"""會員等級的升級門檻（近一年已付款的消費）與自動升級的判斷。

每晚的排程（integration/crm/tiers.py）從訂單算好每位客戶近一年的消費，再交給這裡決定升到哪一級。
只升不降：降級會影響顧客已經在用的折扣，留給店家手動調整。企業客戶由業務設定，不參與。
"""

from decimal import Decimal

from .models import Customer

# (目前等級, 下一級, 近一年消費門檻)
UPGRADE = [
    (Customer.Tier.REGULAR, Customer.Tier.SILVER, Decimal("10000")),
    (Customer.Tier.SILVER, Customer.Tier.GOLD, Decimal("30000")),
]
WINDOW_DAYS = 365
# 參與自動升級的等級，由低到高
LADDER = [Customer.Tier.REGULAR, Customer.Tier.SILVER, Customer.Tier.GOLD]


def next_tier(tier: str):
    """回 (下一級, 門檻)；已經是最高或企業客戶回 None。"""
    for current, upper, threshold in UPGRADE:
        if current == tier:
            return upper, threshold
    return None


def upgrade_target(tier: str, spend: Decimal) -> str | None:
    """依近一年消費該升到哪一級；可以一次跳兩級。不用升（或企業客戶）回 None。"""
    if tier not in LADDER:
        return None
    reached = tier
    while (found := next_tier(reached)) is not None and spend >= found[1]:
        reached = found[0]
    return reached if reached != tier else None


def rules_text() -> list[tuple[str, str]]:
    labels = dict(Customer.Tier.choices)
    return [(f"{labels[a]} → {labels[b]}", f"近一年消費滿 NT${t:,.0f}") for a, b, t in UPGRADE]
