"""第 2 期 2d 平台補齊：報表註冊表與報表中心、背景匯出、CSV 匯入（預覽 → 套用）、功能開關、前台 API。"""

import json
from typing import Any

import pytest
from django.test import Client
from rest_framework.test import APIClient

from backoffice.domain.catalog.models import SKU
from backoffice.domain.inventory.models import Warehouse
from backoffice.foundation.accounts.models import Department
from backoffice.foundation.core.models import AuditLog
from backoffice.platform.dataio import reports
from backoffice.platform.dataio import services as dataio
from backoffice.platform.dataio.models import ImportJob
from backoffice.platform.dataio.reports import InvalidParams
from backoffice.platform.sysconfig import services as sysconfig
from backoffice.platform.tasks.models import TaskRun
from tests.conftest import login_as, make_role, make_staff
from tests.test_inventory import stock

pytestmark = pytest.mark.django_db
HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def warehouses(demo, shop):
    north = Warehouse.objects.create(
        code="WH-N", name="北倉", department=Department.objects.get(code="wh-north"), sort_order=1
    )
    south = Warehouse.objects.create(
        code="WH-S", name="南倉", department=Department.objects.get(code="wh-south"), sort_order=2
    )
    low = stock(shop["tee"], north, 3)
    low.safety_stock = 10
    low.save()
    far = stock(shop["tee"], south, 2)
    far.safety_stock = 10
    far.save()
    stock(shop["coat"], north, 50)
    return {"north": north, "south": south}


# ── 報表 ──────────────────────────────────────────────


def test_reports_follow_permissions_and_scope(demo, shop, warehouses):
    keys = lambda u: {d.key for d in reports.available(u)}  # noqa: E731
    assert "aftersales.refunds" in keys(demo["cs-lead"]) and "inventory.low_stock" not in keys(
        demo["cs-lead"]
    )
    assert "inventory.low_stock" in keys(demo["warehouse"])
    assert keys(demo["agent"]) == set()  # 客服專員沒有報表中心
    for definition in reports.available(demo["manager"]):
        _, params, result = reports.run(demo["manager"], definition.key, {})
        assert isinstance(result.rows, list) and params.keys() == {p.name for p in definition.params}
    # 北倉倉管只看到北倉的低庫存；店長兩倉都看得到
    _, _, mine = reports.run(demo["warehouse"], "inventory.low_stock", {})
    assert {r["warehouse"] for r in mine.rows} == {"北倉"}
    _, _, all_ = reports.run(demo["manager"], "inventory.low_stock", {})
    assert {r["warehouse"] for r in all_.rows} == {"北倉", "南倉"}
    with pytest.raises(InvalidParams):
        reports.run(demo["warehouse"], "inventory.low_stock", {"warehouse": "WH-S"})  # 不是自己的倉
    with pytest.raises(InvalidParams):
        reports.run(demo["manager"], "sales.daily_revenue", {"days": "999"})


def test_report_center_pages_and_export(demo, shop, warehouses, run_on_commit):
    lead = login_as(Client(), demo["cs-lead"])
    page = lead.get("/console/reports/").content.decode()
    assert "退款彙總" in page and "AI 分類準確率" in page and "低於安全庫存" not in page
    assert "報表中心" in page  # 選單
    r = lead.get("/console/reports/aftersales.reasons/?days=7&type=return")
    assert r.status_code == 200 and "退換貨率" in r.content.decode()
    assert lead.get("/console/reports/inventory.low_stock/").status_code == 403
    assert lead.get("/console/reports/sales.daily_revenue/?days=12").status_code == 422
    # 匯出：交給背景任務 → 結果檔是 Excel 打得開的 UTF-8 CSV
    r = run_on_commit(lead.post, "/console/reports/aftersales.reasons/export/", {"days": "30"}, **HX)
    assert r.status_code == 200 and "任務中心" in r.content.decode()
    assert "完成會通知你" in json.loads(r.headers["HX-Trigger"])["toast"]["message"]
    run = TaskRun.objects.get(task_name="dataio.export_report", owner=demo["cs-lead"])
    assert run.status == TaskRun.Status.SUCCEEDED, run.error
    content = run.result_file.read().decode()
    assert content.startswith("\ufeff子原因,工單數,占比")
    # 沒有匯出權限的人看不到按鈕、也不能直接打
    viewer = make_staff(
        "viewer@demo.test", roles=[make_role("report-viewer", ["dataio.report.view", "orders.order.view"])]
    )
    sales = login_as(Client(), viewer)
    assert "匯出 CSV" not in sales.get("/console/reports/sales.daily_revenue/").content.decode()
    assert sales.post("/console/reports/sales.daily_revenue/export/", **HX).status_code == 403


