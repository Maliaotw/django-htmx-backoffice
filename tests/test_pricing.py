"""第 2 期 2c 定價與代客下單：規則送出與核准門檻、試算（為什麼是這個價）、代客下單預留庫存、畫面與 API。"""

import json
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from backoffice.domain.catalog.models import Category
from backoffice.domain.customers.models import Customer
from backoffice.domain.inventory.models import StockLevel, StockMovement, Warehouse
from backoffice.domain.orders.models import Order
from backoffice.domain.pricing import services
from backoffice.domain.pricing.models import PriceRule
from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.models import Department
from backoffice.foundation.core.exceptions import DomainError
from backoffice.integration.flows import services as flows
from backoffice.platform.notifications.models import Notification
from tests.conftest import login_as
from tests.test_inventory import stock

pytestmark = pytest.mark.django_db
HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def biz(demo, shop):
    customer = Customer.objects.create(
        number="C-000900", name="鹿角咖啡有限公司", tier="business", city="台北市"
    )
    north = Warehouse.objects.create(
        code="WH-N", name="北倉", department=Department.objects.get(code="wh-north"), sort_order=1
    )
    stock(shop["coat"], north, 10)
    stock(shop["tee"], north, 10)
    return {"customer": customer, "north": north}


def rule(actor, **kw):
    values = {"name": "測試規則", "kind": "tier", "tier": "business", "percent_off": Decimal("8")}
    values.update(kw)
    return services.create_rule(actor, **values)


def test_small_discount_goes_live_big_one_needs_ops_lead(demo, shop, biz):
    r = rule(demo["sales"])
    assert r.status == PriceRule.Status.ACTIVE and r.discount_label == "92 折"
    big = rule(
        demo["sales"], name="鹿角 85 折", kind="customer", customer=biz["customer"], percent_off=Decimal("15")
    )
    assert big.status == PriceRule.Status.PENDING and big.discount_label == "85 折"
    assert Notification.objects.filter(recipient=demo["ops"], type="pricing.rule_approval").exists()
    with pytest.raises(MissingPermission):
        services.approve_rule(demo["sales"], big)
    big = services.approve_rule(demo["ops"], big)
    assert big.status == PriceRule.Status.ACTIVE and big.decided_by == demo["ops"]
    assert Notification.objects.filter(recipient=demo["sales"], type="pricing.rule_decided").exists()


def test_cannot_approve_own_rule_and_reject_needs_reason(demo, shop, biz):
    mine = rule(
        demo["ops"], name="自己建的", kind="customer", customer=biz["customer"], percent_off=Decimal("20")
    )
    with pytest.raises(DomainError):
        services.approve_rule(demo["ops"], mine)
    with pytest.raises(DomainError):
        services.reject_rule(demo["manager"], mine, reason=" ")
    mine = services.reject_rule(demo["manager"], mine, reason="折扣太多")
    assert mine.status == PriceRule.Status.REJECTED
    mine = services.update_rule(demo["ops"], mine, percent_off=Decimal("10"))
    assert mine.status == PriceRule.Status.ACTIVE  # 改成 9 折後重新送出、沒超過門檻


def test_editing_live_rule_resubmits(demo, shop, biz):
    r = rule(demo["sales"])
    r = services.update_rule(demo["sales"], r, percent_off=Decimal("12"))
    assert r.status == PriceRule.Status.PENDING  # 改大了 → 重新等核准，舊的不會偷偷生效


