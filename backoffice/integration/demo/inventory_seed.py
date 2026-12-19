"""示範庫存：由訂單反推，讓流水帳和結存對得起來。

- 倉庫：北倉、北倉瑕疵倉、南倉；訂單依收件縣市分到北倉或南倉出貨。
- 近 30 天的訂單寫「銷售預留」與「出貨」異動；還沒出貨的訂單只寫預留。
- 進貨單：已入庫、部分入庫、在途（其中一張過了預計到貨日）、草稿各有幾張，入庫寫異動。
- 一張已核准的盤點（北倉，含兩筆差異）、一張待審核的盤點（南倉）。
- 期初 = 目標結存 − 窗口內所有異動，所以每一列「異動後在庫」都是真的累計值。
- 刻意讓 5 個 SKU 低於安全庫存（規格的示範資料要求）。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from django.utils import timezone

from backoffice.domain.catalog.models import Supplier
from backoffice.domain.inventory.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrder,
    PurchaseOrderLine,
    StockCount,
    StockCountLine,
    StockLevel,
    StockMovement,
    Warehouse,
)
from backoffice.domain.inventory.selectors import SOUTH_CITIES
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.models import Department

T = StockMovement.Type
WINDOW_DAYS = 30
SUPPLIERS = [
    ("SUP-01", "晴木織品有限公司", "許經理", 10, "apparel"),
    ("SUP-02", "和風紡織股份有限公司", "林小姐", 14, "apparel"),
    ("SUP-03", "光點電子配件行", "蔡先生", 7, "accessories"),
    ("SUP-04", "森居家生活用品", "高小姐", 9, "home"),
]


def seed_inventory(rng, skus, staff: dict) -> dict:
    now = timezone.now()
    start = now - timedelta(days=WINDOW_DAYS)
    depts = {d.code: d for d in Department.objects.filter(code__in=["wh-north", "wh-south"])}
    north = Warehouse.objects.create(code="WH-N", name="北倉", department=depts["wh-north"], sort_order=1)
    defect = Warehouse.objects.create(
        code="WH-N-D",
        name="北倉瑕疵倉",
        kind=Warehouse.Kind.DEFECT,
        department=depts["wh-north"],
        sort_order=2,
    )
    south = Warehouse.objects.create(code="WH-S", name="南倉", department=depts["wh-south"], sort_order=3)
    suppliers = {
        top: Supplier.objects.create(code=code, name=name, contact=contact, lead_days=lead)
        for code, name, contact, lead, top in SUPPLIERS[::-1]
    }
    sku_by_pk = {s.pk: s for s in skus}

    def top_of(sku) -> str:
        cat = sku.product.category
        return (cat.parent.code if cat.parent_id else cat.code).split("-")[0]

    moves: list[dict] = []  # 先收集，最後依時間算累計
    reserved = defaultdict(int)  # (sku_id, wh_id) → 目前保留量
    shipped_30 = defaultdict(int)

    def add(sku_id, wh, when, type_, qty=0, rdelta=0, **extra):
        moves.append(
            {"sku_id": sku_id, "wh": wh, "at": when, "type": type_, "qty": qty, "rdelta": rdelta, **extra}
        )

    # 1. 訂單：預留與出貨
    orders = (
        Order.objects.filter(placed_at__gte=start - timedelta(days=5))
        .exclude(status=Order.Status.CANCELLED)
        .exclude(status=Order.Status.PENDING_PAYMENT)
        .select_related("customer")
        .prefetch_related("lines")
    )
    for order in orders:
        wh = south if (order.customer.city or "").startswith(SOUTH_CITIES) else north
        open_order = order.status in (Order.Status.PAID, Order.Status.PICKING)
        for line in order.lines.all():
            key = (line.sku_id, wh.pk)
            if order.paid_at and order.paid_at >= start:
                add(
                    line.sku_id,
                    wh,
                    order.paid_at,
                    T.SALE_RESERVE,
                    rdelta=line.quantity,
                    ref=order.number,
                    src="order",
                )
            elif open_order or (order.shipped_at and order.shipped_at >= start):
                reserved[("opening", *key)] += line.quantity  # 窗口前就預留了
            if open_order:
                reserved[key] += line.quantity
            elif order.shipped_at and order.shipped_at >= start:
                add(
                    line.sku_id,
                    wh,
                    order.shipped_at,
                    T.SHIPMENT,
                    qty=-line.quantity,
                    rdelta=-line.quantity,
                    ref=order.number,
                    src="order",
                )
                shipped_30[key] += line.quantity

    # 2. 安全庫存與目標結存
    levels: dict = {}
    sellable = [north, south]
    low_targets = set()
    hot = sorted(shipped_30.items(), key=lambda kv: -kv[1])
    # 低庫存挑「有在賣、但不在補貨候選裡」的 SKU，才不會被進貨補回去
    candidates = {
        wh.pk: [k for k, _ in hot if k[1] == wh.pk][:20] or [(s.pk, wh.pk) for s in skus[:12]]
        for wh in (north, south)
    }
    for key, _n in hot:
        if key[1] == north.pk and key not in candidates[north.pk] and len(low_targets) < 5:
            low_targets.add(key)
    for sku in skus:
        for wh in sellable:
            key = (sku.pk, wh.pk)
            daily = shipped_30.get(key, 0) / WINDOW_DAYS
            safety = max(4, round(daily * 7))
            res = reserved.get(key, 0)
            if key in low_targets:
                final = res + max(0, safety - rng.randint(2, max(2, safety)))
            else:
                final = res + round(safety * rng.uniform(1.6, 4.0)) + rng.randint(0, 6)
            levels[key] = {"safety": safety, "target": final, "reserved": res}

    # 3. 進貨單：已入庫 6、部分入庫 1、在途 2（1 張逾期）、草稿 1
    po_counters: dict[str, int] = defaultdict(int)
    gr_counters: dict[str, int] = defaultdict(int)

    def number(counters, prefix, when):
        day = f"{timezone.localtime(when):%Y%m%d}"
        counters[day] += 1
        return f"{prefix}-{day}-{counters[day]:04d}"

    purchaser, warehouse_user = staff.get("purchaser"), staff.get("warehouse")
    plans = (
        [("received", 26 - i * 4) for i in range(6)]
        + [("partial", 4)]
        + [("ordered", 6), ("ordered", 12)]
        + [("draft", 1)]
    )
    po_rows = []
    for i, (status, days_ago) in enumerate(plans):
        created = now - timedelta(days=days_ago, hours=rng.randint(1, 8))
        wh = south if i % 3 == 2 else north
        picks = candidates[wh.pk][i % 3 :: 3][:4]
        supplier = suppliers.get(top_of(sku_by_pk[picks[0][0]])) or next(iter(suppliers.values()))
        po = PurchaseOrder(
            number=number(po_counters, "PO", created),
            supplier=supplier,
            warehouse=wh,
            status=status,
            created_by=purchaser,
            created_at=created,
        )
        if status != "draft":
            po.ordered_at = created + timedelta(hours=2)
            po.expected_at = timezone.localtime(po.ordered_at).date() + timedelta(days=supplier.lead_days)
        if status == "ordered" and days_ago == 12:
            po.expected_at = timezone.localdate() - timedelta(days=2)  # 逾期未到
        po_rows.append((po, picks))
    PurchaseOrder.objects.bulk_create([p for p, _ in po_rows])
    receipts = 0
    for po, picks in po_rows:
        lines = []
        for sku_id, _wh in picks:
            sku = sku_by_pk[sku_id]
            qty = max(10, round(levels[(sku_id, po.warehouse_id)]["safety"] * rng.uniform(2, 4)))
            lines.append(
                PurchaseOrderLine(
                    purchase_order=po,
                    sku=sku,
                    quantity_ordered=qty,
                    unit_cost=sku.cost,
                    created_at=po.created_at,
                )
            )
        PurchaseOrderLine.objects.bulk_create(lines)
        if po.status in ("received", "partial"):
            when = po.ordered_at + timedelta(
                days=min(po.supplier.lead_days, 3)
                if po.status == "partial"
                else po.supplier.lead_days // 2 + 1
            )
            when = min(when, now - timedelta(hours=3))
            receipt = GoodsReceipt.objects.create(
                number=number(gr_counters, "GR", when),
                purchase_order=po,
                warehouse=po.warehouse,
                received_by=warehouse_user if po.warehouse_id == north.pk else None,
                created_at=when,
            )
            receipts += 1
            for n, line in enumerate(lines):
                got = line.quantity_ordered if po.status == "received" or n % 2 == 0 else 0
                if not got:
                    continue
                line.quantity_received = got
                line.save(update_fields=["quantity_received"])
                GoodsReceiptLine.objects.create(receipt=receipt, po_line=line, quantity=got)
                add(
                    line.sku_id,
                    po.warehouse,
                    when,
                    T.PURCHASE_RECEIPT,
                    qty=got,
                    ref=po.number,
                    src="purchase_order",
                    actor=receipt.received_by,
                )
            if po.status == "received":
                po.received_at = when
                po.save(update_fields=["received_at"])

    # 4. 瑕疵倉：幾件之前退回的瑕疵品
    for sku in rng.sample(skus, 4):
        levels[(sku.pk, defect.pk)] = {"safety": 0, "target": rng.randint(1, 3), "reserved": 0}

    # 5. 算期初，依時間累計
    deltas = defaultdict(lambda: [0, 0])
    for m in moves:
        d = deltas[(m["sku_id"], m["wh"].pk)]
        d[0] += m["qty"]
        d[1] += m["rdelta"]
    whs = {w.pk: w for w in (north, defect, south)}
    opening_at = start - timedelta(hours=1)
    for key, lv in levels.items():
        open_res = reserved.get(("opening", *key), 0)
        open_qty = lv["target"] - deltas[key][0]
        lowest = 0  # 期初加上任何一段時間的累計都不能是負的
        running = open_qty
        for m in sorted((m for m in moves if (m["sku_id"], m["wh"].pk) == key), key=lambda m: m["at"]):
            running += m["qty"]
            lowest = min(lowest, running)
        if lowest < 0:
            open_qty -= lowest
            lv["target"] -= lowest
        open_qty = max(open_qty, open_res)
        add(key[0], whs[key[1]], opening_at, T.OPENING, qty=open_qty, rdelta=open_res, note="期初盤點")

    # 6. 盤點：北倉 10 天前已核准（含兩筆差異）；南倉昨天送審、待審核
    by_level = defaultdict(list)
    for m in moves:
        by_level[(m["sku_id"], m["wh"].pk)].append(m)

    def on_hand_at(key, when) -> int:
        return sum(m["qty"] for m in by_level.get(key, []) if m["at"] <= when)

    counts = []
    for wh, days_ago, status in (
        (north, 10, StockCount.Status.APPROVED),
        (south, 1, StockCount.Status.REVIEW),
    ):
        when = now - timedelta(days=days_ago, hours=3)
        category = skus[0].product.category.parent or skus[0].product.category
        if wh is south:
            category = next(
                (
                    s.product.category.parent
                    for s in skus
                    if s.product.category.parent and s.product.category.parent != category
                ),
                category,
            )
        sc = StockCount.objects.create(
            number=f"SC-{timezone.localtime(when):%Y%m%d}-0001",
            warehouse=wh,
            category=category,
            status=status,
            created_by=warehouse_user if wh is north else None,
            created_at=when,
            submitted_at=when + timedelta(hours=2),
            approved_by=staff.get("manager") if status == StockCount.Status.APPROVED else None,
            approved_at=when + timedelta(hours=5) if status == StockCount.Status.APPROVED else None,
        )
        in_cat = [s for s in skus if s.product.category.path.startswith(category.path)]
        lines, diffs = [], 0
        for sku in in_cat:
            key = (sku.pk, wh.pk)
            if key not in levels:
                continue
            system = on_hand_at(key, when)
            counted = system
            if diffs < 2 and system > 3 and key not in low_targets:
                counted = system + (-1 if diffs == 0 else 1)
                diffs += 1
                if status == StockCount.Status.APPROVED:
                    add(
                        sku.pk,
                        wh,
                        sc.approved_at,
                        T.STOCKTAKE,
                        qty=counted - system,
                        ref=sc.number,
                        src="stock_count",
                        actor=sc.approved_by,
                    )
                    levels[key]["target"] += counted - system
            lines.append(
                StockCountLine(
                    stock_count=sc,
                    sku=sku,
                    system_quantity=system,
                    counted_quantity=counted,
                    counted_at=when + timedelta(hours=1),
                )
            )
        StockCountLine.objects.bulk_create(lines)
        counts.append(sc)
    from .business import _bump_sequences

    _bump_sequences(po_counters, "PO")
    _bump_sequences(gr_counters, "GR")
    for sc in counts:
        _bump_sequences({sc.number.split("-")[1]: 1}, "SC")

    # 7. 寫流水帳與結存
    running = defaultdict(lambda: [0, 0])
    rows = []
    for m in sorted(moves, key=lambda m: m["at"]):
        key = (m["sku_id"], m["wh"].pk)
        r = running[key]
        r[0] += m["qty"]
        r[1] += m["rdelta"]
        rows.append(
            StockMovement(
                sku_id=m["sku_id"],
                warehouse=m["wh"],
                type=m["type"],
                quantity=m["qty"],
                reserved_delta=m["rdelta"],
                on_hand_after=r[0],
                reserved_after=r[1],
                note=m.get("note", ""),
                source_type=m.get("src", ""),
                source_ref=m.get("ref", ""),
                actor=m.get("actor"),
                created_at=m["at"],
            )
        )
    StockMovement.objects.bulk_create(rows, batch_size=2000)
    StockLevel.objects.bulk_create(
        [
            StockLevel(
                sku_id=key[0],
                warehouse_id=key[1],
                on_hand=running[key][0],
                reserved=running[key][1],
                safety_stock=lv["safety"],
            )
            for key, lv in levels.items()
        ]
    )
    low = sum(
        1
        for key, lv in levels.items()
        if lv["safety"] and whs[key[1]].sellable and running[key][0] - running[key][1] < lv["safety"]
    )
    return {"movements": len(rows), "purchase_orders": len(po_rows), "receipts": receipts, "low_stock": low}
