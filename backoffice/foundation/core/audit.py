"""稽核：service 層寫入時呼叫，記誰、何時、改了哪些欄位（前後值）。"""

from __future__ import annotations

import datetime
import decimal
import uuid
from collections.abc import Iterable
from typing import Any

from django.db import models

from . import context
from .models import AuditLog


def _plain(value: Any) -> Any:
    if isinstance(value, models.Model):
        return str(value.pk)
    if isinstance(value, uuid.UUID | decimal.Decimal):
        return str(value)
    if isinstance(value, datetime.datetime | datetime.date):
        return value.isoformat()
    if isinstance(value, list | tuple | set):
        return [_plain(v) for v in value]
    return value


def snapshot(obj: models.Model, fields: Iterable[str]) -> dict[str, Any]:
    data = {}
    for name in fields:
        field = obj._meta.get_field(name)
        attname = getattr(field, "attname", name)
        data[name] = _plain(getattr(obj, attname))
    return data


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[Any]]:
    """{欄位: [前值, 後值]}，只列有變的。"""
    keys = before.keys() | after.keys()
    return {
        k: [_plain(before.get(k)), _plain(after.get(k))]
        for k in sorted(keys)
        if _plain(before.get(k)) != _plain(after.get(k))
    }


def record(
    actor,
    action: str,
    target: models.Model | None = None,
    *,
    changes: dict | None = None,
    category: str = "data",
    reason: str = "",
    target_repr: str | None = None,
) -> AuditLog:
    ctx = context.current()
    actor_obj = actor if getattr(actor, "pk", None) else None
    return AuditLog.objects.create(
        actor=actor_obj,
        actor_label=str(actor) if actor_obj else "系統",
        category=category,
        action=action,
        target_type=target._meta.label_lower if target is not None else "",
        target_id=str(target.pk) if target is not None else "",
        target_repr=(target_repr if target_repr is not None else str(target or ""))[:200],
        changes=changes or {},
        reason=reason,
        channel=ctx.channel,
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
