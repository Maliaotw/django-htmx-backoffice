"""商品的寫入動作：包交易、寫稽核。成本欄位只有 catalog.sku.view_cost 能改。"""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction

from backoffice.foundation.accounts.permissions import authorize, has_perm
from backoffice.foundation.core import audit

from ..models import SKU, Category, Product

AUDITED = ["code", "options", "barcode", "list_price", "cost", "status"]


def _check_price(list_price: Decimal, cost: Decimal) -> None:
    if list_price <= 0:
        raise ValueError("售價要大於 0")
    if cost < 0:
        raise ValueError("成本不能是負數")


@transaction.atomic
def create_product(
    actor,
    *,
    code: str,
    name: str,
    category: Category,
    list_price: Decimal,
    cost: Decimal | None = None,
    brand: str = "",
    description: str = "",
    options: dict | None = None,
    sku_code: str | None = None,
    status: str = SKU.Status.DRAFT,
) -> SKU:
    """建一個商品和它的第一個 SKU。"""
    authorize(actor, "catalog.sku.create")
    if cost is not None and not has_perm(actor, "catalog.sku.view_cost"):
        raise ValueError("沒有看成本的權限，不能填成本")
    cost = cost if cost is not None else Decimal("0")
    _check_price(list_price, cost)
    if Product.all_objects.filter(code=code).exists():
        raise ValueError(f"商品代碼 {code} 已經存在")
    sku_code = sku_code or code
    if SKU.all_objects.filter(code=sku_code).exists():
        raise ValueError(f"SKU {sku_code} 已經存在")
    product = Product.objects.create(
        code=code, name=name, category=category, brand=brand, description=description
    )
    sku = SKU.objects.create(
        product=product, code=sku_code, options=options or {}, list_price=list_price, cost=cost, status=status
    )
    audit.record(
        actor, "商品.建立", sku, changes={"name": [None, name], "list_price": [None, str(list_price)]}
    )
    return sku


@transaction.atomic
def update_sku(
    actor,
    sku: SKU,
    *,
    name: str | None = None,
    category: Category | None = None,
    list_price: Decimal | None = None,
    cost: Decimal | None = None,
    status: str | None = None,
    barcode: str | None = None,
) -> SKU:
    authorize(actor, "catalog.sku.edit")
    if cost is not None and not has_perm(actor, "catalog.sku.view_cost"):
        raise ValueError("沒有看成本的權限，不能改成本")
    before = audit.snapshot(sku, AUDITED)
    product_before = {"name": sku.product.name, "category": str(sku.product.category_id)}
    if list_price is not None:
        sku.list_price = list_price
    if cost is not None:
        sku.cost = cost
    if status is not None:
        if status not in SKU.Status.values:
            raise ValueError("狀態不正確")
        sku.status = status
    if barcode is not None:
        sku.barcode = barcode
    _check_price(sku.list_price, sku.cost)
    sku.save()
    product = sku.product
    if name is not None:
        product.name = name
    if category is not None:
        product.category = category
    product.save()
    changes = audit.diff(before, audit.snapshot(sku, AUDITED))
    changes.update(audit.diff(product_before, {"name": product.name, "category": str(product.category_id)}))
    if changes:
        audit.record(actor, "商品.修改", sku, changes=changes)
    return sku


@transaction.atomic
def set_status(actor, skus, status: str) -> dict:
    authorize(actor, "catalog.sku.edit")
    ok, failed = 0, []
    for sku in skus:
        if sku.status == status:
            failed.append((sku.code, "已經是這個狀態"))
            continue
        before = sku.status
        sku.status = status
        sku.save(update_fields=["status", "updated_at"])
        audit.record(actor, "商品.上下架", sku, changes={"status": [before, status]})
        ok += 1
    return {"ok": ok, "failed": failed}
