"""第 2 期 2b 退換貨：核准 → 待收貨 → 驗收（良品、瑕疵分倉）→ 退款（大額主管核准）；換貨預留新品並出貨。"""

import json
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from backoffice.domain.aftersales import services
from backoffice.domain.aftersales.models import Ticket
from backoffice.domain.catalog.models import SKU
from backoffice.domain.inventory import services as inventory
from backoffice.domain.inventory.models import ReturnReceipt, StockLevel, StockMovement, Warehouse
from backoffice.domain.orders.models import Order, Refund
from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.models import Department, Role
from backoffice.foundation.core.exceptions import DomainError
from backoffice.integration.flows import handlers
from backoffice.integration.flows import services as flows
from backoffice.platform.notifications.models import Notification
from tests.conftest import login_as, make_staff
from tests.test_inventory import ledger_matches, stock

pytestmark = pytest.mark.django_db
HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def wh(demo, shop):
    north = Department.objects.get(code="wh-north")
    south = Department.objects.get(code="wh-south")
    n = Warehouse.objects.create(code="WH-N", name="北倉", department=north, sort_order=1)
    d = Warehouse.objects.create(code="WH-N-D", name="北倉瑕疵倉", kind="defect", department=north)
    s = Warehouse.objects.create(code="WH-S", name="南倉", department=south, sort_order=3)
    tee_l = SKU.objects.create(
        product=shop["tee"].product,
        code="AP-TEE-001-02",
        options={"尺寸": "L"},
        list_price=Decimal("690"),
        cost=Decimal("280"),
    )
    stock(shop["tee"], n, 10)
    return {"north": n, "defect": d, "south": s, "tee_l": tee_l}


def console(user):
    return login_as(Client(), user)


def approved(
    demo, shop, run_on_commit, *, type="return", qty=2, order="recent", line="recent_line", **line_kw
):
    """顧客申請 → 主管分類指派 → 核准（跑事件），回傳最新的工單。"""
    me = shop["me"] if order == "recent" else shop["other"]
    actor = demo["customer"] if order == "recent" else demo["agent"]
    t = services.create_ticket(
        actor,
        customer=me,
        order=shop[order],
        type=type,
        subject="退換貨",
        description="想要退換貨",
        lines=[services.LineIn(shop[line], qty, **line_kw)],
    )
    lead = demo["cs-lead"]
    services.update_classification(lead, t, department=Department.objects.get(code="cs-1"))
    services.assign(lead, Ticket.objects.get(pk=t.pk), demo["agent"])
    run_on_commit(services.approve, lead, Ticket.objects.get(pk=t.pk))
    return Ticket.objects.get(pk=t.pk)


def inspect(demo, t, run_on_commit, good, defect):
    receipt = ReturnReceipt.objects.get(number=t.return_receipt_number)
    line = receipt.lines.get()
    run_on_commit(inventory.inspect_return, demo["warehouse"], receipt, {str(line.pk): (good, defect)})
    return Ticket.objects.get(pk=t.pk)


def test_return_flow_good_and_defect_then_refund(demo, shop, wh, run_on_commit):
    t = approved(demo, shop, run_on_commit)
    assert t.status == Ticket.Status.AWAITING_RECEIPT
    receipt = ReturnReceipt.objects.get(number=t.return_receipt_number)
    assert receipt.warehouse == wh["north"] and receipt.lines.get().quantity_expected == 2
    assert Notification.objects.filter(recipient=demo["warehouse"], type="inventory.return_expected").exists()
    assert "請把要退貨的商品" in t.messages.last().body

    t = inspect(demo, t, run_on_commit, 1, 1)
    assert t.status == Ticket.Status.AWAITING_REFUND
    good = StockLevel.objects.get(sku=shop["tee"], warehouse=wh["north"])
    bad = StockLevel.objects.get(sku=shop["tee"], warehouse=wh["defect"])
    assert (good.on_hand, bad.on_hand) == (11, 1)
    assert ledger_matches(good) and ledger_matches(bad)
    assert t.refund_amount == Decimal("1380")

    t = services.request_refund(demo["agent"], t)
    assert t.status == Ticket.Status.CLOSED and t.refund.status == Refund.Status.REFUNDED
    shop["recent"].refresh_from_db()
    assert shop["recent"].payment_status == Order.PaymentStatus.REFUNDED
    assert "已退款" in t.messages.last().body


