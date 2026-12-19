"""資源目錄：啟動時從 URL 設定收集「哪個權限碼開啟了哪些頁面與選單」。

權限矩陣畫面、permissions.lock 快照和 system check 都讀這份目錄。
"""

from __future__ import annotations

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


def _ours(view) -> bool:
    module = getattr(view, "__module__", "") or ""
    return any(module.startswith(pfx) for pfx in settings.BACKOFFICE_VIEW_MODULES)


@cache
def pages() -> tuple[PageResource, ...]:
    found = []
    for route, namespaces, pattern in _walk(get_resolver().url_patterns):
        view = _view_object(pattern.callback)
        if not _ours(view):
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
            )
        )
    return tuple(found)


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
        }
    return out


def clear_cache() -> None:
    pages.cache_clear()
