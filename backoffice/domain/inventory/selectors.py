"""庫存的查詢。web 與 API 只透過這裡讀，一律先套倉庫範圍。"""

from __future__ import annotations

from django.db.models import F, Q, QuerySet, Sum

from backoffice.foundation.accounts.scoping import scoped

from .models import PurchaseOrder, ReturnReceipt, StockCount, StockLevel, StockMovement, Warehouse

VIEW = "inventory.stock.view"


def warehouses(user, code: str = VIEW) -> QuerySet[Warehouse]:
    return scoped(user, Warehouse.objects.filter(is_active=True), code)


def levels(user) -> QuerySet[StockLevel]:
    return scoped(
        user, StockLevel.objects.select_related("sku__product__category", "warehouse"), VIEW
    ).annotate(available_qty=F("on_hand") - F("reserved"))


def low_condition() -> Q:
    return Q(safety_stock__gt=0, warehouse__kind=Warehouse.Kind.NORMAL) & Q(
        on_hand__lt=F("reserved") + F("safety_stock")
    )


def movements(user) -> QuerySet[StockMovement]:
    return scoped(user, StockMovement.objects.select_related("sku__product", "warehouse", "actor"), VIEW)


def purchase_orders(user) -> QuerySet[PurchaseOrder]:
    return scoped(
        user, PurchaseOrder.objects.select_related("supplier", "warehouse", "created_by"), "inventory.po.view"
    )


def stock_counts(user) -> QuerySet[StockCount]:
    return scoped(
        user,
        StockCount.objects.select_related("warehouse", "category", "created_by", "approved_by"),
        "inventory.stocktake.view",
    )


def sellable_by_sku(user, sku_ids) -> dict:
    """{sku_id: (可用合計, 是否低於安全庫存)}：只算一般倉、只算使用者範圍內的倉庫。"""
    rows = (
        levels(user)
        .filter(sku_id__in=list(sku_ids), warehouse__kind=Warehouse.Kind.NORMAL)
        .values("sku_id")
        .annotate(avail=Sum(F("on_hand") - F("reserved")), safety=Sum("safety_stock"))
    )
    return {r["sku_id"]: (r["avail"], bool(r["safety"]) and r["avail"] < r["safety"]) for r in rows}


def levels_for_sku(user, sku) -> QuerySet[StockLevel]:
    return levels(user).filter(sku=sku).order_by("warehouse__sort_order")


# 出貨倉：中南部縣市從南倉出，其他從北倉出（示範用的簡單規則，之後可以換成依庫存或距離）
SOUTH_CITIES = ("台中市", "彰化縣", "南投縣", "雲林縣", "嘉義市", "嘉義縣", "台南市", "高雄市", "屏東縣")


def fulfilment_warehouse(city: str) -> Warehouse | None:
    code = "WH-S" if (city or "").startswith(SOUTH_CITIES) else "WH-N"
    return Warehouse.objects.filter(code=code, is_active=True).first()


def defect_warehouse_for(warehouse: Warehouse) -> Warehouse | None:
    """同一個部門的瑕疵倉；沒有就用任何一個瑕疵倉。"""
    qs = Warehouse.objects.filter(kind=Warehouse.Kind.DEFECT, is_active=True)
    return qs.filter(department=warehouse.department).first() or qs.first()


def return_receipts(user, code: str = "inventory.return.inspect") -> QuerySet[ReturnReceipt]:
    return scoped(user, ReturnReceipt.objects.select_related("warehouse", "inspected_by"), code)