def test_refund_counts_only_received_units(demo, shop, wh, run_on_commit):
    t = inspect(demo, approved(demo, shop, run_on_commit), run_on_commit, 1, 0)
    assert t.refund_amount == Decimal("690")
    assert t.lines.get().missing_qty == 1


def test_big_refund_needs_lead_and_can_be_rejected(demo, shop, wh, run_on_commit):
    stock(shop["coat"], wh["north"], 3)
    t = approved(demo, shop, run_on_commit, qty=1, order="others", line="other_line")
    t = inspect(demo, t, run_on_commit, 1, 0)
    t = services.request_refund(demo["agent"], t)
    assert t.status == Ticket.Status.AWAITING_REFUND and t.refund.status == Refund.Status.PENDING_APPROVAL
    assert Notification.objects.filter(
        recipient=demo["cs-lead"], type="aftersales.approval_requested"
    ).exists()
    with pytest.raises(MissingPermission):
        services.decide_refund(demo["agent"], t, approve=True)
    with pytest.raises(DomainError):
        services.request_refund(demo["agent"], Ticket.objects.get(pk=t.pk))  # 已經在等核准
    t = services.decide_refund(
        demo["cs-lead"], Ticket.objects.get(pk=t.pk), approve=False, reason="先確認發票"
    )
    assert t.status == Ticket.Status.AWAITING_REFUND and t.refund.status == Refund.Status.REJECTED
    t = services.request_refund(demo["agent"], Ticket.objects.get(pk=t.pk))
    t = services.decide_refund(demo["cs-lead"], Ticket.objects.get(pk=t.pk), approve=True)
    assert t.status == Ticket.Status.CLOSED and t.refund.status == Refund.Status.REFUNDED
    assert Refund.objects.filter(order=shop["others"]).count() == 2


def test_exchange_reserves_new_sku_and_ships(demo, shop, wh, run_on_commit):
    stock(wh["tee_l"], wh["north"], 5)
    t = approved(demo, shop, run_on_commit, type="exchange", qty=1, exchange_note="L 號")
    line = t.lines.get()
    assert line.exchange_sku == wh["tee_l"]  # 依「想換成」猜到 L
    assert t.status == Ticket.Status.AWAITING_RECEIPT
    order = t.exchange_order
    assert order.kind == Order.Kind.EXCHANGE and order.total == 0 and order.source_ref == t.number
    level = StockLevel.objects.get(sku=wh["tee_l"], warehouse=wh["north"])
    assert (level.on_hand, level.reserved) == (5, 1)

    t = inspect(demo, t, run_on_commit, 1, 0)
    assert t.status == Ticket.Status.INSPECTED
    flows.ship_order(demo["warehouse"], order)
    level.refresh_from_db()
    order.refresh_from_db()
    assert (level.on_hand, level.reserved) == (4, 0) and ledger_matches(level)
    assert order.status == Order.Status.SHIPPED and order.shipment.tracking_no
    services.close(demo["agent"], Ticket.objects.get(pk=t.pk))


def test_exchange_without_stock_goes_back_to_agent(demo, shop, wh, run_on_commit):
    t = approved(demo, shop, run_on_commit, type="exchange", qty=1, exchange_note="L 號")
    assert t.status == Ticket.Status.IN_PROGRESS and "AP-TEE-001-02" in t.flow_note
    assert not ReturnReceipt.objects.exists() and not Order.objects.filter(kind="exchange").exists()
    assert Notification.objects.filter(recipient=demo["cs-lead"], type="aftersales.flow").exists()


def test_handlers_are_idempotent(demo, shop, wh, run_on_commit):
    t = approved(demo, shop, run_on_commit)
    handlers.on_return_approved(ticket_id=str(t.pk))
    handlers.on_return_approved.raw(ticket_id=str(t.pk))  # 就算繞過記錄也只會有一張待收貨的單
    assert ReturnReceipt.objects.count() == 1


