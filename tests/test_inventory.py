"""第 2 期 2a 庫存：流水帳與結存一致、進貨分批入庫、調整與調撥、倉庫範圍、盤點、低庫存通知、畫面。"""

import json
from typing import Any

import pytest
from django.db.models import Sum
from django.test import Client

from backoffice.domain.catalog.models import Supplier
from backoffice.domain.inventory import selectors, services
from backoffice.domain.inventory.models import (
    PurchaseOrder,
    StockCount,
    StockLevel,
    StockMovement,
    Warehouse,
)
from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.models import Department
from backoffice.foundation.core.exceptions import DomainError, InvalidTransition
from backoffice.foundation.core.models import AuditLog
from backoffice.platform.notifications.models import Notification
from tests.conftest import login_as

pytestmark = pytest.mark.django_db
HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def wh(demo, shop):
    north = Department.objects.get(code="wh-north")
    south = Department.objects.get(code="wh-south")
    n = Warehouse.objects.create(code="WH-N", name="北倉", department=north, sort_order=1)
    d = Warehouse.objects.create(
        code="WH-N-D", name="北倉瑕疵倉", kind="defect", department=north, sort_order=2
    )
    s = Warehouse.objects.create(code="WH-S", name="南倉", department=south, sort_order=3)
    supplier = Supplier.objects.create(code="SUP-T", name="測試供應商", lead_days=5)
    return {"north": n, "defect": d, "south": s, "supplier": supplier}


def stock(sku, warehouse, qty):
    """用期初異動放一些庫存（和示範資料一樣經過流水帳）。"""
    services._move(sku, warehouse, type=StockMovement.Type.OPENING, quantity=qty)
    return StockLevel.objects.get(sku=sku, warehouse=warehouse)


def ledger_matches(level) -> bool:
    agg = StockMovement.objects.filter(sku=level.sku, warehouse=level.warehouse).aggregate(
        q=Sum("quantity"), r=Sum("reserved_delta")
    )
    last = (
        StockMovement.objects.filter(sku=level.sku, warehouse=level.warehouse).order_by("-created_at").first()
    )
    level.refresh_from_db()
    return (
        (agg["q"], agg["r"]) == (level.on_hand, level.reserved) == (last.on_hand_after, last.reserved_after)
    )


def test_purchase_order_partial_then_full_receipt(demo, shop, wh):
    po = services.create_purchase_order(
        demo["purchaser"],
        supplier=wh["supplier"],
        warehouse=wh["north"],
        lines=[
            services.POLineIn(shop["tee"], 10),
            services.POLineIn(shop["coat"], 4),
            services.POLineIn(shop["tee"], 2),
        ],
    )
    assert po.status == "draft" and po.lines.count() == 2  # 同 SKU 合併
    assert po.lines.get(sku=shop["tee"]).quantity_ordered == 12
    with pytest.raises(InvalidTransition):
        services.receive(demo["warehouse"], po, {})  # 草稿不能收
    services.place_order(demo["purchaser"], po)
    po.refresh_from_db()
    assert po.status == "ordered" and po.expected_at is not None
    assert services.in_transit()[(shop["tee"].pk, wh["north"].pk)] == 12
    tee_line = po.lines.get(sku=shop["tee"])
    with pytest.raises(DomainError):
        services.receive(demo["warehouse"], po, {tee_line.pk: 13})  # 收超過
    services.receive(demo["warehouse"], po, {tee_line.pk: 8}, note="先到 8 件")
    po.refresh_from_db()
    assert po.status == "partial"
    level = StockLevel.objects.get(sku=shop["tee"], warehouse=wh["north"])
    assert level.on_hand == 8 and ledger_matches(level)
    rest = {line.pk: line.outstanding for line in po.lines.all()}
    services.receive(demo["warehouse"], po, rest)
    po.refresh_from_db()
    assert po.status == "received" and po.received_at and po.receipts.count() == 2
    assert StockLevel.objects.get(sku=shop["coat"], warehouse=wh["north"]).on_hand == 4
    assert Notification.objects.filter(recipient=demo["purchaser"], type="inventory.po_received").count() == 2
    assert AuditLog.objects.filter(action="進貨單.收貨").count() == 2
    with pytest.raises(InvalidTransition):
        services.cancel_purchase_order(demo["purchaser"], po, reason="x")


def test_purchase_into_defect_warehouse_refused(demo, shop, wh):
    with pytest.raises(DomainError):
        services.create_purchase_order(
            demo["purchaser"],
            supplier=wh["supplier"],
            warehouse=wh["defect"],
            lines=[services.POLineIn(shop["tee"], 1)],
        )


