"""有效權限：角色的碼聯集，快取在 cache（正式環境是 Redis），角色或部門一改就失效。

authorize() 是唯一的寫入前檢查：碼和資料範圍一起判斷。畫面與 API 都只呼叫 service，
service 開頭呼叫 authorize()，所以同一個人從哪裡做都一樣。
"""

from __future__ import annotations

from collections.abc import Iterable

from django.core.cache import cache
from django.http import Http404

from backoffice.foundation.core import registry

from .exceptions import DemoReadOnly, MissingPermission

CACHE_PREFIX = "bo:perms:"
CACHE_TTL = 60 * 60
SCOPE_RANK = {"own_dept": 0, "dept_tree": 1, "all": 2}

# 公開示範站唯讀的碼：改了會影響每一位訪客的全站設定（settings.DEMO_READONLY 開著才擋）
DEMO_READONLY_CODES = frozenset(
    {"sysconfig.setting.edit", "accounts.role.edit", "accounts.user.edit", "webhooks.endpoint.manage"}
)


def _cache_key(user_id) -> str:
    return f"{CACHE_PREFIX}{user_id}"


def _compute(user) -> dict[str, str]:
    """{權限碼: 最寬的資料範圍}。超管不吃一般 RBAC，擁有所有超管身分的碼。"""
    from .models import Permission, Role

    if not user.is_active:
        return {}
    if user.is_superadmin:
        codes = Permission.objects.filter(identity=registry.SUPERADMIN, deprecated=False)
        return {c: "all" for c in codes.values_list("code", flat=True)}
    result: dict[str, str] = {}
    rows = Role.permissions.through.objects.filter(
        role__users=user,
        role__identity=user.identity,
        permission__identity=user.identity,
        permission__deprecated=False,
    ).values_list("permission_id", "role__scope")
    for code, scope in rows:
        previous = result.get(code)
        if previous is None or SCOPE_RANK[scope] > SCOPE_RANK[previous]:
            result[code] = scope
    return result


def grants(user) -> dict[str, str]:
    if not getattr(user, "is_authenticated", False):
        return {}
    cached = getattr(user, "_bo_grants", None)
    if cached is not None:
        return cached
    key = _cache_key(user.pk)
    data = cache.get(key)
    if data is None:
        data = _compute(user)
        cache.set(key, data, CACHE_TTL)
    scopes = getattr(user, "_bo_token_scopes", None)
    if scopes is not None:
        # 用權杖呼叫 API：有效權限 = 角色的碼 ∩ 權杖 scope，權杖永遠不會比人大
        from fnmatch import fnmatchcase

        data = {c: s for c, s in data.items() if any(fnmatchcase(c, p) for p in scopes)}
    user._bo_grants = data
    return data


def effective_codes(user) -> frozenset[str]:
    return frozenset(grants(user))


def has_perm(user, code: str) -> bool:
    if code == registry.PUBLIC:
        return True
    if code == registry.LOGIN:
        return bool(getattr(user, "is_authenticated", False))
    return code in grants(user)


def scope_for(user, code: str) -> str | None:
    return grants(user).get(code)


def demo_readonly() -> bool:
    from django.conf import settings

    return bool(getattr(settings, "DEMO_READONLY", False))


def authorize(user, code: str, obj=None) -> None:
    """沒碼 → 403（MissingPermission）；示範站唯讀的碼 → 403（DemoReadOnly）；
    有碼但物件不在範圍內 → 404，不讓人猜出它存在。"""
    if not has_perm(user, code):
        raise MissingPermission(code)
    if code in DEMO_READONLY_CODES and demo_readonly():
        raise DemoReadOnly(code)
    if obj is not None:
        from .scoping import scoped

        model = type(obj)
        if not scoped(user, model._default_manager.filter(pk=obj.pk), code).exists():
            raise Http404


def explain(user) -> list[dict]:
    """這個人的每個有效權限碼，各自從哪些角色來、範圍多大。權限矩陣的「查使用者」用。

    跟 grants() 用同一套規則（角色身分要跟帳號一致、停用的碼不算），所以畫面寫的就是實際生效的。
    """
    from .models import Permission, Role

    if not user.is_active:
        return []
    if user.is_superadmin:
        codes = Permission.objects.filter(identity=registry.SUPERADMIN, deprecated=False)
        return [
            {"perm": p, "scope": "all", "sources": [("超級管理員身分", "all")]}
            for p in codes.order_by("code")
        ]
    rows: dict[str, dict] = {}
    roles = Role.objects.filter(users=user, identity=user.identity).prefetch_related("permissions")
    for role in roles:
        for perm in role.permissions.all():
            if perm.identity != user.identity or perm.deprecated:
                continue
            row = rows.setdefault(perm.code, {"perm": perm, "scope": role.scope, "sources": []})
            row["sources"].append((role.name, role.scope))
            if SCOPE_RANK[role.scope] > SCOPE_RANK[row["scope"]]:
                row["scope"] = role.scope
    return [rows[c] for c in sorted(rows)]


def invalidate(user_ids: Iterable) -> None:
    keys = [_cache_key(uid) for uid in user_ids]
    if keys:
        cache.delete_many(keys)
