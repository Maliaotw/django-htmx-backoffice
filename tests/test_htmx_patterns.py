"""htmx 模式：列表與片段同一支 view、OOB 分頁、Modal 表單 422／成功不換畫面、HX-Trigger、批次動作。"""

import json
from typing import Any

import pytest

from backoffice.foundation.accounts.models import User
from backoffice.foundation.core.models import AuditLog
from tests.conftest import login_as

pytestmark = pytest.mark.django_db
HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true", "HTTP_HX_TARGET": "list-region"}


def test_full_page_vs_partial(client, demo):
    login_as(client, demo["manager"])
    full = client.get("/console/settings/people/").content.decode()
    part = client.get("/console/settings/people/", **HX).content.decode()
    assert "<html" in full and "<html" not in part
    assert 'id="list-region"' in part
    assert 'hx-swap-oob="true"' in part  # 分頁列與筆數 OOB 一起更新
    assert 'id="pager"' in part


def test_search_filter_sort_are_in_query_and_whitelisted(client, demo):
    login_as(client, demo["manager"])
    r = client.get("/console/settings/people/?q=客服&sort=-name", **HX)
    rows = r.context["rows"]
    assert [u.name for u in rows] == sorted([u.name for u in rows], reverse=True)
    assert all("客服" in u.name or "客服" in u.email for u in rows)
    # 不在白名單的排序欄位被忽略，不會報錯
    assert client.get("/console/settings/people/?sort=password", **HX).status_code == 200


def test_active_filter(client, demo):
    login_as(client, demo["manager"])
    User.objects.filter(email="agent2@demo.test").update(is_active=False)
    rows = client.get("/console/settings/people/?active=0", **HX).context["rows"]
    assert [u.email for u in rows] == ["agent2@demo.test"]


def test_scope_limits_list(client, demo):
    login_as(client, demo["cs-lead"])  # 客服部與下層
    emails = {u.email for u in client.get("/console/settings/people/", **HX).context["rows"]}
    assert emails == {"agent@demo.test", "agent2@demo.test", "agent3@demo.test", "cs-lead@demo.test"}


def test_modal_form_validation_and_success(client, demo):
    login_as(client, demo["manager"])
    form = client.get("/console/settings/people/new/", HTTP_HX_REQUEST="true")
    assert form.status_code == 200 and "邀請人員" in form.content.decode()
    bad = client.post(
        "/console/settings/people/new/", {"name": "", "email": "agent@demo.test"}, HTTP_HX_REQUEST="true"
    )
    assert bad.status_code == 422
    assert "這個 Email 已經有人使用" in bad.content.decode()
    ok = client.post(
        "/console/settings/people/new/", {"name": "新同事", "email": "new@demo.test"}, HTTP_HX_REQUEST="true"
    )
    assert ok.status_code == 200
    events = json.loads(ok["HX-Trigger"])
    assert events["toast"]["message"] == "已建立 新同事"
    assert "people:changed" in events and "modal:close" in events
    assert AuditLog.objects.filter(action="人員.建立", target_repr="新同事").exists()


def test_edit_records_field_diff_and_role_change_notifies(client, demo):
    from backoffice.foundation.accounts.models import Role

    login_as(client, demo["manager"])
    agent = demo["agent"]
    lead = Role.objects.get(key="cs-lead")
    with_capture = client.post(
        f"/console/settings/people/{agent.pk}/edit/",
        {
            "name": "陳客服（組長）",
            "email": agent.email,
            "department": agent.department_id,
            "roles": [str(lead.pk)],
        },
        HTTP_HX_REQUEST="true",
    )
    assert with_capture.status_code == 200
    log = AuditLog.objects.get(action="人員.修改")
    assert log.changes["name"] == ["陳客服", "陳客服（組長）"]
    assert log.changes["roles"] == [["客服專員"], ["客服主管"]]
    assert log.category == "permission"


