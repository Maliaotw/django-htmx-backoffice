"""從訂單算每位客戶的 R、F、M 數值，交給 customers 打分與分群。

只算期間內已付款（含揀貨、出貨、完成）的一般訂單；換貨出貨單金額是 0、已取消的不算。
"""

from __future__ import annotations

from datetime import timedelta

from django.db.models import Count, Max, Sum
from django.utils import timezone

from backoffice.domain.customers import services as customers
from backoffice.domain.customers.segments import Metrics
from backoffice.domain.orders.models import Order
from backoffice.platform.sysconfig.services import get as setting

PAID = [Order.Status.PAID, Order.Status.PICKING, Order.Status.SHIPPED, Order.Status.COMPLETED]


def metrics(*, at=None, window_days: int | None = None) -> list[Metrics]:
    at = at or timezone.now()
    window_days = window_days or setting("customers.rfm_window_days")
    since = at - timedelta(days=window_days)
    today = timezone.localtime(at).date()
    rows = (
        Order.objects.filter(kind=Order.Kind.SALE, status__in=PAID, placed_at__gte=since, placed_at__lte=at)
        .filter(customer__deleted_at__isnull=True)  # 已刪除的客戶不分群
        .values("customer_id")
        .annotate(last=Max("placed_at"), n=Count("pk"), total=Sum("total"))
    )
    return [
        Metrics(
            customer_id=r["customer_id"],
            recency_days=max(0, (today - timezone.localtime(r["last"]).date()).days),
            frequency=r["n"],
            monetary=float(r["total"] or 0),
        )
        for r in rows
    ]


def recompute(*, at=None, task_run_id=None):
    window = setting("customers.rfm_window_days")
    return customers.save_segments(
        metrics(at=at, window_days=window), window_days=window, at=at, task_run_id=task_run_id
    )
