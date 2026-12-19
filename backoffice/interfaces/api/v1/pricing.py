"""定價（2c）：價格規則（唯讀）與報價試算。建立、核准規則只在後台畫面做（要看試算再決定）。"""

from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers
from rest_framework.response import Response

from backoffice.domain.catalog import selectors as catalog
from backoffice.domain.customers.models import Customer
from backoffice.domain.pricing import selectors, services
from backoffice.domain.pricing.models import PriceRule

from ..pagination import Cursor
from .base import BaseViewSet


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
            "category",
            "sku",
            "min_qty",
            "starts_at",
            "ends_at",
            "priority",
            "stackable",
        ]

    def get_state(self, obj) -> str:
        return obj.state_label()


class PriceRuleViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    serializer_class = PriceRuleOut
    lookup_url_kwarg = "price_rule_id"
    required_perms = {"list": "pricing.rule.view", "retrieve": "pricing.rule.view"}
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

    @extend_schema(summary="單一價格規則", operation_id="getPriceRule")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)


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