def test_adjust_requires_reason_limit_and_keeps_available_non_negative(demo, shop, wh):
    level = stock(shop["tee"], wh["north"], 10)
    services.record_reserve(shop["tee"], wh["north"], 6, source_type="order", source_ref="O-1")
    w = demo["warehouse"]
    with pytest.raises(DomainError):
        services.adjust(w, level, quantity=-1, reason="")
    with pytest.raises(DomainError):
        services.adjust(w, level, quantity=-1, reason="other")  # 其他要寫備註
    with pytest.raises(DomainError):
        services.adjust(w, level, quantity=-5, reason="damaged")  # 可用只有 4
    with pytest.raises(DomainError):
        services.adjust(w, level, quantity=500, reason="found")  # 超過單次上限
    m = services.adjust(w, level, quantity=-3, reason="damaged", note="外箱壓壞")
    assert m.on_hand_after == 7 and m.actor == w
    assert ledger_matches(level) and level.available == 1
    log = AuditLog.objects.get(action="庫存.調整")
    assert log.changes == {"on_hand": [10, 7]} and "破損報廢" in log.reason


def test_shipment_flow_primitives(demo, shop, wh):
    level = stock(shop["coat"], wh["south"], 5)
    services.record_reserve(shop["coat"], wh["south"], 2, source_type="order", source_ref="O-2")
    with pytest.raises(DomainError):
        services.record_reserve(shop["coat"], wh["south"], 4, source_type="order", source_ref="O-3")
    services.record_shipment(shop["coat"], wh["south"], 2, source_type="order", source_ref="O-2")
    services.record_return(shop["coat"], wh["south"], 1, source_type="ticket", source_ref="T-1")
    level.refresh_from_db()
    assert (level.on_hand, level.reserved) == (4, 0) and ledger_matches(level)


def test_warehouse_scope_and_permissions(demo, shop, wh):
    north_level = stock(shop["tee"], wh["north"], 5)
    south_level = stock(shop["tee"], wh["south"], 5)
    w = demo["warehouse"]  # 北倉的倉管，只看本部門
    assert set(selectors.levels(w).values_list("warehouse__code", flat=True)) == {"WH-N"}
    assert set(selectors.levels(demo["purchaser"]).values_list("warehouse__code", flat=True)) == {
        "WH-N",
        "WH-S",
    }
    from django.http import Http404

    with pytest.raises(Http404):
        services.adjust(w, south_level, quantity=1, reason="found")
    with pytest.raises(MissingPermission):
        services.adjust(demo["purchaser"], north_level, quantity=1, reason="found")  # 採購沒有調整權
    with pytest.raises(MissingPermission):
        services.adjust(demo["agent"], north_level, quantity=1, reason="found")


def test_transfer_writes_two_movements(demo, shop, wh):
    stock(shop["tee"], wh["north"], 6)
    ref = services.transfer(
        demo["warehouse"], shop["tee"], wh["north"], wh["defect"], quantity=2, note="外觀瑕疵"
    )
    moves = StockMovement.objects.filter(source_ref=ref)
    assert {m.type: m.quantity for m in moves} == {"transfer_out": -2, "transfer_in": 2}
    assert StockLevel.objects.get(sku=shop["tee"], warehouse=wh["defect"]).on_hand == 2
    from django.http import Http404

    with pytest.raises(Http404):  # 南倉不在北倉倉管的範圍
        services.transfer(demo["warehouse"], shop["tee"], wh["north"], wh["south"], quantity=1)


def test_stock_count_uses_snapshot_and_needs_approval(demo, shop, wh):
    tee = stock(shop["tee"], wh["north"], 10)
    stock(shop["coat"], wh["north"], 3)
    w, manager = demo["warehouse"], demo["manager"]
    count = services.create_stock_count(w, warehouse=wh["north"])
    assert count.lines.count() == 2
    with pytest.raises(DomainError):
        services.create_stock_count(w, warehouse=wh["north"])  # 一個倉同時只能一張
    # 盤點期間出貨 2 件：不應該被盤點差異蓋掉
    services.record_reserve(shop["tee"], wh["north"], 2, source_type="order", source_ref="O-9")
    services.record_shipment(shop["tee"], wh["north"], 2, source_type="order", source_ref="O-9")
    lines = {line.sku_id: line for line in count.lines.all()}
    services.record_counts(w, count, {lines[shop["tee"].pk].pk: 9})  # 系統數 10，盤到 9
    with pytest.raises(DomainError):
        services.submit_stock_count(w, count)  # 大衣還沒盤
    services.record_counts(w, count, {lines[shop["coat"].pk].pk: 3})
    services.submit_stock_count(w, count)
    assert Notification.objects.filter(recipient=manager, type="inventory.stocktake_review").exists()
    with pytest.raises(MissingPermission):
        services.approve_stock_count(w, count)  # 倉管不能核准自己的盤點
    with pytest.raises(InvalidTransition):
        services.record_counts(w, count, {lines[shop["tee"].pk].pk: 8})
    result = services.approve_stock_count(manager, count)
    assert result == {"adjusted": 1, "net": -1}
    tee.refresh_from_db()
    assert tee.on_hand == 7  # 10 − 出貨 2 − 盤虧 1
    assert ledger_matches(tee)
    count.refresh_from_db()
    assert count.status == "approved" and count.approved_by == manager


