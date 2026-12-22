"""即時尾段：執行中最新的幾百行，給畫面輪詢用。

正式環境放 Redis list：RPUSH 一批、LTRIM 只留最後 KEEP 行、EXPIRE 讓沒人收尾的 key 自己消失。
畫面帶「上次看到的序號」來拿，只回比它新的行；尾段有上限，所以不管任務寫了幾萬行，Redis 用量都固定。

Redis 掛掉時寫入會失敗：記一次、之後這個任務就不再寫即時尾段（完整日誌照寫），畫面改說「暫時看不到即時日誌」。
測試和沒有 Redis 的環境用 MemoryLive（同一個程序內的 dict）。
"""

from __future__ import annotations

import json
import threading
from collections import deque
from typing import Protocol

from django.conf import settings

KEEP = 500
TTL_RUNNING = 60 * 60  # 每次寫入都續命；worker 被砍掉沒人收尾，一小時後自己消失
TTL_FINISHED = 10 * 60  # 結束後留 10 分鐘，讓還開著的頁面拿到最後幾行；之後改讀資料庫摘要


ALERT_LEVELS = ("WARNING", "ERROR", "CRITICAL")


def key(run_id, alerts: bool = False) -> str:
    return f"bo:tasklog:{run_id}" + (":alerts" if alerts else "")


class LiveTail(Protocol):
    def push(self, run_id, entries: list[dict]) -> None: ...
    def finish(self, run_id) -> None: ...
    def read(self, run_id, alerts: bool = False) -> list[dict]: ...
    def clear(self, run_id) -> None: ...


class RedisLive:
    def __init__(self, url: str):
        import redis

        # 逾時設短：Redis 慢或掛掉時，不能拖住任務本身
        self.client = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)

    def push(self, run_id, entries):
        if not entries:
            return
        pipe = self.client.pipeline(transaction=False)
        for k, items in (
            (key(run_id), entries),
            (key(run_id, True), [e for e in entries if e["l"] in ALERT_LEVELS]),
        ):
            if items:
                pipe.rpush(k, *[json.dumps(e, ensure_ascii=False) for e in items])
                pipe.ltrim(k, -KEEP, -1)
                pipe.expire(k, TTL_RUNNING)
        pipe.execute()

    def finish(self, run_id):
        pipe = self.client.pipeline(transaction=False)
        pipe.expire(key(run_id), TTL_FINISHED)
        pipe.expire(key(run_id, True), TTL_FINISHED)
        pipe.execute()

    def read(self, run_id, alerts=False):
        return [json.loads(raw) for raw in self.client.lrange(key(run_id, alerts), 0, -1)]

    def clear(self, run_id):
        self.client.delete(key(run_id), key(run_id, True))


class MemoryLive:
    def __init__(self):
        self.lock = threading.Lock()
        self.data: dict[str, deque] = {}

    def push(self, run_id, entries):
        with self.lock:
            self.data.setdefault(key(run_id), deque(maxlen=KEEP)).extend(entries)
            alerts = [e for e in entries if e["l"] in ALERT_LEVELS]
            if alerts:
                self.data.setdefault(key(run_id, True), deque(maxlen=KEEP)).extend(alerts)

    def finish(self, run_id):
        pass

    def read(self, run_id, alerts=False):
        with self.lock:
            return list(self.data.get(key(run_id, alerts), ()))

    def clear(self, run_id):
        with self.lock:
            self.data.pop(key(run_id), None)
            self.data.pop(key(run_id, True), None)


_backend: LiveTail | None = None
_backend_lock = threading.Lock()


def backend() -> LiveTail:
    global _backend
    with _backend_lock:
        if _backend is None:
            kind = getattr(settings, "TASK_LOG_LIVE_BACKEND", "redis")
            _backend = MemoryLive() if kind == "memory" else RedisLive(settings.REDIS_URL)
        return _backend


def reset_backend() -> None:
    """測試用：換掉後端。"""
    global _backend
    with _backend_lock:
        _backend = None
