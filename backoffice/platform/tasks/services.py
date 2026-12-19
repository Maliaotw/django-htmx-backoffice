"""任務中心的動作：送出、取消、重試、結束後通知。"""

from __future__ import annotations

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


def visible_runs(user, *, department: bool = False):
    qs = TaskRun.objects.select_related("owner")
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
    run.refresh_from_db()
    task = current_app.tasks[run.task_name]
    transaction.on_commit(lambda: _enqueue(run, task))
    audit.record(user, "任務.重試", run, category="task")
    return run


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


def result_available(run: TaskRun) -> bool:
    expires = result_expires_at(run)
    return bool(run.result_file) and expires is not None and expires > timezone.now()
