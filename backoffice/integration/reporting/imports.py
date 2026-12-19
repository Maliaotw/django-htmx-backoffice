"""批次匯入的格式。check() 只讀，apply() 呼叫各模組的 services（權限、稽核都在那裡）。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from backoffice.domain.catalog import services as catalog
from backoffice.domain.catalog.models import SKU
from backoffice.domain.inventory import services as inventory
from backoffice.domain.inventory.models import StockLevel
from backoffice.foundation.accounts.scoping import scoped
from backoffice.platform.dataio.imports import Change, Column, RowError, import_format


def _sku(code: str) -> SKU:
    sku = SKU.objects.select_related("product").filter(code=(code or "").strip().upper()).first()
    if sku is None:
        raise RowError(f"找不到 SKU「{code}」")
    return sku


@import_format(
    "catalog.sku_price",
    "SKU 售價批次調整",
    perm="catalog.sku.edit",
    columns=[
        Column("sku", "SKU", required=True, help="例如 AP-TEE-001-01"),
        Column("price", "新售價", required=True, help="整數元，例如 590"),
    ],
    description="一次改很多 SKU 的牌價。代客下單和報價會用新價格；已成立的訂單不受影響。",
    sample=({"sku": "AP-TEE-001-01", "price": "590"}, {"sku": "HM-MUG-001-01", "price": "420"}),
)
class SkuPrice:
    def check(self, user, row):
        sku = _sku(row.get("sku", ""))
        try:
            price = Decimal(row.get("price", "").replace(",", "").replace("NT$", ""))
        except InvalidOperation as exc:
            raise RowError("新售價要是數字") from exc
        if price <= 0 or price != price.to_integral_value():
            raise RowError("新售價要是大於 0 的整數")
        if price > 200_000:
            raise RowError("新售價超過 200,000，請確認是不是多打了 0")
        label = f"{sku.code} {sku.product.name}"
        if price == sku.list_price:
            return Change(label, f"NT${price:,.0f}（沒變）", unchanged=True)
        diff = (price - sku.list_price) * 100 / sku.list_price
        return Change(
            label,
            f"NT${sku.list_price:,.0f} → NT${price:,.0f}（{diff:+.0f}%）",
            {"sku": sku.code, "price": str(price)},
        )

    def apply(self, user, values):
        catalog.update_sku(user, _sku(values["sku"]), list_price=Decimal(values["price"]))


@import_format(
    "inventory.safety_stock",
    "安全庫存批次設定",
    perm="inventory.stock.adjust",
    columns=[
        Column("sku", "SKU", required=True),
        Column("warehouse", "倉庫代碼", required=True, help="例如 WH-N"),
        Column("safety_stock", "安全庫存", required=True, help="0 代表不提醒"),
    ],
    description="一次設定多個 SKU 在各倉的安全庫存；只能改你負責的倉庫。低於安全庫存時每天早上通知。",
    sample=({"sku": "AP-TEE-001-01", "warehouse": "WH-N", "safety_stock": "25"},),
)
class SafetyStock:
    def _level(self, user, row) -> StockLevel:
        sku = _sku(row.get("sku", ""))
        code = (row.get("warehouse") or "").strip().upper()
        level = (
            scoped(user, StockLevel.objects.select_related("warehouse"), "inventory.stock.adjust")
            .filter(sku=sku, warehouse__code=code)
            .first()
        )
        if level is None:
            raise RowError(f"{sku.code} 在倉庫「{code}」沒有庫存紀錄，或這個倉庫不是你負責的")
        return level

    def check(self, user, row):
        level = self._level(user, row)
        try:
            value = int(row.get("safety_stock", ""))
        except ValueError as exc:
            raise RowError("安全庫存要是整數") from exc
        if value < 0 or value > 100_000:
            raise RowError("安全庫存要在 0 到 100000 之間")
        label = f"{level.sku.code} @ {level.warehouse.name}"
        if value == level.safety_stock:
            return Change(label, f"{value}（沒變）", unchanged=True)
        return Change(
            label,
            f"{level.safety_stock} → {value}",
            {"sku": level.sku.code, "warehouse": level.warehouse.code, "safety_stock": value},
        )

    def apply(self, user, values):
        inventory.set_safety_stock(user, self._level(user, values), int(values["safety_stock"]))
