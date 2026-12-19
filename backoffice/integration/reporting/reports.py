"""報表中心的報表。每張都用各模組的 selectors（含資料範圍），只讀不寫。

新增一張報表：寫一個函式回傳 Result，加上 @report(...)。報表中心、CSV 匯出、API 會自動看到。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from backoffice.domain.aftersales import selectors as tickets
from backoffice.domain.aftersales.models import Ticket
from backoffice.domain.customers import segments as segment_defs
from backoffice.domain.customers.models import Customer, SegmentSnapshot
from backoffice.domain.customers.pii import mask_email, mask_phone
from backoffice.domain.inventory import selectors as inventory
from backoffice.domain.inventory.models import StockMovement
from backoffice.domain.orders.models import Order, OrderLine, Refund
from backoffice.platform.dataio.reports import Param, Result, report

DAYS = Param(
    "days",
    "期間",
    choices=(
        ("7", "近 7 天"),
        ("30", "近 30 天"),
        ("90", "近 90 天"),
        ("this_month", "本月"),
        ("last_month", "上個月"),
    ),
    default="30",
)
TICKET_TYPE = Param(
    "type",
    "類型",
    choices=(("all", "退貨＋換貨"), ("return", "只看退貨"), ("exchange", "只看換貨")),
    default="all",
)


def _warehouse_options(user):
    return [("all", "我看得到的全部倉庫"), *((w.code, w.name) for w in inventory.warehouses(user))]


WAREHOUSE = Param("warehouse", "倉庫", default="all", choices_for=_warehouse_options)


def _window(days: str) -> tuple:
    """期間參數換成 [開始, 結束)。本月、上個月用台北時間的月初切。"""
    now = timezone.now()
    if days in ("this_month", "last_month"):
        first = timezone.localtime(now).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if days == "this_month":
            return first, now
        previous = (first - timedelta(days=1)).replace(day=1)
        return previous, first
    return now - timedelta(days=int(days)), now


def _in(field: str, days: str) -> dict:
    start, end = _window(days)
    return {f"{field}__gte": start, f"{field}__lt": end}


def _money(value) -> str:
    return f"{Decimal(value or 0):,.0f}"


def _pct(part, whole) -> str:
    return f"{part * 100 / whole:.1f}%" if whole else "—"


def _sold(days):
    return Order.objects.filter(kind=Order.Kind.SALE, **_in("paid_at", days)).exclude(
        status=Order.Status.CANCELLED
    )


def _bar(labels, values, name, *, horizontal=False):
    cat = {"type": "category", "data": labels}
    val = {"type": "value"}
    return {
        "tooltip": {"trigger": "axis"},
        "grid": {"left": 110 if horizontal else 50, "right": 20, "top": 20, "bottom": 30},
        "xAxis": val if horizontal else cat,
        "yAxis": cat if horizontal else val,
        "series": [{"name": name, "type": "bar", "data": values}],
    }


def _pie(items, name):
    return {
        "tooltip": {"trigger": "item"},
        "legend": {"bottom": 0},
        "series": [
            {
                "name": name,
                "type": "pie",
                "radius": ["35%", "65%"],
                "data": [{"name": k, "value": v} for k, v in items],
            }
        ],
    }


# ── 銷售 ──────────────────────────────────────────────


@report(
    "sales.daily_revenue",
    "每日營收",
    group="銷售",
    perm="orders.order.view",
    params=[DAYS],
    description="已付款的一般訂單（不含換貨出貨單、已取消），依付款日加總。",
)
def daily_revenue(user, days):
    qs = (
        _sold(days)
        .annotate(day=TruncDate("paid_at", tzinfo=timezone.get_current_timezone()))
        .values("day")
        .annotate(revenue=Sum("total"), orders=Count("id"))
        .order_by("day")
    )
    rows = [
        {
            "day": f"{r['day']:%Y/%m/%d}",
            "orders": r["orders"],
            "revenue": _money(r["revenue"]),
            "aov": _money(r["revenue"] / r["orders"]),
        }
        for r in qs
    ]
    total = sum((r["revenue"] for r in qs), Decimal(0))
    count = sum(r["orders"] for r in qs)
    chart = {
        "tooltip": {"trigger": "axis"},
        "grid": {"left": 70, "right": 20, "top": 20, "bottom": 30},
        "xAxis": {"type": "category", "data": [r["day"][5:] for r in rows]},
        "yAxis": {"type": "value"},
        "series": [
            {"name": "營收", "type": "line", "smooth": True, "data": [float(r["revenue"]) for r in qs]}
        ],
    }
    return Result(
        columns=[("day", "日期"), ("orders", "訂單數"), ("revenue", "營收（元）"), ("aov", "客單價（元）")],
        rows=rows,
        chart=chart,
        summary=[
            ("營收合計", f"NT${_money(total)}"),
            ("訂單數", f"{count:,}"),
            ("平均客單價", f"NT${_money(total / count)}" if count else "—"),
        ],
    )


@report(
    "sales.category_ranking",
    "品類銷售排行",
    group="銷售",
    perm="orders.order.view",
    params=[DAYS],
    description="依大分類加總已付款訂單的品項金額與件數。",
)
def category_ranking(user, days):
    qs = (
        OrderLine.objects.filter(order__in=_sold(days))
        .annotate(group=Coalesce("sku__product__category__parent__name", "sku__product__category__name"))
        .values("group")
        .annotate(revenue=Sum("line_total"), qty=Sum("quantity"), orders=Count("order", distinct=True))
        .order_by("-revenue")
    )
    data = list(qs)
    total = sum((r["revenue"] for r in data), Decimal(0))
    rows = [
        {
            "rank": i + 1,
            "group": r["group"],
            "qty": r["qty"],
            "orders": r["orders"],
            "revenue": _money(r["revenue"]),
            "share": _pct(r["revenue"], total),
        }
        for i, r in enumerate(data)
    ]
    return Result(
        columns=[
            ("rank", "排名"),
            ("group", "分類"),
            ("qty", "件數"),
            ("orders", "訂單數"),
            ("revenue", "金額（元）"),
            ("share", "占比"),
        ],
        rows=rows,
        chart=_bar(
            [r["group"] for r in reversed(data)],
            [float(r["revenue"]) for r in reversed(data)],
            "金額",
            horizontal=True,
        ),
        summary=[("品項金額合計", f"NT${_money(total)}")],
    )


@report(
    "sales.assisted_orders",
    "代客下單與折扣",
    group="銷售",
    perm="pricing.rule.view",
    params=[DAYS],
    description="客服、業務代客下單的筆數、原價、折扣和折扣後金額，看專屬價和等級折扣讓了多少。",
)
def assisted_orders(user, days):
    qs = (
        Order.objects.filter(**_in("placed_at", days), created_by__isnull=False, kind=Order.Kind.SALE)
        .exclude(status=Order.Status.CANCELLED)
        .values(name=F("created_by__name"))
        .annotate(
            orders=Count("id"), subtotal=Sum("subtotal"), discount=Sum("discount_total"), total=Sum("total")
        )
        .order_by("-subtotal")
    )
    data = list(qs)
    rows = [
        {
            "name": r["name"],
            "orders": r["orders"],
            "list": _money(r["subtotal"] + r["discount"]),
            "discount": _money(r["discount"]),
            "total": _money(r["subtotal"]),
            "rate": _pct(r["discount"], r["subtotal"] + r["discount"]),
        }
        for r in data
    ]
    discount = sum((r["discount"] for r in data), Decimal(0))
    return Result(
        columns=[
            ("name", "下單人"),
            ("orders", "訂單數"),
            ("list", "原價合計（元）"),
            ("discount", "折扣（元）"),
            ("total", "折扣後金額（元，不含運費）"),
            ("rate", "折扣率"),
        ],
        rows=rows,
        chart=_bar([r["name"] for r in data], [float(r["discount"]) for r in data], "折扣") if data else None,
        summary=[
            ("代客下單", f"{sum(r['orders'] for r in data)} 筆"),
            ("折扣合計", f"NT${_money(discount)}"),
        ],
        note="" if data else "這段期間沒有代客下單。",
    )


# ── 售後 ──────────────────────────────────────────────


@report(
    "aftersales.reasons",
    "退換貨原因分布",
    group="售後",
    perm="aftersales.ticket.view",
    params=[DAYS, TICKET_TYPE],
    description="退貨、換貨工單的子原因件數；只算你看得到的工單。退換貨率＝工單數 ÷ 同期已付款訂單數。",
    by_department=True,
)
def reasons(user, days, type):
    types = [Ticket.Type.RETURN, Ticket.Type.EXCHANGE] if type == "all" else [type]
    qs = tickets.tickets_for(user).filter(**_in("created_at", days), type__in=types)
    labels = dict(Ticket.SubReason.choices)
    data = list(qs.values("sub_reason").annotate(n=Count("id")).order_by("-n"))
    total = sum(r["n"] for r in data)
    rows = [
        {"reason": labels.get(r["sub_reason"], "未分類"), "count": r["n"], "share": _pct(r["n"], total)}
        for r in data
    ]
    orders = _sold(days).count()
    return Result(
        columns=[("reason", "子原因"), ("count", "工單數"), ("share", "占比")],
        rows=rows,
        chart=_pie([(r["reason"], r["count"]) for r in rows], "工單數") if rows else None,
        summary=[("工單數", f"{total:,}"), ("同期訂單", f"{orders:,}"), ("退換貨率", _pct(total, orders))],
    )


@report(
    "aftersales.sla",
    "客服 SLA 達成",
    group="售後",
    perm="aftersales.ticket.view",
    params=[DAYS],
    description="每位負責人的首次回覆與結案是否在期限內；只算你看得到的工單。",
    by_department=True,
)
def sla(user, days):
    qs = tickets.tickets_for(user).filter(**_in("created_at", days)).exclude(assignee=None)
    agg = (
        qs.values(name=F("assignee__name"))
        .annotate(
            total=Count("id"),
            responded=Count("id", filter=Q(first_responded_at__isnull=False)),
            on_time=Count("id", filter=Q(first_responded_at__lte=F("first_response_due"))),
            closed=Count("id", filter=Q(closed_at__isnull=False)),
            closed_on_time=Count("id", filter=Q(closed_at__lte=F("resolve_due"))),
        )
        .order_by("name")
    )
    rows = []
    for r in agg:
        rows.append(
            {
                "name": r["name"],
                "total": r["total"],
                "responded": r["responded"],
                "first": _pct(r["on_time"], r["responded"]),
                "closed": r["closed"],
                "resolve": _pct(r["closed_on_time"], r["closed"]),
            }
        )
    responded = sum(r["responded"] for r in agg)
    on_time = sum(r["on_time"] for r in agg)
    return Result(
        columns=[
            ("name", "負責人"),
            ("total", "工單數"),
            ("responded", "已回覆"),
            ("first", "首次回覆準時"),
            ("closed", "已結案"),
            ("resolve", "結案準時"),
        ],
        rows=rows,
        chart=_bar(
            [r["name"] for r in agg],
            [round(r["on_time"] * 100 / r["responded"], 1) if r["responded"] else 0 for r in agg],
            "首次回覆準時率 %",
        ),
        summary=[
            ("首次回覆準時率", _pct(on_time, responded)),
            ("工單數", f"{sum(r['total'] for r in agg):,}"),
        ],
    )


@report(
    "aftersales.refunds",
    "退款彙總",
    group="售後",
    perm="aftersales.ticket.approve",
    params=[DAYS],
    description="退款申請依狀態的筆數與金額；超過門檻的要主管核准。",
)
def refunds(user, days):
    labels = dict(Refund.Status.choices)
    data = list(
        Refund.objects.filter(**_in("created_at", days))
        .values("status")
        .annotate(n=Count("id"), amount=Sum("amount"))
        .order_by("status")
    )
    rows = [{"status": labels[r["status"]], "count": r["n"], "amount": _money(r["amount"])} for r in data]
    done = sum((r["amount"] for r in data if r["status"] == Refund.Status.REFUNDED), Decimal(0))
    return Result(
        columns=[("status", "狀態"), ("count", "筆數"), ("amount", "金額（元）")],
        rows=rows,
        chart=_pie([(r["status"], float(d["amount"])) for r, d in zip(rows, data, strict=True)], "金額")
        if rows
        else None,
        summary=[("已退款", f"NT${_money(done)}")],
        note="" if rows else "這段期間沒有退款。",
    )


# ── 庫存 ──────────────────────────────────────────────


def _levels(user, warehouse):
    qs = inventory.levels(user)
    return qs if warehouse == "all" else qs.filter(warehouse__code=warehouse)


@report(
    "inventory.low_stock",
    "低於安全庫存",
    group="庫存",
    perm="inventory.stock.view",
    params=[WAREHOUSE],
    description="可用量（在庫減已保留）低於安全庫存的 SKU，缺口最大的在前面；只看你負責的倉庫。",
    by_department=True,
)
def low_stock(user, warehouse):
    qs = (
        _levels(user, warehouse)
        .filter(inventory.low_condition())
        .select_related("sku__product", "warehouse")
        .annotate(gap=F("safety_stock") - (F("on_hand") - F("reserved")))
        .order_by("-gap")[:200]
    )
    rows = [
        {
            "sku": lv.sku.code,
            "name": lv.sku.product.name,
            "warehouse": lv.warehouse.name,
            "on_hand": lv.on_hand,
            "available": lv.available,
            "safety": lv.safety_stock,
            "gap": lv.gap,
        }
        for lv in qs
    ]
    return Result(
        columns=[
            ("sku", "SKU"),
            ("name", "商品"),
            ("warehouse", "倉庫"),
            ("on_hand", "在庫"),
            ("available", "可用"),
            ("safety", "安全庫存"),
            ("gap", "缺口"),
        ],
        rows=rows,
        chart=_bar(
            [r["sku"] for r in reversed(rows[:10])],
            [r["gap"] for r in reversed(rows[:10])],
            "缺口",
            horizontal=True,
        )
        if rows
        else None,
        summary=[("低庫存 SKU", f"{len(rows)} 個")],
        note="" if rows else "沒有低於安全庫存的 SKU。",
    )


@report(
    "inventory.movements",
    "庫存異動彙總",
    group="庫存",
    perm="inventory.stock.view",
    params=[DAYS, WAREHOUSE],
    description="各種異動（進貨、出貨、退貨入庫、盤點差異…）的筆數與在庫增減；只看你負責的倉庫。",
    by_department=True,
)
def movements(user, days, warehouse):
    qs = inventory.movements(user).filter(**_in("created_at", days))
    if warehouse != "all":
        qs = qs.filter(warehouse__code=warehouse)
    labels = dict(StockMovement.Type.choices)
    data = list(qs.values("type").annotate(n=Count("id"), qty=Sum("quantity")).order_by("-n"))
    rows = [
        {"type": labels.get(r["type"], r["type"]), "count": r["n"], "qty": f"{r['qty']:+,}"} for r in data
    ]
    return Result(
        columns=[("type", "異動類型"), ("count", "筆數"), ("qty", "在庫增減")],
        rows=rows,
        chart=_bar([r["type"] for r in rows], [r["count"] for r in rows], "筆數") if rows else None,
        summary=[("異動筆數", f"{sum(r['n'] for r in data):,}")],
    )


# ── 客戶 ──────────────────────────────────────────────


@report(
    "customers.tiers",
    "會員等級與消費",
    group="客戶",
    perm="customers.customer.view",
    params=[DAYS],
    description="各會員等級的客戶數、期間內有下單的客戶、營收與客單價。",
)
def tiers(user, days):
    counts = dict(Customer.objects.values_list("tier").annotate(n=Count("id")))
    spend = defaultdict(lambda: {"buyers": 0, "orders": 0, "revenue": Decimal(0)})
    for r in (
        _sold(days)
        .values(tier=F("customer__tier"))
        .annotate(buyers=Count("customer", distinct=True), orders=Count("id"), revenue=Sum("total"))
    ):
        spend[r["tier"]].update(buyers=r["buyers"], orders=r["orders"], revenue=r["revenue"])
    rows = []
    for value, label in Customer.Tier.choices:
        s = spend[value]
        rows.append(
            {
                "tier": label,
                "customers": counts.get(value, 0),
                "buyers": s["buyers"],
                "orders": s["orders"],
                "revenue": _money(s["revenue"]),
                "aov": _money(s["revenue"] / s["orders"]) if s["orders"] else "—",
            }
        )
    return Result(
        columns=[
            ("tier", "等級"),
            ("customers", "客戶數"),
            ("buyers", "期間有下單"),
            ("orders", "訂單數"),
            ("revenue", "營收（元）"),
            ("aov", "客單價（元）"),
        ],
        rows=rows,
        chart=_bar(
            [r["tier"] for r in rows], [float(spend[v]["revenue"]) for v, _ in Customer.Tier.choices], "營收"
        ),
        summary=[("客戶數", f"{sum(counts.values()):,}")],
    )


SEGMENT = Param(
    "segment",
    "分群",
    choices=(("all", "全部分群"), *segment_defs.CHOICES),
    default="all",
)


@report(
    "customers.segment_list",
    "分群客戶名單",
    group="客戶",
    perm="customers.segment.view",
    params=[SEGMENT],
    description="最近一次 RFM 分群的客戶名單：最近一次下單幾天前、下單次數、消費金額與 R／F／M 分數。"
    "手機與 Email 一律遮罩，匯出給行銷用也不會帶出全文。",
)
def segment_list(user, segment):
    from backoffice.domain.customers import selectors as customer_selectors

    run = customer_selectors.latest_run()
    if run is None:
        note = "還沒有算過分群：每晚會自動算，有重算權限的人也可以在「客戶分群」按重算。"
        return Result(columns=[("number", "客戶編號")], rows=[], note=note)
    if segment == "all":
        qs = (
            SegmentSnapshot.objects.filter(run=run, customer__deleted_at__isnull=True)
            .select_related("customer")
            .order_by("-m_score", "-monetary")
        )
    else:
        qs = customer_selectors.segment_members(run, segment)
    snaps = list(qs)
    rows = []
    for s in snaps:
        c = s.customer
        rows.append(
            {
                "number": c.number,
                "name": c.name,
                "tier": c.get_tier_display(),
                "segment": segment_defs.label(s.segment),
                "recency": s.recency_days,
                "frequency": s.frequency,
                "monetary": _money(s.monetary),
                "rfm": f"{s.r_score}{s.f_score}{s.m_score}",
                "email": mask_email(c.email),
                "phone": mask_phone(c.phone),
            }
        )
    total = sum((s.monetary for s in snaps), Decimal(0))
    return Result(
        columns=[
            ("number", "客戶編號"),
            ("name", "姓名"),
            ("tier", "等級"),
            ("segment", "分群"),
            ("recency", "最近下單（天前）"),
            ("frequency", "下單次數"),
            ("monetary", "消費金額（元）"),
            ("rfm", "RFM 分數"),
            ("email", "Email（遮罩）"),
            ("phone", "手機（遮罩）"),
        ],
        rows=rows,
        summary=[
            ("客戶數", f"{len(rows):,}"),
            ("消費合計（元）", _money(total)),
            ("分群時間", f"{timezone.localtime(run.computed_at):%Y/%m/%d %H:%M}"),
        ],
        note="" if rows else "這個分群目前沒有客戶。",
    )
