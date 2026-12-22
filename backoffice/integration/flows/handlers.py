"""跨模組流程：只訂閱事件、呼叫各 app 的 service，自己不存業務資料（只存已處理的事件編號防重複）。

事件                    做什麼
ticket.return_approved  建一張待收貨的退貨入庫單，工單轉「待收貨」
ticket.exchange_approved 檢查新品可用量：夠就建金額 0 的換貨出貨單並預留、建退貨入庫單；不夠就退回客服
return_receipt.inspected 把驗收結果寫回工單：退貨轉「待退款」、換貨轉「已驗收」
ticket.closed           工單在「待收貨」就結案（顧客沒寄回）→ 取消還沒驗收的退貨入庫單

售後只管工單狀態；驗收、預留和換貨出貨都是這裡接到事件後去叫庫存和訂單做。
"""

from __future__ import annotations

import logging
from functools import wraps

from django.db import IntegrityError, transaction

from backoffice.domain.aftersales import services as aftersales
from backoffice.domain.aftersales.models import Ticket
from backoffice.domain.inventory import selectors as inventory_selectors
from backoffice.domain.inventory import services as inventory
from backoffice.domain.inventory.models import ReturnReceipt
from backoffice.domain.orders import services as orders
from backoffice.foundation.accounts.models import User
from backoffice.foundation.core import events

from .models import ProcessedEvent

logger = logging.getLogger(__name__)


def once(event_name: str, id_field: str):
    """同一個事件（名稱 + 對象 id）只處理一次；處理和記錄在同一個交易裡。"""

    def decorator(func):
        @wraps(func)
        def wrapper(**payload):
            key = f"{event_name}:{payload[id_field]}"
            if ProcessedEvent.objects.filter(key=key).exists():
                return None
            try:
                with transaction.atomic():
                    result = func(**payload)
                    ProcessedEvent.objects.create(key=key, result=str(result or "")[:200])
            except IntegrityError:
                return None  # 另一個 worker 同時處理完了
            return result

        events.subscribe(event_name)(wrapper)
        wrapper.raw = func
        return wrapper

    return decorator


def _ticket(ticket_id) -> Ticket:
    return Ticket.objects.select_related("order__customer", "customer").get(pk=ticket_id)


def _warehouse_for(ticket: Ticket):
    """退回和換貨都走原訂單出貨的那個倉（依收件縣市）。"""
    return inventory_selectors.fulfilment_warehouse(ticket.order.customer.city if ticket.order_id else "")


def _return_lines(ticket: Ticket):
    return [
        inventory.ReturnLineIn(line.order_line.sku, line.quantity, str(line.pk))
        for line in ticket.lines.select_related("order_line__sku")
    ]


def _create_receipt(ticket: Ticket, warehouse):
    return inventory.create_return_receipt(
        warehouse=warehouse,
        source_ref=ticket.number,
        lines=_return_lines(ticket),
        kind_label=ticket.get_type_display(),
        customer_label=f"{ticket.customer.name}（{ticket.customer.number}）",
    )


@once("ticket.return_approved", "ticket_id")
def on_return_approved(ticket_id, **_):
    ticket = _ticket(ticket_id)
    warehouse = _warehouse_for(ticket)
    if warehouse is None:
        logger.warning("沒有可收退貨的倉庫，工單 %s 停在已核准", ticket.number)
        return "no-warehouse"
    receipt = _create_receipt(ticket, warehouse)
    aftersales.mark_awaiting_receipt(ticket.pk, receipt_number=receipt.number, warehouse_label=warehouse.name)
    return receipt.number


@once("ticket.exchange_approved", "ticket_id")
def on_exchange_approved(ticket_id, **_):
    ticket = _ticket(ticket_id)
    warehouse = _warehouse_for(ticket)
    if warehouse is None:
        logger.warning("沒有出貨倉，工單 %s 停在已核准", ticket.number)
        return "no-warehouse"
    wanted: dict = {}
    for line in ticket.lines.select_related("order_line__sku", "exchange_sku"):
        sku = line.exchange_sku or line.order_line.sku
        wanted.setdefault(sku.pk, [sku, 0])[1] += line.quantity
    short = [
        f"{sku.code} 在{warehouse.name}可用 {inventory.available(sku, warehouse)}，需要 {qty}"
        for sku, qty in wanted.values()
        if inventory.available(sku, warehouse) < qty
    ]
    if short:
        aftersales.mark_exchange_blocked(ticket.pk, reason="；".join(short))
        return "blocked"
    order = orders.create_exchange_order(
        ticket.order, [(sku, qty) for sku, qty in wanted.values()], source_ref=ticket.number
    )
    inventory.record_reserve_many(
        [(sku, qty) for sku, qty in wanted.values()], warehouse, source_type="order", source_ref=order.number
    )
    receipt = _create_receipt(ticket, warehouse)
    aftersales.mark_awaiting_receipt(
        ticket.pk, receipt_number=receipt.number, warehouse_label=warehouse.name, exchange_order=order
    )
    return f"{order.number} {receipt.number}"


@once("return_receipt.inspected", "receipt_id")
def on_return_inspected(receipt_id, actor_id=None, **_):
    receipt = ReturnReceipt.objects.get(pk=receipt_id)
    if receipt.source_type != "ticket":
        return "skip"
    results = {
        line.line_ref: (line.good_qty, line.defect_qty) for line in receipt.lines.all() if line.line_ref
    }
    inspector = User.objects.filter(pk=actor_id).first() if actor_id else None
    aftersales.record_inspection(receipt.source_ref, results, inspector=inspector, note=receipt.note)
    return receipt.source_ref


@once("ticket.closed", "ticket_id")
def on_ticket_closed(ticket_id, from_status="", **_):
    if from_status != Ticket.Status.AWAITING_RECEIPT:
        return "skip"
    ticket = Ticket.objects.get(pk=ticket_id)
    receipt = ReturnReceipt.objects.filter(
        source_ref=ticket.number, status=ReturnReceipt.Status.AWAITING
    ).first()
    if receipt is None:
        return "none"
    inventory.cancel_return_receipt(receipt, reason=f"工單 {ticket.number} 已結案")
    return receipt.number
