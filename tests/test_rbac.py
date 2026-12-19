"""權限碼 × 部門範圍：一份註冊表，authorize() 和 scoped() 是唯一的判斷點。"""

import pytest
from django.http import Http404

from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.models import Permission, User
from backoffice.foundation.accounts.permissions import authorize, effective_codes, has_perm
from backoffice.foundation.accounts.scoping import scoped
from backoffice.foundation.accounts.services.registry_sync import sync_permissions
from backoffice.foundation.core import registry
from tests.conftest import make_role, make_staff

pytestmark = pytest.mark.django_db


def test_codes_are_synced_and_removed_codes_are_deprecated():
    sync_permissions()
    assert Permission.objects.filter(code="accounts.user.view", deprecated=False).exists()
    Permission.objects.create(code="old.thing.view", name="舊的")
    result = sync_permissions()
    assert result["deprecated"] == 1
    assert Permission.objects.get(code="old.thing.view").deprecated


def test_code_format_is_enforced():
    with pytest.raises(registry.RegistryError):
        registry.permission("bad-code", "壞的")


def test_effective_perms_follow_roles_and_cache_is_invalidated(depts):
    role = make_role("viewer", ["accounts.user.view"])
    user = make_staff("a@x.test", dept=depts["cs1"], roles=[role])
    assert has_perm(user, "accounts.user.view")
    assert not has_perm(user, "accounts.user.edit")
    role.permissions.add(Permission.objects.get(code="accounts.user.edit"))
    fresh = User.objects.get(pk=user.pk)  # 新的請求會拿到新的物件
    assert has_perm(fresh, "accounts.user.edit")
    fresh.roles.clear()
    assert effective_codes(User.objects.get(pk=user.pk)) == frozenset()


def test_identity_mismatch_codes_are_ignored(depts):
    # 後台角色被硬塞了超管碼：有效權限裡也不會出現
    role = make_role("sneaky", ["accounts.user.view", "accounts.role.edit"])
    user = make_staff("b@x.test", dept=depts["cs1"], roles=[role])
    assert "accounts.role.edit" not in effective_codes(user)


def test_superadmin_has_all_superadmin_codes_without_roles(db):
    sync_permissions()
    sa = User.objects.create_superuser("sa@x.test", "pw-123456789", name="SA")
    codes = effective_codes(sa)
    assert {"accounts.role.edit", "sysconfig.setting.edit", "accounts.audit.view"} <= codes
    assert "accounts.user.view" not in codes  # 後台碼不給超管


def test_inactive_user_has_nothing(depts):
    role = make_role("viewer", ["accounts.user.view"])
    user = make_staff("c@x.test", dept=depts["cs1"], roles=[role])
    user.is_active = False
    user.save()
    assert effective_codes(User.objects.get(pk=user.pk)) == frozenset()


@pytest.mark.parametrize(
    ("scope", "visible"),
    [
        ("own_dept", {"me", "peer1"}),
        ("dept_tree", {"me", "peer1"}),
        ("all", {"me", "peer1", "peer2", "boss"}),
    ],
)
def test_department_scope(depts, scope, visible):
    role = make_role(f"r-{scope}", ["accounts.user.view"], scope=scope)
    me = make_staff("me@x.test", dept=depts["cs1"], roles=[role])
    make_staff("peer1@x.test", dept=depts["cs1"])
    make_staff("peer2@x.test", dept=depts["cs2"])
    make_staff("boss@x.test", dept=depts["hq"])
    qs = scoped(me, User.objects.filter(kind="staff"), "accounts.user.view")
    assert {u.email.split("@")[0] for u in qs} == visible


def test_dept_tree_includes_children(depts):
    role = make_role("lead", ["accounts.user.view"], scope="dept_tree")
    lead = make_staff("lead@x.test", dept=depts["cs"], roles=[role])
    make_staff("a1@x.test", dept=depts["cs1"])
    make_staff("a2@x.test", dept=depts["cs2"])
    make_staff("boss@x.test", dept=depts["hq"])
    names = set(
        scoped(lead, User.objects.filter(kind="staff"), "accounts.user.view").values_list("email", flat=True)
    )
    assert names == {"lead@x.test", "a1@x.test", "a2@x.test"}


def test_authorize_403_without_code_and_404_out_of_scope(depts):
    role = make_role("editor", ["accounts.user.view", "accounts.user.edit"])
    me = make_staff("me@x.test", dept=depts["cs1"], roles=[role])
    other = make_staff("other@x.test", dept=depts["cs2"])
    nobody = make_staff("nobody@x.test", dept=depts["cs1"])
    with pytest.raises(MissingPermission) as exc:
        authorize(nobody, "accounts.user.edit")
    assert exc.value.code == "accounts.user.edit"
    with pytest.raises(Http404):  # 不在範圍內當作不存在
        authorize(me, "accounts.user.edit", other)
    authorize(me, "accounts.user.edit", nobody)  # 同部門：可以
