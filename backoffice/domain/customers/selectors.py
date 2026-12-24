from __future__ import annotations

from dataclasses import dataclass

from django.db.models import Avg, Count, Q, QuerySet

from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core import crypto

from . import pii, segments
from .models import Customer, Interaction, SegmentRun, SegmentSnapshot, TierChange


def customers() -> QuerySet[Customer]:
    return Customer.objects.all()


def phone_match(q: str) -> Q | None:
    """手機加密後只能用雜湊比對完整號碼：輸入看起來是手機（至少 8 個數字）才回條件。"""
    if len(crypto.normalize_phone(q)) < 8:
        return None
    return Q(phone_hash=crypto.blind_index(q))


def for_user_account(user) -> Customer | None:
    if not getattr(user, "is_authenticated", False):
        return None
    return Customer.objects.filter(user=user).first()


@dataclass(frozen=True)
class Contact:
    phone: str
    email: str
    address: str
    masked: bool


def can_reveal(viewer) -> bool:
    return has_perm(viewer, "customers.pii.view")


def masked_contact(customer: Customer) -> Contact:
    """列表和預設畫面一律遮罩。看全文要呼叫 services.reveal_pii（要權限，而且寫稽核）。"""
    return Contact(
        pii.mask_phone(customer.phone),
        pii.mask_email(customer.email),
        pii.mask_address(customer.address),
        True,
    )


# ── 分群 ──────────────────────────────────────────────


def latest_run() -> SegmentRun | None:
    return SegmentRun.objects.order_by("-computed_at").first()


def segment_overview(run: SegmentRun | None = None) -> list[dict]:
    """每個分群的人數、佔比、平均消費、平均 R／F（分群頁卡片用）。"""
    run = run if run is not None else latest_run()
    if run is None:
        return []
    stats = {
        row["segment"]: row
        for row in SegmentSnapshot.objects.filter(run=run)
        .values("segment")
        .annotate(n=Count("pk"), avg_m=Avg("monetary"), avg_r=Avg("recency_days"), avg_f=Avg("frequency"))
    }
    total = run.customers or 1
    out = []
    for seg in segments.SEGMENTS:
        row = stats.get(seg.key, {})
        n = row.get("n", 0)
        out.append(
            {
                "segment": seg,
                "count": n,
                "share": round(n * 100 / total, 1),
                "avg_monetary": row.get("avg_m"),
                "avg_recency": round(row["avg_r"]) if row.get("avg_r") is not None else None,
                "avg_frequency": round(row["avg_f"], 1) if row.get("avg_f") is not None else None,
            }
        )
    return out


def rf_heatmap(run: SegmentRun | None = None) -> list[list[int]]:
    """R（列，5 在上）× F（欄，1 在左）的人數矩陣。"""
    run = run if run is not None else latest_run()
    grid = [[0] * 5 for _ in range(5)]
    if run is None:
        return grid
    for row in SegmentSnapshot.objects.filter(run=run).values("r_score", "f_score").annotate(n=Count("pk")):
        grid[5 - row["r_score"]][row["f_score"] - 1] = row["n"]
    return grid


def snapshots_for(customer: Customer, limit: int = 2) -> list[SegmentSnapshot]:
    """最近幾次的分數，第一筆是最新的；用來看「上次在哪一群」。"""
    return list(customer.segment_snapshots.select_related("run").order_by("-run__computed_at")[:limit])


def interactions_for(customer: Customer) -> QuerySet[Interaction]:
    return customer.interactions.select_related("created_by").order_by("-occurred_at")


def segment_members(run: SegmentRun | None, key: str) -> QuerySet[SegmentSnapshot]:
    """某次計算裡某一群的客戶，依消費分數、金額高到低。沒有計算過就是空的。"""
    if run is None:
        return SegmentSnapshot.objects.none()
    return (
        SegmentSnapshot.objects.filter(run=run, segment=key, customer__deleted_at__isnull=True)
        .select_related("customer")
        .order_by("-m_score", "-monetary", "customer__number")
    )


def recent_tier_changes(limit: int = 10) -> list[TierChange]:
    """最近的會員等級變動（已刪除的客戶不列）。"""
    return list(
        TierChange.objects.filter(customer__deleted_at__isnull=True)
        .select_related("customer")
        .order_by("-changed_at")[:limit]
    )