def test_close_while_awaiting_receipt_needs_reason_and_cancels_receipt(demo, shop, wh, run_on_commit):
    t = approved(demo, shop, run_on_commit)
    with pytest.raises(DomainError):
        services.close(demo["agent"], t)
    run_on_commit(services.close, demo["agent"], Ticket.objects.get(pk=t.pk), note="顧客決定不退了")
    assert ReturnReceipt.objects.get().status == ReturnReceipt.Status.CANCELLED


def test_inspection_rules(demo, shop, wh, run_on_commit):
    t = approved(demo, shop, run_on_commit)
    receipt = ReturnReceipt.objects.get(number=t.return_receipt_number)
    key = str(receipt.lines.get().pk)
    with pytest.raises(DomainError):
        inventory.inspect_return(demo["warehouse"], receipt, {key: (2, 1)})  # 超過應收
    with pytest.raises(DomainError):
        inventory.inspect_return(demo["warehouse"], receipt, {key: (0, 0)})  # 一件都沒收到
    south = make_staff(
        "south@demo.test",
        dept=Department.objects.get(code="wh-south"),
        roles=[Role.objects.get(key="warehouse")],
    )
    from django.http import Http404

    with pytest.raises(Http404):
        inventory.inspect_return(south, receipt, {key: (2, 0)})  # 別倉的單 → 不存在


# ---------- 畫面 ----------


def test_workbench_flow_card_and_refund_button(demo, shop, wh, run_on_commit):
    t = inspect(demo, approved(demo, shop, run_on_commit), run_on_commit, 2, 0)
    agent = console(demo["agent"])
    html = agent.get(f"/console/tickets/{t.number}/").content.decode()
    assert "退貨流程" in html and t.return_receipt_number in html and "退款 NT$1,380" in html
    r = agent.post(f"/console/tickets/{t.number}/refund/", {"version": t.version}, **HX)
    assert r.status_code == 200 and "已退款" in json.loads(r.headers["HX-Trigger"])["toast"]["message"]
    assert Ticket.objects.get(pk=t.pk).status == Ticket.Status.CLOSED


def test_refund_approval_from_workbench(demo, shop, wh, run_on_commit):
    stock(shop["coat"], wh["north"], 3)
    t = approved(demo, shop, run_on_commit, qty=1, order="others", line="other_line")
    t = services.request_refund(demo["agent"], inspect(demo, t, run_on_commit, 1, 0))
    lead = console(demo["cs-lead"])
    assert t.number in lead.get("/console/").content.decode()  # 儀表板「等你核准」
    r = lead.get(f"/console/tickets/{t.number}/refund/reject/", **HX)
    assert r.status_code == 200
    r = lead.post(f"/console/tickets/{t.number}/refund/approve/", {"version": t.version}, **HX)
    assert r.status_code == 200
    assert Ticket.objects.get(pk=t.pk).status == Ticket.Status.CLOSED
    r = console(demo["agent"]).post(f"/console/tickets/{t.number}/refund/approve/", **HX)
    assert r.status_code == 403


def test_pick_exchange_sku_on_workbench(demo, shop, wh):
    t = services.create_ticket(
        demo["customer"],
        customer=shop["me"],
        order=shop["recent"],
        type="exchange",
        subject="換尺寸",
        description="太小",
        lines=[services.LineIn(shop["recent_line"], 1)],
    )
    agent = console(demo["agent"])
    services.assign(demo["cs-lead"], t, demo["agent"])
    line = t.lines.get()
    assert line.exchange_sku is None
    r = agent.post(
        f"/console/tickets/{t.number}/exchange-sku/", {"line": line.pk, "sku": wh["tee_l"].pk}, **HX
    )
    assert r.status_code == 200 and "可用 0" in r.content.decode()
    line.refresh_from_db()
    assert line.exchange_sku == wh["tee_l"]


