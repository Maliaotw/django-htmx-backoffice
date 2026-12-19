from django.db.models import Q
from django.utils.dateparse import parse_date
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers

from backoffice.domain.orders import selectors
from backoffice.domain.orders.models import Order, OrderLine, Shipment

from .base import BaseViewSet
from .catalog import Money


class OrderLineOut(serializers.ModelSerializer):
    sku_id = serializers.UUIDField()
    unit_price = Money()
    line_total = Money()

    class Meta:
        model = OrderLine
        fields = [
            "id",
            "sku_id",
            "sku_code",
            "product_name",
            "options",
            "quantity",
            "unit_price",
            "line_total",
        ]


class ShipmentOut(serializers.ModelSerializer):
    class Meta:
        model = Shipment
        fields = ["carrier", "tracking_no", "status", "shipped_at", "delivered_at"]


class OrderOut(serializers.ModelSerializer):
    customer_id = serializers.UUIDField()
    total = Money()
    lines = OrderLineOut(many=True, read_only=True)
    shipment = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField(source="placed_at")

    class Meta:
        model = Order
        fields = [
            "id",
            "number",
            "customer_id",
            "channel",
            "status",
            "payment_status",
            "total",
            "lines",
            "shipment",
            "created_at",
        ]

    def get_shipment(self, order) -> dict | None:
        shipment = getattr(order, "shipment", None)
        return ShipmentOut(shipment).data if shipment else None


class OrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    """第 1 期只讀：含訂單行、付款與出貨狀態。"""

    serializer_class = OrderOut
    lookup_url_kwarg = "order_id"
    required_perms = {"list": "orders.order.view", "retrieve": "orders.order.view"}
    api_tag = "orders"

    def get_queryset(self):
        qs = selectors.order_detail()
        params = self.request.query_params
        if q := params.get("q", "").strip()[:100]:
            qs = qs.filter(Q(number__icontains=q) | Q(customer__name__icontains=q))
        if statuses := [s for s in params.getlist("status") if s in Order.Status.values]:
            qs = qs.filter(status__in=statuses)
        if customer := params.get("customer_id"):
            qs = qs.filter(customer_id=customer)
        if (after := parse_date(params.get("placed_after", ""))) is not None:
            qs = qs.filter(placed_at__date__gte=after)
        if (before := parse_date(params.get("placed_before", ""))) is not None:
            qs = qs.filter(placed_at__date__lte=before)
        return qs.order_by("-placed_at")

    @extend_schema(
        summary="訂單列表",
        operation_id="listOrders",
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("status", str, many=True, enum=Order.Status.values),
            OpenApiParameter("customer_id", str),
            OpenApiParameter("placed_after", str, description="YYYY-MM-DD"),
            OpenApiParameter("placed_before", str, description="YYYY-MM-DD"),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="單一訂單", operation_id="getOrder")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)
