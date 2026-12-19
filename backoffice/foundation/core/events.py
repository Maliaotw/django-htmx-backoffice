"""同步事件匯流排：交易提交後才派送（transaction.on_commit），handler 要冪等。

耗時的 handler 自己丟 Celery。第 2 期可升級為 outbox 表。
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable

from django.db import transaction

logger = logging.getLogger(__name__)
_handlers: dict[str, list[Callable[..., None]]] = defaultdict(list)


def subscribe(event: str):
    def decorator(func):
        if func not in _handlers[event]:
            _handlers[event].append(func)
        return func

    return decorator


def publish(event: str, **payload) -> None:
    def dispatch():
        for handler in list(_handlers.get(event, [])):
            try:
                handler(**payload)
            except Exception:  # 單一 handler 失敗不影響其他 handler
                logger.exception("event handler failed: %s -> %s", event, handler)

    transaction.on_commit(dispatch)


def handlers(event: str) -> list[Callable[..., None]]:
    return list(_handlers.get(event, []))
