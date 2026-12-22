"""把 logging 接到「目前這個任務」：contextvar + handler + 批次寫出。

任務裡照常用 ``logging.getLogger(__name__).info(...)``，不用傳任何東西。TrackedTask 開始執行時建一個 RunLog
放進 contextvar，結束時收尾；handler 只看 contextvar，所以不是在任務裡打的 log（網頁請求、beat）完全不受影響。

寫出規則：
- 只收 INFO 以上（DEBUG 在 logger 那層就擋掉）；每行最多 MAX_MESSAGE 字，例外的 traceback 最多 MAX_TRACE 字。
- 每 BATCH_LINES 行或每 BATCH_SECONDS 秒寫一次（背景執行緒負責「每秒」）；ERROR 以上立刻寫。
- 警告以上另外留最後 200 行（log_alerts），篩選「只看錯誤」時直接讀這份。
- 每個任務最多存 max_lines 行到完整日誌；超過的只進即時尾段和最後 200 行，
  收尾時寫一行「略過 N 行」再接上尾段，
  所以下載的檔案是「開頭 max_lines 行 + 略過 N 行 + 最後 200 行」。
- 收尾（成功、失敗、取消）一定 flush。worker 被 SIGKILL 時，最後一批（最多 1 秒）和還沒封存的那一段會掉。

自己開執行緒時，contextvar 不會自動帶過去：用 submit_in_context(executor, fn, ...)，不然那些 log 對不到任務。
"""

from __future__ import annotations

import contextvars
import logging
import sys
import threading
import time
from collections import deque

from . import archive, live
from .redact import redact

MAX_MESSAGE = 2000
MAX_TRACE = 4000
BATCH_LINES = 20
BATCH_SECONDS = 1.0
TAIL_KEEP = 200
LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50, "NOTE": 25}

_current: contextvars.ContextVar[RunLog | None] = contextvars.ContextVar("task_run_log", default=None)
_guard = threading.local()


def current() -> RunLog | None:
    return _current.get()


