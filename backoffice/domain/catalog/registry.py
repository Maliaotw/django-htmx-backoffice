from backoffice.foundation.core import registry as r

r.permission("catalog.category.view", "檢視商品分類", module=__name__)
r.permission("catalog.sku.view", "檢視商品與 SKU", module=__name__)
r.permission("catalog.sku.create", "新增商品", module=__name__)
r.permission("catalog.sku.edit", "編輯商品", module=__name__, description="改名稱、分類、售價、上下架")
r.permission(
    "catalog.sku.view_cost", "看成本", sensitive=True, module=__name__, description="看到並修改成本欄位"
)
