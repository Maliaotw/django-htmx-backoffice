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
        TaskRun.objects.filter(pk=run.pk).update(
            status=TaskRun.Status.RUNNING, started_at=timezone.now(), progress=0
        )
        run.refresh_from_db()
        self.run_record = run
        try:
            result = super().__call__(*args, **kwargs)
        except TaskCancelled:
            self._finish(run, TaskRun.Status.CANCELLED, started=started)
            return None
        except Exception as exc:
            logger.exception("task failed: %s", self.name)
            self._finish(run, TaskRun.Status.FAILED, started=started, error=f"{type(exc).__name__}: {exc}")
            return None
        finally:
            self.run_record = None
            if lock and cache.get(lock) == str(run.pk):
                cache.delete(lock)
        self._finish(
            run,
            TaskRun.Status.SUCCEEDED,
            started=started,
            result=result if isinstance(result, dict) else {"value": result},
        )
        return result

    def progress(self, percent: int, note: str = "") -> None:
        """回報進度；同時檢查是否被取消，被取消就中止。"""
        run = self.run_record
        if run is None:
            return
        status = TaskRun.objects.filter(pk=run.pk).values_list("status", flat=True).first()
        if status == TaskRun.Status.CANCELLED:
            raise TaskCancelled
        TaskRun.objects.filter(pk=run.pk).update(
            progress=max(0, min(100, int(percent))), progress_note=note[:200]
        )

    def _finish(self, run, status, *, started=None, error="", result=None):
        from .services import on_finished

        fields = {"status": status, "finished_at": timezone.now(), "error": error}
        if status == TaskRun.Status.SUCCEEDED:
            fields["progress"] = 100
        if result is not None:
            fields["result"] = result
        if started is not None:
            fields["duration_ms"] = int((time.monotonic() - started) * 1000)
        qs = TaskRun.objects.filter(pk=run.pk)
        if status != TaskRun.Status.CANCELLED:
            # 使用者已按取消的話，不要被覆寫成完成或失敗
            qs = qs.exclude(status=TaskRun.Status.CANCELLED)
        qs.update(**fields)
        run.refresh_from_db()
        on_finished(run)
