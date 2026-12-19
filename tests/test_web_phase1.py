"""第 1 期的畫面：前台申請退換貨、後台收件匣與處理頁的 htmx 動作、個資顯示、儀表板。"""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from backoffice.domain.aftersales import services
from backoffice.domain.aftersales.models import AISuggestion, Ticket
from backoffice.foundation.core.models import AuditLog
from tests.conftest import login_as

pytestmark = pytest.mark.django_db
HX = {"HTTP_HX_REQUEST": "true"}
LIST = {**HX, "HTTP_HX_TARGET": "list-region"}


def toast(r):
    import json

    return json.loads(r["HX-Trigger"])["toast"]["message"]


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def portal(user):
    return login_as(Client(), user, realm="portal")


def console(user):
    return login_as(Client(), user)


def test_portal_exchange_application(demo, shop, django_capture_on_commit_callbacks):
    c = portal(demo["customer"])
    page = c.get("/me/orders/").content.decode()
    assert "O-TEST-0001" in page and "O-TEST-0004" not in page
    assert c.get("/me/orders/O-TEST-0004/").status_code == 404  # 別人的訂單
    line = shop["recent_line"]
    with django_capture_on_commit_callbacks(execute=True):
        r = c.post(
            "/me/orders/O-TEST-0001/return/",
            {
                "type": "exchange",
                "subject": "想換大一號",
                "description": "M 號太緊，想換 L",
                f"qty_{line.pk}": "1",
                f"exchange_{line.pk}": "L 號",
                "photos": SimpleUploadedFile("tag.png", PNG, content_type="image/png"),
            },
        )
    assert r.status_code == 302
    ticket = Ticket.objects.get()
    assert r["Location"] == f"/me/tickets/{ticket.number}/"
    assert ticket.attachments.count() == 1 and ticket.lines.get().exchange_note == "L 號"
    assert AISuggestion.objects.get(ticket=ticket).status == "ready"
    detail = c.get(r["Location"]).content.decode()
    assert ticket.number in detail and "M 號太緊" in detail
    # 過了鑑賞期的訂單：表單回 422 並顯示原因
    r = c.post(
        "/me/orders/O-TEST-0002/return/",
        {"type": "return", "description": "x", f"qty_{shop['recent_line'].pk}": "1"},
    )
    assert r.status_code == 422


def test_portal_cannot_see_internal_notes(demo, shop):
    t = services.create_ticket(
        demo["customer"], customer=shop["me"], type="inquiry", subject="q", description="請問運費"
    )
    services.assign(demo["cs-lead"], t, demo["agent"])
    services.add_message(demo["agent"], t, body="這位客戶上次也問過", visibility="internal")
    services.add_message(demo["agent"], t, body="運費 80 元", visibility="public")
    page = portal(demo["customer"]).get(f"/me/tickets/{t.number}/").content.decode()
    assert "運費 80 元" in page and "上次也問過" not in page
    r = portal(demo["customer"]).post(f"/me/tickets/{t.number}/", {"body": "好的謝謝"})
    assert r.status_code in (200, 302)
    t.refresh_from_db()
    assert t.messages.filter(author_kind="customer").exists()


def test_console_inbox_tabs_and_scope(demo, shop):
    mine = services.create_ticket(
        demo["agent"], customer=shop["other"], type="inquiry", subject="一組的單", description="請問"
    )
    services.assign(demo["cs-lead"], mine, demo["agent"])
    page = console(demo["agent"]).get("/console/tickets/?tab=mine").content.decode()
    assert mine.number in page
    page = console(demo["agent2"]).get("/console/tickets/?tab=all").content.decode()
    assert mine.number not in page
    assert console(demo["agent2"]).get(f"/console/tickets/{mine.number}/").status_code == 404
    assert console(demo["warehouse"]).get("/console/tickets/").status_code == 403
    part = console(demo["agent"]).get("/console/tickets/?tab=all&q=一組", **LIST)
    assert part.status_code == 200 and "<html" not in part.content.decode()


