"""Celery 任務基底：自動建執行紀錄（開始、結束、耗時、結果、錯誤、重試），支援 non_reentrant 鎖。

用法：

    @shared_task(base=TrackedTask, bind=True, display_name="匯出訂單", non_reentrant=True)
    def export_orders(self, month):
        self.progress(50, "查詢中")
        return {"rows": 120}

送出用 services.submit(user, export_orders, month="2026-12")，不要直接 .delay()。
"""

from __future__ import annotations

import logging
import time

from celery import Task
from django.core.cache import cache
from django.utils import timezone

from .logs import RunLog
from .models import TaskRun

logger = logging.getLogger(__name__)
LOCK_PREFIX = "bo:task-lock:"


class TaskCancelled(Exception):
    pass


class TrackedTask(Task):
    typing = False  # run_id 由基底吃掉，不交給任務函式
    display_name: str = ""
    non_reentrant: bool = False
    lock_timeout: int = 60 * 30
    lock_params: tuple[str, ...] = ()  # 哪些參數當鎖的鍵；空的代表整個任務同時只跑一份

    run_record: TaskRun | None = None
    run_log: RunLog | None = None
    _tail_saved_at: float = 0.0

    def lock_key(self, kwargs: dict) -> str:
        parts = [self.name, *(f"{p}={kwargs.get(p)}" for p in self.lock_params)]
        return LOCK_PREFIX + "|".join(parts)

    def __call__(self, *args, **kwargs):
        run_id = kwargs.pop("run_id", None)
        if run_id is None:
            # beat 或直接呼叫：也要留一筆執行紀錄
            run = TaskRun.objects.create(
                task_name=self.name,
                display_name=self.display_name or self.name,
                params={k: v for k, v in kwargs.items() if isinstance(v, str | int | float | bool)},
            )
        else:
            run = TaskRun.objects.filter(pk=run_id).first()
        if run is None or run.status != TaskRun.Status.QUEUED:
            return None  # 已取消或已被處理
        lock = None
        if self.non_reentrant:
            lock = self.lock_key(kwargs)
            if not cache.add(lock, str(run.pk), self.lock_timeout):
                self._finish(run, TaskRun.Status.CANCELLED, error="同一個任務正在執行，這次已略過")
                return None
        started = time.monotonic()
        # 只從「排隊中」改成「執行中」：剛好在 worker 收到、還沒開始前按了取消，不能把「已取消」蓋回去
        claimed = TaskRun.objects.filter(pk=run.pk, status=TaskRun.Status.QUEUED).update(
            status=TaskRun.Status.RUNNING, started_at=timezone.now(), progress=0
        )
        if not claimed:
            if lock and cache.get(lock) == str(run.pk):
                cache.delete(lock)
            return None
        run.refresh_from_db()
        self.run_record = run
        outcome, error, result = TaskRun.Status.SUCCEEDED, "", None
        run_log = RunLog(run.pk, attempt=run.retries, max_lines=self._log_max_lines())
        self.run_log = run_log
        self._tail_saved_at = 0.0
        try:
            with run_log:  # 進去時設 contextvar；出來時一定 flush、封存最後一段
                # 開始與結束只寫進任務日誌，不印到 worker 的主控台（那邊 Celery 自己會記）
                attempt = f"（第 {run.retries + 1} 次）" if run.retries else ""
                run_log.add("INFO", "tasks", f"開始執行：{run.display_name}{attempt}")
                try:
                    result = super().__call__(*args, **kwargs)
                except TaskCancelled:
                    outcome = TaskRun.Status.CANCELLED
                    run_log.add("WARNING", "tasks", "已取消，在回報進度時停下")
                except Exception as exc:
                    logger.exception("執行失敗：%s", self.name)
                    outcome, error = TaskRun.Status.FAILED, f"{type(exc).__name__}: {exc}"
                else:
                    run_log.add("INFO", "tasks", f"執行完成，耗時 {time.monotonic() - started:.1f} 秒")
        finally:
            self.run_record = None
            self.run_log = None
            if lock and cache.get(lock) == str(run.pk):
                cache.delete(lock)
        log = run_log.summary()
        if outcome == TaskRun.Status.SUCCEEDED:
            self._finish(
                run,
                outcome,
                started=started,
                result=result if isinstance(result, dict) else {"value": result},
                log=log,
            )
            return result
        self._finish(run, outcome, started=started, error=error, log=log)
        return None

    def _log_max_lines(self) -> int:
        from backoffice.platform.sysconfig.services import get as setting

        return int(setting("tasks.log_max_lines"))

    def progress(self, percent: int, note: str = "") -> None:
        """回報進度；同時檢查是否被取消，被取消就中止。"""
        run = self.run_record
        if run is None:
            return
        status = TaskRun.objects.filter(pk=run.pk).values_list("status", flat=True).first()
        if status == TaskRun.Status.CANCELLED:
            raise TaskCancelled
        fields = {"progress": max(0, min(100, int(percent))), "progress_note": note[:200]}
        if self.run_log is not None:
            # 順便存日誌摘要：worker 中途被砍掉時，畫面還看得到大概到哪。
            # 最後 200 行那兩份 JSON 比較大，最多每 10 秒存一次；計數和分段清單每次都存。
            summary = self.run_log.summary()
            now = time.monotonic()
            if now - self._tail_saved_at < 10:
                summary.pop("log_tail")
                summary.pop("log_alerts")
            else:
                self._tail_saved_at = now
            fields.update(summary)
        TaskRun.objects.filter(pk=run.pk).update(**fields)

    def _finish(self, run, status, *, started=None, error="", result=None, log=None):
        from .services import on_finished

        fields = {"status": status, "finished_at": timezone.now(), "error": error}
        if status == TaskRun.Status.SUCCEEDED:
            fields["progress"] = 100
        if result is not None:
            fields["result"] = result
        if log is not None:
            fields.update(log)
        if started is not None:
            fields["duration_ms"] = int((time.monotonic() - started) * 1000)
        qs = TaskRun.objects.filter(pk=run.pk)
        if status != TaskRun.Status.CANCELLED:
            # 使用者已按取消的話，不要被覆寫成完成或失敗
            qs = qs.exclude(status=TaskRun.Status.CANCELLED)
        qs.update(**fields)
        run.refresh_from_db()
        on_finished(run)
