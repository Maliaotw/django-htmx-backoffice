"""系統設定：型別驗證、快取、改值寫稽核。讀取用 get()，寫入只有超管（sysconfig.setting.edit）。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from backoffice.foundation.accounts.permissions import authorize
from backoffice.foundation.core import audit, registry

from .models import Setting

CACHE_KEY = "bo:sysconfig"


class InvalidSetting(ValueError):
    pass


def _definition(key: str) -> registry.SettingDef:
    try:
        return registry.settings_defs()[key]
    except KeyError as exc:
        raise KeyError(f"沒有宣告的設定鍵：{key}") from exc


def coerce(definition: registry.SettingDef, raw: Any) -> Any:
    """把表單或 JSON 來的值轉成宣告的型別，不合就丟 InvalidSetting（訊息給人看）。"""
    t = definition.type
    try:
        if t == "bool":
            if isinstance(raw, bool):
                return raw
            return str(raw).lower() in {"1", "true", "on", "yes"}
        if t == "int":
            value = int(raw)
            if definition.min_value is not None and value < definition.min_value:
                raise InvalidSetting(f"不能小於 {definition.min_value}")
            if definition.max_value is not None and value > definition.max_value:
                raise InvalidSetting(f"不能大於 {definition.max_value}")
            return value
        if t == "decimal":
            return str(Decimal(str(raw)))
        if t == "choice":
            allowed = {c[0] for c in definition.choices}
            if raw not in allowed:
                raise InvalidSetting("不是可選的值")
            return raw
        value = str(raw).strip()
        if t == "str" and not value:
            raise InvalidSetting("必填")
        return value
    except (TypeError, ValueError, InvalidOperation) as exc:
        if isinstance(exc, InvalidSetting):
            raise
        raise InvalidSetting("格式不正確") from exc


def _stored() -> dict[str, Any]:
    data = cache.get(CACHE_KEY)
    if data is None:
        data = dict(Setting.objects.values_list("key", "value"))
        cache.set(CACHE_KEY, data, 300)
    return data


def get(key: str) -> Any:
    definition = _definition(key)
    return _stored().get(key, definition.default)


def grouped() -> list[tuple[str, list[tuple[registry.SettingDef, Any]]]]:
    groups: dict[str, list] = {}
    for definition in registry.settings_defs().values():
        groups.setdefault(definition.group, []).append((definition, get(definition.key)))
    return [(g, sorted(items, key=lambda x: x[0].key)) for g, items in groups.items()]


@transaction.atomic
def set_many(actor, values: dict[str, Any]) -> dict[str, list]:
    """一次存一個群組。回傳有改到的 {key: [前值, 後值]}；驗證失敗丟 InvalidSetting（帶 key）。"""
    authorize(actor, "sysconfig.setting.edit")
    errors: dict[str, str] = {}
    cleaned: dict[str, Any] = {}
    for key, raw in values.items():
        try:
            cleaned[key] = coerce(_definition(key), raw)
        except InvalidSetting as exc:
            errors[key] = str(exc)
    if errors:
        err = InvalidSetting("設定值不正確")
        err.errors = errors
        raise err
    changes = {}
    for key, value in cleaned.items():
        before = get(key)
        if before == value:
            continue
        Setting.objects.update_or_create(
            key=key, defaults={"value": value, "updated_by": actor, "updated_at": timezone.now()}
        )
        changes[key] = [before, value]
    if changes:
        audit.record(
            actor, "系統設定.修改", None, category="setting", changes=changes, target_repr="系統設定"
        )
        cache.delete(CACHE_KEY)
        transaction.on_commit(lambda: cache.delete(CACHE_KEY))
    return changes


def feature_enabled(name: str | None) -> bool:
    """view／ViewSet 宣告的 feature 是否開著；沒宣告就當開著。"""
    if not name:
        return True
    return bool(get(f"features.{name}"))
