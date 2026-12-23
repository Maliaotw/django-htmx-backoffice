from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from backoffice.domain.customers import pii, segments, selectors, services
from backoffice.domain.customers.models import Customer, Interaction
from backoffice.integration.crm import overview as crm_overview

from .base import BaseViewSet, cleaned


class CustomerOut(serializers.ModelSerializer):
    phone = serializers.CharField(help_text="預設遮罩，例如 0912-•••-678")
    email = serializers.CharField(help_text="預設遮罩")
    address = serializers.CharField()
    pii_masked = serializers.BooleanField()

    class Meta:
        model = Customer
        fields = [
            "id",
            "number",
            "name",
            "tier",
            "city",
            "phone",
            "email",
            "address",
            "pii_masked",
            "tags",
            "created_at",
        ]


def _row(customer, contact) -> dict:
    return {
        "id": customer.pk,
        "number": customer.number,
        "name": customer.name,
        "tier": customer.tier,
        "city": customer.city,
        "phone": contact.phone,
        "email": contact.email,
        "address": contact.address,
        "pii_masked": contact.masked,
        "tags": customer.tags,
        "created_at": customer.created_at,
    }


class SegmentOut(serializers.Serializer):
    key = serializers.CharField(allow_null=True)
    label = serializers.CharField()
    r = serializers.IntegerField(allow_null=True)
    f = serializers.IntegerField(allow_null=True)
    m = serializers.IntegerField(allow_null=True)
    previous = serializers.CharField(allow_null=True, help_text="上一次計算時的分群；沒變就是 null")
    explanation = serializers.CharField()
    scored_at = serializers.DateTimeField(allow_null=True)


class InteractionOut(serializers.ModelSerializer):
    created_by = serializers.CharField(source="created_by.name", default="", allow_null=True)

    class Meta:
        model = Interaction
        fields = ["id", "kind", "summary", "body", "occurred_at", "follow_up_on", "created_by", "created_at"]


class InteractionIn(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Interaction.Kind.choices)
    summary = serializers.CharField(max_length=120)
    body = serializers.CharField(required=False, allow_blank=True, default="", max_length=4000)
    occurred_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    follow_up_on = serializers.DateField(required=False, allow_null=True, default=None)


class TimelineOut(serializers.Serializer):
    kind = serializers.CharField(help_text="order（訂單）、ticket（工單）或 interaction（互動紀錄）")
    at = serializers.DateTimeField()
    title = serializers.CharField()
    detail = serializers.CharField()
    number = serializers.CharField(allow_blank=True)


class RuleOut(serializers.Serializer):
    number = serializers.CharField()
    name = serializers.CharField()
    kind = serializers.CharField()
    discount_label = serializers.CharField()
    target_label = serializers.CharField()


class OverviewOut(serializers.Serializer):
    customer = CustomerOut()
    stats = serializers.DictField(help_text="total、orders、last、avg、return_rate")
    segment = SegmentOut(allow_null=True, help_text="沒有 customers.segment.view 時是 null")
    price_rules = RuleOut(many=True, allow_null=True, help_text="沒有 pricing.rule.view 時是 null")
    timeline = TimelineOut(many=True, help_text="訂單、你範圍內的工單、互動紀錄（有權限才列），新的在前")


def _segment_out(info) -> dict | None:
    if info is None:
        return None
    return {
        "key": info.current.key if info.current else None,
        "label": info.current.label if info.current else "尚未分群",
        "r": info.r,
        "f": info.f,
        "m": info.m,
        "previous": info.previous.key if info.previous else None,
        "explanation": info.explanation,
        "scored_at": info.scored_at,
    }


def _overview_out(ov) -> dict:
    stats = dict(ov.stats)
    for key in ("total", "avg"):
        stats[key] = str(stats[key]) if stats[key] is not None else None
    return {
        "customer": _row(ov.customer, ov.contact),
        "stats": stats,
        "segment": _segment_out(ov.segment),
        "price_rules": None
        if ov.price_rules is None
        else [
            {
                "number": r.number,
                "name": r.name,
                "kind": r.kind,
                "discount_label": r.discount_label,
                "target_label": r.target_label,
            }
            for r in ov.price_rules
        ],
        "timeline": [
            {"kind": t.kind, "at": t.at, "title": t.title, "detail": t.detail, "number": t.number}
            for t in ov.timeline
        ],
    }


class CustomerViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    """列表一律遮罩；單一客戶在有 customers.pii.view 時給全文，並寫一筆稽核。

    客戶 360（overview）跟後台客戶頁共用 integration.crm.overview：工單只列呼叫者範圍內的，
    互動、分群、價格規則各要自己的權限碼，沒有就回 null；個資一律遮罩。
    """

    serializer_class = CustomerOut
    lookup_url_kwarg = "customer_id"
    required_perms = {
        "list": "customers.customer.view",
        "retrieve": "customers.customer.view",
        "overview": "customers.customer.view",
        "interactions": "customers.interaction.view",
        "add_interaction": "customers.interaction.create",
    }
    api_tag = "customers"

    def get_queryset(self):
        qs = selectors.customers()
        params = self.request.query_params
        if q := params.get("q", "").strip()[:100]:
            cond = Q(name__icontains=q) | Q(number__iexact=q)
            if (phone := selectors.phone_match(q)) is not None:
                cond |= phone  # 手機加密了：完整手機改用雜湊比對
            qs = qs.filter(cond)
        if tiers := [t for t in params.getlist("tier") if t in Customer.Tier.values]:
            qs = qs.filter(tier__in=tiers)
        return qs.order_by("number")

    @extend_schema(
        summary="客戶列表（個資遮罩）",
        operation_id="listCustomers",
        parameters=[
            OpenApiParameter("q", str, description="姓名（部分）、客戶編號或完整手機"),
            OpenApiParameter("tier", str, many=True, enum=Customer.Tier.values),
        ],
    )
    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.get_queryset()) or []
        rows = [_row(c, selectors.masked_contact(c)) for c in page]
        return self.get_paginated_response(CustomerOut(rows, many=True).data)

    @extend_schema(summary="單一客戶", operation_id="getCustomer")
    def retrieve(self, request, *args, **kwargs):
        customer = self.get_object()
        if selectors.can_reveal(request.user):
            contact = services.reveal_pii(request.user, customer)
        else:
            contact = selectors.masked_contact(customer)
        return Response(CustomerOut(_row(customer, contact)).data)

    @extend_schema(
        summary="客戶 360：訂單、工單、互動、分群、適用價格規則",
        operation_id="getCustomerOverview",
        responses=OverviewOut,
    )
    @action(detail=True, methods=["get"])
    def overview(self, request, customer_id=None):
        data = _overview_out(crm_overview.build(request.user, self.get_object()))
        return Response(OverviewOut(data).data)

    @extend_schema(
        summary="客戶的互動紀錄（新的在前）",
        operation_id="listCustomerInteractions",
        responses=InteractionOut(many=True),
    )
    @action(detail=True, methods=["get"])
    def interactions(self, request, customer_id=None):
        page = self.paginate_queryset(selectors.interactions_for(self.get_object()))
        return self.get_paginated_response(InteractionOut(page, many=True).data)

    @extend_schema(
        summary="新增互動紀錄",
        operation_id="createCustomerInteraction",
        request=InteractionIn,
        responses={201: InteractionOut},
    )
    @interactions.mapping.post
    def add_interaction(self, request, customer_id=None):
        customer = self.get_object()
        body = InteractionIn(data=request.data)
        body.is_valid(raise_exception=True)
        item = services.add_interaction(request.user, customer, **cleaned(body))
        return Response(InteractionOut(item).data, status=201)


# ── 分群 ──────────────────────────────────────────────


class SegmentSummaryOut(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    rule = serializers.CharField()
    meaning = serializers.CharField()
    action = serializers.CharField()
    count = serializers.IntegerField()
    share = serializers.FloatField(help_text="佔有消費客戶的百分比")
    avg_monetary = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)


class SegmentMemberOut(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    name = serializers.CharField()
    tier = serializers.CharField()
    recency_days = serializers.IntegerField()
    frequency = serializers.IntegerField()
    monetary = serializers.DecimalField(max_digits=12, decimal_places=2)
    r = serializers.IntegerField()
    f = serializers.IntegerField()
    m = serializers.IntegerField()
    email = serializers.CharField(help_text="遮罩")
    phone = serializers.CharField(help_text="遮罩")


class SegmentViewSet(BaseViewSet):
    """RFM 分群：最近一次計算的各群人數，以及某一群的客戶（個資遮罩）。"""

    lookup_url_kwarg = "key"
    lookup_value_regex = "[^/]+"  # 不合法的分群代碼回 404，但先檢查權限
    required_perms = {"list": "customers.segment.view", "customers": "customers.segment.view"}
    api_tag = "customers"
    serializer_class = SegmentSummaryOut

    @extend_schema(summary="各分群人數（最近一次計算）", operation_id="listSegments")
    def list(self, request):
        rows = [
            {
                "key": c["segment"].key,
                "label": c["segment"].label,
                "rule": c["segment"].rule,
                "meaning": c["segment"].meaning,
                "action": c["segment"].action,
                "count": c["count"],
                "share": c["share"],
                "avg_monetary": c["avg_monetary"],
            }
            for c in selectors.segment_overview()
        ]
        return Response(SegmentSummaryOut(rows, many=True).data)

    @extend_schema(
        summary="某一分群的客戶（依消費分數高到低）",
        operation_id="listSegmentCustomers",
        responses=SegmentMemberOut(many=True),
    )
    @action(detail=True, methods=["get"])
    def customers(self, request, key: str = ""):
        if segments.get(key) is None:
            raise NotFound("沒有這個分群")
        qs = selectors.segment_members(selectors.latest_run(), key)
        page = self.paginate_queryset(qs) or []
        rows = [
            {
                "id": s.customer_id,
                "number": s.customer.number,
                "name": s.customer.name,
                "tier": s.customer.tier,
                "recency_days": s.recency_days,
                "frequency": s.frequency,
                "monetary": s.monetary,
                "r": s.r_score,
                "f": s.f_score,
                "m": s.m_score,
                "email": pii.mask_email(s.customer.email),
                "phone": pii.mask_phone(s.customer.phone),
            }
            for s in page
        ]
        return self.get_paginated_response(SegmentMemberOut(rows, many=True).data)