def test_stock_count_return_and_cancel(demo, shop, wh):
    stock(shop["tee"], wh["north"], 4)
    w = demo["warehouse"]
    count = services.create_stock_count(w, warehouse=wh["north"])
    services.record_counts(w, count, {count.lines.get().pk: 4})
    services.submit_stock_count(w, count)
    with pytest.raises(DomainError):
        services.return_stock_count(demo["manager"], count, reason="")
    services.return_stock_count(demo["manager"], count, reason="請複盤")
    count.refresh_from_db()
    assert count.status == "counting"
    services.cancel_stock_count(w, count, reason="改天盤")
    assert StockMovement.objects.filter(type="stocktake").count() == 0


def test_low_stock_check_notifies_once_with_suggestion(demo, shop, wh):
    level = stock(shop["tee"], wh["north"], 3)
    services.set_safety_stock(demo["warehouse"], level, 10)
    result = services.check_low_stock()
    assert result["low"] == 1
    note = Notification.objects.filter(type="inventory.low_stock")
    recipients = set(note.values_list("recipient__email", flat=True))
    assert {"warehouse@demo.test", "purchaser@demo.test"} <= recipients
    assert "agent@demo.test" not in recipients
    assert "建議採購" in note.first().body
    assert services.check_low_stock()["notified"] == 0  # 24 小時內不重複
    services.adjust(demo["warehouse"], level, quantity=20, reason="found")
    level.refresh_from_db()
    assert level.low_notified_at is None  # 補回來就重置


# ---------- 畫面 ----------


def console(user):
    return login_as(Client(), user)


def test_stock_pages_render_and_scope(demo, shop, wh):
    stock(shop["tee"], wh["north"], 5)
    stock(shop["coat"], wh["south"], 5)
    c = console(demo["warehouse"])
    page = c.get("/console/stock/").content.decode()
    assert "AP-TEE-001-01" in page and "南倉" not in page and "調整" in page
    assert c.get("/console/stock/movements/").status_code == 200
    assert c.get("/console/stock/?low=1&transit=1&warehouse=WH-N").status_code == 200
    p = console(demo["purchaser"]).get("/console/stock/").content.decode()
    assert "南倉" in p and "調整" not in p
    assert console(demo["agent"]).get("/console/stock/").status_code == 403
    menu = console(demo["warehouse"]).get("/console/").content.decode()
    assert "庫存總覽" in menu and "盤點" in menu


def test_adjust_modal_via_htmx(demo, shop, wh):
    level = stock(shop["tee"], wh["north"], 5)
    c = console(demo["warehouse"])
    url = f"/console/stock/{level.pk}/adjust/"
    assert "調整庫存" in c.get(url, **HX).content.decode()
    r = c.post(url, {"direction": "out", "quantity": "9", "reason": "lost"}, **HX)
    assert r.status_code == 422 and "在庫只有 5" in r.content.decode()
    r = c.post(url, {"direction": "out", "quantity": "2", "reason": "lost"}, **HX)
    assert r.status_code == 200 and "stock:changed" in json.loads(r["HX-Trigger"])
    level.refresh_from_db()
    assert level.on_hand == 3
    south = stock(shop["tee"], wh["south"], 5)
    assert c.get(f"/console/stock/{south.pk}/adjust/", **HX).status_code == 404


