"""交易提交後馬上派送 outbox 事件，不用等每分鐘的補送。"""

from typing import Any, cast

from django.core.cache import cache

from backoffice.foundation.core import events

KICK_KEY = "bo:webhooks:relay-kick"


@events.on_outbox
def kick_relay() -> None:
    # 一個交易可能發很多事件（例如整批出貨），兩秒內只排一次 relay，它一次會處理一整批
    if cache.add(KICK_KEY, 1, 2):
        from .tasks import relay

        cast(Any, relay).apply_async(countdown=1)
