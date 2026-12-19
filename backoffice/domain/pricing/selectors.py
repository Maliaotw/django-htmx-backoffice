from django.db.models import QuerySet

from .models import PriceRule


def rules() -> QuerySet[PriceRule]:
    return PriceRule.objects.select_related("customer", "category", "sku", "created_by", "decided_by")


def rules_for_customer(customer) -> QuerySet[PriceRule]:
    return rules().filter(customer=customer)