def test_quote_picks_best_exclusive_then_stacks(demo, shop, biz):
    c = biz["customer"]
    tier = rule(demo["ops"], name="企業 92 折", priority=50)
    contract = services.approve_rule(
        demo["ops"],
        rule(
            demo["sales"],
            name="合約 85 折",
            kind="customer",
            customer=c,
            percent_off=Decimal("15"),
            priority=10,
        ),
    )
    top = Category.objects.get(code="apparel")
    bulk = rule(
        demo["ops"],
        name="服飾 3 件再 95 折",
        kind="quantity",
        percent_off=Decimal("5"),
        category=top,
        min_qty=3,
        stackable=True,
    )
    q = services.quote(c, [(shop["coat"], 1), (shop["tee"], 3)])
    coat, tee = q.lines
    assert [s.rule for s in coat.steps] == [contract]
    assert coat.unit_price == Decimal("5083")  # 5980 × 0.85
    assert any(r == tier for r, _ in coat.skipped)
    assert any("3 件以上" in why for r, why in coat.skipped if r == bulk)
    assert [s.rule for s in tee.steps] == [contract, bulk]
    assert tee.unit_price == Decimal("558")  # 690 × 0.85 = 586.5 → 587，再 × 0.95 = 557.65 → 558
    assert q.shipping_fee == 0 and q.total == coat.line_total + tee.line_total
    assert "合約 85 折（85 折）→ NT$5,083" in coat.explain()
    # 一般客戶：沒有任何規則，未滿額要運費
    q = services.quote(shop["other"], [(shop["tee"], 1)])
    assert q.lines[0].unit_price == Decimal("690") and q.shipping_fee == Decimal("80")


def test_rules_outside_period_or_disabled_do_not_apply(demo, shop, biz):
    from datetime import timedelta

    from django.utils import timezone

    later = rule(demo["ops"], starts_at=timezone.now() + timedelta(days=3))
    assert later.state_label() == "排程中"
    assert services.quote(biz["customer"], [(shop["tee"], 1)]).lines[0].steps == []
    now = rule(demo["ops"])
    services.disable_rule(demo["ops"], now)
    assert services.quote(biz["customer"], [(shop["tee"], 1)]).lines[0].steps == []


def test_place_order_reprices_and_reserves(demo, shop, biz):
    rule(demo["ops"], name="企業 92 折")
    order = flows.place_order(
        demo["agent"],
        customer=biz["customer"],
        items=[(shop["coat"], 2)],
        recipient_name="王小姐",
        recipient_phone="02-2345-6789",
        shipping_address="台北市信義區松仁路 1 號",
        payment_method="月結（企業客戶）",
    )
    assert order.status == Order.Status.PAID and order.created_by == demo["agent"]
    line = order.lines.get()
    assert line.list_price == Decimal("5980") and line.unit_price == Decimal("5502")
    assert "企業 92 折" in line.pricing[1] and order.discount_total == Decimal("956")
    level = StockLevel.objects.get(sku=shop["coat"], warehouse=biz["north"])
    assert level.reserved == 2
    assert StockMovement.objects.filter(source_ref=order.number, type="sale_reserve").exists()


def test_place_order_rejects_short_stock_and_wrong_payment(demo, shop, biz):
    kw = dict(recipient_name="A", recipient_phone="1", shipping_address="X", customer=shop["other"])
    with pytest.raises(DomainError, match="庫存不夠"):
        flows.place_order(
            demo["agent"], items=[(shop["coat"], 11)], payment_method="電話刷卡（已授權）", **kw
        )
    with pytest.raises(DomainError, match="月結"):
        flows.place_order(demo["agent"], items=[(shop["coat"], 1)], payment_method="月結（企業客戶）", **kw)
    assert not Order.objects.filter(channel="phone").exists()
    with pytest.raises(MissingPermission):
        flows.place_order(
            demo["warehouse"], items=[(shop["coat"], 1)], payment_method="電話刷卡（已授權）", **kw
        )


# ---------- 畫面 ----------


