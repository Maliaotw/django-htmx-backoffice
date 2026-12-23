"""資源目錄：啟動時從 URL 設定收集「哪個權限碼開啟了哪些頁面與選單」。

權限矩陣畫面、permissions.lock 快照和 system check 都讀這份目錄。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache

from django.conf import settings
from django.urls import URLPattern, URLResolver, get_resolver

from . import registry

REALMS = {"portal": registry.PORTAL, "console": registry.CONSOLE, "superadmin": registry.SUPERADMIN}


@dataclass(frozen=True)
class PageResource:
    realm: str
    route: str
    url_name: str
    view_path: str
    required_perm: str | None
    menu: registry.MenuItem | None
    feature: str | None = None

    @property
    def kind(self) -> str:
        return "選單頁" if self.menu else "頁面"


def _view_object(callback):
    return getattr(callback, "view_class", None) or callback


def _walk(patterns, prefix="", namespaces=()):
    for p in patterns:
        if isinstance(p, URLResolver):
            ns = (*namespaces, p.namespace) if p.namespace else namespaces
            yield from _walk(p.url_patterns, prefix + str(p.pattern), ns)
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern), namespaces, p


walk_urls = _walk  # 給 system check 用：走過所有網址（路徑、namespace、URLPattern）

API_MODULE = "backoffice.interfaces.api"


def _ours(view) -> bool:
    module = getattr(view, "__module__", "") or ""
    return any(module.startswith(pfx) for pfx in settings.BACKOFFICE_VIEW_MODULES)


def _is_api(view) -> bool:
    return (getattr(view, "__module__", "") or "").startswith(API_MODULE)


@cache
def pages() -> tuple[PageResource, ...]:
    found = []
    for route, namespaces, pattern in _walk(get_resolver().url_patterns):
        view = _view_object(pattern.callback)
        if not _ours(view) or _is_api(getattr(pattern.callback, "cls", view)):
            continue
        realm = next((REALMS[n] for n in namespaces if n in REALMS), "")
        name = ":".join([*namespaces, pattern.name]) if pattern.name else ""
        found.append(
            PageResource(
                realm=realm,
                route="/" + route.replace("^", "").replace("$", ""),
                url_name=name,
                view_path=f"{view.__module__}.{getattr(view, '__qualname__', view)}",
                required_perm=getattr(view, "required_perm", None),
                menu=getattr(view, "menu", None),
                feature=getattr(view, "feature", None),
            )
        )
    return tuple(found)


@dataclass(frozen=True)
class ApiEndpoint:
    method: str
    route: str
    action: str
    view_path: str
    required_perm: str | None
    audience: str = "staff"  # "portal"：前台 API，只收顧客帳號、用前台的權限碼
    feature: str | None = None


def _clean_route(route: str) -> str:
    route = route.replace("^", "").replace("$", "")
    route = re.sub(r"\(\?P<(\w+)>[^)]*\)", r"{\1}", route)
    route = re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", route)
    return "/" + route


@cache
def api_endpoints() -> tuple[ApiEndpoint, ...]:
    """每支 API 端點（方法加路徑）和它宣告的權限碼。DRF 的 ViewSet 在 required_perms 寫 action → 碼。"""
    found = []
    for route, _namespaces, pattern in _walk(get_resolver().url_patterns):
        callback = pattern.callback
        view = getattr(callback, "cls", None) or getattr(callback, "view_class", None)
        if view is None or not _is_api(view) or not hasattr(view, "required_perms"):
            continue
        perms = view.required_perms
        actions = getattr(callback, "actions", None)
        if actions is None:
            actions = {m: m for m in ("get", "post", "patch", "put", "delete") if hasattr(view, m)}
        for method, action in actions.items():
            code = perms if isinstance(perms, str) or perms is None else perms.get(action)
            found.append(
                ApiEndpoint(
                    method.upper(),
                    _clean_route(route),
                    action,
                    f"{view.__module__}.{view.__qualname__}",
                    code,
                    getattr(view, "audience", "staff"),
                    getattr(view, "feature", None),
                )
            )
    return tuple(sorted(found, key=lambda e: (e.route, e.method)))


def pages_for_perm(code: str) -> list[PageResource]:
    return [p for p in pages() if p.required_perm == code]


def resources_by_perm() -> dict[str, dict]:
    """permissions.lock 的內容：每個碼開啟的頁面、選單與系統設定群組。"""
    from . import registry as reg  # 避免循環

    out: dict[str, dict] = {}
    for code, perm in sorted(reg.permissions().items()):
        out[code] = {
            "name": perm.name,
            "identity": perm.identity,
            "sensitive": perm.sensitive,
            "pages": sorted(
                f"{p.realm} {p.route}" + (f" [選單 {p.menu.group}/{p.menu.label}]" if p.menu else "")
                for p in pages_for_perm(code)
            ),
            "api": sorted(f"{e.method} {e.route}" for e in api_endpoints() if e.required_perm == code),
        }
    return out


def clear_cache() -> None:
    pages.cache_clear()
    api_endpoints.cache_clear()
    menu_of_perm.cache_clear()


# ---------- 權限碼對應到選單 ----------
# 「我的權限」、角色頁、權限矩陣都依左側選單分組，讓人看得出每個碼管的是哪個選單。
# 對應的順序：碼直接開啟的選單頁 → 碼開啟的頁面所在的同一組網址（例如報表底下的 AI 準確率屬於「報表中心」）
# → 同一功能（前兩段相同）的其他碼開啟的選單 → 同一大類的選單群組 → 「其他」。

OTHER_GROUP = "其他"
PORTAL_GROUP = "顧客前台"


def _menu_pages() -> list[PageResource]:
    return [p for p in pages() if p.menu]


def _namespace(page: PageResource) -> str:
    """「console:reports:index」→「console:reports」。只有一段（整個後台）時太寬，不拿來比。"""
    namespace = page.url_name.rsplit(":", 1)[0] if ":" in page.url_name else ""
    return namespace if ":" in namespace else ""


def _menus_of_page(page: PageResource) -> list[PageResource]:
    if page.menu:
        return [page]
    namespace = _namespace(page)
    return [m for m in _menu_pages() if namespace and _namespace(m) == namespace]


def _menus_of_code(code: str) -> list[PageResource]:
    found: list[PageResource] = []
    for page in pages_for_perm(code):
        found += [m for m in _menus_of_page(page) if m not in found]
    return found


@cache
def menu_of_perm(code: str) -> tuple[str, tuple[str, ...]]:
    """(選單群組, 選單項目名稱們)。找不到選單時項目是空的，群組是「其他」或推得出的群組。"""
    perm = registry.permissions().get(code)
    if perm and perm.identity == registry.PORTAL:
        return PORTAL_GROUP, ()
    menus = _menus_of_code(code)
    parts = code.split(".")
    if not menus and len(parts) >= 2:
        feature = ".".join(parts[:2]) + "."
        for other in registry.permissions():
            if other.startswith(feature) and other != code:
                menus += [m for m in _menus_of_code(other) if m not in menus]
    if menus:
        group = menus[0].menu.group
        labels = tuple(
            m.menu.label for m in sorted(menus, key=lambda m: m.menu.order) if m.menu.group == group
        )
        return group, labels
    # 網址就叫這個大類的選單（例如 tasks → 任務中心）
    named = [m for m in _menu_pages() if _namespace(m).rsplit(":", 1)[-1] == parts[0]]
    if named:
        return named[0].menu.group, tuple(m.menu.label for m in named)
    category = parts[0] + "."
    for other in sorted(registry.permissions()):
        if other.startswith(category):
            other_menus = _menus_of_code(other)
            if other_menus:
                return other_menus[0].menu.group, ()
    return OTHER_GROUP, ()


def group_by_menu(items, code=lambda item: item.code) -> list[tuple[str, list[tuple[tuple[str, ...], list]]]]:
    """依選單分組：[(群組, [(選單項目們, [item, …]), …]), …]。群組照左側選單的順序，「其他」放最後。"""
    order = {g: i for i, g in enumerate([*registry.MENU_GROUP_ORDER, PORTAL_GROUP])}
    item_order = {m.menu.label: m.menu.order for m in _menu_pages()}
    sections: dict[str, dict[tuple[str, ...], list]] = {}
    for item in sorted(items, key=code):
        group, labels = menu_of_perm(code(item))
        sections.setdefault(group, {}).setdefault(labels, []).append(item)
    out = []
    for group, subs in sorted(sections.items(), key=lambda kv: (kv[0] == OTHER_GROUP, order.get(kv[0], 99))):
        # 選單項目有重疊的併成一組（例如「工單收件匣」和「工單收件匣、退換貨進度」）
        merged: list[tuple[set[str], list]] = []
        for labels, members in subs.items():
            hit = next((m for m in merged if labels and m[0] & set(labels)), None)
            if hit:
                hit[0].update(labels)
                hit[1].extend(members)
            else:
                merged.append((set(labels), list(members)))
        rows = [
            (tuple(sorted(labels, key=lambda label: item_order.get(label, 999))), sorted(members, key=code))
            for labels, members in merged
        ]
        rows.sort(key=lambda kv: (not kv[0], [item_order.get(label, 999) for label in kv[0]]))
        out.append((group, rows))
    return out
