"""庫存的寫入動作。數量只能經過這裡改：每筆異動寫流水帳，同一個交易裡鎖住並更新庫存水位。

- 給人用的動作（調整、調撥、進貨、盤點）開頭 authorize()：碼和倉庫範圍一起檢查（範圍外 → 404）。
- 給跨模組流程用的動作（預留、釋放、出貨、退貨入庫）以 record_ 開頭，不檢查權限，
  由 integration/flows 在已授權的業務動作之後呼叫，操作者記成觸發的人或「系統」。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from backoffice.foundation.accounts.models import User
from backoffice.foundation.accounts.permissions import authorize, has_perm
from backoffice.foundation.accounts.scoping import scoped
from backoffice.foundation.core import audit, events
from backoffice.foundation.core.exceptions import DomainError, InvalidTransition, StaleVersion
from backoffice.foundation.core.ids import next_number
from backoffice.platform.notifications.services import notify
from backoffice.platform.sysconfig.services import get as setting

from ..models import (
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrder,
    PurchaseOrderLine,
    ReturnReceipt,
    ReturnReceiptLine,
    StockCount,
    StockCountLine,
    StockLevel,
    StockMovement,
    Warehouse,
)

T = StockMovement.Type


# ---------- 核心：一筆異動 ----------


def _lock_level(sku, warehouse) -> StockLevel:
    StockLevel.objects.get_or_create(sku=sku, warehouse=warehouse)
    return (
        StockLevel.objects.select_for_update().select_related("warehouse").get(sku=sku, warehouse=warehouse)
    )


def _move(
    sku,
    warehouse,
    *,
    type: str,
    quantity: int = 0,
    reserved_delta: int = 0,
    actor=None,
    reason: str = "",
    note: str = "",
    source_type: str = "",
    source_ref: str = "",
    allow_oversell: bool = False,
) -> StockMovement:
    """唯一會改數量的地方。呼叫端要在 transaction.atomic 裡。"""
    if quantity == 0 and reserved_delta == 0:
        raise DomainError("數量不能是 0")
    level = _lock_level(sku, warehouse)
    on_hand = level.on_hand + quantity
    reserved = level.reserved + reserved_delta
    if on_hand < 0:
        raise DomainError(f"{sku.code} 在{warehouse.name}的在庫只有 {level.on_hand}，不夠扣 {-quantity}")
    if reserved < 0:
        raise DomainError(f"{sku.code} 在{warehouse.name}的保留量只有 {level.reserved}")
    if not allow_oversell and reserved > on_hand and (quantity < 0 or reserved_delta > 0):
        raise DomainError(
            f"{sku.code} 在{warehouse.name}的可用只有 {level.available}，這個動作會讓可用變成負數"
        )
    level.on_hand, level.reserved = on_hand, reserved
    if not level.is_low:
        level.low_notified_at = None
    level.save(update_fields=["on_hand", "reserved", "low_notified_at", "updated_at"])
    return StockMovement.objects.create(
        sku=sku,
        warehouse=warehouse,
        type=type,
        quantity=quantity,
        reserved_delta=reserved_delta,
        on_hand_after=on_hand,
        reserved_after=reserved,
        reason=reason,
        note=note[:200],
        source_type=source_type,
        source_ref=source_ref,
        actor=actor if getattr(actor, "pk", None) else None,
    )


def _authorize_warehouse(actor, code: str, warehouse: Warehouse) -> None:
    authorize(actor, code, warehouse)


# ---------- 人工：調整、安全庫存、調撥 ----------


@transaction.atomic
def adjust(actor, level: StockLevel, *, quantity: int, reason: str, note: str = "") -> StockMovement:
    authorize(actor, "inventory.stock.adjust", level)
    if reason not in StockMovement.Reason.values:
        raise DomainError("請選擇調整原因")
    if reason == StockMovement.Reason.OTHER and not note.strip():
        raise DomainError("原因選「其他」時要寫備註")
    limit = setting("inventory.adjust_limit")
    if abs(quantity) > limit:
        raise DomainError(f"單次調整最多 {limit} 件，數量更大請用盤點")
    movement = _move(
        level.sku,
        level.warehouse,
        type=T.ADJUSTMENT,
        quantity=quantity,
        actor=actor,
        reason=reason,
        note=note,
        source_type="adjustment",
    )
    audit.record(
        actor,
        "庫存.調整",
        level,
        changes={"on_hand": [movement.on_hand_after - quantity, movement.on_hand_after]},
        reason=f"{movement.get_reason_display()} {note}".strip(),
        target_repr=f"{level.sku.code} @ {level.warehouse.name}",
    )
    return movement


@transaction.atomic
def set_safety_stock(actor, level: StockLevel, value: int) -> StockLevel:
    authorize(actor, "inventory.stock.adjust", level)
    if value < 0 or value > 100_000:
        raise DomainError("安全庫存要在 0 到 100000 之間")
    locked = StockLevel.objects.select_for_update().get(pk=level.pk)
    before = locked.safety_stock
    if before == value:
        return locked
    locked.safety_stock = value
    locked.low_notified_at = None
    locked.save(update_fields=["safety_stock", "low_notified_at", "updated_at"])
    audit.record(
        actor,
        "庫存.安全庫存",
        locked,
        changes={"safety_stock": [before, value]},
        target_repr=f"{locked.sku.code} @ {locked.warehouse.name}",
    )
    return locked


@transaction.atomic
def transfer(actor, sku, source: Warehouse, target: Warehouse, *, quantity: int, note: str = "") -> str:
    authorize(actor, "inventory.stock.transfer")
    _authorize_warehouse(actor, "inventory.stock.transfer", source)
    _authorize_warehouse(actor, "inventory.stock.transfer", target)
    if source.pk == target.pk:
        raise DomainError("轉出和轉入不能是同一個倉庫")
    if quantity <= 0:
        raise DomainError("調撥數量要大於 0")
    ref = next_number("TR")
    _move(
        sku,
        source,
        type=T.TRANSFER_OUT,
        quantity=-quantity,
        actor=actor,
        note=note,
        source_type="transfer",
        source_ref=ref,
    )
    _move(
        sku,
        target,
        type=T.TRANSFER_IN,
        quantity=quantity,
        actor=actor,
        note=note,
        source_type="transfer",
        source_ref=ref,
    )
    audit.record(
        actor,
        "庫存.調撥",
        target_repr=f"{sku.code} {source.name} → {target.name} × {quantity}",
        changes={"quantity": [None, quantity], "ref": [None, ref]},
    )
    return ref


# ---------- 跨模組流程用（integration/flows 呼叫） ----------


@transaction.atomic
def record_reserve(
    sku, warehouse, quantity: int, *, source_type: str, source_ref: str, actor=None, allow_oversell=False
):
    return _move(
        sku,
        warehouse,
        type=T.SALE_RESERVE,
        reserved_delta=quantity,
        actor=actor,
        source_type=source_type,
        source_ref=source_ref,
        allow_oversell=allow_oversell,
    )


@transaction.atomic
def record_reserve_many(
    lines, warehouse, *, source_type: str, source_ref: str, actor=None, allow_oversell=False
) -> list[StockMovement]:
    """一張單的多個品項一次預留。lines 是 (sku, 數量)。

    一律依 SKU 的 id 排序後才逐一上鎖：所有交易用同一個順序拿鎖，就不會出現
    A 單「T 恤、大衣」、B 單「大衣、T 恤」各鎖住第一個再等對方的死結。
    """
    return [
        record_reserve(
            sku,
            warehouse,
            quantity,
            source_type=source_type,
            source_ref=source_ref,
            actor=actor,
            allow_oversell=allow_oversell,
        )
        for sku, quantity in sorted(lines, key=lambda line: str(line[0].pk))
    ]


@transaction.atomic
def record_release(sku, warehouse, quantity: int, *, source_type: str, source_ref: str, actor=None):
    return _move(
        sku,
        warehouse,
        type=T.RESERVE_RELEASE,
        reserved_delta=-quantity,
        actor=actor,
        source_type=source_type,
        source_ref=source_ref,
    )


@transaction.atomic
def record_shipment(sku, warehouse, quantity: int, *, source_type: str, source_ref: str, actor=None):
    """預留轉出貨：在庫和保留一起減。"""
    return _move(
        sku,
        warehouse,
        type=T.SHIPMENT,
        quantity=-quantity,
        reserved_delta=-quantity,
        actor=actor,
        source_type=source_type,
        source_ref=source_ref,
    )


@transaction.atomic
def record_return(sku, warehouse, quantity: int, *, source_type: str, source_ref: str, actor=None, note=""):
    return _move(
        sku,
        warehouse,
        type=T.RETURN_RECEIPT,
        quantity=quantity,
        actor=actor,
        note=note,
        source_type=source_type,
        source_ref=source_ref,
    )


def available(sku, warehouse) -> int:
    level = StockLevel.objects.filter(sku=sku, warehouse=warehouse).first()
    return level.available if level else 0


# ---------- 進貨單 ----------


@dataclass
class POLineIn:
    sku: object
    quantity: int
    unit_cost: Decimal | None = None


def _po_lock(po: PurchaseOrder, expected_version: int | None = None) -> PurchaseOrder:
    locked = PurchaseOrder.objects.select_for_update().select_related("warehouse").get(pk=po.pk)
    if expected_version is not None and locked.version != expected_version:
        raise StaleVersion("別人剛改過這張進貨單，請重新載入後再試")
    return locked


def _po_save(po: PurchaseOrder, *fields: str) -> None:
    po.version += 1
    po.save(update_fields=[*fields, "version", "updated_at"])


@transaction.atomic
def create_purchase_order(
    actor, *, supplier, warehouse: Warehouse, lines: Iterable[POLineIn], expected_at=None, note: str = ""
) -> PurchaseOrder:
    authorize(actor, "inventory.po.edit")
    _authorize_warehouse(actor, "inventory.po.edit", warehouse)
    if not warehouse.sellable:
        raise DomainError("進貨只能進一般倉")
    merged: dict = {}
    for line in lines:
        if line.quantity <= 0:
            raise DomainError("訂購量要大於 0")
        if line.sku.pk in merged:
            merged[line.sku.pk].quantity += line.quantity
        else:
            merged[line.sku.pk] = POLineIn(line.sku, line.quantity, line.unit_cost)
    if not merged:
        raise DomainError("至少要有一個品項")
    po = PurchaseOrder.objects.create(
        number=next_number("PO"),
        supplier=supplier,
        warehouse=warehouse,
        expected_at=expected_at,
        note=note,
        created_by=actor,
    )
    PurchaseOrderLine.objects.bulk_create(
        [
            PurchaseOrderLine(
                purchase_order=po,
                sku=line.sku,
                quantity_ordered=line.quantity,
                unit_cost=line.unit_cost if line.unit_cost is not None else line.sku.cost,
            )
            for line in merged.values()
        ]
    )
    audit.record(
        actor,
        "進貨單.建立",
        po,
        changes={"supplier": [None, supplier.name], "lines": [None, len(merged)]},
    )
    return po


@transaction.atomic
def place_order(actor, po: PurchaseOrder, *, expected_version: int | None = None) -> PurchaseOrder:
    authorize(actor, "inventory.po.edit", po)
    po = _po_lock(po, expected_version)
    if po.status != PurchaseOrder.Status.DRAFT:
        raise InvalidTransition("只有草稿可以下單")
    po.status, po.ordered_at = PurchaseOrder.Status.ORDERED, timezone.now()
    if po.expected_at is None:
        po.expected_at = timezone.localdate() + timedelta(days=po.supplier.lead_days)
    _po_save(po, "status", "ordered_at", "expected_at")
    audit.record(actor, "進貨單.下單", po, changes={"status": ["draft", "ordered"]})
    return po


@transaction.atomic
def cancel_purchase_order(actor, po: PurchaseOrder, *, reason: str, expected_version: int | None = None):
    authorize(actor, "inventory.po.edit", po)
    po = _po_lock(po, expected_version)
    if po.status not in (PurchaseOrder.Status.DRAFT, PurchaseOrder.Status.ORDERED):
        raise InvalidTransition("已經開始收貨的進貨單不能取消")
    if not reason.strip():
        raise DomainError("請寫取消原因")
    before = po.status
    po.status = PurchaseOrder.Status.CANCELLED
    _po_save(po, "status")
    audit.record(actor, "進貨單.取消", po, changes={"status": [before, "cancelled"]}, reason=reason)
    return po


@transaction.atomic
def receive(
    actor,
    po: PurchaseOrder,
    quantities: dict,
    *,
    note: str = "",
    expected_version: int | None = None,
) -> GoodsReceipt:
    """quantities：{進貨單品項 id: 實收數量}。可以分批收；收超過訂購量會被擋。"""
    authorize(actor, "inventory.po.receive", po)
    po = _po_lock(po, expected_version)
    if not po.is_open:
        raise InvalidTransition("只有已下單或部分入庫的進貨單可以收貨")
    lines = {str(line.pk): line for line in po.lines.select_for_update().select_related("sku")}
    wanted = {str(k): int(v) for k, v in quantities.items() if int(v or 0) != 0}
    if not wanted:
        raise DomainError("至少要填一個品項的實收數量")
    for key, qty in wanted.items():
        line = lines.get(key)
        if line is None:
            raise DomainError("品項不屬於這張進貨單")
        if qty < 0:
            raise DomainError("實收數量不能是負數")
        if qty > line.outstanding:
            raise DomainError(f"{line.sku.code} 只剩 {line.outstanding} 件未收，不能收 {qty} 件")
    receipt = GoodsReceipt.objects.create(
        number=next_number("GR"), purchase_order=po, warehouse=po.warehouse, received_by=actor, note=note
    )
    for key, qty in wanted.items():
        line = lines[key]
        GoodsReceiptLine.objects.create(receipt=receipt, po_line=line, quantity=qty)
        line.quantity_received += qty
        line.save(update_fields=["quantity_received", "updated_at"])
        _move(
            line.sku,
            po.warehouse,
            type=T.PURCHASE_RECEIPT,
            quantity=qty,
            actor=actor,
            note=note,
            source_type="purchase_order",
            source_ref=po.number,
        )
    before = po.status
    if all(line.outstanding == 0 for line in lines.values()):
        po.status, po.received_at = PurchaseOrder.Status.RECEIVED, timezone.now()
    else:
        po.status = PurchaseOrder.Status.PARTIAL
    _po_save(po, "status", "received_at")
    audit.record(
        actor,
        "進貨單.收貨",
        po,
        changes={"status": [before, po.status], "received": [None, sum(wanted.values())]},
        reason=note,
    )
    if po.created_by_id and po.created_by_id != getattr(actor, "pk", None):
        notify(
            [po.created_by],
            "inventory.po_received",
            f"{po.number} 已收貨 {sum(wanted.values())} 件",
            f"{po.get_status_display()}，收貨人 {actor}",
            f"/console/purchases/{po.number}/",
        )
    return receipt


def in_transit(sku_ids=None) -> dict:
    """{(sku_id, warehouse_id): 在途數量}：已下單、還沒收的量。"""
    qs = PurchaseOrderLine.objects.filter(purchase_order__status__in=PurchaseOrder.OPEN)
    if sku_ids is not None:
        qs = qs.filter(sku_id__in=list(sku_ids))
    rows = qs.values("sku_id", "purchase_order__warehouse_id").annotate(
        n=Sum(F("quantity_ordered") - F("quantity_received"))
    )
    return {(r["sku_id"], r["purchase_order__warehouse_id"]): r["n"] for r in rows}


# ---------- 盤點 ----------


@transaction.atomic
def create_stock_count(actor, *, warehouse: Warehouse, category=None, note: str = "") -> StockCount:
    authorize(actor, "inventory.stocktake.edit")
    _authorize_warehouse(actor, "inventory.stocktake.edit", warehouse)
    open_counts = StockCount.objects.select_for_update().filter(
        warehouse=warehouse, status__in=[StockCount.Status.COUNTING, StockCount.Status.REVIEW]
    )
    if open_counts.exists():
        raise DomainError(f"{warehouse.name}已經有一張進行中的盤點單（{open_counts.first().number}）")
    levels = StockLevel.objects.filter(warehouse=warehouse).select_related("sku")
    if category is not None:
        levels = levels.filter(sku__product__category__path__startswith=category.path)
    levels = list(levels)
    if not levels:
        raise DomainError("這個倉庫（和分類）沒有任何庫存品項")
    count = StockCount.objects.create(
        number=next_number("SC"), warehouse=warehouse, category=category, note=note, created_by=actor
    )
    StockCountLine.objects.bulk_create(
        [StockCountLine(stock_count=count, sku=lv.sku, system_quantity=lv.on_hand) for lv in levels]
    )
    audit.record(actor, "盤點.建立", count, changes={"lines": [None, len(levels)]})
    return count


def _count_lock(count: StockCount) -> StockCount:
    return StockCount.objects.select_for_update().select_related("warehouse").get(pk=count.pk)


@transaction.atomic
def record_counts(actor, count: StockCount, quantities: dict) -> int:
    """quantities：{盤點品項 id: 實盤數}；空字串代表還沒盤。回傳寫入幾列。"""
    authorize(actor, "inventory.stocktake.edit", count)
    count = _count_lock(count)
    if count.status != StockCount.Status.COUNTING:
        raise InvalidTransition("盤點單已送審，不能再改數量")
    lines = {str(line.pk): line for line in count.lines.all()}
    now, changed = timezone.now(), 0
    for key, raw in quantities.items():
        line = lines.get(str(key))
        if line is None:
            raise DomainError("品項不屬於這張盤點單")
        value = None if raw in (None, "") else int(raw)
        if value is not None and value < 0:
            raise DomainError("實盤數不能是負數")
        if line.counted_quantity != value:
            line.counted_quantity, line.counted_at = value, now if value is not None else None
            line.save(update_fields=["counted_quantity", "counted_at"])
            changed += 1
    return changed


def _approvers(count: StockCount) -> list[User]:
    people = User.objects.filter(kind=User.Kind.STAFF, is_active=True)
    return [
        p
        for p in people
        if has_perm(p, "inventory.stocktake.approve")
        and scoped(p, StockCount.objects.filter(pk=count.pk), "inventory.stocktake.approve").exists()
    ]


@transaction.atomic
def submit_stock_count(actor, count: StockCount) -> StockCount:
    authorize(actor, "inventory.stocktake.edit", count)
    count = _count_lock(count)
    if count.status != StockCount.Status.COUNTING:
        raise InvalidTransition("只有盤點中的單可以送審")
    missing = count.lines.filter(counted_quantity__isnull=True).count()
    if missing:
        raise DomainError(f"還有 {missing} 個品項沒填實盤數")
    count.status, count.submitted_at = StockCount.Status.REVIEW, timezone.now()
    count.save(update_fields=["status", "submitted_at", "updated_at"])
    diffs = sum(1 for line in count.lines.all() if line.difference)
    audit.record(
        actor, "盤點.送審", count, changes={"status": ["counting", "review"], "diff_lines": [None, diffs]}
    )
    notify(
        [p for p in _approvers(count) if p.pk != getattr(actor, "pk", None)],
        "inventory.stocktake_review",
        f"盤點 {count.number} 待審核",
        f"{count.warehouse.name}，{diffs} 個品項有差異",
        f"/console/stocktakes/{count.number}/",
    )
    return count


@transaction.atomic
def approve_stock_count(actor, count: StockCount) -> dict:
    """依差異（實盤 − 建單時系統數）調整在庫；盤點期間的其他異動不會被吃掉。"""
    authorize(actor, "inventory.stocktake.approve", count)
    count = _count_lock(count)
    if count.status != StockCount.Status.REVIEW:
        raise InvalidTransition("只有待審核的盤點單可以核准")
    adjusted, net = 0, 0
    for line in count.lines.select_related("sku"):
        diff = line.difference or 0
        if diff:
            _move(
                line.sku,
                count.warehouse,
                type=T.STOCKTAKE,
                quantity=diff,
                actor=actor,
                source_type="stock_count",
                source_ref=count.number,
                allow_oversell=True,
            )
            adjusted += 1
            net += diff
    count.status, count.approved_by, count.approved_at = StockCount.Status.APPROVED, actor, timezone.now()
    count.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
    audit.record(
        actor, "盤點.核准", count, changes={"status": ["review", "approved"], "adjusted": [None, adjusted]}
    )
    return {"adjusted": adjusted, "net": net}


@transaction.atomic
def return_stock_count(actor, count: StockCount, *, reason: str) -> StockCount:
    """退回重盤：審核者覺得某些差異要再確認。"""
    authorize(actor, "inventory.stocktake.approve", count)
    count = _count_lock(count)
    if count.status != StockCount.Status.REVIEW:
        raise InvalidTransition("只有待審核的盤點單可以退回")
    if not reason.strip():
        raise DomainError("請寫退回原因")
    count.status = StockCount.Status.COUNTING
    count.save(update_fields=["status", "updated_at"])
    audit.record(actor, "盤點.退回", count, changes={"status": ["review", "counting"]}, reason=reason)
    if count.created_by_id:
        notify(
            [count.created_by],
            "inventory.stocktake_review",
            f"盤點 {count.number} 被退回重盤",
            reason,
            f"/console/stocktakes/{count.number}/",
        )
    return count


@transaction.atomic
def cancel_stock_count(actor, count: StockCount, *, reason: str = "") -> StockCount:
    authorize(actor, "inventory.stocktake.edit", count)
    count = _count_lock(count)
    if count.status not in (StockCount.Status.COUNTING, StockCount.Status.REVIEW):
        raise InvalidTransition("已調整的盤點單不能取消")
    before = count.status
    count.status = StockCount.Status.CANCELLED
    count.save(update_fields=["status", "updated_at"])
    audit.record(actor, "盤點.取消", count, changes={"status": [before, "cancelled"]}, reason=reason)
    return count


# ---------- 補貨檢查（每天跑） ----------


def reorder_suggestion(level: StockLevel, *, daily_sales: float, transit: int) -> int:
    cover = setting("inventory.reorder_cover_days")
    need = round(daily_sales * cover) + level.safety_stock - level.available - transit
    floor = level.safety_stock - level.available - transit
    return max(need, floor, 0)


def low_stock_levels():
    return (
        StockLevel.objects.filter(warehouse__kind=Warehouse.Kind.NORMAL, safety_stock__gt=0)
        .filter(on_hand__lt=F("reserved") + F("safety_stock"))
        .select_related("sku__product", "warehouse")
    )


def daily_sales(sku_ids, warehouse_id, days: int = 30) -> dict:
    since = timezone.now() - timedelta(days=days)
    rows = (
        StockMovement.objects.filter(
            type=T.SHIPMENT, warehouse_id=warehouse_id, sku_id__in=list(sku_ids), created_at__gte=since
        )
        .values("sku_id")
        .annotate(n=Sum("quantity"))
    )
    return {r["sku_id"]: -r["n"] / days for r in rows}


def check_low_stock() -> dict:
    """低於安全庫存：每個倉庫一則通知給該倉的倉管，另一則彙總給採購；同一筆 24 小時內不重複通知。"""
    now = timezone.now()
    levels = list(low_stock_levels())
    fresh = [
        lv for lv in levels if lv.low_notified_at is None or now - lv.low_notified_at > timedelta(hours=23)
    ]
    if not fresh:
        return {"low": len(levels), "notified": 0}
    staff = list(User.objects.filter(kind=User.Kind.STAFF, is_active=True))
    by_wh: dict = {}
    for lv in fresh:
        by_wh.setdefault(lv.warehouse, []).append(lv)
    sent = 0
    for wh, items in by_wh.items():
        transit = in_transit(lv.sku_id for lv in items)
        sales = daily_sales([lv.sku_id for lv in items], wh.pk)
        lines = []
        for lv in items[:5]:
            qty = reorder_suggestion(
                lv, daily_sales=sales.get(lv.sku_id, 0), transit=transit.get((lv.sku_id, wh.pk), 0)
            )
            lines.append(f"{lv.sku.code} 可用 {lv.available}／安全 {lv.safety_stock}，建議採購 {qty}")
        if len(items) > 5:
            lines.append(f"…另外 {len(items) - 5} 個")
        recipients = [
            p
            for p in staff
            if (has_perm(p, "inventory.po.edit") or has_perm(p, "inventory.stock.adjust"))
            and scoped(p, Warehouse.objects.filter(pk=wh.pk), "inventory.stock.view").exists()
        ]
        notify(
            recipients,
            "inventory.low_stock",
            f"{wh.name}有 {len(items)} 個 SKU 低於安全庫存",
            "；".join(lines),
            f"/console/stock/?warehouse={wh.code}&low=1",
        )
        sent += len(recipients)
    StockLevel.objects.filter(pk__in=[lv.pk for lv in fresh]).update(low_notified_at=now)
    return {"low": len(levels), "notified": sent}


# ---------- 退貨入庫與驗收 ----------


@dataclass
class ReturnLineIn:
    sku: object
    quantity: int
    line_ref: str = ""


@transaction.atomic
def create_return_receipt(
    *,
    warehouse: Warehouse,
    source_ref: str,
    lines: Iterable[ReturnLineIn],
    kind_label: str = "",
    customer_label: str = "",
) -> ReturnReceipt:
    """流程用：售後核准後由 integration/flows 呼叫。同一個來源單據只會有一張待收貨的單。"""
    existing = ReturnReceipt.objects.filter(
        source_ref=source_ref, status=ReturnReceipt.Status.AWAITING
    ).first()
    if existing:
        return existing
    lines = [line for line in lines if line.quantity > 0]
    if not lines:
        raise DomainError("退貨入庫單至少要有一個品項")
    receipt = ReturnReceipt.objects.create(
        number=next_number("RR"),
        warehouse=warehouse,
        source_ref=source_ref,
        kind_label=kind_label,
        customer_label=customer_label,
    )
    ReturnReceiptLine.objects.bulk_create(
        [
            ReturnReceiptLine(
                receipt=receipt, sku=line.sku, quantity_expected=line.quantity, line_ref=line.line_ref
            )
            for line in lines
        ]
    )
    audit.record(None, "退貨入庫單.建立", receipt, changes={"source_ref": [None, source_ref]})
    staff = User.objects.filter(kind=User.Kind.STAFF, is_active=True)
    notify(
        [
            p
            for p in staff
            if has_perm(p, "inventory.return.inspect")
            and scoped(p, ReturnReceipt.objects.filter(pk=receipt.pk), "inventory.return.inspect").exists()
        ],
        "inventory.return_expected",
        f"{receipt.number} 等顧客寄回（{kind_label} {source_ref}）",
        "、".join(f"{line.sku.code} × {line.quantity}" for line in lines),
        f"/console/stock/returns/{receipt.number}/",
    )
    return receipt


@transaction.atomic
def inspect_return(actor, receipt: ReturnReceipt, results: dict, *, note: str = "") -> ReturnReceipt:
    """results：{品項 id: (良品, 瑕疵)}。良品回收貨倉、瑕疵進同部門的瑕疵倉；少收的記在單上。"""
    authorize(actor, "inventory.return.inspect", receipt)
    receipt = ReturnReceipt.objects.select_for_update().select_related("warehouse").get(pk=receipt.pk)
    if receipt.status != ReturnReceipt.Status.AWAITING:
        raise InvalidTransition("這張退貨入庫單已經驗收過")
    lines = {str(line.pk): line for line in receipt.lines.select_related("sku")}
    total = 0
    for key, line in lines.items():
        good, defect = results.get(key, (0, 0))
        good, defect = int(good or 0), int(defect or 0)
        if good < 0 or defect < 0:
            raise DomainError("數量不能是負數")
        if good + defect > line.quantity_expected:
            raise DomainError(f"{line.sku.code} 應收 {line.quantity_expected} 件，良品加瑕疵不能超過")
        line.good_qty, line.defect_qty = good, defect
        total += good + defect
    if total == 0:
        raise DomainError("一件都沒收到的話先不要驗收，等包裹到了再驗")
    from ..selectors import defect_warehouse_for

    defect_wh = defect_warehouse_for(receipt.warehouse)
    for line in lines.values():
        line.save(update_fields=["good_qty", "defect_qty"])
        common = {"actor": actor, "source_type": "return_receipt", "source_ref": receipt.number}
        if line.good_qty:
            _move(
                line.sku,
                receipt.warehouse,
                type=T.RETURN_RECEIPT,
                quantity=line.good_qty,
                note="良品",
                **common,
            )
        if line.defect_qty:
            if defect_wh is None:
                raise DomainError("還沒有設定瑕疵倉，不能收瑕疵品")
            _move(line.sku, defect_wh, type=T.RETURN_RECEIPT, quantity=line.defect_qty, note="瑕疵", **common)
    receipt.status, receipt.inspected_by, receipt.inspected_at = (
        ReturnReceipt.Status.INSPECTED,
        actor,
        timezone.now(),
    )
    receipt.note = note[:200]
    receipt.save(update_fields=["status", "inspected_by", "inspected_at", "note", "updated_at"])
    audit.record(
        actor,
        "退貨入庫單.驗收",
        receipt,
        changes={
            "good": [None, sum(line.good_qty for line in lines.values())],
            "defect": [None, sum(line.defect_qty for line in lines.values())],
        },
        reason=note,
    )
    events.publish(
        "return_receipt.inspected",
        receipt_id=str(receipt.pk),
        actor_id=str(actor.pk) if getattr(actor, "pk", None) else None,
    )
    return receipt


@transaction.atomic
def cancel_return_receipt(receipt: ReturnReceipt, *, reason: str = "") -> ReturnReceipt:
    """流程用：來源工單沒等到寄回就結案時取消。"""
    receipt = ReturnReceipt.objects.select_for_update().get(pk=receipt.pk)
    if receipt.status != ReturnReceipt.Status.AWAITING:
        return receipt
    receipt.status = ReturnReceipt.Status.CANCELLED
    receipt.note = reason[:200]
    receipt.save(update_fields=["status", "note", "updated_at"])
    audit.record(None, "退貨入庫單.取消", receipt, reason=reason)
    return receipt
