"""庫存 API：倉庫、庫存水位、異動流水帳（游標分頁、只讀）、手動調整、進貨單與收貨入庫。

範圍和畫面一樣：倉庫的負責部門不在你的範圍內，就當作不存在（404）。
"""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from backoffice.domain.catalog import selectors as catalog
from backoffice.domain.inventory import selectors, services
from backoffice.domain.inventory.models import (
    PurchaseOrder,
    ReturnReceipt,
    StockLevel,
    StockMovement,
    Warehouse,
)

from ..common import IDEMPOTENCY_KEY, expected_version, idempotent, with_etag
from ..pagination import Cursor
from .base import BaseViewSet


class NewestFirst(Cursor):
    ordering = ("-created_at", "-id")


class WarehouseOut(serializers.ModelSerializer):
    class Meta:
        model = Warehouse
        fields = ["id", "code", "name", "kind", "sellable"]


class StockLevelOut(serializers.ModelSerializer):
    sku_id = serializers.UUIDField()
    sku_code = serializers.CharField(source="sku.code")
    product_name = serializers.CharField(source="sku.product.name")
    warehouse = serializers.CharField(source="warehouse.code")
    available = serializers.IntegerField()
    below_safety = serializers.BooleanField(source="is_low")

    class Meta:
        model = StockLevel
        fields = [
            "id",
            "sku_id",
            "sku_code",
            "product_name",
            "warehouse",
            "on_hand",
            "reserved",
            "available",
            "safety_stock",
            "below_safety",
        ]


class MovementOut(serializers.ModelSerializer):
    sku_code = serializers.CharField(source="sku.code")
    warehouse = serializers.CharField(source="warehouse.code")
    actor = serializers.CharField(source="actor.name", default=None)

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "created_at",
            "sku_code",
            "warehouse",
            "type",
            "quantity",
            "reserved_delta",
            "on_hand_after",
            "reserved_after",
            "reason",
            "note",
            "source_type",
            "source_ref",
            "actor",
        ]


class WarehouseViewSet(mixins.ListModelMixin, BaseViewSet):
    serializer_class = WarehouseOut
    pagination_class = None
    required_perms = {"list": "inventory.stock.view"}
    api_tag = "inventory"

    def get_queryset(self):
        return selectors.warehouses(self.request.user)

    @extend_schema(summary="倉庫（只列你範圍內的）", operation_id="listWarehouses")
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)