def test_workbench_actions_through_htmx(demo, shop, run_on_commit):
    t = run_on_commit(
        services.create_ticket,
        demo["customer"],
        customer=shop["me"],
        order=shop["recent"],
        type="exchange",
        subject="換尺寸",
        description="M 號太小想換大一號",
        lines=[services.LineIn(shop["recent_line"], 1)],
    )
    agent, lead = console(demo["agent"]), console(demo["cs-lead"])
    base = f"/console/tickets/{t.number}"
    assert "AI 建議" in agent.get(f"{base}/").content.decode()

    def post(c, path, data=None):
        t.refresh_from_db()
        return c.post(f"{base}/{path}/", {"version": t.version, **(data or {})}, **HX)

    r = post(agent, "ai/review", {"decision": "accept"})
    assert r.status_code == 200 and toast(r) == "已採用 AI 建議"
    r = post(agent, "assign", {"assignee": demo["agent"].pk})
    assert r.status_code == 200
    r = post(agent, "reply", {"body": "幫您確認庫存", "visibility": "public"})
    assert r.status_code == 200
    # 版本過期：不覆蓋，重新載入並提示
    t.refresh_from_db()
    r = agent.post(f"{base}/classify/", {"version": t.version - 1, "priority": 1}, **HX)
    assert r.status_code == 200 and "重新載入" in toast(r)
    r = post(agent, "request-approval")
    assert r.status_code == 200
    r = post(agent, "approve")
    assert r.status_code == 403
    r = post(lead, "approve")
    assert r.status_code == 200
    t.refresh_from_db()
    assert t.status == Ticket.Status.APPROVED
    r = post(agent, "close")
    t.refresh_from_db()
    assert t.status == Ticket.Status.CLOSED


def test_reject_modal_requires_reason(demo, shop):
    t = services.create_ticket(
        demo["agent"],
        customer=shop["other"],
        order=shop["others"],
        type="return",
        subject="想退",
        description="想退",
        lines=[services.LineIn(shop["other_line"], 1)],
    )
    services.assign(demo["cs-lead"], t, demo["agent"])
    lead = console(demo["cs-lead"])
    assert lead.get(f"/console/tickets/{t.number}/reject/", **HX).status_code == 200
    t.refresh_from_db()
    r = lead.post(f"/console/tickets/{t.number}/reject/", {"version": t.version, "reason": ""}, **HX)
    assert r.status_code == 422
    r = lead.post(
        f"/console/tickets/{t.number}/reject/", {"version": t.version, "reason": "超過鑑賞期"}, **HX
    )
    assert r.status_code == 200
    t.refresh_from_db()
    assert t.status == Ticket.Status.REJECTED


def test_customer_pii_reveal_is_audited(demo, shop):
    page = console(demo["agent"]).get(f"/console/customers/{shop['other'].number}/").content.decode()
    assert "0922-111-222" not in page
    assert (
        console(demo["agent"]).post(f"/console/customers/{shop['other'].number}/reveal/", **HX).status_code
        == 403
    )
    r = console(demo["cs-lead"]).post(f"/console/customers/{shop['other'].number}/reveal/", **HX)
    assert r.status_code == 200 and "0922-111-222" in r.content.decode()
    assert AuditLog.objects.filter(action="個資.查看", actor=demo["cs-lead"]).exists()


def test_products_hide_cost_without_permission(demo, shop):
    assert "2400" not in console(demo["agent"]).get("/console/products/").content.decode().replace(",", "")
    assert "2400" in console(demo["manager"]).get("/console/products/").content.decode().replace(",", "")


def test_dashboard_reports_and_api_page(demo, shop):
    lead = console(demo["cs-lead"])
    assert lead.get("/console/").status_code == 200
    for rng in ("1", "7", "30"):
        assert lead.get(f"/console/?range={rng}").status_code == 200
    assert lead.get("/console/reports/ai-accuracy/").status_code == 200
    page = lead.get("/console/api/").content.decode()
    assert "bo_pat_" in page or "權杖" in page
    r = lead.post("/console/api/tokens/", {"name": "我的腳本", "scopes": ["*.view"], "days": "30"}, **HX)
    assert r.status_code == 200 and "bo_pat_" in r.content.decode()
