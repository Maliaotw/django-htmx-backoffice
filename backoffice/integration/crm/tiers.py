"""從訂單算每位客戶近一年已付款的消費，交給 customers 判斷要不要升級。

和前台「距離下一級還差多少」用同一個算法：一般訂單、已付款以後的狀態、付款時間在近一年內。
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from backoffice.domain.customers import services as customers
from backoffice.domain.customers import tiers as tier_rules
from backoffice.domain.customers.models import Customer, TierChange
from backoffice.domain.orders.models import Order

PAID = [Order.Status.PAID, Order.Status.PICKING, Order.Status.SHIPPED, Order.Status.COMPLETED]


def yearly_spend(*, at=None) -> dict:
    """{客戶 id: 近一年消費}，只算還能升級的等級（一般、銀卡），一次 GROUP BY 算完。"""
    at = at or timezone.now()
    since = at - timedelta(days=tier_rules.WINDOW_DAYS)
    rows = (
        Order.objects.filter(kind=Order.Kind.SALE, status__in=PAID, paid_at__gte=since, paid_at__lte=at)
        .filter(customer__deleted_at__isnull=True, customer__tier__in=tier_rules.LADDER[:-1])
        .values("customer_id")
        .annotate(total=Sum("total"))
    )
    return {r["customer_id"]: r["total"] or Decimal("0") for r in rows}


def upgrade(*, at=None, task_run_id=None) -> list[TierChange]:
    return customers.apply_tier_upgrades(yearly_spend(at=at), at=at, task_run_id=task_run_id)


def summary(changes: list[TierChange]) -> dict:
    labels: dict[str, str] = {str(k): str(v) for k, v in Customer.Tier.choices}
    counts: dict[str, int] = {}
    for c in changes:
        name = labels[c.to_tier]
        counts[name] = counts.get(name, 0) + 1
    return {"upgraded": len(changes), "by_tier": counts}
