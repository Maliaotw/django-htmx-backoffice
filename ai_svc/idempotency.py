"""Idempotency-Key 的暫存：同一個鍵在一天內重送，回上次的結果。

只放在記憶體：ai-svc 重啟就清空，這時最壞情況是同一個請求再呼叫一次模型（示範站用假模型，不花錢）。
要跨程序共用時換成 Redis，介面不變。
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from contextlib import contextmanager

TTL_SECONDS = 24 * 3600


class IdempotencyStore:
    def __init__(self, max_items: int = 2000, ttl: int = TTL_SECONDS):
        self.max_items, self.ttl = max_items, ttl
        self._items: OrderedDict[str, tuple[float, str, dict]] = OrderedDict()
        self._guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}

    @contextmanager
    def lock(self, key: str):
        """同一個鍵同時送兩次時，第二個等第一個做完再讀結果，不會呼叫兩次模型。"""
        with self._guard:
            lock = self._key_locks.setdefault(key, threading.Lock())
        with lock:
            yield
        with self._guard:
            if not lock.locked():
                self._key_locks.pop(key, None)

    def get(self, key: str) -> tuple[str, dict] | None:
        with self._guard:
            item = self._items.get(key)
            if item is None:
                return None
            stored_at, fingerprint, body = item
            if time.monotonic() - stored_at > self.ttl:
                del self._items[key]
                return None
            return fingerprint, body

    def put(self, key: str, fingerprint: str, body: dict) -> None:
        with self._guard:
            self._items[key] = (time.monotonic(), fingerprint, body)
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)
