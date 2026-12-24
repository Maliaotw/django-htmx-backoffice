"""公開示範站唯讀（DEMO_READONLY）：全站共用的設定只能看，業務操作照常。"""

import json
from typing import Any

import pytest
from django.test import Client, override_settings

from backoffice.foundation.accounts.exceptions import DemoReadOnly
from backoffice.foundation.accounts.models import User
from backoffice.foundation.core.models import AuditLog
from backoffice.platform.sysconfig import services as sysconfig
from tests.conftest import login_as

pytestmark = pytest.mark.django_db
HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
readonly = override_settings(DEMO_READONLY=True)


def _blocked(response) -> bool:
    """htmx 請求被擋：畫面不換（HX-Reswap: none），跳一則說明原因的 Toast。"""
    toast = json.loads(response["HX-Trigger"])["toast"]
    return response.get("HX-Reswap") == "none" and "示範站不開放修改" in toast["message"]


@readonly
def test_superadmin_can_look_but_not_toggle_features(demo):
    admin = login_as(Client(), demo["superadmin"], realm="superadmin")
    page = admin.get("/superadmin/features/")
    assert page.status_code == 200 and "示範站唯讀" in page.content.decode()
    r = admin.post("/superadmin/features/pricing/", {"on": "0"}, **HX)
    assert _blocked(r)
    assert sysconfig.feature_enabled("pricing") is True
    assert not AuditLog.objects.filter(action="系統設定.修改").exists()


@readonly
def test_settings_and_matrix_are_read_only(demo):
    admin = login_as(Client(), demo["superadmin"], realm="superadmin")
    assert "示範站唯讀" in admin.get("/superadmin/settings/").content.decode()
    assert "示範站唯讀" in admin.get("/superadmin/permissions/").content.decode()
    r = admin.post("/superadmin/settings/", {"group": "一般", "general.shop_name": "被改掉了"}, **HX)
    assert _blocked(r) and sysconfig.get("general.shop_name") != "被改掉了"
    # 整頁送出（不是 htmx）回 403 頁，寫出原因而不是「缺少權限碼」
    full = admin.post("/superadmin/settings/", {"group": "一般", "general.shop_name": "被改掉了"})
    assert full.status_code == 403 and "示範站不開放修改" in full.content.decode()


@readonly
def test_store_manager_cannot_invite_or_disable_demo_staff(demo):
    manager = login_as(Client(), demo["manager"])
    assert "示範站唯讀" in manager.get("/console/settings/people/").content.decode()
    before = User.objects.count()
    r = manager.post(
        "/console/settings/people/new/",
        {"email": "new@demo.test", "name": "新人", "department": demo["agent"].department_id},
        **HX,
    )
    assert _blocked(r) and User.objects.count() == before
    from backoffice.foundation.accounts.services import users

    result = users.set_active(demo["manager"], [demo["agent"]], False)  # 批次停用：逐筆寫出原因
    assert result["ok"] == 0 and "示範站不開放修改" in result["failed"][0][1]
    assert User.objects.get(pk=demo["agent"].pk).is_active


@readonly
def test_api_answers_with_its_own_problem_code(demo):
    from backoffice.interfaces.api.exceptions import handler

    response = handler(DemoReadOnly("sysconfig.setting.edit"), {})
    assert response.status_code == 403
    assert response.data["code"] == "demo_read_only"
    assert response.data["permission"] == "sysconfig.setting.edit"


@readonly
def test_other_permissions_are_untouched(demo):
    """唯讀只擋全站設定的四個碼（含 Webhook 端點：訪客不能把事件送到任意網址）；業務的寫入碼和讀取碼照常。"""
    from backoffice.foundation.accounts.permissions import DEMO_READONLY_CODES, authorize

    assert {
        "sysconfig.setting.edit",
        "accounts.role.edit",
        "accounts.user.edit",
        "webhooks.endpoint.manage",
    } == DEMO_READONLY_CODES
    authorize(demo["superadmin"], "webhooks.delivery.replay")  # 內建收件匣的測試、重播照常
    authorize(demo["superadmin"], "accounts.audit.view")
    authorize(demo["manager"], "accounts.user.view")
    admin = login_as(Client(), demo["superadmin"], realm="superadmin")
    assert "重置" in admin.get("/superadmin/demo/").content.decode()  # 示範資料照樣能重置


def test_off_by_default_in_tests_and_locally(demo):
    admin = login_as(Client(), demo["superadmin"], realm="superadmin")
    assert "示範站唯讀" not in admin.get("/superadmin/features/").content.decode()
    r = admin.post("/superadmin/features/pricing/", {"on": "0"}, **HX)
    assert r.status_code == 200 and sysconfig.feature_enabled("pricing") is False
