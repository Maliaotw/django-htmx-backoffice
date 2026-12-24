"""示範業務資料：商品、客戶、訂單、工單（含 AI 建議與人工審核紀錄）。

- 固定亂數種子，每次產生同一份資料，測試與 demo 都可重現。
- 客戶的購買行為優先取自 UCI Online Retail II 的抽樣（fixtures/uci_sample.csv.gz，CC BY 4.0）；
  檔案不在時改用生成的購買序列。姓名、電話、地址一律用 Faker zh_TW 生成。
- 工單文字是 300 則預先寫好並標好答案的繁中描述（fixtures/tickets.yaml），同時是 AI 分類的評估集。
- 這裡直接寫資料表（不走 service），因為要回填過去的時間；即時的操作都走 service。
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import itertools
import random
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import yaml
from django.utils import timezone
from faker import Faker

from backoffice.domain.aftersales.models import (
    AISuggestion,
    AISuggestionReview,
    Ticket,
    TicketEvent,
    TicketLine,
    TicketMessage,
)
from backoffice.domain.aftersales.services import guess_exchange_sku, sla_hours
from backoffice.domain.aftersales.tasks import build_input
from backoffice.domain.catalog.models import SKU, Category, Product
from backoffice.domain.customers.models import Customer
from backoffice.domain.orders.models import Order, OrderLine, Shipment
from backoffice.foundation.accounts.models import Department
from backoffice.platform.ai.clients import FakeLLMClient
from backoffice.platform.ai.models import AICall

FIXTURES = Path(__file__).parent / "fixtures"
UCI_SAMPLE = FIXTURES / "uci_sample.csv.gz"
CARRIERS = ["黑貓宅急便", "新竹物流", "7-11 交貨便", "全家店到店", "中華郵政"]
CITIES = ["台北市", "新北市", "桃園市", "台中市", "台南市", "高雄市", "新竹市", "基隆市", "宜蘭縣", "花蓮縣"]
TIER_WEIGHTS = [("regular", 70), ("silver", 18), ("gold", 9), ("business", 3)]


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


# ---------- 商品 ----------


def seed_catalog() -> list[SKU]:
    data = yaml.safe_load((FIXTURES / "catalog.yaml").read_text(encoding="utf-8"))
    cats = {}
    for i, top in enumerate(data["categories"]):
        parent = Category.objects.create(code=top["code"], name=top["name"], sort_order=i)
        cats[top["code"]] = parent
        for j, child in enumerate(top.get("children", [])):
            cats[child["code"]] = Category.objects.create(
                code=child["code"], name=child["name"], parent=parent, sort_order=j
            )
    skus = []
    for p in data["products"]:
        product = Product.objects.create(
            code=p["code"],
            name=p["name"],
            category=cats[p["category"]],
            brand=p.get("brand", ""),
            description=p.get("description", ""),
        )
        axes = list((p.get("options") or {}).items())
        combos = itertools.product(*[values for _, values in axes]) if axes else [()]
        for n, combo in enumerate(combos, start=1):
            options = {axis: str(value) for (axis, _), value in zip(axes, combo, strict=True)}
            code = f"{p['code']}-{n:02d}" if axes else p["code"]
            digest = int(hashlib.sha1(code.encode()).hexdigest(), 16)
            skus.append(
                SKU(
                    product=product,
                    code=code,
                    options=options,
                    barcode=f"471{digest % 10**10:010d}",
                    list_price=_money(p["price"]),
                    cost=_money(p["cost"]),
                    status=SKU.Status.ACTIVE,
                )
            )
    SKU.objects.bulk_create(skus)
    return list(SKU.objects.select_related("product__category__parent"))


# ---------- 客戶與購買序列 ----------


def _phone(rng) -> str:
    return f"09{rng.randint(10, 99)}-{rng.randint(0, 999):03d}-{rng.randint(0, 999):03d}"


def _uci_sequences(limit: int):
    """讀抽樣檔：{客戶編號: [(發票號, 日期, 商品代碼, 數量), ...]}。"""
    if not UCI_SAMPLE.exists():
        return None
    by_customer: dict[str, list] = defaultdict(list)
    with gzip.open(UCI_SAMPLE, "rt", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            by_customer[row["customer"]].append(
                (row["invoice"], datetime.fromisoformat(row["date"]), row["stock_code"], int(row["quantity"]))
            )
    keys = sorted(by_customer)[:limit]
    return {k: by_customer[k] for k in keys}


def _synthetic_sequences(rng, count: int, start, end):
    seqs = {}
    span = (end - start).total_seconds()
    for i in range(count):
        n_orders = max(1, min(12, int(rng.expovariate(1 / 2.6)) + 1))
        rows = []
        for k in range(n_orders):
            day = start + timedelta(seconds=rng.random() * span)
            for _ in range(rng.choice([1, 1, 1, 2, 2, 3])):
                rows.append((f"S{i:05d}{k:02d}", day, f"P{rng.randint(1, 400)}", rng.choice([1, 1, 1, 2])))
        seqs[f"G{i:05d}"] = rows
    return seqs


def seed_customers_and_orders(rng, skus: list[SKU], *, customers: int, demo_user, months: int = 6):
    fake = Faker("zh_TW")
    fake.seed_instance(rng.randint(0, 10**9))
    now = timezone.now()
    start = now - timedelta(days=30 * months)
    seqs = _uci_sequences(customers)
    source = "uci" if seqs else "synthetic"
    if not seqs:
        seqs = _synthetic_sequences(rng, customers, start, now)
    else:
        # UCI 是 2009–2011 年的資料：線性平移壓縮到最近 N 個月，只保留購買節奏
        dates = [r[1] for rows in seqs.values() for r in rows]
        lo, hi = min(dates), max(dates)
        span = (hi - lo).total_seconds() or 1

        def shift(d):
            return start + timedelta(seconds=(d - lo).total_seconds() / span * (now - start).total_seconds())

        seqs = {k: [(inv, shift(d), code, q) for inv, d, code, q in rows] for k, rows in seqs.items()}

    tiers, weights = zip(*TIER_WEIGHTS, strict=True)
    customer_objs = []
    for i, ref in enumerate(sorted(seqs)):
        city = rng.choice(CITIES)
        customer_objs.append(
            Customer(
                number=f"C-{i + 1:06d}",
                name=fake.name(),
                email=f"customer{i + 1:05d}@example.com",
                phone=_phone(rng),
                city=city,
                address=f"{city}{fake.street_address()}",
                tier=rng.choices(tiers, weights)[0],
                source_ref=ref,
                created_at=start - timedelta(days=rng.randint(0, 400)),
            )
        )
    # 示範顧客林小晴：綁前台帳號，資料另外安排，方便照 demo 腳本操作
    demo_customer = Customer(
        number="C-000000",
        user=demo_user,
        name="林小晴",
        email="customer@demo.test",
        phone="0912-345-678",
        city="台北市",
        address="台北市大安區復興南路一段 100 號 5 樓",
        tier="gold",
        created_at=start - timedelta(days=200),
    )
    Customer.objects.bulk_create([demo_customer, *customer_objs])
    by_ref = {c.source_ref: c for c in Customer.objects.exclude(source_ref="")}
    demo_customer = Customer.objects.get(number="C-000000")

    sku_list = sorted(skus, key=lambda s: s.code)
    orders, lines, shipments = [], [], []
    for ref, rows in seqs.items():
        customer = by_ref[ref]
        invoices: dict[str, list] = defaultdict(list)
        for inv, day, code, qty in rows:
            invoices[inv].append((day, code, qty))
        for inv, items in invoices.items():
            day = min(d for d, _, _ in items)
            cancelled = inv.startswith("C")
            order, order_lines, shipment = _make_order(rng, customer, day, now, items, sku_list, cancelled)
            orders.append(order)
            lines.extend(order_lines)
            if shipment:
                shipments.append(shipment)
    demo_orders = _demo_customer_orders(rng, demo_customer, now, sku_list)
    for order, order_lines, shipment in demo_orders:
        orders.append(order)
        lines.extend(order_lines)
        if shipment:
            shipments.append(shipment)
    orders.sort(key=lambda o: o.placed_at)
    counters: dict[str, int] = defaultdict(int)
    for order in orders:
        key = f"{timezone.localtime(order.placed_at):%Y%m%d}"
        counters[key] += 1
        order.number = f"O-{key}-{counters[key]:04d}"
    Order.objects.bulk_create(orders, batch_size=1000)
    OrderLine.objects.bulk_create(lines, batch_size=2000)
    Shipment.objects.bulk_create(shipments, batch_size=1000)
    _bump_sequences(counters, "O")
    return {"source": source, "customers": len(customer_objs) + 1, "orders": len(orders), "lines": len(lines)}


def _bump_sequences(counters: dict[str, int], prefix: str) -> None:
    from backoffice.foundation.core.models import Sequence

    for day, value in counters.items():
        Sequence.objects.update_or_create(key=f"{prefix}-{day}", defaults={"value": value})


def _sku_for(code: str, sku_list):
    digest = int(hashlib.sha1(code.encode()).hexdigest(), 16)
    return sku_list[digest % len(sku_list)]


def _make_order(rng, customer, day, now, items, sku_list, cancelled, *, status=None, delivered_at=None):
    order = Order(
        customer=customer,
        placed_at=day,
        created_at=day,
        channel=rng.choice(["web"] * 6 + ["app"] * 3 + ["phone"]),
    )
    merged: dict[str, list] = {}
    for _day, code, qty in items:
        sku = code if isinstance(code, SKU) else _sku_for(code, sku_list)
        q = max(1, min(abs(qty), 3))
        if sku.code in merged:
            merged[sku.code][1] = min(merged[sku.code][1] + q, 4)
        else:
            merged[sku.code] = [sku, q]
    order_lines = []
    subtotal = Decimal("0")
    for sku, q in list(merged.values())[:6]:
        total = sku.list_price * q
        subtotal += total
        order_lines.append(
            OrderLine(
                order=order,
                sku=sku,
                sku_code=sku.code,
                product_name=sku.product.name,
                options=sku.options,
                quantity=q,
                unit_price=sku.list_price,
                line_total=total,
                created_at=day,
            )
        )
    order.subtotal = subtotal
    order.shipping_fee = Decimal("0") if subtotal >= 1500 else Decimal("80")
    order.total = subtotal + order.shipping_fee
    order.recipient_name, order.recipient_phone, order.shipping_address = (
        customer.name,
        customer.phone,
        customer.address,
    )
    age = now - day
    if status is None:
        if cancelled:
            status = Order.Status.CANCELLED
        elif age < timedelta(hours=6):
            status = rng.choice([Order.Status.PENDING_PAYMENT, Order.Status.PAID])
        elif age < timedelta(days=1):
            status = Order.Status.PICKING
        elif age < timedelta(days=3):
            status = Order.Status.SHIPPED
        else:
            status = Order.Status.COMPLETED
    order.status = status
    shipment = None
    if status != Order.Status.PENDING_PAYMENT and status != Order.Status.CANCELLED:
        order.payment_status = Order.PaymentStatus.PAID
        order.paid_at = day + timedelta(minutes=rng.randint(1, 90))
    if status == Order.Status.CANCELLED:
        order.cancelled_at = day + timedelta(hours=rng.randint(1, 20))
    if status in (Order.Status.SHIPPED, Order.Status.COMPLETED):
        order.shipped_at = day + timedelta(hours=rng.randint(12, 30))
        delivered = delivered_at
        if delivered is None and status == Order.Status.COMPLETED:
            delivered = order.shipped_at + timedelta(hours=rng.randint(18, 60))
        if status == Order.Status.COMPLETED:
            order.completed_at = delivered
        shipment = Shipment(
            order=order,
            carrier=rng.choice(CARRIERS),
            tracking_no=f"{rng.randint(10**11, 10**12 - 1)}",
            status=Shipment.Status.DELIVERED if delivered else Shipment.Status.IN_TRANSIT,
            shipped_at=order.shipped_at,
            delivered_at=delivered,
            created_at=order.shipped_at,
        )
    return order, order_lines, shipment


def _demo_customer_orders(rng, customer, now, sku_list):
    def pick(prefix):
        return next(s for s in sku_list if s.code.startswith(prefix))

    tee = next(
        s for s in sku_list if s.product.category.code == "apparel-tops" and s.options.get("尺寸") == "M"
    )
    audio = next(s for s in sku_list if s.product.category.code == "accessories-audio")
    home = next(s for s in sku_list if s.product.category.code == "home-kitchen")
    bedding = next(s for s in sku_list if s.product.category.code == "home-bedding")
    del pick
    out = []
    # 2 天前送達：給「申請換尺寸」用
    day = now - timedelta(days=4)
    out.append(
        _make_order(
            rng,
            customer,
            day,
            now,
            [(day, tee, 1), (day, home, 2)],
            sku_list,
            False,
            status=Order.Status.COMPLETED,
            delivered_at=now - timedelta(days=2),
        )
    )
    # 配送中
    day = now - timedelta(days=2)
    out.append(
        _make_order(rng, customer, day, now, [(day, audio, 1)], sku_list, False, status=Order.Status.SHIPPED)
    )
    # 一個月前完成（已超過退換貨期限）
    day = now - timedelta(days=35)
    out.append(
        _make_order(
            rng, customer, day, now, [(day, bedding, 1)], sku_list, False, status=Order.Status.COMPLETED
        )
    )
    return out


# ---------- 工單 ----------


def seed_tickets(rng, *, staff: dict, history_ratio: float = 0.8, limit: int | None = None) -> dict:
    data = yaml.safe_load((FIXTURES / "tickets.yaml").read_text(encoding="utf-8"))
    if limit:
        data = data[:limit]
    rng.shuffle(data)
    now = timezone.now()
    depts = {d.code: d for d in Department.objects.filter(code__in=["cs", "cs-1", "cs-2"])}
    agents = {"cs-1": [staff["agent"], staff["agent3"]], "cs-2": [staff["agent2"]]}
    lead = staff["cs-lead"]
    # 每個大分類一組可用的已送達訂單行。只放 id：近 75 天約 7,700 行，
    # 整批載入模型（連同訂單、客戶、商品、分類）會讓重置多吃約 60 MB，
    # 在 Render 免費方案 512 MB 的容器裡會超量；抽中的那一行再查出來。
    delivered = OrderLine.objects.filter(
        order__status=Order.Status.COMPLETED,
        order__customer__user__isnull=True,
        order__placed_at__gte=now - timedelta(days=75),
    ).order_by("order__placed_at")
    pools: dict[str, list[int]] = defaultdict(list)
    for line_id, category in delivered.values_list("id", "sku__product__category__parent__code").iterator():
        pools[category].append(line_id)
    lines = OrderLine.objects.select_related("order__customer", "sku__product__category__parent")
    client = FakeLLMClient()
    types = [t for t, _ in Ticket.Type.choices]
    n_history = int(len(data) * history_ratio)
    counters: dict[str, int] = defaultdict(int)
    created = 0
    for i, item in enumerate(data):
        pool = pools.get(item["category"]) or next(iter(pools.values()))
        line = lines.get(pk=pool[rng.randrange(len(pool))])
        order = line.order
        history = i < n_history
        if history:
            created_at = now - timedelta(days=rng.uniform(1.5, 60), minutes=rng.randint(0, 600))
        else:
            created_at = now - timedelta(hours=rng.uniform(0.3, 40))
        # 顧客選的類型：八成選對，其餘隨便選（AI 要能看內容改正）
        customer_type = item["type"] if rng.random() < 0.8 else rng.choice(types)
        ticket = _ticket(item, customer_type, order, line, created_at, depts)
        state = _ticket_state(rng, i, n_history, len(data))
        ai_result = client.classify_ticket(build_input_for(ticket, order, depts)).data
        _apply_state(rng, ticket, item, ai_result, state, depts, agents, lead, created_at, now)
        day = f"{timezone.localtime(created_at):%Y%m%d}"
        counters[day] += 1
        ticket.number = f"T-{day}-{counters[day]:04d}"
        ticket.save()
        if item["type"] in ("return", "exchange"):
            TicketLine.objects.create(
                ticket=ticket,
                order_line=line,
                quantity=1,
                reason=item["subject"][:200],
                condition="未使用"
                if item["sub_reason"] in ("size", "changed_mind", "wrong_item")
                else "有瑕疵",
                exchange_note="換大一號"
                if item["sub_reason"] == "size" and item["type"] == "exchange"
                else "",
            )
            if item["type"] == "exchange":  # 和前台申請一樣，依「想換成」預選要換的規格
                tl = ticket.lines.select_related("order_line__sku").first()
                if tl is not None and (guess := guess_exchange_sku(tl)) is not None:
                    tl.exchange_sku = guess
                    tl.save(update_fields=["exchange_sku"])
        _ai_records(ticket, item, ai_result, state, depts, agents, lead, created_at)
        _conversation(rng, ticket, state, created_at)
        created += 1
    _bump_sequences(counters, "T")
    return {"tickets": created}


def build_input_for(ticket, order, depts):
    ticket.order = order
    data = build_input(ticket)
    return data.model_copy(update={"departments": {"cs-1": depts["cs-1"].name, "cs-2": depts["cs-2"].name}})


def _ticket(item, customer_type, order, line, created_at, depts):
    t = Ticket(
        type=customer_type,
        subject=item["subject"][:120],
        description=item["body"],
        customer=order.customer,
        order=order,
        channel=Ticket.Channel.PORTAL,
        department=depts["cs-1"],
        created_at=created_at,
        last_customer_message_at=created_at,
    )
    first, resolve = sla_hours(None)
    t.first_response_due = created_at + timedelta(hours=first)
    t.resolve_due = created_at + timedelta(hours=resolve)
    return t


def _ticket_state(rng, i, n_history, total) -> str:
    if i < n_history:
        return "closed"
    # 待處理的工單分佈：新建（AI 建議待審）、待分派、處理中、待顧客回覆、待核准
    k = (i - n_history) % 10
    return [
        "new",
        "new",
        "new",
        "pending_assign",
        "in_progress",
        "in_progress",
        "in_progress",
        "awaiting_customer",
        "approval",
        "in_progress",
    ][k]


def _apply_state(rng, t, item, ai, state, depts, agents, lead, created_at, now):
    truth_dept = depts["cs-1"] if item["type"] in ("return", "exchange") else depts["cs-2"]
    if state == "new":
        t.status = Ticket.Status.NEW
        return
    # 已經由人確認分類：值等於標準答案
    t.type, t.sub_reason, t.priority, t.department, t.classified = (
        item["type"],
        item["sub_reason"],
        item["priority"],
        truth_dept,
        True,
    )
    first, resolve = sla_hours(t.priority)
    t.first_response_due = created_at + timedelta(hours=first)
    t.resolve_due = created_at + timedelta(hours=resolve)
    if state == "pending_assign":
        t.status = Ticket.Status.PENDING_ASSIGN
        return
    t.assignee = rng.choice(agents[truth_dept.code])
    if state in ("in_progress", "approval"):
        t.status = Ticket.Status.IN_PROGRESS
        if rng.random() < 0.6:
            t.first_responded_at = created_at + timedelta(hours=rng.uniform(0.2, first * 1.2))
            if t.first_responded_at > now:
                t.first_responded_at = None
        if state == "approval":
            t.approval_requested_at = (t.first_responded_at or created_at) + timedelta(minutes=20)
            if t.approval_requested_at > now:
                t.approval_requested_at = now - timedelta(minutes=5)
            if t.type not in ("return", "exchange"):
                t.approval_requested_at = None
        return
    if state == "awaiting_customer":
        t.status = Ticket.Status.AWAITING_CUSTOMER
        t.first_responded_at = min(now, created_at + timedelta(hours=rng.uniform(0.2, first)))
        return
    # 歷史工單：都已結案；退換貨先經過核准或駁回
    t.first_responded_at = created_at + timedelta(
        hours=rng.uniform(0.1, first * (1.4 if rng.random() < 0.15 else 0.9))
    )
    t.closed_at = t.first_responded_at + timedelta(hours=rng.uniform(2, resolve * 0.9))
    if t.closed_at > now:
        t.closed_at = now - timedelta(minutes=rng.randint(5, 600))
    t.status = Ticket.Status.CLOSED
    if t.type in ("return", "exchange"):
        approved = rng.random() < 0.85
        t.decided_by, t.decided_at = lead, t.closed_at - timedelta(minutes=30)
        if not approved:
            t.decision_reason = "超過鑑賞期或商品已使用，依退換貨規定無法受理"


def _ai_records(t, item, ai, state, depts, agents, lead, created_at):
    model = FakeLLMClient.model
    dept = depts.get(ai["department_code"])
    generated = created_at + timedelta(seconds=4)
    call = AICall.objects.create(
        created_at=generated,
        purpose="ticket_classification",
        provider="fake",
        model=model,
        input_tokens=len(t.description) // 2 + 80,
        output_tokens=60,
        status=AICall.Status.OK,
        duration_ms=random.Random(t.subject).randint(3, 30),
        target_type="aftersales.ticket",
        target_id=str(t.pk),
    )
    suggestion = AISuggestion.objects.create(
        ticket=t,
        status=AISuggestion.Status.READY if state == "new" else AISuggestion.Status.REVIEWED,
        type=ai["type"],
        sub_reason=ai["sub_reason"],
        priority=ai["priority"],
        department=dept,
        rationale=ai["rationale"],
        confidence=ai["confidence"],
        model=model,
        ai_call_id=call.pk,
        generated_at=generated,
    )
    TicketEvent.objects.create(
        ticket=t,
        kind=TicketEvent.Kind.CREATED,
        to_status=Ticket.Status.NEW,
        created_at=created_at,
        channel="web",
    )
    TicketEvent.objects.create(
        ticket=t,
        kind=TicketEvent.Kind.AI_SUGGESTED,
        created_at=generated,
        data={"confidence": ai["confidence"], "model": model, **suggestion.values()},
    )
    if state == "new":
        return
    suggested = suggestion.values()
    final = {
        "type": t.type,
        "sub_reason": t.sub_reason,
        "priority": t.priority,
        "department": str(t.department_id),
    }
    decision = "accept" if all(str(suggested[k]) == str(final[k]) for k in final) else "modify"
    reviewer = t.assignee or lead
    reviewed_at = generated + timedelta(minutes=random.Random(t.description).randint(3, 90))
    AISuggestionReview.objects.create(
        ticket=t,
        reviewer=reviewer,
        decision=decision,
        suggested=suggested,
        final=final,
        confidence=ai["confidence"],
        model=model,
        created_at=reviewed_at,
    )
    TicketEvent.objects.create(
        ticket=t,
        kind=TicketEvent.Kind.AI_REVIEWED,
        actor=reviewer,
        created_at=reviewed_at,
        note="全部採納" if decision == "accept" else "修改後採用",
        channel="web",
    )
    TicketEvent.objects.create(
        ticket=t,
        kind=TicketEvent.Kind.STATUS_CHANGED,
        actor=reviewer,
        created_at=reviewed_at,
        from_status=Ticket.Status.NEW,
        to_status=Ticket.Status.PENDING_ASSIGN,
        channel="web",
    )
    if t.assignee_id:
        TicketEvent.objects.create(
            ticket=t,
            kind=TicketEvent.Kind.ASSIGNED,
            actor=lead,
            channel="web",
            created_at=reviewed_at + timedelta(minutes=2),
            data={"to": t.assignee.name},
        )
    if t.decided_at:
        to = Ticket.Status.REJECTED if t.decision_reason else Ticket.Status.APPROVED
        TicketEvent.objects.create(
            ticket=t,
            kind=TicketEvent.Kind.STATUS_CHANGED,
            actor=lead,
            created_at=t.decided_at,
            from_status=Ticket.Status.IN_PROGRESS,
            to_status=to,
            channel="web",
            note=t.decision_reason,
        )
    if t.closed_at:
        TicketEvent.objects.create(
            ticket=t,
            kind=TicketEvent.Kind.STATUS_CHANGED,
            actor=reviewer,
            created_at=t.closed_at,
            to_status=Ticket.Status.CLOSED,
            channel="web",
        )


REPLIES = [
    "您好，已經收到您的申請，我們正在確認訂單內容，會盡快回覆您。",
    "不好意思造成您的困擾，我們已經請倉庫協助確認，稍後再跟您說明處理方式。",
    "謝謝您的耐心等候，這邊已經幫您登記，後續會有專人與您聯繫。",
]
ASK_INFO = "想跟您確認一下，方便提供商品的照片（含吊牌或外箱）嗎？我們收到後會立刻幫您處理。"


def _conversation(rng, t, state, created_at):
    if t.first_responded_at:
        TicketMessage.objects.create(
            ticket=t,
            author=t.assignee,
            author_kind="staff",
            visibility="public",
            body=ASK_INFO if state == "awaiting_customer" else rng.choice(REPLIES),
            created_at=t.first_responded_at,
        )
    if state == "in_progress" and t.assignee_id and rng.random() < 0.4:
        TicketMessage.objects.create(
            ticket=t,
            author=t.assignee,
            author_kind="staff",
            visibility="internal",
            body="已查過出貨紀錄，品項正確；等顧客回覆照片。",
            created_at=created_at + timedelta(minutes=30),
        )


def seed_demo_customer_ticket(staff) -> None:
    """林小晴的一張進行中工單（耳機配送詢問），讓前台的「我的客服工單」不是空的。"""
    customer = Customer.objects.get(number="C-000000")
    order = Order.objects.filter(customer=customer, status=Order.Status.SHIPPED).first()
    if order is None:
        return
    now = timezone.now()
    created = now - timedelta(hours=20)
    t = Ticket(
        number="",
        type=Ticket.Type.INQUIRY,
        sub_reason="order_status",
        priority=1,
        classified=True,
        status=Ticket.Status.AWAITING_CUSTOMER,
        customer=customer,
        order=order,
        subject="耳機什麼時候會到",
        description="物流顯示已出貨，想問大概哪天會送到？週末可能不在家。",
        channel=Ticket.Channel.PORTAL,
        department=Department.objects.get(code="cs-2"),
        assignee=staff["agent2"],
        created_at=created,
        first_responded_at=created + timedelta(hours=1),
        last_customer_message_at=created,
    )
    first, resolve = sla_hours(1)
    t.first_response_due, t.resolve_due = created + timedelta(hours=first), created + timedelta(hours=resolve)
    from backoffice.foundation.core.ids import next_number

    t.number = next_number("T", day=timezone.localdate(created))
    t.save()
    AISuggestion.objects.create(
        ticket=t,
        status=AISuggestion.Status.REVIEWED,
        type="inquiry",
        sub_reason="order_status",
        priority=1,
        department=t.department,
        confidence=0.82,
        model=FakeLLMClient.model,
        rationale="內容提到「訂單進度」相關字眼",
        generated_at=created,
    )
    TicketEvent.objects.create(ticket=t, kind=TicketEvent.Kind.CREATED, to_status="new", created_at=created)
    TicketMessage.objects.create(
        ticket=t,
        author=staff["agent2"],
        author_kind="staff",
        visibility="public",
        created_at=created + timedelta(hours=1),
        body="您好，包裹目前在配送中，預計明天送達。請問週末不在家的話，需要幫您改成超商取貨嗎？",
    )
