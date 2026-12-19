from __future__ import annotations

import re

from django.db import transaction

from backoffice.foundation.accounts.permissions import authorize
from backoffice.foundation.core import audit
from backoffice.foundation.core.exceptions import DomainError

from ..models import Customer
from ..selectors import Contact


def reveal_pii(actor, customer: Customer) -> Contact:
    """看個資全文：要 customers.pii.view，而且每次都寫一筆稽核。"""
    authorize(actor, "customers.pii.view")
    audit.record(actor, "個資.查看", customer, category="pii")
    return Contact(customer.phone, customer.email, customer.address, masked=False)


PHONE = re.compile(r"^09\d{2}-?\d{3}-?\d{3}$")


@transaction.atomic
def update_own_contact(user, *, phone: str, city: str, address: str) -> Customer:
    """顧客在前台改自己的手機與收件地址。稽核只記哪些欄位改了，不記內容（個資）。"""
    customer = Customer.objects.select_for_update().filter(user=user).first()
    if customer is None:
        raise DomainError("這個帳號沒有對應的客戶資料")
    phone, city, address = phone.strip(), city.strip(), address.strip()
    if phone and not PHONE.match(phone):
        raise DomainError("手機格式是 09 開頭的 10 碼，例如 0912-345-678")
    if len(address) > 200 or len(city) > 20:
        raise DomainError("地址太長了")
    changed = [
        label
        for label, old, new in (
            ("手機", customer.phone, phone),
            ("縣市", customer.city, city),
            ("地址", customer.address, address),
        )
        if old != new
    ]
    if not changed:
        return customer
    customer.phone, customer.city, customer.address = phone, city, address
    customer.save(update_fields=["phone", "city", "address", "updated_at"])
    audit.record(
        user, "客戶.更新聯絡資料", customer, category="pii", changes={"欄位": [None, "、".join(changed)]}
    )
    return customer
