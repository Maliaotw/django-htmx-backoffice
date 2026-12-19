"""人員的寫入動作：包交易、寫稽核、清權限快取。web 與 API 都只呼叫這裡。"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from backoffice.foundation.core import audit, events

from ..models import Department, Role, User
from ..permissions import authorize

AUDITED = ["name", "email", "department", "is_active"]


def _check_roles(roles, kind: str) -> None:
    identity = {User.Kind.STAFF: "console", User.Kind.CUSTOMER: "portal"}.get(kind)
    for role in roles:
        if role.identity != identity:
            raise ValueError(f"角色「{role}」不能指派給這種帳號")


@transaction.atomic
def create_staff(
    actor, *, email: str, name: str, department: Department | None, roles=(), password: str | None = None
) -> User:
    authorize(actor, "accounts.user.edit")
    roles = list(roles)
    _check_roles(roles, User.Kind.STAFF)
    user = User.objects.create_user(
        email=email, password=password, name=name, department=department, kind=User.Kind.STAFF
    )
    if password is None:
        user.set_unusable_password()
        user.save(update_fields=["password"])
    user.roles.set(roles)
    audit.record(
        actor,
        "人員.建立",
        user,
        changes={
            **{k: [None, v] for k, v in audit.snapshot(user, AUDITED).items()},
            "roles": [[], sorted(r.name for r in roles)],
        },
    )
    events.publish("accounts.user_created", user_id=user.pk)
    return user


@transaction.atomic
def update_staff(
    actor, user: User, *, name: str, email: str, department: Department | None, roles=None
) -> User:
    authorize(actor, "accounts.user.edit", user)
    before = audit.snapshot(user, AUDITED)
    before_roles = sorted(user.roles.values_list("name", flat=True))
    user.name, user.email, user.department = name, email.lower(), department
    user.save()
    changes = audit.diff(before, audit.snapshot(user, AUDITED))
    if roles is not None:
        roles = list(roles)
        _check_roles(roles, user.kind)
        user.roles.set(roles)
        after_roles = sorted(r.name for r in roles)
        if after_roles != before_roles:
            changes["roles"] = [before_roles, after_roles]
            _notify_role_change(user, before_roles, after_roles)
    if changes:
        audit.record(
            actor, "人員.修改", user, changes=changes, category="permission" if "roles" in changes else "data"
        )
    return user


def _notify_role_change(user, before, after) -> None:
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    parts = []
    if added:
        parts.append("加入角色：" + "、".join(added))
    if removed:
        parts.append("移出角色：" + "、".join(removed))
    events.publish(
        "accounts.permissions_changed",
        user_ids=[user.pk],
        title="你的權限有變更",
        body="；".join(parts),
    )


@transaction.atomic
def set_active(actor, users, active: bool) -> dict:
    """批次啟用／停用。回傳成功筆數與失敗原因，給批次動作列顯示。"""
    ok, failed = 0, []
    for user in users:
        try:
            authorize(actor, "accounts.user.edit", user)
            if user.pk == actor.pk and not active:
                raise ValueError("不能停用自己")
        except Exception as exc:  # 逐筆收集原因
            failed.append((str(user), str(exc) or "沒有權限"))
            continue
        if user.is_active != active:
            user.is_active = active
            user.save(update_fields=["is_active"])
            audit.record(
                actor,
                "人員.啟用" if active else "人員.停用",
                user,
                changes={"is_active": [not active, active]},
            )
        ok += 1
    return {"ok": ok, "failed": failed}


def touch_login(user) -> None:
    User.objects.filter(pk=user.pk).update(last_login=timezone.now())


def assignable_roles(kind=User.Kind.STAFF):
    identity = "portal" if kind == User.Kind.CUSTOMER else "console"
    return Role.objects.filter(identity=identity)
