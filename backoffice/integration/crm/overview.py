"""客戶 360：一位客戶的訂單、工單、互動、分群、目前適用的價格規則。後台畫面和 API 共用這一份。

每一塊都照看的人的權限決定給不給：工單只列他範圍內的、互動紀錄要 customers.interaction.view、
價格規則要 pricing.rule.view、分群要 customers.segment.view。個資一律遮罩（看全文另走 reveal_pii）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Count, Max, Sum

from backoffice.domain.aftersales.selectors import tickets_for
from backoffice.domain.customers import segments
from backoffice.domain.customers import selectors as customers
from backoffice.domain.customers.models import Customer
from backoffice.domain.orders.models import Order
from backoffice.domain.pricing import selectors as pricing
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.platform.sysconfig.services import get as setting

PAID = [Order.Status.PAID, Order.Status.PICKING, Order.Status.SHIPPED, Order.Status.COMPLETED]


@dataclass
class TimelineItem:
    kind: str  # order / ticket / interaction
    at: object
    title: str
    detail: str
    number: str = ""
    tone: str = ""
    obj: object = None


@dataclass
class SegmentInfo:
    current: segments.Segment | None
    r: int | None = None
    f: int | None = None
    m: int | None = None
    recency_days: int | None = None
    frequency: int = 0
    monetary: Decimal = Decimal(0)
    previous: segments.Segment | None = None
    scored_at: object = None
    explanation: str = ""


@dataclass
class Overview:
    customer: Customer
    contact: customers.Contact
    stats: dict
    orders: list
    tickets: list | None
    interactions: list | None
    segment: SegmentInfo | None
    price_rules: list | None
    timeline: list[TimelineItem] = field(default_factory=list)


def segment_info(customer: Customer) -> SegmentInfo:
    """以最近一次計算為準：這次沒有消費（沒被分群）就是「尚未分群」，不拿舊的快照充數。"""
    window = setting("customers.rfm_window_days")
    run = customers.latest_run()
    snaps = customers.snapshots_for(customer, limit=2)
    latest = snaps[0] if snaps and run is not None and snaps[0].run_id == run.pk else None
    if latest is None:
        return SegmentInfo(None, explanation=segments.explain(None, 0, 0, window))
    previous = segments.get(snaps[1].segment) if len(snaps) > 1 else None
    return SegmentInfo(
        current=segments.get(latest.segment),
        r=latest.r_score,
        f=latest.f_score,
        m=latest.m_score,
        recency_days=latest.recency_days,
        frequency=latest.frequency,
        monetary=latest.monetary,
        previous=previous if previous and previous.key != latest.segment else None,
        scored_at=latest.run.computed_at,
        explanation=segments.explain(
            latest.recency_days, latest.frequency, latest.monetary, latest.run.window_days
        ),
    )


def build(user, customer: Customer, *, limit: int = 20) -> Overview:
    orders = customer.orders.all().order_by("-placed_at")
    paid = orders.filter(status__in=PAID, kind=Order.Kind.SALE)
    agg = paid.aggregate(total=Sum("total"), n=Count("pk"), last=Max("placed_at"))
    can_tickets = has_perm(user, "aftersales.ticket.view")
    # 退換貨率也只算看的人範圍內的工單，否則數字會透露別組的工單
    returns = (
        tickets_for(user).filter(customer=customer, type__in=["return", "exchange"]).count()
        if can_tickets
        else None
    )
    stats = {
        "total": agg["total"],
        "orders": agg["n"],
        "last": agg["last"],
        "avg": (agg["total"] / agg["n"]) if agg["n"] else None,
        "return_rate": round(returns / agg["n"] * 100, 1) if agg["n"] and returns is not None else None,
    }
    order_rows = list(orders[:limit])
    ticket_rows = (
        list(tickets_for(user).filter(customer=customer).order_by("-created_at")[:limit])
        if can_tickets
        else None
    )
    interaction_rows = (
        list(customers.interactions_for(customer)[:limit])
        if has_perm(user, "customers.interaction.view")
        else None
    )
    timeline = [
        TimelineItem(
            "order",
            o.placed_at,
            f"下單 {o.number}",
            f"NT${o.total:,.0f}・{o.get_status_display()}",
            o.number,
            obj=o,
        )
        for o in order_rows
    ]
    for t in ticket_rows or []:
        timeline.append(
            TimelineItem(
                "ticket", t.created_at, f"{t.get_type_display()}工單 {t.number}", t.subject, t.number, obj=t
            )
        )
    for i in interaction_rows or []:
        who = i.created_by.name if i.created_by_id else "系統"
        timeline.append(
            TimelineItem("interaction", i.occurred_at, f"{i.get_kind_display()}：{i.summary}", who, obj=i)
        )
    timeline.sort(key=lambda item: item.at, reverse=True)
    return Overview(
        customer=customer,
        contact=customers.masked_contact(customer),
        stats=stats,
        orders=order_rows,
        tickets=ticket_rows,
        interactions=interaction_rows,
        segment=segment_info(customer) if has_perm(user, "customers.segment.view") else None,
        price_rules=pricing.applicable_to(customer) if has_perm(user, "pricing.rule.view") else None,
        timeline=timeline[: limit * 2],
    )
