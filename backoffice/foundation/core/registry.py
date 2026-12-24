"""各種註冊表。業務 app 在自己的 registry.py 宣告，平台負責執行和畫面。

這裡只放「宣告」的資料結構與收集；同步進資料庫、套用權限等由 accounts、sysconfig 等模組負責。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

PERM_CODE_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")

# 身分：一個權限碼只屬於一種身分，前台角色勾不到後台的碼，一般角色勾不到超管的碼。
PORTAL = "portal"
CONSOLE = "console"
SUPERADMIN = "superadmin"
IDENTITIES = {PORTAL: "前台", CONSOLE: "後台", SUPERADMIN: "超級管理員"}

# view 宣告的特殊值：不需要權限碼。必須明寫，system check 才放行。
PUBLIC = "__public__"
LOGIN = "__login__"


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class PermissionDef:
    code: str
    name: str
    identity: str = CONSOLE
    sensitive: bool = False
    description: str = ""
    app_label: str = ""

    @property
    def category(self) -> str:
        return self.code.split(".")[0]

    @property
    def feature(self) -> str:
        return self.code.split(".")[1]

    @property
    def action(self) -> str:
        return self.code.split(".")[2]


@dataclass(frozen=True)
class SettingDef:
    key: str
    label: str
    type: str  # str / int / bool / decimal / choice / text
    default: Any
    group: str = "一般"
    help: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    min_value: int | None = None
    max_value: int | None = None
    app_label: str = ""


@dataclass(frozen=True)
class NotificationTypeDef:
    key: str
    label: str
    default_channels: tuple[str, ...] = ("site",)
    app_label: str = ""
    audiences: tuple[str, ...] = (CONSOLE,)  # 哪些身分會收到；個人偏好頁只列自己會收到的
    requires: tuple[str, ...] = ()  # 有其中任一個權限碼才可能收到；偏好頁不列沒機會收到的


@dataclass(frozen=True)
class ScopeRule:
    """資料範圍規則：哪個欄位是負責部門、哪個是建立者或收件人。"""

    model_label: str
    department_field: str | None = None
    owner_field: str | None = None


@dataclass(frozen=True)
class MenuItem:
    """宣告在 view 上：選單從 view 推出來，不另外維護。"""

    group: str
    label: str
    icon: str = "dot"
    order: int = 100


MENU_GROUP_ORDER = ["首頁", "訂單", "售後", "庫存", "客戶", "價格", "報表", "平台", "設定"]


@dataclass(frozen=True)
class OutboxEventDef:
    """會寫進 outbox、可以用 webhook 對外送的事件。

    payload 只放編號與少數欄位（瘦事件），細節由接收端用 API 查。
    """

    key: str
    label: str
    app_label: str


@dataclass
class _Registry:
    permissions: dict[str, PermissionDef] = field(default_factory=dict)
    settings: dict[str, SettingDef] = field(default_factory=dict)
    notification_types: dict[str, NotificationTypeDef] = field(default_factory=dict)
    scope_rules: dict[str, ScopeRule] = field(default_factory=dict)
    outbox_events: dict[str, OutboxEventDef] = field(default_factory=dict)


_registry = _Registry()


def _app_label_of(module: str | None) -> str:
    if not module:
        return ""
    parts = module.split(".")
    return parts[-2] if parts[-1] == "registry" and len(parts) >= 2 else parts[-1]


def permission(
    code: str,
    name: str,
    *,
    identity: str = CONSOLE,
    sensitive: bool = False,
    description: str = "",
    module: str | None = None,
) -> PermissionDef:
    if not PERM_CODE_RE.match(code):
        raise RegistryError(f"權限碼格式要是「分類.功能.動作」：{code!r}")
    if identity not in IDENTITIES:
        raise RegistryError(f"未知的身分 {identity!r}")
    existing = _registry.permissions.get(code)
    perm = PermissionDef(code, name, identity, sensitive, description, _app_label_of(module))
    if existing and existing != perm:
        raise RegistryError(f"權限碼重複宣告：{code}")
    _registry.permissions[code] = perm
    return perm


def setting(
    key: str,
    label: str,
    *,
    type: str,
    default: Any,
    group: str = "一般",
    help: str = "",
    choices: tuple[tuple[str, str], ...] = (),
    min_value: int | None = None,
    max_value: int | None = None,
    module: str | None = None,
) -> SettingDef:
    if type not in {"str", "int", "bool", "decimal", "choice", "text"}:
        raise RegistryError(f"不支援的設定型別 {type!r}")
    if type == "choice" and not choices:
        raise RegistryError(f"choice 型別要給 choices：{key}")
    definition = SettingDef(
        key,
        label,
        type,
        default,
        group,
        help,
        tuple(choices),
        min_value,
        max_value,
        _app_label_of(module),
    )
    existing = _registry.settings.get(key)
    if existing and existing != definition:
        raise RegistryError(f"設定鍵重複宣告：{key}")
    _registry.settings[key] = definition
    return definition


def notification_type(
    key: str,
    label: str,
    *,
    default_channels: tuple[str, ...] = ("site",),
    audiences: tuple[str, ...] = (CONSOLE,),
    requires: tuple[str, ...] = (),
    module: str | None = None,
) -> NotificationTypeDef:
    if any(a not in IDENTITIES for a in audiences):
        raise RegistryError(f"未知的身分：{audiences!r}")
    definition = NotificationTypeDef(
        key, label, tuple(default_channels), _app_label_of(module), tuple(audiences), tuple(requires)
    )
    _registry.notification_types[key] = definition
    return definition


def outbox_event(key: str, label: str, *, module: str | None = None) -> OutboxEventDef:
    definition = OutboxEventDef(key, label, _app_label_of(module))
    _registry.outbox_events[key] = definition
    return definition


def outbox_events() -> dict[str, OutboxEventDef]:
    return dict(_registry.outbox_events)


def scope_rule(
    model_label: str, *, department_field: str | None = None, owner_field: str | None = None
) -> ScopeRule:
    rule = ScopeRule(model_label.lower(), department_field, owner_field)
    _registry.scope_rules[rule.model_label] = rule
    return rule


def permissions() -> dict[str, PermissionDef]:
    return dict(_registry.permissions)


def settings_defs() -> dict[str, SettingDef]:
    return dict(_registry.settings)


def notification_types(identity: str | None = None) -> dict[str, NotificationTypeDef]:
    """identity 給了就只回這個身分會收到的類型。"""
    return {
        k: d for k, d in _registry.notification_types.items() if identity is None or identity in d.audiences
    }


def scope_rules() -> dict[str, ScopeRule]:
    return dict(_registry.scope_rules)


def unregister(*, permissions: tuple[str, ...] = (), settings: tuple[str, ...] = ()) -> None:
    """測試用：移除宣告。"""
    for code in permissions:
        _registry.permissions.pop(code, None)
    for key in settings:
        _registry.settings.pop(key, None)
