"""事件匯流排。

- 程序內：交易提交後才派送給 subscribe 的 handler（transaction.on_commit），handler 要冪等；
  耗時的自己丟 Celery。
- 對外：registry 宣告成 outbox_event 的事件，publish 當下就在同一個交易裡寫一筆 OutboxEvent（交易式 outbox），
  由 platform/webhooks 的派送任務送出去。交易回滾，事件也一起不見。
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable

from django.db import transaction

logger = logging.getLogger(__name__)
_handlers: dict[str, list[Callable[..., None]]] = defaultdict(list)
_outbox_listeners: list[Callable[[], None]] = []


def subscribe(event: str):
    def decorator(func):
        if func not in _handlers[event]:
            _handlers[event].append(func)
        return func

    return decorator


def on_outbox(func: Callable[[], None]):
    """交易提交後、有寫 outbox 時呼叫（platform/webhooks 用來馬上派送）。foundation 不用知道誰在聽。"""
    if func not in _outbox_listeners:
        _outbox_listeners.append(func)
    return func


def publish(event: str, **payload) -> None:
    from . import registry
    from .models import OutboxEvent

    if event in registry.outbox_events():
        OutboxEvent.objects.create(event=event, payload=_json_safe(payload))
        transaction.on_commit(_notify_outbox)

    def dispatch():
        for handler in list(_handlers.get(event, [])):
            try:
                handler(**payload)
            except Exception:  # 單一 handler 失敗不影響其他 handler
                logger.exception("event handler failed: %s -> %s", event, handler)

    transaction.on_commit(dispatch)


def _notify_outbox() -> None:
    for listener in list(_outbox_listeners):
        try:
            listener()
        except Exception:  # 派送晚一點沒關係，每分鐘的補送會接手
            logger.exception("outbox listener failed: %s", listener)


def handlers(event: str) -> list[Callable[..., None]]:
    return list(_handlers.get(event, []))


def _json_safe(payload: dict) -> dict:
    """UUID、Decimal、日期轉成字串，存進 JSONField 和送 webhook 都不會出錯。"""
    import json

    from django.core.serializers.json import DjangoJSONEncoder

    return json.loads(json.dumps(payload, cls=DjangoJSONEncoder))
