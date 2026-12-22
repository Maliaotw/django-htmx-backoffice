"""要同時動到訂單、庫存、定價，而且必須一起成功或一起失敗的動作（出貨、代客下單）。"""

from __future__ import annotations

from django.db import transaction

from backoffice.domain.inventory import selectors as inventory_selectors
from backoffice.domain.inventory import services as inventory
from backoffice.domain.orders import services as orders
from backoffice.domain.orders.models import Order
from backoffice.domain.pricing import services as pricing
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


def quote_with_stock(customer, items, *, extra_rules=()):
    """試算加上出貨倉的可用量（代客下單畫面用）。回傳 (quote, {sku_id: 可用})。"""
    q = pricing.quote(customer, items, extra_rules=extra_rules)
    warehouse = inventory_selectors.fulfilment_warehouse(getattr(customer, "city", "") or "")
    stock = {line.sku.pk: inventory.available(line.sku, warehouse) if warehouse else 0 for line in q.lines}
    return q, warehouse, stock


@transaction.atomic
def place_order(
    actor,
    *,
    customer,
    items,
    recipient_name: str,
    recipient_phone: str,
    shipping_address: str,
    payment_method: str,
    note: str = "",
) -> Order:
    """代客下單：價格以送出當下的規則重算一次（不信任畫面上的數字），建單並在出貨倉預留庫存。

    任何一個品項庫存不夠就整張不建。
    """
    authorize(actor, "orders.order.create")
    authorize(actor, "pricing.quote.run")
    q, warehouse, stock = quote_with_stock(customer, items)
    if warehouse is None:
        raise DomainError("沒有可以出貨的倉庫")
    short = [
        f"{line.sku.code} 可用 {stock[line.sku.pk]}，要 {line.quantity}"
        for line in q.lines
        if stock[line.sku.pk] < line.quantity
    ]
    if short:
        raise DomainError(f"{warehouse.name}庫存不夠：" + "；".join(short))
    order = orders.create_order(
        actor,
        customer=customer,
        lines=[
            orders.OrderLineIn(line.sku, line.quantity, line.unit_price, line.list_price, line.explain())
            for line in q.lines
        ],
        shipping_fee=q.shipping_fee,
        recipient_name=recipient_name,
        recipient_phone=recipient_phone,
        shipping_address=shipping_address,
        payment_method=payment_method,
        note=note,
    )
    inventory.record_reserve_many(
        [(line.sku, line.quantity) for line in q.lines],
        warehouse,
        source_type="order",
        source_ref=order.number,
        actor=actor,
    )
    return order
