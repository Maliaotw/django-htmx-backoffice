"""訂單狀態轉換只走這裡，不合法的轉換直接拒絕。第 1 期只有示範資料用到；後台的出貨、取消在第 2 期。"""

from __future__ import annotations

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
