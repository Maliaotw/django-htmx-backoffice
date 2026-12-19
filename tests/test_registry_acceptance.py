"""第 0 期驗收：一個空白業務 app 只靠註冊就掛出選單、權限、設定；system check 擋下漏宣告。"""

import pytest
from django.core import checks
from django.test import override_settings

from backoffice.foundation.accounts.models import Permission
from backoffice.foundation.core import catalog, registry
from backoffice.platform.sysconfig import services as sysconfig
from tests.conftest import login_as, make_role, make_staff

pytestmark = pytest.mark.django_db


def test_blank_app_permission_is_synced():
    make_role("tmp", [])
    assert Permission.objects.filter(code="blankapp.widget.view").exists()


def test_blank_app_setting_appears_in_settings_with_default():
    assert sysconfig.get("blankapp.greeting") == "你好"
    groups = dict(sysconfig.grouped())
    assert "小工具" in groups


def test_blank_app_menu_appears_only_with_permission(client, depts):
    viewer = make_staff("v@x.test", dept=depts["cs1"], roles=[make_role("widget", ["blankapp.widget.view"])])
    other = make_staff("o@x.test", dept=depts["cs1"])
    login_as(client, viewer)
    html = client.get("/console/").content.decode()
    assert "小工具" in html and "/console/widgets/" in html
    assert client.get("/console/widgets/").content.decode() == "你好"
    login_as(client, other)
    html = client.get("/console/").content.decode()
    assert "/console/widgets/" not in html
    assert client.get("/console/widgets/").status_code == 403


def test_blank_app_appears_in_resource_catalog():
    resources = catalog.resources_by_perm()
    assert any("/console/widgets/" in p for p in resources["blankapp.widget.view"]["pages"])


def test_whole_menu_group_hidden_when_no_entry_visible(client, depts):
    user = make_staff("n@x.test", dept=depts["cs1"])
    login_as(client, user)
    html = client.get("/console/").content.decode()
    assert "部門、人員與角色" not in html  # 「設定」整組都沒權限
    assert "任務中心" in html  # 只需登入的頁面


def test_checks_pass_on_real_project():
    assert checks.run_checks(tags=["backoffice"]) == []


def test_check_catches_missing_and_unknown_codes(monkeypatch):
    from backoffice.foundation.core import checks as bo_checks

    fake = [
        catalog.PageResource("console", "/console/x/", "x", "m.X", None, None),
        catalog.PageResource("console", "/console/y/", "y", "m.Y", "nope.thing.view", None),
        catalog.PageResource("portal", "/me/z/", "z", "m.Z", "accounts.user.view", None),
    ]
    monkeypatch.setattr(catalog, "pages", lambda: tuple(fake))
    ids = sorted(e.id for e in bo_checks.check_view_permissions())
    assert ids == ["backoffice.E001", "backoffice.E002", "backoffice.E003"]


@override_settings(ENVIRONMENT="prod", DEMO_MODE=True)
def test_check_blocks_demo_login_in_prod():
    from backoffice.foundation.core import checks as bo_checks

    assert [e.id for e in bo_checks.check_demo_mode()] == ["backoffice.E004"]


def test_every_project_view_declares_a_permission():
    missing = [p.route for p in catalog.pages() if p.required_perm is None]
    assert missing == []
    assert registry.LOGIN != registry.PUBLIC
