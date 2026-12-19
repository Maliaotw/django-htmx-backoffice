"""訂單狀態轉換只走這裡，不合法的轉換直接拒絕。另有代客下單、出貨、換貨出貨單與退款。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from backoffice.foundation.core import events
from backoffice.foundation.core.exceptions import InvalidTransition

from ..models import Order

TRANSITIONS = {
    Order.Status.PENDING_PAYMENT: {Order.Status.PAID, Order.Status.CANCELLED},
    Order.Status.PAID: {Order.Status.PICKING, Order.Status.CANCELLED},
    Order.Status.PICKING: {Order.Status.SHIPPED, Order.Status.CANCELLED},
    Order.Status.SHIPPED: {Order.Status.COMPLETED},
    Order.Status.COMPLETED: set(),
    Order.Status.CANCELLED: set(),
}
TIMESTAMP = {
    Order.Status.PAID: "paid_at",
    Order.Status.SHIPPED: "shipped_at",
    Order.Status.COMPLETED: "completed_at",
    Order.Status.CANCELLED: "cancelled_at",
}


def can_transition(order: Order, to: str) -> bool:
    return to in TRANSITIONS.get(order.status, set())


@transaction.atomic
def transition(order: Order, to: str, *, at=None) -> Order:
    if not can_transition(order, to):
        raise InvalidTransition(
            f"訂單 {order.number} 不能從「{order.get_status_display()}」改成「{Order.Status(to).label}」"
        )
    at = at or timezone.now()
    order.status = to
    field = TIMESTAMP.get(to)
    if field:
        setattr(order, field, at)
    if to == Order.Status.PAID:
        order.payment_status = Order.PaymentStatus.PAID
    order.save()
    events.publish(f"order.{to}", order_id=str(order.pk))
    return order


CARRIERS = ("黑貓宅急便", "新竹物流", "超商取貨")
PAYMENT_METHODS = ("電話刷卡（已授權）", "銀行轉帳（已入帳）", "月結（企業客戶）")


@dataclass
class OrderLineIn:
    sku: object
    quantity: int
    unit_price: Decimal
    list_price: Decimal
    pricing: list[str]


@transaction.atomic
def create_order(
    actor,
    *,
    customer,
    lines: list[OrderLineIn],
    shipping_fee: Decimal,
    recipient_name: str,
    recipient_phone: str,
    shipping_address: str,
    payment_method: str,
    note: str = "",
) -> Order:
    """代客下單（電話、企業客戶）：價格由呼叫端算好（integration/flows 先跑定價試算），這裡只負責存單。

    付款方式都是已確認收款的，所以單子直接是「已付款」，等倉庫出貨。
    """
    from backoffice.foundation.accounts.permissions import authorize
    from backoffice.foundation.core import audit
    from backoffice.foundation.core.exceptions import DomainError
    from backoffice.foundation.core.ids import next_number

    from ..models import OrderLine

    authorize(actor, "orders.order.create")
    if not lines:
        raise DomainError("至少要一個品項")
    if payment_method not in PAYMENT_METHODS:
        raise DomainError("請選付款方式")
    if payment_method == PAYMENT_METHODS[2] and customer.tier != "business":
        raise DomainError("月結只開放企業客戶")
    if not (recipient_name.strip() and recipient_phone.strip() and shipping_address.strip()):
        raise DomainError("收件人、電話、地址都要填")
    now = timezone.now()
    subtotal = sum((line.unit_price * line.quantity for line in lines), Decimal("0"))
    list_subtotal = sum((line.list_price * line.quantity for line in lines), Decimal("0"))
    order = Order.objects.create(
        number=next_number("O"),
        customer=customer,
        channel=Order.Channel.PHONE,
        status=Order.Status.PAID,
        payment_status=Order.PaymentStatus.PAID,
        payment_method=payment_method,
        subtotal=subtotal,
        discount_total=list_subtotal - subtotal,
        shipping_fee=shipping_fee,
        total=subtotal + shipping_fee,
        recipient_name=recipient_name.strip()[:100],
        recipient_phone=recipient_phone.strip()[:20],
        shipping_address=shipping_address.strip()[:200],
        placed_at=now,
        paid_at=now,
        note=note.strip()[:200],
        created_by=actor,
    )
    for line in lines:
        OrderLine.objects.create(
            order=order,
            sku=line.sku,
            sku_code=line.sku.code,
            product_name=line.sku.product.name,
            options=line.sku.options,
            quantity=line.quantity,
            unit_price=line.unit_price,
            line_total=line.unit_price * line.quantity,
            list_price=line.list_price,
            pricing=line.pricing,
        )
    audit.record(
        actor,
        "訂單.代客下單",
        order,
        changes={"total": [None, str(order.total)], "discount": [None, str(order.discount_total)]},
    )
    events.publish("order.paid", order_id=str(order.pk))
    return order


@transaction.atomic
def ship(actor, order: Order, *, carrier: str = CARRIERS[0]) -> Order:
    """倉庫出貨：已付款 → 揀貨中 → 已出貨，建出貨紀錄。扣庫存由 integration/flows 包在同一個交易裡做。"""
    from backoffice.foundation.accounts.permissions import authorize
    from backoffice.foundation.core import audit

    from ..models import Shipment

    authorize(actor, "orders.order.ship")
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status == Order.Status.PAID:
        transition(order, Order.Status.PICKING)
    if order.status != Order.Status.PICKING:
        raise InvalidTransition(f"訂單 {order.number} 是「{order.get_status_display()}」，不能出貨")
    now = timezone.now()
    transition(order, Order.Status.SHIPPED, at=now)
    Shipment.objects.update_or_create(
        order=order,
        defaults={
            "carrier": carrier,
            "tracking_no": "TW" + order.number.replace("-", "")[-10:],
            "status": Shipment.Status.IN_TRANSIT,
            "shipped_at": now,
        },
    )
    audit.record(actor, "訂單.出貨", order, changes={"status": ["picking", "shipped"]})
    return order


# ---------- 換貨出貨單、退款（第 2 期 2b） ----------
# 這兩組函式由售後 service 在自己授權之後呼叫（售後的碼和工單範圍已經檢查過），所以這裡不再 authorize。


@transaction.atomic
def create_exchange_order(original: Order, lines, *, source_ref: str, actor=None) -> Order:
    """換貨出貨單：金額 0、直接是已付款，等倉庫揀貨出貨。lines：[(sku, 數量)]。"""
    from decimal import Decimal

    from backoffice.foundation.core import audit
    from backoffice.foundation.core.ids import next_number

    from ..models import OrderLine

    now = timezone.now()
    order = Order.objects.create(
        number=next_number("O"),
        customer=original.customer,
        channel=original.channel,
        kind=Order.Kind.EXCHANGE,
        source_ref=source_ref,
        status=Order.Status.PAID,
        payment_status=Order.PaymentStatus.PAID,
        paid_at=now,
        placed_at=now,
        recipient_name=original.recipient_name,
        recipient_phone=original.recipient_phone,
        shipping_address=original.shipping_address,
    )
    for sku, qty in lines:
        OrderLine.objects.create(
            order=order,
            sku=sku,
            sku_code=sku.code,
            product_name=sku.product.name,
            options=sku.options,
            quantity=qty,
            unit_price=Decimal("0"),
            line_total=Decimal("0"),
        )
    audit.record(actor, "訂單.建立換貨出貨單", order, changes={"source_ref": [None, source_ref]})
    return order


@transaction.atomic
def create_refund(order: Order, amount, *, source_ref: str, reason: str, needs_approval: bool, actor=None):
    from backoffice.foundation.core import audit
    from backoffice.foundation.core.exceptions import DomainError
    from backoffice.foundation.core.ids import next_number

    from ..models import Refund

    if amount <= 0:
        raise DomainError("退款金額要大於 0")
    already = sum(r.amount for r in order.refunds.exclude(status=Refund.Status.REJECTED))
    if already + amount > order.total:
        raise DomainError(f"這張訂單已退或待退 NT${already:,.0f}，再退 NT${amount:,.0f} 會超過訂單金額")
    refund = Refund.objects.create(
        number=next_number("RF"),
        order=order,
        amount=amount,
        status=Refund.Status.PENDING_APPROVAL if needs_approval else Refund.Status.REFUNDED,
        source_ref=source_ref,
        reason=reason,
        requested_by=actor,
        refunded_at=None if needs_approval else timezone.now(),
    )
    if not needs_approval:
        _mark_refunded(order)
    audit.record(
        actor, "退款.申請" if needs_approval else "退款.執行", refund, changes={"amount": [None, str(amount)]}
    )
    return refund


def _mark_refunded(order: Order) -> None:
    from ..models import Refund

    total = sum(r.amount for r in order.refunds.filter(status=Refund.Status.REFUNDED))
    if total >= order.total and order.payment_status != Order.PaymentStatus.REFUNDED:
        order.payment_status = Order.PaymentStatus.REFUNDED
        order.save(update_fields=["payment_status", "updated_at"])


@transaction.atomic
def decide_refund(refund, *, approve: bool, actor, reason: str = ""):
    from backoffice.foundation.core import audit
    from backoffice.foundation.core.exceptions import DomainError

    from ..models import Refund

    refund = Refund.objects.select_for_update().get(pk=refund.pk)
    if refund.status != Refund.Status.PENDING_APPROVAL:
        raise InvalidTransition("這筆退款已經處理過")
    if not approve and not reason.strip():
        raise DomainError("退回要寫原因")
    now = timezone.now()
    refund.decided_by, refund.decided_at = actor, now
    if approve:
        refund.status, refund.refunded_at = Refund.Status.REFUNDED, now
    else:
        refund.status, refund.decision_reason = Refund.Status.REJECTED, reason.strip()
    refund.save()
    if approve:
        _mark_refunded(refund.order)
    audit.record(actor, "退款.核准" if approve else "退款.退回", refund, reason=reason)
    return refund