# ── 匯入 ──────────────────────────────────────────────


def _csv(*lines):
    return ("\n".join(lines) + "\n").encode()


def test_sku_price_import_previews_then_applies(demo, shop, run_on_commit):
    manager = demo["manager"]
    tee = shop["tee"]
    old = tee.list_price
    data = _csv(
        "SKU,新售價",
        f"{tee.code},{int(old) + 100}",
        f"{shop['coat'].code},{int(shop['coat'].list_price)}",
        "NOPE-1,100",
        f"{tee.code},abc",
    )
    job = dataio.create_import(manager, "catalog.sku_price", "prices.csv", data)
    assert (job.total_rows, job.valid_rows, job.unchanged_rows, job.error_rows) == (4, 1, 1, 2)
    assert "找不到 SKU" in job.rows[2]["error"] and job.rows[0]["summary"].startswith(f"NT${old:,.0f} → ")
    tee.refresh_from_db()
    assert tee.list_price == old  # 預覽不寫入
    client = login_as(Client(), manager)
    page = client.get(f"/console/data/imports/{job.number}/").content.decode()
    assert "套用 1 列" in page and "找不到 SKU" in page
    r = run_on_commit(client.post, f"/console/data/imports/{job.number}/apply/", **HX)
    assert r.status_code == 200
    job.refresh_from_db()
    tee.refresh_from_db()
    assert job.status == ImportJob.Status.APPLIED and job.summary["applied"] == 1
    assert tee.list_price == old + 100
    assert (
        AuditLog.objects.filter(action="商品.修改").exists()
        and AuditLog.objects.filter(action="匯入.套用").exists()
    )
    # 同一份不能套用兩次；別人看不到我的匯入
    assert client.post(f"/console/data/imports/{job.number}/apply/", **HX).status_code in (200, 422)
    job.refresh_from_db()
    assert job.status == ImportJob.Status.APPLIED
    other = login_as(Client(), demo["purchaser"])
    assert other.get(f"/console/data/imports/{job.number}/").status_code == 404


def test_safety_stock_import_respects_warehouse_scope_and_bad_files(demo, shop, warehouses):
    wh = demo["warehouse"]
    data = _csv("sku,warehouse,safety_stock", f"{shop['tee'].code},WH-N,20", f"{shop['tee'].code},WH-S,20")
    job = dataio.create_import(wh, "inventory.safety_stock", "s.csv", data)
    assert job.valid_rows == 1 and "不是你負責的" in job.rows[1]["error"]
    client = login_as(Client(), wh)
    r = client.post("/console/data/upload/", {"format": "catalog.sku_price", "file": _upload("a.csv", b"x")})
    assert r.status_code == 403  # 倉管沒有改售價的權限
    r = client.post(
        "/console/data/upload/", {"format": "inventory.safety_stock", "file": _upload("b.csv", b"sku\n")}
    )
    assert r.status_code == 422 and "少了欄位" in r.content.decode()
    r = client.post(
        "/console/data/upload/",
        {"format": "inventory.safety_stock", "file": _upload("c.csv", "\xff".encode("latin-1"))},
    )
    assert r.status_code == 422 and "UTF-8" in r.content.decode()
    tpl = client.get("/console/data/template/inventory.safety_stock/")
    assert tpl.content.decode().startswith("\ufeffsku,warehouse,safety_stock")


def _upload(name, content):
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile(name, content, content_type="text/csv")


# ── 功能開關 ──────────────────────────────────────────


def test_feature_flag_hides_menu_pages_and_api(demo, shop):
    sales = login_as(Client(), demo["sales"])
    assert "價格與折扣規則" in sales.get("/console/").content.decode()
    admin = login_as(Client(), demo["superadmin"], realm="superadmin")
    page = admin.get("/superadmin/features/").content.decode()
    assert "價格規則與代客下單" in page and "價格／價格與折扣規則" in page
    r = admin.post("/superadmin/features/pricing/", {"on": "0"}, **HX)
    assert r.status_code == 200 and "關閉" in r.content.decode()
    assert sysconfig.feature_enabled("pricing") is False
    assert "價格與折扣規則" not in sales.get("/console/").content.decode()
    assert sales.get("/console/pricing/rules/").status_code == 404
    assert sales.get("/console/orders/new/").status_code == 404
    from tests.test_api import client_for

    api = client_for(demo["sales"])
    r = api.get("/api/v1/price-rules")
    assert r.status_code == 404 and r["Content-Type"].startswith("application/problem+json")
    assert api.get("/api/v1/orders").status_code == 200  # 其他功能不受影響
    agent_api = client_for(demo["agent"])
    assert agent_api.post("/api/v1/orders", {}, format="json").status_code == 404  # 代客下單也一起關
    admin.post("/superadmin/features/pricing/", {"on": "1"}, **HX)
    assert sales.get("/console/pricing/rules/").status_code == 200
    assert AuditLog.objects.filter(action="系統設定.修改").count() == 2
    # 只有超管能切
    assert sales.post("/superadmin/features/pricing/", {"on": "0"}).status_code in (302, 403)


