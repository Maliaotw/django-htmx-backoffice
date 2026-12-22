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
def num(value):
    """表格裡的整數加千分位（5662 → 5,662）；其他值原樣顯示。CSV 匯出不經過這裡，仍是原始數字。"""
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value:,}"
    return value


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
    "collapse": mark_safe('<path d="M11 17l-5-5 5-5M18 17l-5-5 5-5"/>'),
    "dot": mark_safe('<circle cx="12" cy="12" r="3"/>'),
    "search": mark_safe('<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>'),
    "alert": mark_safe('<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18h.01"/>'),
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
    "refresh": mark_safe(
        '<path d="M20 11a8 8 0 0 0-14.9-3M4 4v4h4"/><path d="M4 13a8 8 0 0 0 14.9 3M20 20v-4h-4"/>'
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
    "cart": mark_safe(
        '<path d="M3 4h2l2.4 11h10.2L20 7H6.2"/>'
        '<circle cx="9" cy="19" r="1.5"/><circle cx="17" cy="19" r="1.5"/>'
    ),
    "inbox": mark_safe('<path d="M3 13h5l1.5 3h5l1.5-3h5"/><path d="M5 5h14l2 8v6H3v-6z"/>'),
    "tag": mark_safe('<path d="M3 12V4h8l10 10-8 8z"/><circle cx="7.5" cy="7.5" r="1.5"/>'),
    "chart": mark_safe('<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>'),
    "help": mark_safe(
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6v.6M12 17h.01"/>'
    ),
    "upload": mark_safe('<path d="M12 16V4M7 9l5-5 5 5M4 20h16"/>'),
    "toggle": mark_safe('<rect x="2" y="7" width="20" height="10" rx="5"/><circle cx="16" cy="12" r="3"/>'),
    "user": mark_safe('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),
    "code": mark_safe('<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16"/>'),
    "sparkles": mark_safe(
        '<path d="M12 3l1.8 4.7L18 9.5l-4.2 1.8L12 16l-1.8-4.7L6 9.5l4.2-1.8z"/>'
        '<path d="M19 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>'
    ),
    "clip": mark_safe(
        '<path d="M21 11l-8.5 8.5a5 5 0 0 1-7-7L14 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L15 7"/>'
    ),
    "warehouse": mark_safe('<path d="M3 21V8l9-5 9 5v13"/><path d="M7 21v-8h10v8M7 17h10"/>'),
    "truck": mark_safe(
        '<path d="M3 6h11v10H3zM14 10h4l3 3v3h-7"/>'
        '<circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>'
    ),
    "clipboard": mark_safe('<path d="M9 4h6v3H9z"/><path d="M7 5H5v16h14V5h-2"/><path d="M9 12h6M9 16h4"/>'),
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


LOG_TONES = {"ERROR": "error", "CRITICAL": "error", "WARNING": "warning", "NOTE": "info"}


@register.filter
def log_tone(level: str) -> str:
    return LOG_TONES.get(level, "neutral")


LOG_LABELS = {
    "DEBUG": "除錯",
    "INFO": "資訊",
    "WARNING": "警告",
    "ERROR": "錯誤",
    "CRITICAL": "嚴重",
    "NOTE": "說明",
}


@register.filter
def log_label(level: str) -> str:
    return LOG_LABELS.get(level, level)


@register.filter
def log_time(ts) -> str:
    """任務日誌一行的時間：時:分:秒.毫秒（台北時間）。"""
    from backoffice.platform.tasks.logs.reader import local_time

    return local_time(ts)[6:]


@register.filter
def money(value) -> str:
    """NT$1,280（台灣習慣，整數元）。"""
    if value in (None, ""):
        return ""
    try:
        from decimal import Decimal

        return f"NT${Decimal(value):,.0f}"
    except (ValueError, ArithmeticError):
        return str(value)


ORDER_TONES = {
    "pending_payment": "warning",
    "paid": "info",
    "picking": "info",
    "shipped": "primary",
    "completed": "success",
    "cancelled": "neutral",
}
TICKET_TONES = {
    "new": "info",
    "pending_assign": "warning-solid",
    "in_progress": "primary",
    "awaiting_customer": "neutral",
    "approved": "success",
    "rejected": "error",
    "awaiting_receipt": "warning",
    "inspected": "info",
    "awaiting_refund": "warning",
    "closed": "neutral",
}
PRIORITY_TONES = {4: "error-solid", 3: "error", 2: "neutral", 1: "neutral"}  # 只有「緊急」用實心


PO_TONES = {"draft": "warning", "ordered": "info", "partial": "primary", "received": "success"}
COUNT_TONES = {"counting": "info", "review": "warning-solid", "approved": "success"}


@register.filter
def po_tone(status: str) -> str:
    return PO_TONES.get(status, "neutral")


RECEIPT_TONES = {"awaiting": "warning", "inspected": "success", "cancelled": "neutral"}
REFUND_TONES = {"pending_approval": "warning-solid", "refunded": "success", "rejected": "error"}


@register.filter
def receipt_tone(status: str) -> str:
    return RECEIPT_TONES.get(status, "neutral")


@register.filter
def refund_tone(status: str) -> str:
    return REFUND_TONES.get(status, "neutral")


@register.filter
def count_tone(status: str) -> str:
    return COUNT_TONES.get(status, "neutral")


@register.filter
def signed(value) -> str:
    """+3、−2、0：數量的正負號一定寫出來，不只靠顏色。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ""
    return f"+{n}" if n > 0 else (f"−{-n}" if n < 0 else "0")


@register.filter
def order_tone(status: str) -> str:
    return ORDER_TONES.get(status, "neutral")


@register.filter
def ticket_tone(status: str) -> str:
    return TICKET_TONES.get(status, "neutral")


@register.filter
def portal_ticket_status(ticket) -> str:
    """前台給顧客看的工單狀態：「待顧客回覆」是後台用語，對顧客寫「等你回覆」。"""
    if ticket.status == "awaiting_customer":
        return "等你回覆"
    return ticket.get_status_display()


@register.filter
def portal_ticket_tone(status: str) -> str:
    """前台：要顧客動手的（等你回覆、把商品寄回）用實心黃，其他和後台一樣。"""
    if status in ("awaiting_customer", "awaiting_receipt"):
        return "warning-solid"
    return TICKET_TONES.get(status, "neutral")


@register.filter
def priority_tone(priority) -> str:
    return PRIORITY_TONES.get(priority or 0, "neutral")


def _duration(seconds: float) -> str:
    minutes = int(abs(seconds) // 60)
    if minutes < 60:
        return f"{max(minutes, 1)} 分"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} 小時" + (f" {minutes} 分" if minutes and hours < 10 else "")
    return f"{hours // 24} 天"


@register.simple_tag
def sla(ticket):
    """SLA 文字與顏色：剩 2 小時內淡黃、逾時實心紅（要人處理），顏色之外一定有文字。"""
    from django.utils import timezone

    due = ticket.due_at
    if due is None:
        return mark_safe('<span class="text-muted">—</span>')
    left = (due - timezone.now()).total_seconds()
    if left < 0:
        return format_html(
            '<span class="badge badge-sm badge-error whitespace-nowrap">逾時 {}</span>', _duration(left)
        )
    if left < 2 * 3600:
        return format_html(
            '<span class="badge badge-sm badge-soft badge-warning whitespace-nowrap">剩 {}</span>',
            _duration(left),
        )
    return format_html(
        '<span class="text-sm tabular-nums text-muted whitespace-nowrap">剩 {}</span>',
        _duration(left),
    )


@register.filter
def label_of(value, choices) -> str:
    return dict(choices).get(value, value or "")


@register.filter
def split_pairs(value: str):
    """ "7:近 7 天,30:近 30 天" → [("7", "近 7 天"), ("30", "近 30 天")]。模板裡做小型選單用。"""
    return [tuple(part.split(":", 1)) for part in value.split(",")]


@register.filter
def segment_tone(key: str) -> str:
    from backoffice.domain.customers.segments import get

    seg = get(key or "")
    return seg.tone if seg else "neutral"
