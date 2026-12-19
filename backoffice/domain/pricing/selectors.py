from django.db.models import Q, QuerySet
from django.utils import timezone

from .models import PriceRule


def rules() -> QuerySet[PriceRule]:
    return PriceRule.objects.select_related("customer", "category", "sku", "created_by", "decided_by")


def rules_for_customer(customer) -> QuerySet[PriceRule]:
    return rules().filter(customer=customer)


def applicable_to(customer, at=None) -> list[PriceRule]:
    """目前生效、對象符合這位客戶的規則（專屬價、等級、分群、全部客戶的數量級距），依優先序。

    商品範圍和件數要到算價時才知道，這裡只看「對象」。
    """
    at = at or timezone.now()
    qs = (
        rules()
        .filter(status=PriceRule.Status.ACTIVE, starts_at__lte=at)
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=at))
        .filter(
            Q(kind=PriceRule.Kind.CUSTOMER, customer=customer)
            | Q(kind=PriceRule.Kind.TIER, tier=customer.tier)
            | Q(kind=PriceRule.Kind.QUANTITY)
            | (Q(kind=PriceRule.Kind.SEGMENT, segment=customer.segment) if customer.segment else Q(pk__in=[]))
        )
    )
    return list(qs.order_by("priority", "number"))
