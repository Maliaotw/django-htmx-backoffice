"""定價示範資料：全部走 service（建立 → 送出 → 超過門檻的由營運主管核准），稽核和通知跟線上一樣。

- 等級折扣：銀卡 97 折、金卡 95 折、企業客戶 92 折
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
    return {
        "rules": len(made),
        "pending": sum(1 for r in made if r.status == "pending_approval"),
        "script3_customer": business[2].number if len(business) >= 3 else "",
    }