def test_rule_pages_create_simulate_approve(demo, shop, biz):
    sales = login_as(Client(), demo["sales"])
    assert sales.get("/console/pricing/rules/").status_code == 200
    # 開始日預設今天，而且要是 <input type=date> 認得的 YYYY-MM-DD（不然瀏覽器會當成空的、擋住試算）
    page = sales.get("/console/pricing/rules/new/?customer=C-000900").content.decode()
    assert f'value="{timezone.localdate():%Y-%m-%d}"' in page
    data = {
        "name": "鹿角咖啡 85 折",
        "kind": "customer",
        "customer": "C-000900",
        "discount": "85",
        "min_qty": "1",
        "starts_at": "2026-12-01",
        "priority": "10",
        "action": "submit",
    }
    r = sales.post(
        "/console/pricing/rules/simulate/",
        {**data, "sim_customer": "C-000900", "sim_sku": ["AP-COAT-001"], "sim_qty": ["1"]},
        **HX,
    )
    assert (
        r.status_code == 200 and "鹿角咖啡 85 折" in r.content.decode() and "NT$5,083" in r.content.decode()
    )
    r = sales.post("/console/pricing/rules/new/", data, **HX)
    assert r.status_code == 200 and r.headers["HX-Redirect"].startswith("/console/pricing/rules/PR-")
    assert "營運主管" in json.loads(r.headers["HX-Trigger"])["toast"]["message"]
    created = PriceRule.objects.get(name="鹿角咖啡 85 折")
    assert created.status == PriceRule.Status.PENDING
    # 業務看不到核准按鈕；營運主管儀表板與規則頁看得到
    assert "核准</button>" not in sales.get(f"/console/pricing/rules/{created.number}/").content.decode()
    ops = login_as(Client(), demo["ops"])
    assert created.name in ops.get("/console/").content.decode()
    assert sales.post(f"/console/pricing/rules/{created.number}/approve/", **HX).status_code == 403
    r = ops.post(f"/console/pricing/rules/{created.number}/approve/", **HX)
    assert r.status_code == 200
    created.refresh_from_db()
    assert created.status == PriceRule.Status.ACTIVE
    # 表單錯誤留在頁面上
    r = sales.post("/console/pricing/rules/new/", {**data, "customer": ""}, **HX)
    assert r.status_code == 422 and "客戶專屬價要填客戶編號" in r.content.decode()


def test_order_create_page_quote_and_submit(demo, shop, biz):
    rule(demo["ops"], name="企業 92 折")
    agent = login_as(Client(), demo["agent"])
    page = agent.get("/console/orders/new/?customer=C-000900").content.decode()
    assert "代客下單" in page and "C-000900" in page
    r = agent.post(
        "/console/orders/new/quote/",
        {"customer": "C-000900", "line_sku": ["AP-COAT-001"], "line_qty": ["1"]},
        **HX,
    )
    html = r.content.decode()
    assert "為什麼是這個價" in html and "企業 92 折" in html and "北倉可用 10" in html
    r = agent.post(
        "/console/orders/new/",
        {
            "customer": "C-000900",
            "line_sku": ["AP-COAT-001"],
            "line_qty": ["1"],
            "recipient_name": "王小姐",
            "recipient_phone": "02-1234-5678",
            "shipping_address": "台北市",
            "payment_method": "銀行轉帳（已入帳）",
        },
    )
    order = Order.objects.get(channel="phone")
    assert r.status_code == 302 and r["Location"] == f"/console/orders/{order.number}/"
    detail = agent.get(r["Location"]).content.decode()
    assert "由 陳客服 代客下單" in detail and "為什麼是這個價" in detail and "已建立訂單" in detail
    r = agent.post("/console/orders/new/", {"customer": "C-000900", "line_sku": ["NOPE"], "line_qty": ["1"]})
    assert r.status_code == 422 and "找不到上架中的 SKU" in r.content.decode()
    assert login_as(Client(), demo["warehouse"]).get("/console/orders/new/").status_code == 403


def test_customer_page_shows_price_rules(demo, shop, biz):
    rule(demo["sales"], name="鹿角專屬", kind="customer", customer=biz["customer"], percent_off=Decimal("5"))
    html = login_as(Client(), demo["sales"]).get("/console/customers/C-000900/?tab=prices").content.decode()
    assert "適用價格" in html and "鹿角專屬" in html and "建立專屬價" in html