def test_purchase_pages_create_order_receive(demo, shop, wh):
    p = console(demo["purchaser"])
    assert p.get("/console/purchases/new/?sku=AP-TEE-001-01").status_code == 200
    r = p.post(
        "/console/purchases/new/",
        {
            "supplier": wh["supplier"].pk,
            "warehouse": "WH-N",
            "line_sku": ["AP-TEE-001-01", "NOPE"],
            "line_qty": ["5", "1"],
        },
    )
    assert r.status_code == 422 and "找不到 SKU" in r.content.decode()
    r = p.post(
        "/console/purchases/new/",
        {
            "supplier": wh["supplier"].pk,
            "warehouse": "WH-N",
            "line_sku": ["AP-TEE-001-01"],
            "line_qty": ["5"],
        },
    )
    po = PurchaseOrder.objects.get()
    assert r.status_code == 302 and r["Location"].endswith(f"/{po.number}/")
    assert p.post(f"/console/purchases/{po.number}/order/", **HX).status_code == 200
    w = console(demo["warehouse"])
    line = po.lines.get()
    assert w.post(f"/console/purchases/{po.number}/order/", **HX).status_code == 403  # 倉管不能下單
    r = w.post(f"/console/purchases/{po.number}/receive/", {f"qty_{line.pk}": "6"}, **HX)
    assert r.status_code == 422
    r = w.post(f"/console/purchases/{po.number}/receive/", {f"qty_{line.pk}": "5"}, **HX)
    assert r.status_code == 200
    page = w.get(f"/console/purchases/{po.number}/").content.decode()
    assert "已入庫" in page and "收貨紀錄" in page
    assert po.number in w.get("/console/purchases/").content.decode()


def test_stocktake_pages(demo, shop, wh):
    stock(shop["tee"], wh["north"], 4)
    w = console(demo["warehouse"])
    r = w.post("/console/stocktakes/new/", {"warehouse": "WH-N", "category": "", "note": ""}, **HX)
    count = StockCount.objects.get()
    assert r.status_code == 200 and r["HX-Redirect"] == f"/console/stocktakes/{count.number}/"
    page = w.get(f"/console/stocktakes/{count.number}/").content.decode()
    assert "盤點表" in page and "掃條碼" in page
    line = count.lines.get()
    r = w.post(f"/console/stocktakes/{count.number}/", {"line": line.pk, "counted": "-1"}, **HX)
    assert r.status_code == 422
    r = w.post(f"/console/stocktakes/{count.number}/", {"line": line.pk, "counted": "3"}, **HX)
    assert r.status_code == 200 and "已盤 1 / 1" in r.content.decode()
    assert w.post(f"/console/stocktakes/{count.number}/submit/", **HX).status_code == 200
    assert w.post(f"/console/stocktakes/{count.number}/approve/", **HX).status_code == 403
    m = console(demo["manager"])
    assert "核准並調整庫存" in m.get(f"/console/stocktakes/{count.number}/").content.decode()
    r = m.post(f"/console/stocktakes/{count.number}/approve/", **HX)
    assert r.status_code == 200 and "淨差 -1" in json.loads(r["HX-Trigger"])["toast"]["message"]


def test_products_show_available_stock_and_dashboard_cards(demo, shop, wh):
    level = stock(shop["tee"], wh["north"], 2)
    services.set_safety_stock(demo["warehouse"], level, 5)
    page = console(demo["warehouse"]).get("/console/products/").content.decode()
    assert "可用庫存" in page and "低庫存" in page
    assert "可用庫存" not in console(demo["agent"]).get("/console/products/").content.decode()
    edit = console(demo["warehouse"]).get("/console/products/AP-TEE-001-01/").content.decode()
    assert "各倉庫存" in edit
    dash = console(demo["warehouse"]).get("/console/").content.decode()
    assert "低於安全庫存" in dash and "最缺的 5 個" in dash


def test_customer_profile_shows_only_customer_notification_types(demo):
    page = login_as(Client(), demo["customer"], realm="portal").get("/me/profile/").content.decode()
    assert "售後進度更新" in page and "工單指派給我" not in page and "低於安全庫存" not in page
    assert "只看本部門" not in page and "只看自己的" in page
    staff = console(demo["agent"]).get("/console/me/").content.decode()
    assert "工單指派給我" in staff and "售後進度更新" not in staff


# ---------- API ----------


def api(user, scopes=("*",)):
    from rest_framework.test import APIClient

    from backoffice.foundation.accounts.services import tokens

    _, plaintext = tokens.create_token(user, name="測試", scopes=list(scopes))
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {plaintext}")
    return c


