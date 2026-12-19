"""客戶關係示範資料：兩次 RFM 分群（兩週前一次、現在一次，客戶頁看得到「上次在哪一群」）和互動紀錄。

互動紀錄走 service（稽核跟線上一樣）：示範顧客林小晴、幾位「需喚回」的高價值客戶各有幾筆。
"""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from backoffice.domain.customers import selectors as customer_selectors
from backoffice.domain.customers import services as customers
from backoffice.domain.customers.models import Customer, Interaction
from backoffice.integration.crm import rfm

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
