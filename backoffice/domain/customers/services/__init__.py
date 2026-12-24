from __future__ import annotations

import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from backoffice.foundation.accounts.permissions import authorize
from backoffice.foundation.core import audit, events
from backoffice.foundation.core.exceptions import DomainError
from backoffice.platform.notifications.services import notify
from backoffice.platform.sysconfig.services import get as setting

from .. import segments, tiers
from ..models import Customer, Interaction, SegmentRun, SegmentSnapshot, TierChange
from ..selectors import Contact


def reveal_pii(actor, customer: Customer) -> Contact:
    """看個資全文：要 customers.pii.view，而且每次都寫一筆稽核。"""
    authorize(actor, "customers.pii.view")
    audit.record(actor, "個資.查看", customer, category="pii")
    return Contact(customer.phone, customer.email, customer.address, masked=False)


PHONE = re.compile(r"^09\d{2}-?\d{3}-?\d{3}$")


@transaction.atomic
def update_own_contact(user, *, phone: str, city: str, address: str) -> Customer:
    """顧客在前台改自己的手機與收件地址。稽核只記哪些欄位改了，不記內容（個資）。"""
    customer = Customer.objects.select_for_update().filter(user=user).first()
    if customer is None:
        raise DomainError("這個帳號沒有對應的客戶資料")
    phone, city, address = phone.strip(), city.strip(), address.strip()
    if phone and not PHONE.match(phone):
        raise DomainError("手機格式是 09 開頭的 10 碼，例如 0912-345-678")
    if len(address) > 200 or len(city) > 20:
        raise DomainError("地址太長了")
    changed = [
        label
        for label, old, new in (
            ("手機", customer.phone, phone),
            ("縣市", customer.city, city),
            ("地址", customer.address, address),
        )
        if old != new
    ]
    if not changed:
        return customer
    customer.phone, customer.city, customer.address = phone, city, address
    customer.save(update_fields=["phone", "city", "address", "updated_at"])
    audit.record(
        user, "客戶.更新聯絡資料", customer, category="pii", changes={"欄位": [None, "、".join(changed)]}
    )
    return customer


# ── 互動紀錄 ──────────────────────────────────────────


@transaction.atomic
def add_interaction(
    actor, customer: Customer, *, kind: str, summary: str, body: str = "", occurred_at=None, follow_up_on=None
) -> Interaction:
    authorize(actor, "customers.interaction.create")
    summary, body = summary.strip(), body.strip()
    if kind not in Interaction.Kind.values:
        raise DomainError("請選互動類型")
    if not summary:
        raise DomainError("摘要必填，一句話說這次聯繫的重點")
    if len(summary) > 120 or len(body) > 4000:
        raise DomainError("內容太長了：摘要 120 字、內容 4000 字以內")
    now = timezone.now()
    occurred_at = occurred_at or now
    if occurred_at > now + timedelta(minutes=5):
        raise DomainError("發生時間不能晚於現在")
    if occurred_at < now - timedelta(days=365 * 5):
        raise DomainError("發生時間太早了，只能記 5 年內的互動")
    item = Interaction.objects.create(
        customer=customer,
        kind=kind,
        summary=summary,
        body=body,
        occurred_at=occurred_at,
        follow_up_on=follow_up_on,
        created_by=actor,
    )
    # 稽核不記內容（可能有個資），只記類型和摘要長度以外的事實
    audit.record(
        actor,
        "客戶.新增互動",
        customer,
        category="crm",
        target_repr=f"{customer.name}：{item.get_kind_display()}",
    )
    return item


# ── RFM 分群 ──────────────────────────────────────────


