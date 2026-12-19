from __future__ import annotations

from dataclasses import dataclass

from django.db.models import QuerySet

from backoffice.foundation.accounts.permissions import has_perm

from . import pii
from .models import Customer


def customers() -> QuerySet[Customer]:
    return Customer.objects.all()


def for_user_account(user) -> Customer | None:
    if not getattr(user, "is_authenticated", False):
        return None
    return Customer.objects.filter(user=user).first()


@dataclass(frozen=True)
class Contact:
    phone: str
    email: str
    address: str
    masked: bool


def can_reveal(viewer) -> bool:
    return has_perm(viewer, "customers.pii.view")


def masked_contact(customer: Customer) -> Contact:
    """列表和預設畫面一律遮罩。看全文要呼叫 services.reveal_pii（要權限，而且寫稽核）。"""
    return Contact(
        pii.mask_phone(customer.phone),
        pii.mask_email(customer.email),
        pii.mask_address(customer.address),
        True,
    )