def test_api_price_rules_and_quote(demo, shop, biz):
    from tests.test_inventory import api

    rule(demo["ops"], name="企業 92 折")
    c = api(demo["agent"])
    r = c.post(
        "/api/v1/pricing/quote",
        {"customer": "C-000900", "items": [{"sku_code": "AP-COAT-001", "quantity": 1}]},
        format="json",
    )
    assert r.status_code == 200
    body = r.json()
    assert body["lines"][0]["unit_price"] == "5502" and body["lines"][0]["steps"][0]["name"] == "企業 92 折"
    assert c.get("/api/v1/price-rules").status_code == 403  # 客服專員沒有 pricing.rule.view
    items = api(demo["sales"]).get("/api/v1/price-rules?status=active").json()["items"]
    assert [x["name"] for x in items] == ["企業 92 折"]


def test_api_rule_lifecycle_and_order(demo, shop, biz):
    from tests.test_inventory import api

    sales, ops = api(demo["sales"]), api(demo["ops"])
    r = sales.post(
        "/api/v1/price-rules",
        {"name": "API 85 折", "kind": "customer", "customer": "C-000900", "percent_off": "15"},
        format="json",
    )
    assert r.status_code == 201 and r.json()["status"] == "pending_approval"
    rule_id, etag = r.json()["id"], r["ETag"]
    assert ops.post(f"/api/v1/price-rules/{rule_id}/approve").json()["state"] == "生效中"
    # 改規則要 If-Match：沒帶 428、過期 412
    assert (
        sales.patch(f"/api/v1/price-rules/{rule_id}", {"percent_off": "5"}, format="json").status_code == 428
    )
    r = sales.patch(f"/api/v1/price-rules/{rule_id}", {"percent_off": "5"}, format="json", HTTP_IF_MATCH=etag)
    assert r.status_code == 412
    etag = sales.get(f"/api/v1/price-rules/{rule_id}")["ETag"]
    r = sales.patch(f"/api/v1/price-rules/{rule_id}", {"percent_off": "5"}, format="json", HTTP_IF_MATCH=etag)
    assert r.status_code == 200 and r.json()["discount_label"] == "95 折" and r.json()["status"] == "active"
    # 代客下單：價格由規則算，呼叫端不能給價
    agent = api(demo["agent"])
    body = {
        "customer": "C-000900",
        "items": [{"sku_code": "AP-COAT-001", "quantity": 1}],
        "recipient_name": "王小姐",
        "recipient_phone": "02-1234-5678",
        "shipping_address": "台北市",
        "payment_method": "月結（企業客戶）",
    }
    r = agent.post("/api/v1/orders", body, format="json", HTTP_IDEMPOTENCY_KEY="k1")
    assert r.status_code == 201 and r.json()["lines"][0]["unit_price"]["amount"] == "5681.00"
    again = agent.post("/api/v1/orders", body, format="json", HTTP_IDEMPOTENCY_KEY="k1")
    assert again.json()["id"] == r.json()["id"] and Order.objects.filter(channel="phone").count() == 1
    order_id = r.json()["id"]
    keeper = api(demo["warehouse"])
    assert keeper.post(f"/api/v1/orders/{order_id}/ship", {}, format="json").json()["status"] == "shipped"
    assert keeper.post(f"/api/v1/orders/{order_id}/ship", {}, format="json").status_code == 409


def test_assisted_order_page_opens_without_a_customer(demo, client):
    """從選單直接點「代客下單」（還沒選客戶）也要打得開；之前收件人欄位的預設值讓它 500。"""
    login_as(client, demo["agent"])
    page = client.get("/console/orders/new/")
    assert page.status_code == 200
    assert 'name="recipient_name"' in page.content.decode()