# ── 前台 API ──────────────────────────────────────────


def _portal(user):
    client = APIClient(enforce_csrf_checks=False)
    login_as(client, user, realm="portal")
    return client


def test_portal_api_only_shows_own_orders_and_tickets(demo, shop):
    me = _portal(demo["customer"])
    r = me.get("/api/v1/portal/orders")
    assert r.status_code == 200
    numbers = {o["number"] for o in r.json()["items"]}
    assert shop["recent"].number in numbers and shop["others"].number not in numbers
    assert me.get(f"/api/v1/portal/orders/{shop['others'].number}").status_code == 404
    detail = me.get(f"/api/v1/portal/orders/{shop['recent'].number}").json()
    assert detail["lines"][0]["sku_code"] and "cost" not in json.dumps(detail)
    # 開工單、補充說明
    r = me.post(
        "/api/v1/portal/tickets",
        {"type": "inquiry", "subject": "發票抬頭", "description": "想改成公司抬頭"},
        format="json",
    )
    assert r.status_code == 201, r.json()
    number = r.json()["number"]
    r = me.post(f"/api/v1/portal/tickets/{number}/messages", {"body": "統編 12345678"}, format="json")
    assert r.status_code == 201 and r.json()["messages"][-1]["body"] == "統編 12345678"
    assert any(t["number"] == number for t in me.get("/api/v1/portal/tickets").json()["items"])
    # 退換貨要帶訂單和品項
    r = me.post(
        "/api/v1/portal/tickets", {"type": "return", "subject": "退", "description": "太大"}, format="json"
    )
    assert r.status_code == 422
    # 員工帳號不能用前台 API；顧客不能用後台 API
    staff = _portal(demo["agent"])
    staff.cookies.clear()
    login_as(staff, demo["agent"])
    assert staff.get("/api/v1/portal/orders").status_code in (401, 403)
    assert me.get("/api/v1/orders").status_code in (401, 403)


def test_reports_and_imports_api(demo, shop, warehouses, run_on_commit):
    from tests.test_api import client_for

    api = client_for(demo["manager"])
    listing = api.get("/api/v1/reports").json()["items"]
    assert {"key", "title", "params"} <= listing[0].keys()
    r = api.get("/api/v1/reports/inventory.low_stock", {"warehouse": "WH-S"})
    assert r.status_code == 200 and r.json()["rows"][0]["warehouse"] == "南倉" and r.json()["chart"]
    assert api.get("/api/v1/reports/sales.daily_revenue", {"days": "5"}).status_code == 422
    r = run_on_commit(api.post, "/api/v1/reports/sales.daily_revenue/runs", {"days": "7"}, format="json")
    assert r.status_code == 202 and r.json()["kind"] == "dataio.export_report"
    assert api.get("/api/v1/exports").json()["items"][0]["status"] == "succeeded"
    formats = {f["key"] for f in api.get("/api/v1/import-formats").json()["items"]}
    assert formats == {"catalog.sku_price"}  # 店長沒有調整庫存的權限
    sku = SKU.objects.get(pk=shop["coat"].pk)
    r = api.post(
        "/api/v1/imports",
        {"format": "catalog.sku_price", "file": _upload("p.csv", _csv("sku,price", f"{sku.code},1999"))},
        format="multipart",
    )
    assert r.status_code == 201 and r.json()["valid_rows"] == 1
    number = r.json()["number"]
    r = run_on_commit(api.post, f"/api/v1/imports/{number}/apply")
    assert r.status_code == 202
    assert api.get(f"/api/v1/imports/{number}").json()["status"] == "applied"
    sku.refresh_from_db()
    assert sku.list_price == 1999


def test_browsable_api_pages_open_in_a_browser(demo, shop):
    """瀏覽器直接打開 API 網址（Accept: text/html）不能因為「沒有 POST 權限」整頁變 403。"""
    lead = login_as(Client(), demo["cs-lead"])
    assert lead.get("/api/v1/orders", HTTP_ACCEPT="text/html").status_code == 200
    me = login_as(Client(), demo["customer"], realm="portal")
    assert me.get("/api/v1/portal/orders", HTTP_ACCEPT="text/html").status_code == 200
    admin = login_as(Client(), demo["superadmin"], realm="superadmin")
    assert "6 支 API" in admin.get("/superadmin/features/").content.decode()  # 前台 API 的開關
