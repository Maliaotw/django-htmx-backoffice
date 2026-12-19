"""退換貨流程的示範資料：全部走真的 service 與流程 handler，所以庫存異動、通知、稽核都和線上操作一樣。

- 林小晴退 2 件居家用品：已核准、等寄回北倉（demo 腳本 2：倉管驗收一件良品一件瑕疵）
- 一張大額退貨已驗收、客服申請退款超過門檻 → 等王主管核准
- 一張小額退貨已退款結案
- 換貨：北倉一張已驗收待出貨、南倉一張等顧客寄回（新品已預留）
"""

from __future__ import annotations

from datetime import timedelta

from django.db.models import F, Sum
from django.utils import timezone

from backoffice.domain.aftersales import services as aftersales
from backoffice.domain.aftersales.models import Ticket
from backoffice.domain.customers.models import Customer
from backoffice.domain.inventory import selectors as inventory_selectors
from backoffice.domain.inventory import services as inventory
from backoffice.domain.inventory.models import ReturnReceipt
from backoffice.domain.orders.models import Order, OrderLine
from backoffice.foundation.accounts.models import Department
from backoffice.integration.flows import handlers

NORTH_EXCLUDE = inventory_selectors.SOUTH_CITIES


def _delivered_orders(window_days: int = 6):
    now = timezone.now()
    return (
        Order.objects.filter(
            kind=Order.Kind.SALE,
            status=Order.Status.COMPLETED,
            shipment__delivered_at__gte=now - timedelta(days=window_days),
        )
        .exclude(customer__number="C-000000")
        .exclude(tickets__isnull=False)
        .select_related("customer")
        .annotate(goods=Sum(F("lines__line_total")))
    )


def _north(qs):
    for city in NORTH_EXCLUDE:
        qs = qs.exclude(customer__city__startswith=city)
    return qs


def _south(qs):
    from django.db.models import Q

    cond = Q()
    for city in NORTH_EXCLUDE:
        cond |= Q(customer__city__startswith=city)
    return qs.filter(cond)


def _open(staff, order, ticket_type, lines, subject, description):
    """客服代建工單 → 主管分類、指派 → 核准 → 跑核准後的流程。"""
    agent, lead = staff["agent"], staff["cs-lead"]
    ticket = aftersales.create_ticket(
        agent,
        customer=order.customer,
        order=order,
        type=ticket_type,
        subject=subject,
        description=description,
        lines=lines,
    )
    aftersales.update_classification(
        lead,
        ticket,
        type=ticket_type,
        sub_reason="defect" if ticket_type == Ticket.Type.EXCHANGE else "changed_mind",
        priority="2",
        department=Department.objects.get(code="cs-1"),
    )
    aftersales.assign(lead, Ticket.objects.get(pk=ticket.pk), agent)
    aftersales.approve(lead, Ticket.objects.get(pk=ticket.pk))
    if ticket_type == Ticket.Type.RETURN:
        handlers.on_return_approved(ticket_id=str(ticket.pk))
    else:
        handlers.on_exchange_approved(ticket_id=str(ticket.pk))
    return Ticket.objects.get(pk=ticket.pk)


def _inspect(ticket, inspector, *, defect: int = 0, note: str = ""):
    receipt = ReturnReceipt.objects.get(number=ticket.return_receipt_number)
    results = {}
    for line in receipt.lines.all():
        bad = min(defect, line.quantity_expected)
        defect -= bad
        results[str(line.pk)] = (line.quantity_expected - bad, bad)
    inventory.inspect_return(inspector, receipt, results, note=note)
    handlers.on_return_inspected(receipt_id=str(receipt.pk), actor_id=str(inspector.pk))
    return Ticket.objects.get(pk=ticket.pk)


def _lines(order, *, qty=None, max_lines=1):
    out = []
    for line in order.lines.all()[:max_lines]:
        out.append(aftersales.LineIn(line, qty or line.quantity, reason="示範資料"))
    return out


def seed_returns(staff) -> dict:
    done = {}
    threshold = aftersales.refund_threshold()
    # 1. 林小晴：退 2 件居家用品，等寄回北倉
    demo = Customer.objects.get(number="C-000000")
    order = (
        Order.objects.filter(
            customer=demo, status=Order.Status.COMPLETED, shipment__delivered_at__isnull=False
        )
        .order_by("-placed_at")
        .first()
    )
    line = order and OrderLine.objects.filter(order=order, quantity__gte=2).first()
    if line:
        t = _open(
            staff,
            order,
            Ticket.Type.RETURN,
            [aftersales.LineIn(line, 2, reason="尺寸和想像的不同", condition="未使用")],
            "居家用品想退貨",
            "收到後發現尺寸比想像中大，兩件都還沒拆封使用，想要退貨。",
        )
        done["demo_return"] = t.number

    north = _north(_delivered_orders())
    # 2. 大額退貨：驗收完、申請退款超過門檻 → 等主管核准
    big = north.filter(goods__gt=threshold).order_by("goods").first()
    if big:
        t = _open(
            staff,
            big,
            Ticket.Type.RETURN,
            _lines(big, max_lines=3),
            "整筆退貨",
            "家人重複買了同樣的東西，想把這張訂單的商品退掉，都還沒拆封。",
        )
        t = _inspect(t, staff["warehouse"])
        if t.refund_amount > threshold:
            aftersales.request_refund(staff["agent"], t)
            done["refund_pending"] = t.number
    # 3. 小額退貨：驗收（一件瑕疵）後直接退款結案
    small = north.filter(goods__lte=threshold, goods__gt=0).exclude(pk=getattr(big, "pk", None)).first()
    if small:
        t = _open(
            staff,
            small,
            Ticket.Type.RETURN,
            _lines(small),
            "商品不喜歡想退",
            "顏色和網頁上看到的差很多，想退貨。",
        )
        t = _inspect(
            t, staff["warehouse"], defect=1 if t.lines.first().quantity > 1 else 0, note="外盒有壓痕"
        )
        aftersales.request_refund(staff["agent"], t)
        done["refund_done"] = t.number
    # 4. 換貨：北倉已驗收、等出貨；南倉等顧客寄回
    used = {getattr(big, "pk", None), getattr(small, "pk", None)}
    for qs, key, inspect in (
        (north, "exchange_inspected", True),
        (_south(_delivered_orders()), "exchange_waiting", False),
    ):
        for candidate in qs.exclude(pk__in=[u for u in used if u])[:20]:
            line = candidate.lines.first()
            wh = inventory_selectors.fulfilment_warehouse(candidate.customer.city)
            if line is None or wh is None or inventory.available(line.sku, wh) < line.quantity:
                continue
            t = _open(
                staff,
                candidate,
                Ticket.Type.EXCHANGE,
                [aftersales.LineIn(line, line.quantity, reason="收到的商品有瑕疵", exchange_note="同款換新")],
                "收到瑕疵想換新",
                "商品表面有刮痕，想換一個新的。",
            )
            if t.status != Ticket.Status.AWAITING_RECEIPT:
                continue
            if inspect:
                t = _inspect(t, staff["warehouse"], defect=line.quantity, note="確認表面刮傷")
            used.add(candidate.pk)
            done[key] = t.number
            break
    return done
