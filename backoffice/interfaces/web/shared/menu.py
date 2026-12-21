"""選單從 view 推出來：每個 view 宣告 required_perm 和 menu，沒權限就不出現；整組都沒權限就整組不出現。"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.urls import reverse

from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core import catalog
from backoffice.foundation.core.registry import MENU_GROUP_ORDER
from backoffice.platform.sysconfig.services import feature_enabled


@dataclass
class Entry:
    label: str
    url: str
    icon: str
    url_name: str
    active: bool = False


@dataclass
class Group:
    label: str
    entries: list[Entry] = field(default_factory=list)


def build(request, realm: str) -> list[Group]:
    user = request.user
    current = getattr(request.resolver_match, "view_name", "")
    items = []
    for page in catalog.pages():
        if page.realm != realm or page.menu is None or not page.url_name:
            continue
        if not has_perm(user, page.required_perm) or not feature_enabled(page.feature):
            continue
        items.append(page)
    groups: dict[str, Group] = {}
    for page in sorted(items, key=lambda p: (p.menu.order, p.menu.label)):
        group = groups.setdefault(page.menu.group, Group(page.menu.group))
        group.entries.append(
            Entry(
                page.menu.label,
                reverse(page.url_name),
                page.menu.icon,
                page.url_name,
                active=current == page.url_name,
            )
        )
    # 子頁（例如編輯、匯出）也要亮起所屬選單：沒有完全相同的 view 時，取網址前綴最長的那一項
    if not any(e.active for g in groups.values() for e in g.entries):
        # 入口首頁（例如 /console/）是所有網址的前綴，只在完全相同時才算，否則個人資料頁也會亮起儀表板
        candidates = [
            e
            for g in groups.values()
            for e in g.entries
            if request.path.startswith(e.url) and e.url.rstrip("/").count("/") > 1
        ]
        if candidates:
            max(candidates, key=lambda e: len(e.url)).active = True
    order = {g: i for i, g in enumerate(MENU_GROUP_ORDER)}
    return sorted(groups.values(), key=lambda g: order.get(g.label, len(order)))


def breadcrumb(realm_label: str, groups: list[Group]) -> list[str]:
    """頂列顯示的位置：入口名稱 › 選單分組 › 目前頁面。"""
    for group in groups:
        for entry in group.entries:
            if entry.active:
                return [realm_label, group.label, entry.label]
    return [realm_label]