def test_inspection_page_and_returns_list(demo, shop, wh, run_on_commit):
    t = approved(demo, shop, run_on_commit)
    receipt = ReturnReceipt.objects.get(number=t.return_receipt_number)
    keeper = console(demo["warehouse"])
    assert receipt.number in keeper.get("/console/stock/returns/").content.decode()
    page = keeper.get(f"/console/stock/returns/{receipt.number}/").content.decode()
    assert "驗收入庫" in page
    line = receipt.lines.get()
    r = keeper.post(
        f"/console/stock/returns/{receipt.number}/", {f"good_{line.pk}": "3", f"defect_{line.pk}": "0"}, **HX
    )
    assert r.status_code == 422 and "不能超過" in r.content.decode()
    r = run_on_commit(
        keeper.post,
        f"/console/stock/returns/{receipt.number}/",
        {f"good_{line.pk}": "1", f"defect_{line.pk}": "1", "note": "外盒破"},
        **HX,
    )
    assert r.status_code == 200 and "驗收結果" in r.content.decode()
    assert Ticket.objects.get(pk=t.pk).status == Ticket.Status.AWAITING_REFUND
    # 客服的退換貨進度頁
    agent = console(demo["agent"])
    html = agent.get("/console/returns/?tab=awaiting_refund").content.decode()
    assert t.number in html
    assert console(demo["customer"]).get("/console/returns/").status_code in (302, 403)
    # 別倉的倉管看不到
    south = make_staff(
        "south@demo.test",
        dept=Department.objects.get(code="wh-south"),
        roles=[Role.objects.get(key="warehouse")],
    )
    assert console(south).get(f"/console/stock/returns/{receipt.number}/").status_code == 404


def test_ship_button_on_order_page(demo, shop, wh):
    order = Order.objects.create(
        number="O-TEST-0099",
        customer=shop["me"],
        status=Order.Status.PAID,
        payment_status=Order.PaymentStatus.PAID,
        total=690,
        subtotal=690,
        placed_at=shop["recent"].placed_at,
    )
    from backoffice.domain.orders.models import OrderLine

    OrderLine.objects.create(
        order=order,
        sku=shop["tee"],
        sku_code=shop["tee"].code,
        product_name="T",
        quantity=1,
        unit_price=690,
        line_total=690,
    )
    inventory.record_reserve(shop["tee"], wh["north"], 1, source_type="order", source_ref=order.number)
    keeper = console(demo["warehouse"])
    assert "出貨" in keeper.get(f"/console/orders/{order.number}/").content.decode()
    assert console(demo["agent"]).post(f"/console/orders/{order.number}/ship/", **HX).status_code == 403
    r = keeper.post(f"/console/orders/{order.number}/ship/", {"carrier": "新竹物流"}, **HX)
    assert r.status_code == 200 and r.headers["HX-Refresh"] == "true"
    order.refresh_from_db()
    assert order.status == Order.Status.SHIPPED and order.shipment.carrier == "新竹物流"
    level = StockLevel.objects.get(sku=shop["tee"], warehouse=wh["north"])
    assert (level.on_hand, level.reserved) == (9, 0)
    assert StockMovement.objects.filter(type="shipment", source_ref=order.number).exists()


def test_portal_shows_return_progress(demo, shop, wh, run_on_commit):
    t = approved(demo, shop, run_on_commit)
    c = login_as(Client(), demo["customer"], realm="portal")
    html = c.get(f"/me/tickets/{t.number}/").content.decode()
    import re

    text = re.sub(r"<[^>]+>", " ", html)
    assert "請把商品寄回" in text and "待收貨" in text, text[-3000:]


def test_api_return_receipts(demo, shop, wh, run_on_commit):
    from tests.test_inventory import api

    t = approved(demo, shop, run_on_commit)
    receipt = ReturnReceipt.objects.get(number=t.return_receipt_number)
    c = api(demo["warehouse"])
    rows = c.get("/api/v1/return-receipts?status=awaiting").json()["items"]
    assert [r["number"] for r in rows] == [receipt.number]
    line = receipt.lines.get()
    r = run_on_commit(
        c.post,
        f"/api/v1/return-receipts/{receipt.pk}/inspect",
        {"lines": [{"line_id": str(line.pk), "good": 2, "defect": 0}]},
        format="json",
    )
    assert r.status_code == 200 and r.json()["status"] == "inspected"
    assert Ticket.objects.get(pk=t.pk).status == Ticket.Status.AWAITING_REFUND
    assert api(demo["agent"]).get("/api/v1/return-receipts").status_code == 403
