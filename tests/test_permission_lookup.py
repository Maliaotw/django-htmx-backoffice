"""權限矩陣的「查使用者」：每個有效權限碼來自哪個角色、範圍多大，跟實際檢查一致。"""

from typing import Any

import pytest
from django.test import Client

from backoffice.foundation.accounts.permissions import explain, grants
from tests.conftest import login_as, make_role

pytestmark = pytest.mark.django_db
HX: dict[str, Any] = {"HX-Request": "true"}


def test_explain_matches_effective_permissions(demo):
    for key in ("agent", "cs-lead", "manager", "warehouse", "superadmin", "customer"):
        user = demo[key]
        rows = explain(user)
        assert {r["perm"].code: r["scope"] for r in rows} == grants(user), key


def test_two_roles_widest_scope_wins_and_both_are_listed(demo):
    agent = demo["agent"]
    wide = make_role("wide-tickets", ["aftersales.ticket.view"], scope="all")
    agent.roles.add(wide)
    row = next(r for r in explain(agent) if r["perm"].code == "aftersales.ticket.view")
    assert row["scope"] == "all"
    assert {name for name, _ in row["sources"]} >= {wide.name}
    assert len(row["sources"]) >= 2


def test_lookup_modal_by_email_and_by_name(demo):
    admin = login_as(Client(), demo["superadmin"], realm="superadmin")
    assert "查使用者" in admin.get("/superadmin/permissions/").content.decode()
    page = admin.get("/superadmin/permissions/lookup/?q=agent@demo.test", headers=HX).content.decode()
    assert "陳客服" in page and "aftersales.ticket.view" in page and "只看本部門" in page
    only_result = {**HX, "HX-Target": "lookup-result"}
    many = admin.get("/superadmin/permissions/lookup/?q=demo.test", headers=only_result)
    html = many.content.decode()
    assert "選一位" in html and "?user=" in html and 'id="modal-title"' not in html  # 只換結果區
    assert "找不到" in admin.get("/superadmin/permissions/lookup/?q=nobody", headers=HX).content.decode()
    assert admin.get("/superadmin/permissions/lookup/?user=not-a-uuid", headers=HX).status_code == 200


def test_lookup_is_superadmin_only(demo):
    manager = login_as(Client(), demo["manager"])
    assert manager.get("/superadmin/permissions/lookup/?q=agent").status_code in (302, 403)
