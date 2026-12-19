"""商品的查詢。web 與 API 只透過這裡讀。"""

from django.db.models import QuerySet

from backoffice.foundation.accounts.permissions import has_perm

from .models import SKU, Category


def skus() -> QuerySet[SKU]:
    return SKU.objects.select_related("product", "product__category")


def categories() -> QuerySet[Category]:
    return Category.objects.all()


def category_tree() -> list[dict]:
    nodes = {c.pk: {"id": c.pk, "code": c.code, "name": c.name, "children": []} for c in categories()}
    roots = []
    for c in categories():
        (nodes[c.parent_id]["children"] if c.parent_id else roots).append(nodes[c.pk])
    return roots


def can_view_cost(user) -> bool:
    return has_perm(user, "catalog.sku.view_cost")


def suppliers():
    from .models import Supplier

    return Supplier.objects.filter(is_active=True)
