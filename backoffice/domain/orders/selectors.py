from __future__ import annotations

from django.db.models import Count, QuerySet

from .models import Order


def orders() -> QuerySet[Order]:
    return Order.objects.select_related("customer").annotate(line_count=Count("lines"))


def order_detail() -> QuerySet[Order]:
    return Order.objects.select_related("customer", "shipment").prefetch_related("lines")


def for_customer(customer) -> QuerySet[Order]:
    """前台：只看得到自己的訂單（顧客本人範圍）。"""
    if customer is None:
        return Order.objects.none()
    return order_detail().filter(customer=customer)
