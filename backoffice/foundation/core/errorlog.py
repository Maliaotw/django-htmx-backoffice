"""最近的伺服器錯誤：記在 Redis（快取），超管在「錯誤紀錄」頁看。

免費主機看 log 不方便，示範站出錯時要能直接在系統裡看到是哪個網址、哪個例外。
只留最近 50 筆、每筆的 traceback 截到 6,000 字；不記請求內容和 Cookie，也不記本機變數。
"""

from __future__ import annotations

import logging
import traceback

KEY = "bo:errors:recent"
KEEP = 50
MAX_TRACE = 6000


class RecentErrorsHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            from django.core.cache import cache
            from django.utils import timezone

            from . import context

            request = getattr(record, "request", None)
            entry = {
                "at": timezone.now().isoformat(),
                "logger": record.name,
                "message": record.getMessage()[:500],
                "status": getattr(record, "status_code", None),
                "method": getattr(request, "method", ""),
                "path": getattr(request, "path", "")[:300],
                "request_id": getattr(request, "request_id", "") or context.current().request_id,
                "exception": "",
                "trace": "",
            }
            if record.exc_info and record.exc_info[0] is not None:
                exc_type, exc, tb = record.exc_info
                entry["exception"] = f"{exc_type.__name__}: {exc}"[:500]
                entry["trace"] = "".join(traceback.format_exception(exc_type, exc, tb))[-MAX_TRACE:]
            items = cache.get(KEY) or []
            cache.set(KEY, [entry, *items][:KEEP], timeout=7 * 24 * 3600)
        except Exception:  # 記錯誤本身不能再讓請求出錯
            self.handleError(record)


def recent() -> list[dict]:
    from django.core.cache import cache

    return cache.get(KEY) or []


def clear() -> None:
    from django.core.cache import cache

    cache.delete(KEY)
