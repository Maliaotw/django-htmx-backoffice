"""任務中心的動作：送出、取消、重試、結束後通知。"""

from __future__ import annotations

import contextlib
import datetime

from django.db import transaction
from django.utils import timezone

from backoffice.foundation.accounts.permissions import authorize, has_perm
from backoffice.foundation.accounts.scoping import scoped
from backoffice.foundation.core import audit
from backoffice.platform.notifications.services import notify
from backoffice.platform.sysconfig.services import get as setting

from .models import TaskRun


def submit(user, task, **params) -> TaskRun:
    """建一筆 TaskRun 並在交易提交後丟給 Celery。"""
    run = TaskRun.objects.create(
        task_name=task.name,
        display_name=params.pop("_display_name", None) or getattr(task, "display_name", "") or task.name,
        owner=user if getattr(user, "pk", None) else None,
        department=getattr(user, "department", None),
        params=params,
    )
    transaction.on_commit(lambda: _enqueue(run, task))
    return run


def _enqueue(run: TaskRun, task) -> None:
    result = task.apply_async(kwargs={**run.params, "run_id": str(run.pk)})
    TaskRun.objects.filter(pk=run.pk, celery_task_id="").update(celery_task_id=result.id or "")


HEAVY_LOG_FIELDS = ("log_tail", "log_alerts", "log_chunks")


def visible_runs(user, *, department: bool = False, with_logs: bool = False):
    """看得到的任務。列表和每 2 秒的輪詢不需要日誌內容（每筆最多 400 行 JSON），預設不讀。"""
    qs = TaskRun.objects.select_related("owner")
    if not with_logs:
        qs = qs.defer(*HEAVY_LOG_FIELDS)
    if department and has_perm(user, "tasks.run.manage"):
        return scoped(user, qs, "tasks.run.manage")
    return qs.filter(owner=user)


def _authorize_run(user, run: TaskRun) -> None:
    if run.owner_id == user.pk:
        return
    authorize(user, "tasks.run.manage", run)


def cancel(user, run: TaskRun) -> bool:
    _authorize_run(user, run)
    updated = TaskRun.objects.filter(pk=run.pk, status__in=TaskRun.ACTIVE).update(
        status=TaskRun.Status.CANCELLED, finished_at=timezone.now()
    )
    if updated:
        if run.celery_task_id:
            from config.celery import app

            app.control.revoke(run.celery_task_id)
        audit.record(user, "任務.取消", run, category="task")
    run.refresh_from_db()
    return bool(updated)


def retry(user, run: TaskRun) -> TaskRun:
    from celery import current_app

    _authorize_run(user, run)
    if run.status not in (TaskRun.Status.FAILED, TaskRun.Status.CANCELLED):
        raise ValueError("只有失敗或已取消的任務可以重試")
    TaskRun.objects.filter(pk=run.pk).update(
        status=TaskRun.Status.QUEUED,
        progress=0,
        progress_note="",
        error="",
        result={},
        started_at=None,
        finished_at=None,
        duration_ms=None,
        retries=run.retries + 1,
        celery_task_id="",
    )
    clear_logs(run)
    run.refresh_from_db()
    task = current_app.tasks[run.task_name]
    transaction.on_commit(lambda: _enqueue(run, task))
    audit.record(user, "任務.重試", run, category="task")
    return run


LOG_RESET = {
    "log_lines": 0,
    "log_errors": 0,
    "log_warnings": 0,
    "log_skipped": 0,
    "log_bytes": 0,
    "log_tail": [],
    "log_alerts": [],
    "log_chunks": [],
    "log_live_ok": True,
    "log_purged_at": None,
}


def clear_logs(run: TaskRun) -> None:
    """重試前清掉上一次的日誌：畫面看到的永遠是這一次執行的。上一次的錯誤原因留在稽核和通知裡。"""
    from .logs import archive, live

    archive.delete(run.log_chunks or [])
    with contextlib.suppress(Exception):  # Redis 掛了也沒關係，key 會自己過期
        live.backend().clear(run.pk)
    TaskRun.objects.filter(pk=run.pk).update(**LOG_RESET)


def purge_logs(now=None) -> int:
    """刪掉過期的完整日誌檔；摘要和最後 200 行留在資料庫。"""
    from .logs import archive

    now = now or timezone.now()
    before = now - datetime.timedelta(days=setting("tasks.log_retention_days"))
    purged = 0
    qs = TaskRun.objects.filter(finished_at__lt=before, log_purged_at=None).exclude(log_chunks=[])
    for run in qs.only("pk", "log_chunks").iterator():
        archive.delete(run.log_chunks)
        TaskRun.objects.filter(pk=run.pk).update(log_chunks=[], log_purged_at=now)
        purged += 1
    return purged


def on_finished(run: TaskRun) -> None:
    if run.owner is None or run.status == TaskRun.Status.CANCELLED:
        return
    url = f"/console/tasks/?highlight={run.pk}"
    if run.status == TaskRun.Status.SUCCEEDED:
        # 有結果檔（例如匯出）：通知直接附下載連結，不用再進任務中心找
        has_file = bool(run.result_file)
        notify(
            [run.owner],
            "tasks.finished",
            f"任務完成：{run.display_name}",
            f"耗時 {run.duration_display}" + ("，按這則通知下載檔案" if has_file else ""),
            f"/console/tasks/{run.pk}/download/" if has_file else url,
        )
    elif run.status == TaskRun.Status.FAILED:
        notify([run.owner], "tasks.failed", f"任務失敗：{run.display_name}", run.error[:200], url)


def result_expires_at(run: TaskRun):
    if run.finished_at is None:
        return None
    return run.finished_at + datetime.timedelta(days=setting("tasks.result_retention_days"))


def result_state(run: TaskRun) -> str:
    """結果檔的狀態：none（沒有）、expired（過了保留期限）、missing（紀錄有、檔案不在了）、ok。"""
    if not run.result_file:
        return "none"
    expires = result_expires_at(run)
    if expires is None or expires <= timezone.now():
        return "expired"
    if not run.result_file_present:
        return "missing"
    return "ok"


def result_available(run: TaskRun) -> bool:
    return result_state(run) == "ok"


QUEUED_LOST = "服務重新啟動或佇列被清空，這個任務排隊後一直沒有開始；請按重試。"
RUNNING_LOST = "背景程式中途被重新啟動，這個任務沒有跑完；請按重試。"


def recover_stale(now=None) -> dict:
    """把遺失的任務標成失敗並通知建立者：排隊太久沒開始的、執行太久沒結束的。

    Redis 免費版重啟會清空佇列；免費方案休眠時 worker 也會被停掉，這些任務不會自己恢復。
    同一筆只會被標一次（條件含狀態），所以開機和週期檢查重疊也沒關係。
    """
    now = now or timezone.now()
    queued_before = now - datetime.timedelta(minutes=setting("tasks.stale_queued_minutes"))
    running_before = now - datetime.timedelta(minutes=setting("tasks.stale_running_minutes"))
    counts = {"queued": 0, "running": 0}
    for status, field, before, message in (
        (TaskRun.Status.QUEUED, "created_at", queued_before, QUEUED_LOST),
        (TaskRun.Status.RUNNING, "started_at", running_before, RUNNING_LOST),
    ):
        for run in TaskRun.objects.filter(status=status, **{f"{field}__lt": before}):
            updated = TaskRun.objects.filter(pk=run.pk, status=status).update(
                status=TaskRun.Status.FAILED, finished_at=now, error=message
            )
            if updated:
                run.refresh_from_db()
                on_finished(run)
                counts[status] += 1
    return counts
