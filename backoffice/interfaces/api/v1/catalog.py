from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import mixins, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from backoffice.domain.catalog import selectors, services
from backoffice.domain.catalog.models import SKU
from backoffice.foundation.core.exceptions import DomainError

from ..common import IF_MATCH, MoneyField, expected_version, with_etag
from .base import BaseViewSet, cleaned


class CategoryOut(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    children = serializers.ListField(child=serializers.DictField(), help_text="同樣結構的子分類")


class CategoryView(APIView):
    required_perms = "catalog.category.view"
    api_tag = "catalog"

    @extend_schema(summary="樹狀分類", responses=CategoryOut(many=True), operation_id="listCategories")
    def get(self, request):
        return Response(CategoryOut(selectors.category_tree(), many=True).data)


@extend_schema_field(
    {"type": "object", "properties": {"amount": {"type": "string"}, "currency": {"type": "string"}}}
)
class Money(MoneyField):
    pass


class SkuOut(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name")
    category = serializers.CharField(source="product.category.name")
    list_price = Money()
    cost = Money(help_text="只有 catalog.sku.view_cost 才會出現")
    is_active = serializers.BooleanField()

    class Meta:
        model = SKU
        fields = [
            "id",
            "code",
            "product_name",
            "category",
            "options",
            "barcode",
            "list_price",
            "cost",
            "status",
            "is_active",
            "version",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.context.get("can_view_cost"):
            data.pop("cost", None)  # 欄位層級權限：沒有碼就不輸出
        return data


class SkuPatchIn(serializers.Serializer):
    name = serializers.CharField(max_length=200, required=False, help_text="商品名稱（同商品的 SKU 共用）")
    list_price = serializers.DecimalField(max_digits=10, decimal_places=2, required=False)
    cost = serializers.DecimalField(max_digits=10, decimal_places=2, required=False)
    status = serializers.ChoiceField(choices=SKU.Status.choices, required=False)
    barcode = serializers.CharField(max_length=32, required=False, allow_blank=True)


class SkuViewSet(mixins.ListModelMixin, BaseViewSet):
    serializer_class = SkuOut
    lookup_url_kwarg = "sku_id"
    required_perms = {
        "list": "catalog.sku.view",
        "retrieve": "catalog.sku.view",
        "partial_update": "catalog.sku.edit",
    }
    api_tag = "catalog"

    def get_queryset(self):
        qs = selectors.skus()
        params = self.request.query_params
        if q := params.get("q", "").strip()[:100]:
            qs = qs.filter(Q(code__icontains=q) | Q(product__name__icontains=q) | Q(barcode=q))
        if category := params.get("category"):
            qs = qs.filter(product__category__path__contains=f"/{category}/")
        if statuses := [s for s in params.getlist("status") if s in SKU.Status.values]:
            qs = qs.filter(status__in=statuses)
        return qs.order_by("code")

    def get_serializer_context(self):
        return {
            **super().get_serializer_context(),
            "can_view_cost": selectors.can_view_cost(self.request.user),
        }

    @extend_schema(
        summary="SKU 列表",
        operation_id="listSkus",
        parameters=[
            OpenApiParameter("q", str, description="SKU、商品名稱或條碼"),
            OpenApiParameter("category", str, description="分類代碼（含子分類）"),
            OpenApiParameter("status", str, many=True, enum=SKU.Status.values),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def _respond(self, sku):
        return with_etag(Response(self.get_serializer(sku).data), sku.version)

    @extend_schema(summary="單一 SKU（回 ETag）", operation_id="getSku")
    def retrieve(self, request, *args, **kwargs):
        return self._respond(self.get_object())

    @extend_schema(
        summary="修改 SKU（要 If-Match）；版本不符回 412。樂觀鎖：不鎖列，用版本條件更新",
        request=SkuPatchIn,
        responses=SkuOut,
        parameters=[IF_MATCH],
        operation_id="updateSku",
    )
    def partial_update(self, request, sku_id=None):
        sku = self.get_object()
        version = expected_version(request)
        body = SkuPatchIn(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            sku = services.update_sku(request.user, sku, expected_version=version, **cleaned(body))
        except ValueError as exc:
            if isinstance(exc, DomainError):  # StaleVersion 交給例外處理回 412
                raise
            raise serializers.ValidationError({"non_field_errors": [str(exc)]}) from exc
        return self._respond(selectors.skus().get(pk=sku.pk))
