"""權限碼依左側選單分組：「我的權限」、角色頁、權限矩陣共用 catalog.group_by_menu。"""

import pytest

from backoffice.foundation.core import catalog, registry
from tests.conftest import login_as

pytestmark = pytest.mark.django_db


def _flat():
    return {
        code.code: (group, labels)
        for group, rows in catalog.group_by_menu(registry.permissions().values())
        for labels, members in rows
        for code in members
    }


def test_codes_follow_the_menu_they_open():
    flat = _flat()
    # 直接開啟選單頁
    assert flat["orders.order.view"] == ("訂單", ("訂單列表",))
    # 同一功能的動作碼跟著選單走，兩個選單共用一個碼時併成一組
    assert flat["aftersales.ticket.approve"] == ("售後", ("工單收件匣", "退換貨進度"))
    # 只開啟選單底下的頁面：AI 準確率在報表網址底下
    assert flat["ai.report.view"] == ("報表", ("報表中心",))
    # 網址就叫這個大類：tasks → 任務中心
    assert flat["tasks.run.manage"] == ("平台", ("任務中心",))
    # 前台的碼另成一組
    assert flat["portal.order.view"][0] == catalog.PORTAL_GROUP


def test_every_code_lands_somewhere_and_groups_follow_menu_order():
    sections = catalog.group_by_menu(registry.permissions().values())
    assert sum(len(m) for _, rows in sections for _, m in rows) == len(registry.permissions())
    order = [*registry.MENU_GROUP_ORDER, catalog.PORTAL_GROUP, catalog.OTHER_GROUP]
    names = [g for g, _ in sections]
    assert names == sorted(names, key=order.index)


def test_profile_roles_and_matrix_group_by_menu(client, demo):
    login_as(client, demo["manager"])
    me = client.get("/console/me/").content.decode()
    assert "工單收件匣、退換貨進度" in me and "<code>aftersales.ticket.view</code>" in me
    roles = client.get("/console/settings/people/roles/").content.decode()
    assert "工單收件匣、退換貨進度" in roles
    login_as(client, demo["superadmin"], "superadmin")
    matrix = client.get("/superadmin/permissions/").content.decode()
    assert "售後 › 工單收件匣、退換貨進度" in matrix
    # 分類篩選照舊
    tasks = client.get(
        "/superadmin/permissions/?category=tasks", HTTP_HX_REQUEST="true", HTTP_HX_TARGET="matrix-body"
    ).content.decode()
    assert "平台 › 任務中心" in tasks and "accounts.user.view" not in tasks
