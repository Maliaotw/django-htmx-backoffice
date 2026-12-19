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
