"""權限矩陣：角色 × 權限碼。一次送出整批差異，必填原因，寫稽核、清快取、通知受影響的人。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from django.db import transaction

from backoffice.foundation.core import audit, events

from ..models import Permission, Role, User
from ..permissions import authorize, invalidate


class StaleMatrix(Exception):
    """別人先存過：回 412，請重新載入。"""


@dataclass(frozen=True)
class Change:
    role_id: str
    code: str
    grant: bool  # True 新增、False 移除


def matrix_version() -> str:
    rows = Role.permissions.through.objects.order_by("role_id", "permission_id").values_list(
        "role_id", "permission_id"
    )
    digest = hashlib.sha256()
    for role_id, code in rows:
        digest.update(f"{role_id}:{code};".encode())
    digest.update(str(Role.objects.count()).encode())
    return digest.hexdigest()[:16]


def preview(changes: list[Change]) -> dict:
    """儲存前的差異：新增幾格、移除幾格、影響哪些人。"""
    role_ids = {c.role_id for c in changes}
    users = User.objects.filter(roles__in=role_ids, is_active=True).distinct()
    return {
        "added": sum(1 for c in changes if c.grant),
        "removed": sum(1 for c in changes if not c.grant),
        "users": list(users),
    }


def _validate(role: Role, perm: Permission) -> None:
    if perm.identity != role.identity:
        raise ValueError(f"{perm.code} 不能放進{role.get_identity_display()}角色「{role}」")
    if perm.deprecated:
        raise ValueError(f"{perm.code} 已停用")


@transaction.atomic
def apply_matrix(actor, changes: list[Change], *, reason: str, version: str) -> dict:
    authorize(actor, "accounts.role.edit")
    if not reason.strip():
        raise ValueError("請填變更原因")
    # 鎖住角色表，避免兩人同時存
    list(Role.objects.select_for_update().order_by("pk").values_list("pk", flat=True))
    if version != matrix_version():
        raise StaleMatrix
    roles = {str(r.pk): r for r in Role.objects.filter(pk__in={c.role_id for c in changes})}
    perms = {p.code: p for p in Permission.objects.filter(code__in={c.code for c in changes})}
    affected: set = set()
    by_role: dict[str, dict[str, list[str]]] = {}
    for c in changes:
        role, perm = roles.get(c.role_id), perms.get(c.code)
        if role is None or perm is None:
            raise ValueError("角色或權限碼不存在")
        _validate(role, perm)
        if c.grant:
            role.permissions.add(perm)
        else:
            role.permissions.remove(perm)
        entry = by_role.setdefault(c.role_id, {"added": [], "removed": []})
        entry["added" if c.grant else "removed"].append(c.code)
    for role_id, entry in by_role.items():
        role = roles[role_id]
        audit.record(
            actor,
            "角色.權限碼變更",
            role,
            category="permission",
            reason=reason,
            changes={"added": sorted(entry["added"]), "removed": sorted(entry["removed"])},
        )
        ids = list(role.users.values_list("pk", flat=True))
        affected.update(ids)
    invalidate(affected)
    if affected:
        events.publish(
            "accounts.permissions_changed",
            user_ids=list(affected),
            title="你的權限有變更",
            body=f"原因：{reason}",
        )
    return {"roles": len(by_role), "users": len(affected)}


@transaction.atomic
def create_role(actor, *, name: str, key: str, identity: str, scope: str, description: str = "") -> Role:
    authorize(actor, "accounts.role.edit")
    role = Role.objects.create(name=name, key=key, identity=identity, scope=scope, description=description)
    audit.record(
        actor,
        "角色.建立",
        role,
        category="permission",
        changes={"identity": [None, identity], "scope": [None, scope]},
    )
    return role