def test_inventory_api_scope_adjust_and_movements(demo, shop, wh):
    north = stock(shop["tee"], wh["north"], 5)
    south = stock(shop["tee"], wh["south"], 5)
    c = api(demo["warehouse"])
    assert [w["code"] for w in c.get("/api/v1/warehouses").json()] == ["WH-N", "WH-N-D"]
    items = c.get("/api/v1/stock-levels").json()["items"]
    assert {i["warehouse"] for i in items} == {"WH-N"} and items[0]["available"] == 5
    body = {"stock_level_id": str(south.pk), "quantity": 1, "reason": "found"}
    assert c.post("/api/v1/stock-adjustments", body, format="json").status_code == 404
    body = {"stock_level_id": str(north.pk), "quantity": -2, "reason": "damaged", "note": "摔壞"}
    r = c.post("/api/v1/stock-adjustments", body, format="json", HTTP_IDEMPOTENCY_KEY="adj-1")
    assert r.status_code == 201 and r.json()["on_hand_after"] == 3
    again = c.post("/api/v1/stock-adjustments", body, format="json", HTTP_IDEMPOTENCY_KEY="adj-1")
    assert again.status_code == 201 and again["Idempotent-Replayed"] == "true"
    assert StockMovement.objects.filter(type="adjustment").count() == 1
    r = c.post("/api/v1/stock-adjustments", {**body, "quantity": -9}, format="json")
    assert r.status_code == 422
    moves = c.get("/api/v1/stock-movements?limit=1").json()
    assert moves["items"][0]["type"] == "adjustment" and moves["next_cursor"]
    assert c.get("/api/v1/stock-levels?below_safety=true").json()["count"] == 0


def test_inventory_api_purchase_order_flow_and_permissions(demo, shop, wh):
    buyer, keeper = api(demo["purchaser"]), api(demo["warehouse"])
    body = {"supplier": "SUP-T", "warehouse": "WH-N", "lines": [{"sku_code": "AP-TEE-001-01", "quantity": 6}]}
    assert keeper.post("/api/v1/purchase-orders", body, format="json").status_code == 403
    r = buyer.post(
        "/api/v1/purchase-orders", {**body, "lines": [{"sku_code": "NOPE", "quantity": 1}]}, format="json"
    )
    assert r.status_code == 422
    r = buyer.post("/api/v1/purchase-orders", {**body, "place_order": True}, format="json")
    assert r.status_code == 201 and r.json()["status"] == "ordered"
    po_id, line_id = r.json()["id"], r.json()["lines"][0]["id"]
    assert buyer.post(
        f"/api/v1/purchase-orders/{po_id}/receive", {"lines": []}, format="json"
    ).status_code in (
        403,
        422,
    )
    r = keeper.post(
        f"/api/v1/purchase-orders/{po_id}/receive",
        {"lines": [{"line_id": line_id, "quantity": 7}]},
        format="json",
    )
    assert r.status_code == 422
    r = keeper.post(
        f"/api/v1/purchase-orders/{po_id}/receive",
        {"lines": [{"line_id": line_id, "quantity": 6}]},
        format="json",
        HTTP_IF_MATCH='"1"',
    )
    assert r.status_code == 412  # 下單時版本已經變了
    etag = keeper.get(f"/api/v1/purchase-orders/{po_id}")["ETag"]
    r = keeper.post(
        f"/api/v1/purchase-orders/{po_id}/receive",
        {"lines": [{"line_id": line_id, "quantity": 6}]},
        format="json",
        HTTP_IF_MATCH=etag,
    )
    assert r.status_code == 200 and r.json()["status"] == "received"
    r = api(demo["warehouse"], scopes=["inventory.stock.view"]).get(f"/api/v1/purchase-orders/{po_id}")
    assert r.status_code == 403 and r.json()["missing_permission"] == "inventory.po.view"


def test_movement_source_links_only_when_user_can_open_them(demo, shop, wh):
    """來源單據沒權限開的話只顯示編號，不給會被擋的連結（逐頁驗收發現）。"""
    level = stock(shop["tee"], wh["north"], 5)
    services._move(
        level.sku,
        wh["north"],
        type=StockMovement.Type.ADJUSTMENT,
        quantity=-1,
        source_type="order",
        source_ref="O-20990101-0001",
    )
    services._move(
        level.sku,
        wh["north"],
        type=StockMovement.Type.ADJUSTMENT,
        quantity=1,
        source_type="stock_count",
        source_ref="SC-20990101-0001",
    )
    purchaser = console(demo["purchaser"]).get("/console/stock/movements/").content.decode()
    assert "O-20990101-0001" in purchaser and "/console/orders/O-20990101-0001/" not in purchaser
    assert "/console/stocktakes/SC-20990101-0001/" not in purchaser
    manager = console(demo["manager"]).get("/console/stock/movements/").content.decode()
    assert "/console/orders/O-20990101-0001/" in manager
    assert "/console/stocktakes/SC-20990101-0001/" in manager
