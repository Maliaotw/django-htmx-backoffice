from typing import cast

from django.db.models import Q
from django.utils.dateparse import parse_date
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, mixins, serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from backoffice.domain.catalog import selectors as catalog
from backoffice.domain.customers.models import Customer
from backoffice.domain.orders import selectors
from backoffice.domain.orders.models import Order, OrderLine, Shipment
from backoffice.domain.orders.services import CARRIERS, PAYMENT_METHODS
from backoffice.integration.flows import services as flows
from backoffice.platform.sysconfig.services import feature_enabled

from ..common import IDEMPOTENCY_KEY, idempotent
from .base import BaseViewSet, cleaned
from .catalog import Money


class OrderLineOut(serializers.ModelSerializer):
    sku_id = serializers.UUIDField()
    unit_price = Money()
    line_total = Money()
    list_price = Money(allow_null=True)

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
            "list_price",
            "pricing",
        ]


class ShipmentOut(serializers.ModelSerializer):
    class Meta:
        model = Shipment
        fields = ["carrier", "tracking_no", "status", "shipped_at", "delivered_at"]


class OrderOut(serializers.ModelSerializer):
    customer_id = serializers.UUIDField()
    total = Money()
    discount_total = Money()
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
            "kind",
            "discount_total",
            "total",
            "lines",
            "shipment",
            "created_at",
        ]

    def get_shipment(self, order) -> dict | None:
        shipment = getattr(order, "shipment", None)
        return cast(dict, ShipmentOut(shipment).data) if shipment else None


class OrderItemIn(serializers.Serializer):
    sku_code = serializers.CharField()
    quantity = serializers.IntegerField(min_value=1, max_value=999)


class OrderIn(serializers.Serializer):
    customer = serializers.CharField(help_text="客戶編號")
    items = OrderItemIn(many=True, min_length=1, max_length=50)
    recipient_name = serializers.CharField(max_length=100)
    recipient_phone = serializers.CharField(max_length=20)
    shipping_address = serializers.CharField(max_length=200)
    payment_method = serializers.ChoiceField(choices=PAYMENT_METHODS)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class ShipIn(serializers.Serializer):
    carrier = serializers.ChoiceField(choices=CARRIERS, default=CARRIERS[0])


class OrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    """訂單：列表、單筆、代客下單（價格由定價規則算，不接受呼叫端給價）、出貨。"""

    serializer_class = OrderOut
    lookup_url_kwarg = "order_id"
    required_perms = {
        "list": "orders.order.view",
        "retrieve": "orders.order.view",
        "create": "orders.order.create",
        "ship": "orders.order.ship",
    }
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

    @extend_schema(
        summary="代客下單：依目前的價格規則算價、建單並預留庫存（庫存不夠回 422）",
        request=OrderIn,
        responses={201: OrderOut},
        parameters=[IDEMPOTENCY_KEY],
        operation_id="createOrder",
    )
    def create(self, request):
        # 代客下單屬於「價格規則與代客下單」功能開關；列表與查詢不受影響
        if not feature_enabled("pricing"):
            raise exceptions.NotFound()

        def compute():
            body = OrderIn(data=request.data)
            body.is_valid(raise_exception=True)
            d = dict(cleaned(body))
            customer = Customer.objects.filter(number=d.pop("customer").strip().upper()).first()
            if customer is None:
                raise serializers.ValidationError({"customer": ["找不到這個客戶編號"]})
            codes = [x["sku_code"].strip().upper() for x in d["items"]]
            skus = {s.code: s for s in catalog.skus().filter(code__in=codes, status="active")}
            missing = [c for c in codes if c not in skus]
            if missing:
                raise serializers.ValidationError({"items": [f"找不到上架中的 SKU：{', '.join(missing)}"]})
            items = [(skus[c], x["quantity"]) for c, x in zip(codes, d.pop("items"), strict=True)]
            order = flows.place_order(request.user, customer=customer, items=items, **d)
            order = selectors.order_detail().get(pk=order.pk)
            response = Response(OrderOut(order).data, status=201)
            response["Location"] = f"/api/v1/orders/{order.pk}"
            return response

        return idempotent(request, compute)

    @extend_schema(
        summary="出貨：保留量轉出貨；狀態不能出貨回 409",
        request=ShipIn,
        responses=OrderOut,
        operation_id="shipOrder",
    )
    @action(detail=True, methods=["post"])
    def ship(self, request, order_id=None):
        order = self.get_object()
        body = ShipIn(data=request.data)
        body.is_valid(raise_exception=True)
        flows.ship_order(request.user, order, carrier=cleaned(body)["carrier"])
        return Response(OrderOut(selectors.order_detail().get(pk=order.pk)).data)