def test_edit_out_of_scope_is_404(client, demo):
    from backoffice.foundation.accounts.models import Permission

    lead_role = demo["cs-lead"].roles.first()
    lead_role.permissions.add(Permission.objects.get(code="accounts.user.edit"))
    login_as(client, demo["cs-lead"])
    r = client.get(f"/console/settings/people/{demo['sales'].pk}/edit/", HTTP_HX_REQUEST="true")
    assert r.status_code == 404


def test_batch_action_reports_summary(client, demo):
    login_as(client, demo["manager"])
    ids = [str(demo["agent"].pk), str(demo["agent2"].pk), str(demo["manager"].pk)]
    r = client.post(
        "/console/settings/people/batch/", {"action": "deactivate", "ids": ids}, HTTP_HX_REQUEST="true"
    )
    events = json.loads(r["HX-Trigger"])
    assert "成功 2 筆" in events["toast"]["message"]
    assert "失敗 1 筆" in events["toast"]["message"] and "不能停用自己" in events["toast"]["message"]
    assert events["toast"]["level"] == "warning"
    assert "batch:clear" in events and "people:changed" in events


def test_missing_permission_htmx_gets_toast(client, demo):
    login_as(client, demo["agent"])
    r = client.get("/console/settings/people/", HTTP_HX_REQUEST="true")
    assert r.status_code == 403
    assert "accounts.user.view" in json.loads(r["HX-Trigger"])["toast"]["message"]


def test_missing_permission_page_names_the_code(client, demo):
    login_as(client, demo["agent"])
    r = client.get("/console/settings/people/")
    assert r.status_code == 403 and "accounts.user.view" in r.content.decode()


def test_readonly_settings_page_for_console(client, demo):
    login_as(client, demo["manager"])
    html = client.get("/console/settings/").content.decode()
    assert "唯讀" in html and "晴木選物" in html


def test_topbar_shows_readable_location(client, demo):
    login_as(client, demo["manager"])
    r = client.get("/console/settings/people/")
    assert r.context["breadcrumb"] == ["後台", "設定", "部門、人員與角色"]
    html = r.content.decode()
    assert 'aria-current="page">部門、人員與角色<' in html
    assert "console:people" not in html


def test_no_content_responses_are_200_with_reswap_none():
    """示範站前面的代理對 204 回 5xx：htmx 的「沒有內容」一律回 200 加 HX-Reswap: none。"""
    from backoffice.interfaces.web.shared.htmx import done, no_content

    for response in (no_content(), done("好了")):
        assert response.status_code == 200 and response["HX-Reswap"] == "none" and response.content == b""


def test_web_code_never_returns_204():
    """防回歸：網頁程式不直接回 204，一律用 no_content()。"""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "backoffice" / "interfaces" / "web"
    offenders = [str(p) for p in root.rglob("*.py") if "status=204" in p.read_text()]
    assert offenders == []


def test_report_table_numbers_get_thousands_separators():
    from backoffice.interfaces.web.shared.templatetags.backoffice import num

    assert num(5662) == "5,662"
    assert num("10,208,550") == "10,208,550"
    assert num(True) is True and num(None) is None


@pytest.mark.parametrize(
    "role,url",
    [
        ("manager", "/console/stock/movements/"),
        ("manager", "/console/returns/"),
        ("manager", "/console/purchases/"),
        ("warehouse", "/console/stock/returns/"),
        ("manager", "/console/stocktakes/"),
        ("manager", "/console/pricing/rules/"),
    ],
)
def test_list_pages_announce_counts_to_screen_readers(client, demo, role, url):
    """每個列表換頁、篩選後都用 aria-live 讀出筆數（規格：無障礙檢查項）。"""
    login_as(client, demo[role])
    part = client.get(url, **HX).content.decode()
    assert 'aria-live="polite"' in part and "顯示" in part


def test_audit_list_announces_count(client, demo):
    login_as(client, demo["superadmin"], realm="superadmin")
    part = client.get("/superadmin/audit/", **HX).content.decode()
    assert 'aria-live="polite"' in part
