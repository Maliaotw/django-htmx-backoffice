"""定價示範資料：全部走 service（建立 → 送出 → 超過門檻的由營運主管核准），稽核和通知跟線上一樣。

- 等級折扣：銀卡 97 折、金卡 95 折、企業客戶 92 折
- 分群活動：「需喚回」客戶 9 折（業務建立，沒超過門檻直接生效）
- 數量級距：3C 配件同品項 5 件以上再 95 折（可疊加）
- 客戶專屬價：森野設計年度合約 88 折（已核准）、光合室內設計春季專案 8 折（等營運主管核准）
- demo 腳本 3 的主角：鹿角咖啡有限公司（企業客戶），還沒有專屬價，讓審閱者自己建一條 85 折
"""

from __future__ import annotations

from decimal import Decimal

from backoffice.domain.catalog.models import Category
from backoffice.domain.customers.models import Customer
from backoffice.domain.pricing import services as pricing

COMPANIES = ["森野設計工作室", "光合室內設計有限公司", "鹿角咖啡有限公司"]


def seed_pricing(staff) -> dict:
    sales, ops = staff["sales"], staff["ops"]
    business = list(Customer.objects.filter(tier=Customer.Tier.BUSINESS).order_by("number")[: len(COMPANIES)])
    for customer, name in zip(business, COMPANIES, strict=False):
        customer.name = name
        customer.save(update_fields=["name"])
    made = []
    for tier, label, pct in (
        ("silver", "銀卡會員", "3"),
        ("gold", "金卡會員", "5"),
        ("business", "企業客戶", "8"),
    ):
        made.append(
            pricing.create_rule(
                ops, name=f"{label}折扣", kind="tier", tier=tier, percent_off=Decimal(pct), priority=50
            )
        )
    made.append(
        pricing.create_rule(
            sales,
            name="需喚回客戶回流 9 折",
            kind="segment",
            segment="at_risk",
            percent_off=Decimal("10"),
            priority=60,
            note="每晚分群後，落在「需喚回」的客戶自動適用；回到其他分群就不再適用",
        )
    )
    accessories = Category.objects.filter(code="accessories").first()
    made.append(
        pricing.create_rule(
            ops,
            name="3C 配件 5 件以上再 95 折",
            kind="quantity",
            percent_off=Decimal("5"),
            category=accessories,
            min_qty=5,
            stackable=True,
            priority=80,
            note="企業客戶常一次買多條線材和充電器",
        )
    )
    if len(business) >= 2:
        contract = pricing.create_rule(
            sales,
            name=f"{business[0].name}年度合約價",
            kind="customer",
            customer=business[0],
            percent_off=Decimal("12"),
            priority=10,
            note="年度採購合約，預估全年 NT$20 萬",
        )
        made.append(pricing.approve_rule(ops, contract))
        made.append(
            pricing.create_rule(
                sales,
                name=f"{business[1].name}春季專案",
                kind="customer",
                customer=business[1],
                percent_off=Decimal("20"),
                priority=10,
                note="新辦公室裝修，一次採購居家用品約 60 件",
            )
        )
    assisted = _assisted_orders(staff, business, accessories)
    return {
        "assisted": assisted,
        "rules": len(made),
        "pending": sum(1 for r in made if r.status == "pending_approval"),
        "script3_customer": business[2].number if len(business) >= 3 else "",
    }


def _assisted_orders(staff, business, accessories) -> int:
    """兩筆代客下單，讓「代客下單與折扣」報表和訂單頁有東西看。庫存不夠的商品就跳過。"""
    from backoffice.domain.catalog.models import SKU
    from backoffice.foundation.core.exceptions import DomainError
    from backoffice.integration.flows import services as flows

    if not business or accessories is None:
        return 0
    skus = list(
        SKU.objects.filter(
            status=SKU.Status.ACTIVE, product__category__path__startswith=accessories.path
        ).order_by("code")[:12]
    )
    gold = Customer.objects.filter(tier=Customer.Tier.GOLD).order_by("number").first()
    plans = [
        (staff["agent"], business[0], 6, "月結（企業客戶）", "電話訂購，月結"),
        (staff["sales"], gold or business[0], 1, "電話刷卡（已授權）", "老客戶電話下單"),
    ]
    placed = 0
    for actor, customer, qty, payment, note in plans:
        for start in range(0, len(skus), 2):
            items = [(sku, qty) for sku in skus[start : start + 2]]
            try:
                flows.place_order(
                    actor,
                    customer=customer,
                    items=items,
                    recipient_name=customer.name,
                    recipient_phone="0912-000-000",
                    shipping_address=f"{customer.city or '台北市'}示範路 1 號",
                    payment_method=payment,
                    note=note,
                )
            except DomainError:
                continue
            placed += 1
            break
    return placed