class RunLog:
    def __init__(self, run_id, *, attempt: int = 0, max_lines: int = 5000, flusher: bool = True):
        self.run_id = run_id
        self.max_lines = max_lines
        self.lock = threading.RLock()
        self.seq = 0
        self.lines = self.errors = self.warnings = 0
        self.overflow = 0  # 超過上限、沒進完整日誌的行數
        self.pending: list[tuple[dict, bool]] = []  # (行, 要不要進完整日誌)
        self.tail: deque[dict] = deque(maxlen=TAIL_KEEP)
        self.overflow_tail: deque[dict] = deque(maxlen=TAIL_KEEP)
        self.alerts: deque[dict] = deque(maxlen=TAIL_KEEP)  # 警告以上另外留一份：「只看錯誤」不用翻整份日誌
        self.writer = archive.ChunkWriter(run_id, attempt)
        self.live = live.backend()
        self.live_ok = True
        self.archive_ok = True
        self.last_flush = time.monotonic()
        self.closed = False
        self._token = None
        self._stop = threading.Event()
        self._thread = (
            threading.Thread(target=self._flush_loop, name=f"tasklog-{run_id}", daemon=True)
            if flusher
            else None
        )

    # ── 生命週期 ─────────────────────────────────────

    def __enter__(self):
        install_handler()
        self._token = _current.set(self)
        if self._thread:
            self._thread.start()
        return self

    def __exit__(self, *exc):
        if self._token is not None:
            _current.reset(self._token)
            self._token = None
        self.close()
        return False

    def _flush_loop(self):
        while not self._stop.wait(BATCH_SECONDS):
            if self.pending and time.monotonic() - self.last_flush >= BATCH_SECONDS:
                self.flush()

    # ── 寫入 ─────────────────────────────────────────

    def add(self, level: str, logger_name: str, message: str) -> None:
        with self.lock:
            if self.closed:
                return
            self.seq += 1
            entry = {
                "s": self.seq,
                "t": round(time.time(), 3),
                "l": level,
                "n": logger_name[:80],
                "m": message,
            }
            self.lines += 1
            if level in ("ERROR", "CRITICAL"):
                self.errors += 1
                self.alerts.append(entry)
            elif level == "WARNING":
                self.warnings += 1
                self.alerts.append(entry)
            self.tail.append(entry)
            keep = self.lines <= self.max_lines
            if not keep:
                self.overflow += 1
                self.overflow_tail.append(entry)
            self.pending.append((entry, keep))
            urgent = LEVELS.get(level, 20) >= 40
            if (
                urgent
                or len(self.pending) >= BATCH_LINES
                or time.monotonic() - self.last_flush >= BATCH_SECONDS
            ):
                self.flush()

    def flush(self) -> None:
        with self.lock:
            batch, self.pending = self.pending, []
            self.last_flush = time.monotonic()
            if not batch:
                return
            if self.live_ok:
                try:
                    self.live.push(self.run_id, [e for e, _ in batch])
                except Exception as exc:  # Redis 掛了：之後只寫完整日誌
                    self.live_ok = False
                    print(f"tasklog: live tail disabled for {self.run_id}: {exc!r}", file=sys.stderr)
            self._archive(self.writer.write, [e for e, keep in batch if keep])

    def _archive(self, fn, *args):
        """完整日誌寫不進去（磁碟滿、物件儲存斷線）不能讓任務失敗：記一次，之後只留即時尾段和摘要。"""
        if not self.archive_ok:
            return
        try:
            fn(*args)
        except Exception as exc:
            self.archive_ok = False
            print(f"tasklog: archive disabled for {self.run_id}: {exc!r}", file=sys.stderr)

    def close(self) -> dict:
        with self.lock:
            if self.closed:
                return self.summary()
            self._stop.set()
            self.flush()
            if self.overflow:
                kept = list(self.overflow_tail)
                skipped = self.overflow - len(kept)
                if skipped > 0:
                    last_skipped = kept[0]["s"] - 1 if kept else self.seq
                    note = {
                        "s": last_skipped,
                        "t": round(time.time(), 3),
                        "l": "NOTE",
                        "n": "",
                        "m": (
                            f"略過 {skipped:,} 行（每個任務最多存 {self.max_lines:,} 行，"
                            f"下面是最後 {len(kept)} 行）"
                        ),
                    }
                    self._archive(self.writer.write, [note])
                self._archive(self.writer.write, kept)
            self._archive(self.writer.seal)
            self.closed = True
            if self.live_ok:
                try:
                    self.live.finish(self.run_id)
                except Exception:
                    self.live_ok = False
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        return self.summary()

    @property
    def skipped(self) -> int:
        return max(0, self.overflow - len(self.overflow_tail))

    def summary(self) -> dict:
        """要存進 TaskRun 的欄位。執行中也能呼叫（進度回報時順便存，worker 被砍掉也留得下大概）。"""
        with self.lock:
            return {
                "log_lines": self.lines,
                "log_errors": self.errors,
                "log_warnings": self.warnings,
                "log_skipped": self.skipped,
                "log_bytes": self.writer.bytes,
                "log_chunks": list(self.writer.chunks),
                "log_tail": list(self.tail),
                "log_alerts": list(self.alerts),
                "log_live_ok": self.live_ok,
            }


# ── logging handler ─────────────────────────────────


class TaskRunLogHandler(logging.Handler):
    """掛在 root logger。不在任務裡（沒有 RunLog）就什麼都不做。"""

    def __init__(self):
        super().__init__(level=logging.INFO)

    def emit(self, record: logging.LogRecord) -> None:
        run_log = _current.get()
        if run_log is None or getattr(_guard, "busy", False):
            return
        if record.name.startswith(("kombu", "amqp", "redis", "urllib3", "celery.worker", "celery.app.trace")):
            return
        _guard.busy = True
        try:
            message = record.getMessage()
            if len(message) > MAX_MESSAGE:
                message = message[:MAX_MESSAGE] + f"…（截斷，原本 {len(message):,} 字）"
            if record.exc_info and record.exc_info[0] is not None:
                trace = logging.Formatter().formatException(record.exc_info)
                if len(trace) > MAX_TRACE:
                    trace = "…" + trace[-MAX_TRACE:]
                message = f"{message}\n{trace}"
            run_log.add(record.levelname, record.name, redact(message))
        except Exception:
            self.handleError(record)
        finally:
            _guard.busy = False


_handler: TaskRunLogHandler | None = None


def install_handler() -> None:
    """掛上 handler；重複呼叫沒關係。

    Celery worker 啟動時會接管 root logger（換掉 LOGGING 設的 handler），所以在任務開始時才掛。
    """
    global _handler
    root = logging.getLogger()
    if _handler is None:
        _handler = TaskRunLogHandler()
    if _handler not in root.handlers:
        root.addHandler(_handler)


def submit_in_context(executor, fn, /, *args, **kwargs):
    """把工作丟給執行緒池時帶上目前的 contextvar。

    每次都要新 copy：同一個 Context 不能同時被兩條執行緒進入。
    """
    return executor.submit(contextvars.copy_context().run, fn, *args, **kwargs)
