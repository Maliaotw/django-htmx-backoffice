"""定價（2c）：價格規則（唯讀）與報價試算。建立、核准規則只在後台畫面做（要看試算再決定）。"""

from decimal import Decimal

from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from backoffice.domain.catalog import selectors as catalog
from backoffice.domain.catalog.models import SKU, Category
from backoffice.domain.customers.models import Customer
from backoffice.domain.pricing import selectors, services
from backoffice.domain.pricing.models import PriceRule

from ..common import IDEMPOTENCY_KEY, expected_version, idempotent, with_etag
from ..pagination import Cursor
from .base import BaseViewSet

IF_MATCH = OpenApiParameter(
    "If-Match", str, OpenApiParameter.HEADER, required=True, description="取自 GET 的 ETag"
)


class PriceRuleOut(serializers.ModelSerializer):
    customer = serializers.CharField(source="customer.number", allow_null=True, default=None)
    category = serializers.CharField(source="category.code", allow_null=True, default=None)
    sku = serializers.CharField(source="sku.code", allow_null=True, default=None)
    discount_label = serializers.CharField()
    state = serializers.SerializerMethodField()

    class Meta:
        model = PriceRule
        fields = [
            "id",
            "number",
            "name",
            "kind",
            "status",
            "state",
            "percent_off",
            "discount_label",
            "customer",
            "tier",
            "segment",
            "category",
            "sku",
            "min_qty",
            "starts_at",
            "ends_at",
            "priority",
            "stackable",
            "note",
            "decision_reason",
            "version",
        ]

    def get_state(self, obj) -> str:
        return obj.state_label()


class PriceRuleIn(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    kind = serializers.ChoiceField(choices=PriceRule.Kind.choices)
    percent_off = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0.5"),
        max_value=Decimal("50"),
        help_text="15 代表 85 折",
    )
    customer = serializers.CharField(required=False, allow_blank=True, default="", help_text="客戶編號")
    tier = serializers.CharField(required=False, allow_blank=True, default="")
    segment = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="分群代碼，例如 at_risk（分群活動才要填）"
    )
    category = serializers.CharField(required=False, allow_blank=True, default="", help_text="分類代碼")
    sku = serializers.CharField(required=False, allow_blank=True, default="", help_text="SKU 代碼")
    min_qty = serializers.IntegerField(min_value=1, default=1)
    starts_at = serializers.DateTimeField(required=False)
    ends_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    priority = serializers.IntegerField(min_value=1, max_value=999, default=100)
    stackable = serializers.BooleanField(default=False)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    submit = serializers.BooleanField(default=True, help_text="false 只存草稿")

    def to_values(self) -> tuple[dict, bool]:
        d = dict(self.validated_data)
        submit = d.pop("submit", True)
        errors = {}
        for key, model, field in (
            ("customer", Customer, "number"),
            ("category", Category, "code"),
            ("sku", SKU, "code"),
        ):
            raw = (d.get(key) or "").strip()
            if not raw:
                d[key] = None
                continue
            obj = model.objects.filter(**{field: raw.upper() if key != "category" else raw}).first()
            if obj is None:
                errors[key] = [f"找不到 {raw}"]
            d[key] = obj
        if errors:
            raise serializers.ValidationError(errors)
        if not d.get("starts_at"):
            d.pop("starts_at", None)
        return d, submit


class RejectIn(serializers.Serializer):
    reason = serializers.CharField(max_length=200)


class PriceRuleViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    feature = "pricing"
    serializer_class = PriceRuleOut
    lookup_url_kwarg = "price_rule_id"
    required_perms = {
        "list": "pricing.rule.view",
        "retrieve": "pricing.rule.view",
        "create": "pricing.rule.edit",
        "partial_update": "pricing.rule.edit",
        "submit": "pricing.rule.edit",
        "approve": "pricing.rule.approve",
        "reject": "pricing.rule.approve",
    }
    api_tag = "pricing"
    pagination_class = Cursor

    def get_queryset(self):
        qs = selectors.rules()
        params = self.request.query_params
        if statuses := [s for s in params.getlist("status") if s in PriceRule.Status.values]:
            qs = qs.filter(status__in=statuses)
        if customer := params.get("customer"):
            qs = qs.filter(Q(customer__number=customer))
        return qs.order_by("priority", "number")

    @extend_schema(
        summary="價格規則列表",
        operation_id="listPriceRules",
        parameters=[
            OpenApiParameter("status", str, many=True, enum=PriceRule.Status.values),
            OpenApiParameter("customer", str, description="客戶編號，只列這位客戶的專屬價"),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def _respond(self, rule, status=200):
        rule = self.get_queryset().get(pk=rule.pk)
        return with_etag(Response(PriceRuleOut(rule).data, status=status), rule.version)

    @extend_schema(summary="單一價格規則（回 ETag）", operation_id="getPriceRule")
    def retrieve(self, request, *args, **kwargs):
        return self._respond(self.get_object())

    @extend_schema(
        summary="建立價格規則；送出時折扣超過門檻會轉待核准",
        request=PriceRuleIn,
        responses={201: PriceRuleOut},
        parameters=[IDEMPOTENCY_KEY],
        operation_id="createPriceRule",
    )
    def create(self, request):
        def compute():
            body = PriceRuleIn(data=request.data)
            body.is_valid(raise_exception=True)
            values, submit = body.to_values()
            rule = services.create_rule(request.user, submit=submit, **values)
            response = self._respond(rule, status=201)
            response["Location"] = f"/api/v1/price-rules/{rule.pk}"
            return response

        return idempotent(request, compute)

    @extend_schema(
        summary="修改價格規則（要 If-Match）；改了已核准的規則會重新送出",
        request=PriceRuleIn(partial=True),
        responses=PriceRuleOut,
        parameters=[IF_MATCH],
        operation_id="updatePriceRule",
    )
    def partial_update(self, request, price_rule_id=None):
        rule = self.get_object()
        version = expected_version(request)
        body = PriceRuleIn(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        values, submit = body.to_values()
        values = {k: v for k, v in values.items() if k in request.data}
        rule = services.update_rule(request.user, rule, expected_version=version, submit=submit, **values)
        return self._respond(rule)

    @extend_schema(
        summary="送出草稿或被退回的規則", request=None, responses=PriceRuleOut, operation_id="submitPriceRule"
    )
    @action(detail=True, methods=["post"])
    def submit(self, request, price_rule_id=None):
        return self._respond(services.submit_rule(request.user, self.get_object()))

    @extend_schema(
        summary="核准（不能核准自己建立的規則）",
        request=None,
        responses=PriceRuleOut,
        operation_id="approvePriceRule",
    )
    @action(detail=True, methods=["post"])
    def approve(self, request, price_rule_id=None):
        return self._respond(services.approve_rule(request.user, self.get_object()))

    @extend_schema(
        summary="退回（要寫原因）", request=RejectIn, responses=PriceRuleOut, operation_id="rejectPriceRule"
    )
    @action(detail=True, methods=["post"])
    def reject(self, request, price_rule_id=None):
        body = RejectIn(data=request.data)
        body.is_valid(raise_exception=True)
        return self._respond(
            services.reject_rule(request.user, self.get_object(), reason=body.validated_data["reason"])
        )


class QuoteItemIn(serializers.Serializer):
    sku_code = serializers.CharField()
    quantity = serializers.IntegerField(min_value=1, max_value=999)


class QuoteIn(serializers.Serializer):
    customer = serializers.CharField(required=False, allow_blank=True, default="", help_text="客戶編號")
    items = QuoteItemIn(many=True, min_length=1, max_length=50)


class StepOut(serializers.Serializer):
    rule = serializers.CharField(source="rule.number")
    name = serializers.CharField(source="rule.name")
    discount_label = serializers.CharField(source="rule.discount_label")
    before = serializers.DecimalField(max_digits=10, decimal_places=0)
    after = serializers.DecimalField(max_digits=10, decimal_places=0)


class QuoteLineOut(serializers.Serializer):
    sku_code = serializers.CharField(source="sku.code")
    quantity = serializers.IntegerField()
    list_price = serializers.DecimalField(max_digits=10, decimal_places=0)
    unit_price = serializers.DecimalField(max_digits=10, decimal_places=0)
    line_total = serializers.DecimalField(max_digits=12, decimal_places=0)
    steps = StepOut(many=True)
    explanation = serializers.ListField(child=serializers.CharField(), source="explain")


class QuoteOut(serializers.Serializer):
    customer = serializers.CharField(source="customer.number", allow_null=True, default=None)
    lines = QuoteLineOut(many=True)
    list_subtotal = serializers.DecimalField(max_digits=12, decimal_places=0)
    discount_total = serializers.DecimalField(max_digits=12, decimal_places=0)
    shipping_fee = serializers.DecimalField(max_digits=10, decimal_places=0)
    total = serializers.DecimalField(max_digits=12, decimal_places=0)


class QuoteViewSet(BaseViewSet):
    feature = "pricing"
    required_perms = {"create": "pricing.quote.run"}
    api_tag = "pricing"

    @extend_schema(
        summary="報價試算：依目前生效的價格規則算出每個品項的價格，並列出每一步套用了哪條規則",
        request=QuoteIn,
        responses=QuoteOut,
        operation_id="createQuote",
    )
    def create(self, request):
        body = QuoteIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        customer = None
        if d["customer"]:
            customer = Customer.objects.filter(number=d["customer"].strip().upper()).first()
            if customer is None:
                raise serializers.ValidationError({"customer": ["找不到這個客戶編號"]})
        codes = [x["sku_code"].strip().upper() for x in d["items"]]
        skus = {s.code: s for s in catalog.skus().filter(code__in=codes).select_related("product__category")}
        missing = [c for c in codes if c not in skus]
        if missing:
            raise serializers.ValidationError({"items": [f"找不到 SKU：{', '.join(missing)}"]})
        quote = services.quote(
            customer, [(skus[c], x["quantity"]) for c, x in zip(codes, d["items"], strict=True)]
        )
        return Response(QuoteOut(quote).data)
