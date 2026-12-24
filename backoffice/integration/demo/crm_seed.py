"""客戶關係示範資料：兩次 RFM 分群（兩週前一次、現在一次，客戶頁看得到「上次在哪一群」）和互動紀錄。

互動紀錄走 service（稽核跟線上一樣）：示範顧客林小晴、幾位「需喚回」的高價值客戶各有幾筆。
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from backoffice.domain.customers import selectors as customer_selectors
from backoffice.domain.customers import services as customers
from backoffice.domain.customers import tiers as tier_rules
from backoffice.domain.customers.models import Customer, Interaction
from backoffice.domain.orders.models import Order
from backoffice.integration.crm import rfm
from backoffice.integration.crm.tiers import PAID

K = Interaction.Kind


def seed_crm(staff) -> dict:
    now = timezone.now()
    rfm.recompute(at=now - timedelta(days=14))
    run = rfm.recompute(at=now)
    sales, agent = staff["sales"], staff["agent"]
    made = 0
    demo = Customer.objects.filter(number="C-000000").first()
    if demo is not None:
        for actor, kind, summary, body, days in (
            (
                agent,
                K.CALL_IN,
                "詢問保溫瓶換貨進度",
                "顧客來電確認換貨品寄出時間，已說明預計 2 天內出貨。",
                3,
            ),
            (sales, K.EMAIL, "寄送金卡會員年度優惠", "附上金卡會員專屬 95 折與新品預購連結。", 12),
            (agent, K.NOTE, "偏好晚上 7 點後聯絡", "", 40),
        ):
            customers.add_interaction(
                actor, demo, kind=kind, summary=summary, body=body, occurred_at=now - timedelta(days=days)
            )
            made += 1
    at_risk = [s.customer for s in customer_selectors.segment_members(run, "at_risk")[:3]]
    for i, customer in enumerate(at_risk):
        customers.add_interaction(
            sales,
            customer,
            kind=K.CALL_OUT,
            summary="回流關懷電話：沒接，留言",
            body="依「需喚回」名單撥出，未接聽，已留言說明回流優惠。",
            occurred_at=now - timedelta(days=2 + i),
            follow_up_on=timezone.localdate() + timedelta(days=3),
        )
        made += 1
    return {"segment_customers": run.customers, "interactions": made, **run.counts}


def align_tiers(*, days_ago: int = 3) -> dict[str, int]:
    """示範客戶的等級依「幾天前」的近一年消費設定，和升級門檻一致。

    灌資料時等級原本是隨機的，會出現消費十萬還是一般會員；照幾天前的消費設定，
    之後跑「會員等級自動升級」只會升那幾天內剛跨過門檻的幾十位，畫面上的「最近升級」才像真的。
    企業客戶和示範顧客林小晴（前台腳本固定是金卡）不動。
    """
    at = timezone.now() - timedelta(days=days_ago)
    rows = (
        Order.objects.filter(
            kind=Order.Kind.SALE,
            status__in=PAID,
            paid_at__gte=at - timedelta(days=tier_rules.WINDOW_DAYS),
            paid_at__lte=at,
        )
        .values("customer_id")
        .annotate(total=Sum("total"))
    )
    spend: dict = {r["customer_id"]: r["total"] or Decimal("0") for r in rows}
    groups: dict[str, list] = {t: [] for t in tier_rules.LADDER}
    people = (
        Customer.objects.filter(tier__in=tier_rules.LADDER)
        .exclude(number="C-000000")
        .values_list("pk", flat=True)
    )
    for pk in people:
        target = tier_rules.upgrade_target(Customer.Tier.REGULAR, spend.get(pk, Decimal("0")))
        reached = target or Customer.Tier.REGULAR
        groups[reached].append(pk)
    for tier, ids in groups.items():
        Customer.objects.filter(pk__in=ids).update(tier=tier)
    return {str(t): len(ids) for t, ids in groups.items()}
