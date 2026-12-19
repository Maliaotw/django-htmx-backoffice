import json

import pytest

from backoffice.foundation.accounts.models import Permission, Role, User
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.accounts.services import roles as role_services
from backoffice.foundation.core.models import AuditLog
from backoffice.platform.notifications.models import Notification
from backoffice.platform.sysconfig import services as sysconfig
from tests.conftest import login_as

pytestmark = pytest.mark.django_db


def _changes(role, code, grant=True):
    return json.dumps([{"role": str(role.pk), "code": code, "grant": grant}])


def test_matrix_two_step_save(client, demo, django_capture_on_commit_callbacks):
    agent_role = Role.objects.get(key="agent")
    login_as(client, demo["superadmin"], "superadmin")
    version = role_services.matrix_version()
    preview = client.post(
        "/superadmin/permissions/save/",
        {"changes": _changes(agent_role, "accounts.user.view"), "version": version},
        HTTP_HX_REQUEST="true",
    )
    assert preview.status_code == 200 and "影響 3 人" in preview.content.decode()
    assert not has_perm(User.objects.get(pk=demo["agent"].pk), "accounts.user.view")
    no_reason = client.post(
        "/superadmin/permissions/save/",
        {
            "changes": _changes(agent_role, "accounts.user.view"),
            "version": version,
            "confirm": "1",
            "reason": " ",
        },
        HTTP_HX_REQUEST="true",
    )
    assert no_reason.status_code == 422
    with django_capture_on_commit_callbacks(execute=True):
        ok = client.post(
            "/superadmin/permissions/save/",
            {
                "changes": _changes(agent_role, "accounts.user.view"),
                "version": version,
                "confirm": "1",
                "reason": "客服要看同事名單",
            },
            HTTP_HX_REQUEST="true",
        )
    assert ok.status_code == 200
    assert has_perm(User.objects.get(pk=demo["agent"].pk), "accounts.user.view")  # 快取已失效
    log = AuditLog.objects.get(action="角色.權限碼變更")
    assert log.reason == "客服要看同事名單" and log.changes["added"] == ["accounts.user.view"]
    assert Notification.objects.filter(recipient=demo["agent"], type="accounts.role_changed").exists()


def test_matrix_stale_version_is_412(client, demo):
    agent_role = Role.objects.get(key="agent")
    login_as(client, demo["superadmin"], "superadmin")
    r = client.post(
        "/superadmin/permissions/save/",
        {
            "changes": _changes(agent_role, "accounts.user.view"),
            "version": "stale",
            "confirm": "1",
            "reason": "x",
        },
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 412


def test_matrix_rejects_identity_mismatch(demo):
    agent_role = Role.objects.get(key="agent")
    with pytest.raises(ValueError):
        role_services.apply_matrix(
            demo["superadmin"],
            [role_services.Change(str(agent_role.pk), "accounts.role.edit", True)],
            reason="x",
            version=role_services.matrix_version(),
        )
    assert not agent_role.permissions.filter(code="accounts.role.edit").exists()


def test_staff_cannot_change_matrix(demo):
    from backoffice.foundation.accounts.exceptions import MissingPermission

    with pytest.raises(MissingPermission):
        role_services.apply_matrix(demo["manager"], [], reason="x", version="")


def test_impact_drawer_lists_pages(client, demo):
    login_as(client, demo["superadmin"], "superadmin")
    html = client.get("/superadmin/permissions/accounts.user.view/").content.decode()
    assert "/console/settings/people/" in html and "店長" in html


def test_matrix_filter_partial(client, demo):
    login_as(client, demo["superadmin"], "superadmin")
    r = client.get(
        "/superadmin/permissions/?category=tasks", HTTP_HX_REQUEST="true", HTTP_HX_TARGET="matrix-body"
    )
    html = r.content.decode()
    assert "<html" not in html and "tasks.run.manage" in html and "accounts.user.view" not in html


def test_create_role(client, demo):
    login_as(client, demo["superadmin"], "superadmin")
    r = client.post(
        "/superadmin/permissions/roles/new/",
        {"name": "財務", "key": "finance", "identity": "console", "scope": "all"},
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 200 and Role.objects.filter(key="finance").exists()


def test_settings_typed_validation_cache_and_audit(client, demo):
    login_as(client, demo["superadmin"], "superadmin")
    bad = client.post(
        "/superadmin/settings/",
        {"group": "任務", "tasks.result_retention_days": "0", "tasks.purge_hour": "3"},
        HTTP_HX_REQUEST="true",
    )
    assert bad.status_code == 422 and "不能小於 1" in bad.content.decode()
    ok = client.post(
        "/superadmin/settings/",
        {
            "group": "一般",
            "general.shop_name": "晴木選物 測試",
            "general.timezone": "Asia/Taipei",
            "general.currency": "TWD",
        },
        HTTP_HX_REQUEST="true",
    )
    assert ok.status_code == 200
    assert sysconfig.get("general.shop_name") == "晴木選物 測試"
    log = AuditLog.objects.get(category="setting")
    assert log.changes == {"general.shop_name": ["晴木選物", "晴木選物 測試"]}


def test_bool_setting_unchecked_means_false(demo):
    sysconfig.set_many(demo["superadmin"], {"notifications.email_enabled": True})
    assert sysconfig.get("notifications.email_enabled") is True
    sysconfig.set_many(demo["superadmin"], {"notifications.email_enabled": False})
    assert sysconfig.get("notifications.email_enabled") is False


def test_console_cannot_edit_settings(demo):
    from backoffice.foundation.accounts.exceptions import MissingPermission

    with pytest.raises(MissingPermission):
        sysconfig.set_many(demo["manager"], {"general.shop_name": "x"})


def test_permission_codes_have_one_identity():
    from backoffice.foundation.accounts.services.registry_sync import sync_permissions

    sync_permissions()
    assert set(Permission.objects.values_list("identity", flat=True)) <= {"portal", "console", "superadmin"}