@transaction.atomic
def save_segments(rows: list[segments.Metrics], *, window_days: int, at=None, task_run_id=None) -> SegmentRun:
    """把算好的 R、F、M 數值打分、分群、存快照，並更新每位客戶目前的分群。

    數值由 integration 層從訂單算好再交進來（客戶 app 不認得訂單）。這段期間沒消費的客戶分群清空。
    """
    at = at or timezone.now()
    scored = segments.score_all(rows)
    counts: dict[str, int] = {s.key: 0 for s in segments.SEGMENTS}
    for item in scored:
        counts[item.segment] += 1
    run = SegmentRun.objects.create(
        computed_at=at, window_days=window_days, customers=len(scored), counts=counts, task_run_id=task_run_id
    )
    SegmentSnapshot.objects.bulk_create(
        [
            SegmentSnapshot(
                run=run,
                customer_id=item.metrics.customer_id,
                recency_days=item.metrics.recency_days,
                frequency=item.metrics.frequency,
                monetary=item.metrics.monetary,
                r_score=item.r,
                f_score=item.f,
                m_score=item.m,
                segment=item.segment,
            )
            for item in scored
        ],
        batch_size=2000,
    )
    # 同一組（分群, R, F, M）的客戶一次更新，約一百多次 UPDATE 而不是每人一次
    groups: dict[tuple, list] = {}
    for item in scored:
        groups.setdefault((item.segment, item.r, item.f, item.m), []).append(item.metrics.customer_id)
    for (key, r, f, m), ids in groups.items():
        Customer.all_objects.filter(pk__in=ids).update(
            segment=key, r_score=r, f_score=f, m_score=m, segment_scored_at=at
        )
    scored_ids = [item.metrics.customer_id for item in scored]
    Customer.all_objects.exclude(pk__in=scored_ids).exclude(segment="").update(
        segment="", r_score=None, f_score=None, m_score=None, segment_scored_at=at
    )
    # 只留最近幾次的快照，夠看「上次在哪一群」就好
    keep = setting("customers.rfm_keep_runs")
    old = list(SegmentRun.objects.order_by("-computed_at").values_list("pk", flat=True)[keep:])
    if old:
        SegmentRun.objects.filter(pk__in=old).delete()
    return run


# ── 會員等級自動升級 ──────────────────────────────────


@transaction.atomic
def apply_tier_upgrades(spends: dict, *, at=None, task_run_id=None) -> list[TierChange]:
    """依近一年消費替客戶升級（只升不降），每位升級的客戶寫一筆等級變動、一筆稽核，並通知顧客。

    spends 是 {客戶 id: 近一年已付款消費}，由 integration 層從訂單算好再交進來（客戶 app 不認得訂單）。
    同一天重跑不會重複升級：已經升上去的客戶，門檻判斷就不成立了。
    """
    at = at or timezone.now()
    labels: dict[str, str] = {str(k): str(v) for k, v in Customer.Tier.choices}
    candidates = (
        Customer.objects.select_for_update(of=("self",))
        .filter(pk__in=list(spends), tier__in=tiers.LADDER)
        .select_related("user")
        .order_by("pk")  # 固定鎖的順序，避免和其他交易互相等待
    )
    changes: list[TierChange] = []
    for customer in candidates:
        spend = spends[customer.pk]
        target = tiers.upgrade_target(customer.tier, spend)
        if target is None:
            continue
        before = customer.tier
        customer.tier = target
        customer.save(update_fields=["tier", "updated_at"])
        change = TierChange.objects.create(
            customer=customer,
            from_tier=before,
            to_tier=target,
            spend=spend,
            changed_at=at,
            task_run_id=task_run_id,
        )
        changes.append(change)
        audit.record(
            None,
            "客戶.等級自動升級",
            customer,
            changes={"tier": [before, target]},
            reason=f"近一年消費 NT${spend:,.0f}",
        )
        if customer.user_id:
            notify(
                [customer.user],
                "customers.tier_upgraded",
                f"恭喜升級為{labels[target]}會員",
                f"你近一年的消費滿 NT${spend:,.0f}，從{labels[before]}升為{labels[target]}，"
                "之後下單自動套用會員折扣。",
                url="/me/",
            )
        events.publish(
            "customer.tier_upgraded", customer_id=str(customer.pk), from_tier=before, to_tier=target
        )
    return changes
