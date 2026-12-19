"""會員等級的升級門檻（近一年已付款的消費）。等級目前由店家調整，還沒有自動升級的排程。"""

from decimal import Decimal

from .models import Customer

# (目前等級, 下一級, 近一年消費門檻)
UPGRADE = [
    (Customer.Tier.REGULAR, Customer.Tier.SILVER, Decimal("10000")),
    (Customer.Tier.SILVER, Customer.Tier.GOLD, Decimal("30000")),
]


def next_tier(tier: str):
    """回 (下一級, 門檻)；已經是最高或企業客戶回 None。"""
    for current, upper, threshold in UPGRADE:
        if current == tier:
            return upper, threshold
    return None


def rules_text() -> list[tuple[str, str]]:
    labels = dict(Customer.Tier.choices)
    return [(f"{labels[a]} → {labels[b]}", f"近一年消費滿 NT${t:,.0f}") for a, b, t in UPGRADE]
