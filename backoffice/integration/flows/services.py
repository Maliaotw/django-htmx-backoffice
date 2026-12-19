"""要同時動到訂單和庫存、而且必須一起成功或一起失敗的動作（不能等事件，否則一邊失敗另一邊已經寫了）。"""

from __future__ import annotations

from django.db import transaction

from backoffice.domain.inventory import selectors as inventory_selectors
from backoffice.domain.inventory import services as inventory
from backoffice.domain.orders import services as orders
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.permissions import authorize
from backoffice.foundation.core.exceptions import DomainError


@transaction.atomic
def ship_order(actor, order: Order, *, carrier: str = orders.CARRIERS[0]) -> Order:
    """出貨：訂單轉已出貨，並把每個品項的保留量轉成出貨（在庫、保留一起減）。"""
    warehouse = inventory_selectors.fulfilment_warehouse(order.customer.city or "")
    if warehouse is None:
        raise DomainError("沒有可以出貨的倉庫")
    authorize(actor, "orders.order.ship")
    authorize(actor, "inventory.stock.view", warehouse)  # 只能出自己倉的貨（北倉看不到南倉 → 404）
    order = orders.ship(actor, order, carrier=carrier)
    for line in order.lines.select_related("sku"):
        if line.sku_id is None:
            continue
        inventory.record_shipment(
            line.sku, warehouse, line.quantity, source_type="order", source_ref=order.number, actor=actor
        )
    return order
