from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from backoffice.foundation.accounts.permissions import has_perm
from backoffice.interfaces.web.shared.htmx import querystring

register = template.Library()


@register.filter
def can(user, code: str) -> bool:
    """{% if request.user|can:"aftersales.ticket.approve" %} …；模板裡不寫角色名稱。"""
    return has_perm(user, code)


@register.simple_tag(takes_context=True)
def qs(context, **updates):
    """保留目前的篩選，只改指定參數：{% qs page=2 %}、{% qs sort="-name" %}。"""
    return querystring(context.get("base_query", ""), **updates)


@register.simple_tag(takes_context=True)
def sort_link(context, key: str) -> str:
    current = context.get("sort", "")
    nxt = f"-{key}" if current == key else key
    return querystring(context.get("base_query", ""), sort=nxt)


@register.simple_tag(takes_context=True)
def aria_sort(context, key: str) -> str:
    current = context.get("sort", "")
    if current == key:
        return "ascending"
    if current == f"-{key}":
        return "descending"
    return "none"


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def json_attr(value) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


@register.simple_tag
def icon(name: str, cls: str = "size-4"):
    """極簡的內嵌 SVG 圖示（避免依賴外部字型或 CDN）。"""
    paths = ICONS.get(name, ICONS["dot"])
    return format_html(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" '
        'class="{}" aria-hidden="true">{}</svg>',
        cls,
        paths,
    )


ICONS = {
    "dot": mark_safe('<circle cx="12" cy="12" r="3"/>'),
    "home": mark_safe('<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/>'),
    "tasks": mark_safe('<path d="M4 6h16M4 12h16M4 18h10"/>'),
    "bell": mark_safe('<path d="M6 8a6 6 0 1 1 12 0c0 7 3 8 3 8H3s3-1 3-8"/><path d="M10 21h4"/>'),
    "users": mark_safe(
        '<circle cx="9" cy="8" r="4"/><path d="M2 21a7 7 0 0 1 14 0"/>'
        '<path d="M17 4a4 4 0 0 1 0 8M22 21a7 7 0 0 0-4-6"/>'
    ),
    "settings": mark_safe(
        '<circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1.2l2-1.6'
        "-2-3.4-2.4 1a7 7 0 0 0-2-1.2L14 3h-4l-.5 2.6a7 7 0 0 0-2 1.2l-2.4-1"
        "-2 3.4 2 1.6A7 7 0 0 0 5 12a7 7 0 0 0 .1 1.2l-2 1.6 2 3.4 2.4-1a7 7"
        " 0 0 0 2 1.2L10 21h4l.5-2.6a7 7 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6A7 7 0"
        ' 0 0 19 12z"/>'
    ),
    "shield": mark_safe('<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>'),
    "grid": mark_safe(
        '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" '
        'height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" '
        'y="14" width="7" height="7"/>'
    ),
    "log": mark_safe('<path d="M6 3h9l3 3v15H6z"/><path d="M9 10h6M9 14h6M9 18h4"/>'),
    "box": mark_safe('<path d="M3 7l9-4 9 4-9 4z"/><path d="M3 7v10l9 4 9-4V7"/>'),
    "x": mark_safe('<path d="M6 6l12 12M18 6L6 18"/>'),
    "menu": mark_safe('<path d="M4 6h16M4 12h16M4 18h16"/>'),
    "check": mark_safe('<path d="M5 12l5 5 9-10"/>'),
    "sun": mark_safe(
        '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2'
        'M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5"/>'
    ),
    "logout": mark_safe('<path d="M15 4h4v16h-4"/><path d="M10 8l-4 4 4 4M6 12h10"/>'),
    "building": mark_safe(
        '<path d="M4 21V5l8-2v18M12 9h8v12"/><path d="M8 8v0M8 12v0M8 16v0M16 13v0M16 17v0"/>'
    ),
}


TASK_TONES = {
    "queued": "neutral",
    "running": "info",
    "succeeded": "success",
    "failed": "error",
    "cancelled": "neutral",
}


@register.filter
def task_tone(status: str) -> str:
    return TASK_TONES.get(status, "neutral")
