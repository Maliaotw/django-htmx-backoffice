"""第 1 期的畫面：前台申請退換貨、後台收件匣與處理頁的 htmx 動作、個資顯示、儀表板。"""

from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from backoffice.domain.aftersales import services
from backoffice.domain.aftersales.models import AISuggestion, Ticket
from backoffice.foundation.core.models import AuditLog
from tests.conftest import login_as

pytestmark = pytest.mark.django_db
HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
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


def test_portal_profile_updates_shipping_info(demo, shop):
    c = portal(demo["customer"])
    page = c.get("/me/profile/").content.decode()
    assert "手機與收件地址" in page and "復興南路" in page
    r = c.post("/me/profile/", {"section": "shipping", "phone": "123", "city": "", "address": ""}, **HX)
    assert r.status_code == 422 and "09 開頭" in r.content.decode()
    r = c.post(
        "/me/profile/",
        {
            "section": "shipping",
            "phone": "0933-222-111",
            "city": "新竹市",
            "address": "新竹市東區光復路二段 101 號",
        },
        **HX,
    )
    assert r.status_code == 200
    shop["me"].refresh_from_db()
    assert shop["me"].phone == "0933-222-111" and shop["me"].city == "新竹市"
    log = AuditLog.objects.get(action="客戶.更新聯絡資料")
    assert "0933" not in str(log.changes)  # 稽核不記個資內容
    # 員工的個人頁沒有這張卡
    assert "手機與收件地址" not in console(demo["agent"]).get("/console/me/").content.decode()


def test_dashboard_no_longer_says_sales_work_is_coming(demo):
    # 第 3 期上線後業務的主要工作（分群、客戶 360）都在了，儀表板不再說「陸續上線」
    page = console(demo["sales"]).get("/console/").content.decode()
    assert "陸續上線" not in page and "客戶分群" in page


def test_superadmin_demo_page_and_manual_reset(demo, monkeypatch):
    from backoffice.integration.demo import tasks

    calls = []
    monkeypatch.setattr(tasks.reset_demo, "delay", lambda **kw: calls.append(kw))
    c = login_as(Client(), demo["superadmin"], realm="superadmin")
    page = c.get("/superadmin/demo/").content.decode()
    assert "立即重置示範資料" in page
    assert c.post("/superadmin/demo/", **HX).status_code == 200
    assert calls == [{"manual": True, "requested_by": demo["superadmin"].name}]
    r = c.post("/superadmin/demo/", **HX)  # 10 分鐘內第二次
    assert "稍後再試" in toast(r) and len(calls) == 1
    assert AuditLog.objects.filter(action="示範資料.手動重置").exists()


def test_pick_keeps_current_values_for_unticked_fields(demo, shop, run_on_commit):
    from backoffice.domain.aftersales.models import AISuggestion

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
    suggestion = AISuggestion.objects.get(ticket=t)
    assert suggestion.status == AISuggestion.Status.READY
    t.refresh_from_db()
    keep = 1 if suggestion.priority != 1 else 2
    t.priority = keep
    t.save(update_fields=["priority"])
    agent = console(demo["agent"])
    r = agent.post(
        f"/console/tickets/{t.number}/ai/review/",
        {
            "version": t.version,
            "decision": "pick",
            "take_type": "1",
            "take_sub_reason": "1",
            "take_department": "1",
        },
        **HX,
    )
    assert r.status_code == 200 and toast(r) == "已依你的修改採用"
    t.refresh_from_db()
    assert t.priority == keep  # 沒勾急迫度：維持原本的值，不被 AI 的值蓋掉
    assert t.type == suggestion.type


def test_portal_apply_keeps_picks_after_error_and_checks_steps(demo, shop):
    """送出失敗時保留已選的品項與數量（WCAG 3.3.7），每一步有前端檢查（逐頁驗收發現）。"""
    c = portal(demo["customer"])
    line = shop["recent_line"]
    r = c.post(
        "/me/orders/O-TEST-0001/return/",
        {
            "type": "exchange",
            "subject": "想換大一號",
            "description": "",
            f"qty_{line.pk}": "1",
            f"condition_{line.pk}": "已拆封試用",
            f"exchange_{line.pk}": "L 號",
        },
    )
    assert r.status_code == 422
    page = r.content.decode()
    assert '<option value="1" selected>' in page
    assert "<option selected>已拆封試用</option>" in page
    assert 'value="L 號"' in page
    # 前端在每一步擋下：沒選品項、沒寫說明不能往下
    blank = c.get("/me/orders/O-TEST-0001/return/").content.decode()
    assert "請至少選一項商品" in blank and "請描述遇到的狀況" in blank


def test_my_permissions_only_claim_department_scope_where_data_is_scoped(demo):
    """「我的權限」只在真的依部門分資料的碼寫「只看本部門」；訂單、商品不分部門（逐頁驗收發現）。"""
    import re

    page = console(demo["agent"]).get("/console/me/").content.decode()

    def label(code):
        m = re.search(rf"<code>{re.escape(code)}</code>[^<]*(?:<span[^>]*>（([^）]*)）</span>)?", page)
        assert m, code
        return m.group(1)

    assert label("aftersales.ticket.view") == "只看本部門"
    # 不分部門的碼不寫範圍（有些動作還會被別的碼的範圍限制，寫「全部」也不對）
    assert label("orders.order.view") is None
    assert label("catalog.sku.view") is None


def test_profile_page_does_not_light_up_dashboard_menu(demo):
    """不在選單裡的頁面（個人資料）不該被當成儀表板（逐頁驗收發現）。"""
    r = console(demo["agent"]).get("/console/me/")
    assert not any(e.active for g in r.context["menu_groups"] for e in g.entries)
    assert r.context["breadcrumb"] == ["後台"]
    # 子頁仍然亮起所屬選單
    sub = console(demo["manager"]).get("/console/stock/movements/")
    assert sub.context["breadcrumb"][-1] == "庫存異動紀錄"


def test_dashboard_hides_ticket_card_without_ticket_permission(demo):
    """沒有工單權限的角色不出現「平均首次回覆」空卡片（逐頁驗收發現）。"""
    assert "平均首次回覆" not in console(demo["warehouse"]).get("/console/").content.decode()
    assert "退換貨申請率" not in console(demo["warehouse"]).get("/console/").content.decode()
    assert "平均首次回覆" in console(demo["agent"]).get("/console/").content.decode()


def test_portal_apply_never_echoes_unknown_type_into_script(demo, shop):
    """類型只回填合法值，不把任意字串塞進 x-data（審查發現）。"""
    c = portal(demo["customer"])
    r = c.post("/me/orders/O-TEST-0001/return/", {"type": "exchange'+alert(1)+'", "description": ""})
    assert r.status_code == 422
    assert "alert(1)" not in r.content.decode()


def test_portal_apply_starts_on_complaint_when_order_cannot_be_returned(demo, shop):
    """不能退換的訂單（O-TEST-0002 過了鑑賞期）一進來就選客訴，不卡在被停用的換貨。"""
    page = portal(demo["customer"]).get("/me/orders/O-TEST-0002/return/").content.decode()
    assert "type: 'complaint'" in page
