from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import mixins, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from backoffice.domain.catalog import selectors
from backoffice.domain.catalog.models import SKU

from ..common import MoneyField
from .base import BaseViewSet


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
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.context.get("can_view_cost"):
            data.pop("cost", None)  # 欄位層級權限：沒有碼就不輸出
        return data


class SkuViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    serializer_class = SkuOut
    lookup_url_kwarg = "sku_id"
    required_perms = {"list": "catalog.sku.view", "retrieve": "catalog.sku.view"}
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

    @extend_schema(summary="單一 SKU", operation_id="getSku")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)
