from __future__ import annotations

from backoffice.foundation.accounts.permissions import authorize
from backoffice.foundation.core import audit

from ..models import Customer
from ..selectors import Contact


def reveal_pii(actor, customer: Customer) -> Contact:
    """看個資全文：要 customers.pii.view，而且每次都寫一筆稽核。"""
    authorize(actor, "customers.pii.view")
    audit.record(actor, "個資.查看", customer, category="pii")
    return Contact(customer.phone, customer.email, customer.address, masked=False)