class StockLevelViewSet(mixins.ListModelMixin, BaseViewSet):
    serializer_class = StockLevelOut
    required_perms = {"list": "inventory.stock.view"}
    api_tag = "inventory"

    def get_queryset(self):
        qs = selectors.levels(self.request.user)
        params = self.request.query_params
        if wh := params.get("warehouse"):
            qs = qs.filter(warehouse__code=wh)
        if sku := params.get("sku"):
            qs = qs.filter(sku__code=sku)
        if params.get("below_safety") in ("true", "1"):
            qs = qs.filter(selectors.low_condition())
        return qs.order_by("sku__code", "warehouse__sort_order")

    @extend_schema(
        summary="庫存水位（每 SKU 每倉一筆）",
        operation_id="listStockLevels",
        parameters=[
            OpenApiParameter("warehouse", str, description="倉庫代碼"),
            OpenApiParameter("sku", str, description="SKU 代碼"),
            OpenApiParameter("below_safety", bool, description="只看低於安全庫存的"),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)


class StockMovementViewSet(mixins.ListModelMixin, BaseViewSet):
    serializer_class = MovementOut
    pagination_class = NewestFirst
    required_perms = {"list": "inventory.stock.view"}
    api_tag = "inventory"

    def get_queryset(self):
        qs = selectors.movements(self.request.user)
        params = self.request.query_params
        if wh := params.get("warehouse"):
            qs = qs.filter(warehouse__code=wh)
        if sku := params.get("sku"):
            qs = qs.filter(sku__code=sku)
        if types := [t for t in params.getlist("type") if t in StockMovement.Type.values]:
            qs = qs.filter(type__in=types)
        return qs

    @extend_schema(
        summary="庫存異動流水帳（只讀，新的在前，游標分頁）",
        operation_id="listStockMovements",
        parameters=[
            OpenApiParameter("warehouse", str),
            OpenApiParameter("sku", str),
            OpenApiParameter("type", str, many=True, enum=StockMovement.Type.values),
            OpenApiParameter("cursor", str),
            OpenApiParameter("limit", int),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)


class AdjustmentIn(serializers.Serializer):
    stock_level_id = serializers.UUIDField()
    quantity = serializers.IntegerField(help_text="正數增加、負數減少，不能是 0")
    reason = serializers.ChoiceField(choices=StockMovement.Reason.choices)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")

    def validate_quantity(self, value):
        if value == 0:
            raise serializers.ValidationError("數量不能是 0")
        return value


class StockAdjustmentViewSet(BaseViewSet):
    required_perms = {"create": "inventory.stock.adjust"}
    api_tag = "inventory"

    @extend_schema(
        summary="手動調整庫存（原因必填，產生一筆異動）",
        request=AdjustmentIn,
        responses={201: MovementOut},
        parameters=[IDEMPOTENCY_KEY],
        operation_id="createStockAdjustment",
    )
    def create(self, request):
        def compute():
            body = AdjustmentIn(data=request.data)
            body.is_valid(raise_exception=True)
            d = body.validated_data
            level = get_object_or_404(selectors.levels(request.user), pk=d["stock_level_id"])
            movement = services.adjust(
                request.user, level, quantity=d["quantity"], reason=d["reason"], note=d["note"]
            )
            return Response(MovementOut(movement).data, status=201)

        return idempotent(request, compute)


class POLineOut(serializers.Serializer):
    id = serializers.UUIDField()
    sku_code = serializers.CharField(source="sku.code")
    quantity_ordered = serializers.IntegerField()
    quantity_received = serializers.IntegerField()
    outstanding = serializers.IntegerField()


class PurchaseOrderOut(serializers.ModelSerializer):
    supplier = serializers.CharField(source="supplier.code")
    warehouse = serializers.CharField(source="warehouse.code")
    lines = POLineOut(many=True, read_only=True)

    class Meta:
        model = PurchaseOrder
        fields = [
            "id",
            "number",
            "supplier",
            "warehouse",
            "status",
            "expected_at",
            "note",
            "ordered_at",
            "received_at",
            "version",
            "lines",
        ]


class POLineIn(serializers.Serializer):
    sku_code = serializers.CharField(max_length=60)
    quantity = serializers.IntegerField(min_value=1)


class PurchaseOrderIn(serializers.Serializer):
    supplier = serializers.CharField(max_length=20, help_text="供應商代碼")
    warehouse = serializers.CharField(max_length=20, help_text="入庫倉代碼（一般倉）")
    expected_at = serializers.DateField(required=False, allow_null=True, default=None)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    lines = POLineIn(many=True, min_length=1)
    place_order = serializers.BooleanField(default=False, help_text="建立後直接下單（否則是草稿）")


class ReceiveLineIn(serializers.Serializer):
    line_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=0)


class ReceiveIn(serializers.Serializer):
    lines = ReceiveLineIn(many=True, min_length=1)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class PurchaseOrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    serializer_class = PurchaseOrderOut
    lookup_url_kwarg = "purchase_order_id"
    required_perms = {
        "list": "inventory.po.view",
        "retrieve": "inventory.po.view",
        "create": "inventory.po.edit",
        "receive": "inventory.po.receive",
    }
    api_tag = "inventory"

    def get_queryset(self):
        qs = selectors.purchase_orders(self.request.user).prefetch_related("lines__sku")
        if statuses := [
            s for s in self.request.query_params.getlist("status") if s in PurchaseOrder.Status.values
        ]:
            qs = qs.filter(status__in=statuses)
        return qs.order_by("-created_at")

    def _respond(self, po, status=200):
        po = self.get_queryset().get(pk=po.pk)
        return with_etag(Response(PurchaseOrderOut(po).data, status=status), po.version)

    @extend_schema(
        summary="進貨單列表",
        operation_id="listPurchaseOrders",
        parameters=[OpenApiParameter("status", str, many=True, enum=PurchaseOrder.Status.values)],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="單一進貨單（回 ETag）", operation_id="getPurchaseOrder")
    def retrieve(self, request, *args, **kwargs):
        return self._respond(self.get_object())

    @extend_schema(
        summary="建立進貨單（草稿，可選直接下單）；進價帶 SKU 成本",
        request=PurchaseOrderIn,
        responses={201: PurchaseOrderOut},
        parameters=[IDEMPOTENCY_KEY],
        operation_id="createPurchaseOrder",
    )
    def create(self, request):
        def compute():
            body = PurchaseOrderIn(data=request.data)
            body.is_valid(raise_exception=True)
            d = body.validated_data
            supplier = get_object_or_404(catalog.suppliers(), code=d["supplier"])
            warehouse = get_object_or_404(
                selectors.warehouses(request.user, "inventory.po.edit"), code=d["warehouse"]
            )
            skus = {s.code: s for s in catalog.skus().filter(code__in=[x["sku_code"] for x in d["lines"]])}
            missing = [x["sku_code"] for x in d["lines"] if x["sku_code"] not in skus]
            if missing:
                raise serializers.ValidationError({"lines": [f"找不到 SKU：{', '.join(missing)}"]})
            po = services.create_purchase_order(
                request.user,
                supplier=supplier,
                warehouse=warehouse,
                lines=[services.POLineIn(skus[x["sku_code"]], x["quantity"]) for x in d["lines"]],
                expected_at=d["expected_at"],
                note=d["note"],
            )
            if d["place_order"]:
                services.place_order(request.user, po)
            response = self._respond(po, status=201)
            response["Location"] = f"/api/v1/purchase-orders/{po.pk}"
            return response

        return idempotent(request, compute)

    @extend_schema(
        summary="收貨入庫（可分批；收超過未收量回 422）",
        request=ReceiveIn,
        responses=PurchaseOrderOut,
        parameters=[
            OpenApiParameter(
                "If-Match", str, OpenApiParameter.HEADER, required=False, description="可選：版本不符回 412"
            )
        ],
        operation_id="receivePurchaseOrder",
    )
    @action(detail=True, methods=["post"])
    def receive(self, request, purchase_order_id=None):
        po = self.get_object()
        body = ReceiveIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        services.receive(
            request.user,
            po,
            {str(x["line_id"]): x["quantity"] for x in d["lines"]},
            note=d["note"],
            expected_version=expected_version(request, required=False),
        )
        return self._respond(po)


# ---------- 退貨驗收（2b） ----------


class ReturnLineOut(serializers.Serializer):
    id = serializers.UUIDField()
    sku_code = serializers.CharField(source="sku.code")
    quantity_expected = serializers.IntegerField()
    good_qty = serializers.IntegerField()
    defect_qty = serializers.IntegerField()
    missing_qty = serializers.IntegerField()


class ReturnReceiptOut(serializers.ModelSerializer):
    warehouse = serializers.CharField(source="warehouse.code")
    lines = ReturnLineOut(many=True, read_only=True)

    class Meta:
        model = ReturnReceipt
        fields = [
            "id",
            "number",
            "warehouse",
            "status",
            "kind_label",
            "source_type",
            "source_ref",
            "note",
            "inspected_at",
            "created_at",
            "lines",
        ]


class InspectLineIn(serializers.Serializer):
    line_id = serializers.UUIDField()
    good = serializers.IntegerField(min_value=0)
    defect = serializers.IntegerField(min_value=0, default=0)


class InspectIn(serializers.Serializer):
    lines = InspectLineIn(many=True, min_length=1)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class ReturnReceiptViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    serializer_class = ReturnReceiptOut
    lookup_url_kwarg = "return_receipt_id"
    required_perms = {
        "list": "inventory.return.inspect",
        "retrieve": "inventory.return.inspect",
        "inspect": "inventory.return.inspect",
    }
    api_tag = "inventory"

    def get_queryset(self):
        qs = selectors.return_receipts(self.request.user).prefetch_related("lines__sku")
        if statuses := [
            s for s in self.request.query_params.getlist("status") if s in ReturnReceipt.Status.values
        ]:
            qs = qs.filter(status__in=statuses)
        return qs.order_by("-created_at")

    @extend_schema(
        summary="退貨入庫單列表（售後核准退換貨後自動建立；只列你負責的倉）",
        operation_id="listReturnReceipts",
        parameters=[OpenApiParameter("status", str, many=True, enum=ReturnReceipt.Status.values)],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="單一退貨入庫單", operation_id="getReturnReceipt")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(
        summary="驗收：每個品項的良品與瑕疵數（良品回收貨倉、瑕疵進瑕疵倉，並通知售後）",
        request=InspectIn,
        responses=ReturnReceiptOut,
        operation_id="inspectReturnReceipt",
    )
    @action(detail=True, methods=["post"])
    def inspect(self, request, return_receipt_id=None):
        receipt = self.get_object()
        body = InspectIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        services.inspect_return(
            request.user,
            receipt,
            {str(x["line_id"]): (x["good"], x["defect"]) for x in d["lines"]},
            note=d["note"],
        )
        return Response(ReturnReceiptOut(self.get_queryset().get(pk=receipt.pk)).data)
