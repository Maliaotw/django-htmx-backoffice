"""報表匯出與 CSV 匯入的動作。匯出、套用都走任務中心；匯入先預覽，按了套用才寫入。"""

from __future__ import annotations

import csv
import io

from django.db import transaction
from django.http import Http404
from django.utils import timezone

from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.permissions import authorize
from backoffice.foundation.core import audit
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.ids import next_number
from backoffice.platform.sysconfig.services import get as setting
from backoffice.platform.tasks.services import submit

from . import imports, reports
from .models import ImportJob

MAX_BYTES = 2 * 1024 * 1024


# ── 匯出 ──────────────────────────────────────────────


def export_report(user, key: str, raw_params: dict | None = None):
    """把報表交給背景任務產生 CSV。回傳 TaskRun；完成時任務中心通知、可下載。"""
    from .tasks import export_report as task

    definition = reports.get(key)
    authorize(user, "dataio.export.run")
    authorize(user, "dataio.report.view")
    authorize(user, definition.perm)
    params = definition.clean_params(user, raw_params or {})
    run = submit(user, task, key=key, params=params, _display_name=f"匯出報表：{definition.title}")
    audit.record(user, "報表.匯出", run, category="task", target_repr=definition.title)
    return run


# ── 匯入 ──────────────────────────────────────────────


def _read_rows(fmt: imports.ImportFormat, data: bytes) -> list[dict]:
    if len(data) > MAX_BYTES:
        raise DomainError("檔案太大了，請拆成 2 MB 以內")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DomainError("讀不出檔案內容，請用 UTF-8 存成 CSV（Excel：另存新檔 → CSV UTF-8）") from exc
    reader = csv.reader(io.StringIO(text))
    try:
        header = [h.strip() for h in next(reader)]
    except StopIteration as exc:
        raise DomainError("檔案是空的") from exc
    # 欄名用代碼或中文都認得
    aliases = {c.name: c.name for c in fmt.columns} | {c.label: c.name for c in fmt.columns}
    names = [aliases.get(h) for h in header]
    missing = [c.label for c in fmt.columns if c.required and c.name not in names]
    if missing:
        raise DomainError(f"少了欄位：{'、'.join(missing)}。第一列要是欄名：{','.join(fmt.header())}")
    limit = setting("dataio.import_max_rows")
    rows = []
    for values in reader:
        if not any(v.strip() for v in values):
            continue
        rows.append({n: v.strip() for n, v in zip(names, values, strict=False) if n})
        if len(rows) > limit:
            raise DomainError(f"一次最多匯入 {limit} 筆，請拆成幾個檔案")
    if not rows:
        raise DomainError("檔案裡沒有資料列")
    return rows


def _check(fmt, user, row: dict) -> dict:
    try:
        change = fmt.handler.check(user, row)
    except Http404:
        return {
            "values": row,
            "target": next(iter(row.values()), ""),
            "summary": "",
            "error": "找不到，或不在你的資料範圍",
        }
    except (ValueError, MissingPermission) as exc:
        return {"values": row, "target": next(iter(row.values()), ""), "summary": "", "error": str(exc)}
    return {
        "values": row,
        "target": change.target,
        "summary": change.summary,
        "unchanged": change.unchanged,
        "apply": change.values,
        "error": "",
    }


@transaction.atomic
def create_import(user, format_key: str, filename: str, data: bytes) -> ImportJob:
    """讀檔、逐列檢查，存成待確認的匯入。不寫任何業務資料。"""
    fmt = imports.get(format_key)
    authorize(user, "dataio.import.run")
    authorize(user, fmt.perm)
    rows = _read_rows(fmt, data)
    checked = [{"line": i + 2, **_check(fmt, user, row)} for i, row in enumerate(rows)]
    errors = sum(1 for r in checked if r["error"])
    unchanged = sum(1 for r in checked if not r["error"] and r.get("unchanged"))
    job = ImportJob.objects.create(
        number=next_number("IM"),
        format_key=format_key,
        filename=filename[:200],
        uploaded_by=user,
        total_rows=len(checked),
        error_rows=errors,
        unchanged_rows=unchanged,
        valid_rows=len(checked) - errors - unchanged,
        rows=checked,
    )
    audit.record(
        user, "匯入.上傳", job, category="import", target_repr=f"{fmt.title}：{filename}（{len(checked)} 列）"
    )
    return job


def _own(user, job: ImportJob) -> None:
    if job.uploaded_by_id != user.pk:
        raise MissingPermission("dataio.import.run")


@transaction.atomic
def apply_import(user, job: ImportJob) -> ImportJob:
    from .tasks import apply_import as task

    _own(user, job)
    authorize(user, "dataio.import.run")
    authorize(user, imports.get(job.format_key).perm)
    locked = ImportJob.objects.select_for_update().get(pk=job.pk)
    if locked.status != ImportJob.Status.PREVIEW:
        raise DomainError("這次匯入已經處理過了")
    if locked.valid_rows == 0:
        raise DomainError("沒有可以套用的資料列")
    run = submit(user, task, job_id=str(locked.pk), _display_name=f"套用匯入：{locked.format_title}")
    locked.status = ImportJob.Status.QUEUED
    locked.task_run = run
    locked.save(update_fields=["status", "task_run"])
    audit.record(user, "匯入.套用", locked, category="import", target_repr=locked.number)
    return locked


@transaction.atomic
def discard_import(user, job: ImportJob) -> ImportJob:
    _own(user, job)
    updated = ImportJob.objects.filter(pk=job.pk, status=ImportJob.Status.PREVIEW).update(
        status=ImportJob.Status.DISCARDED
    )
    if not updated:
        raise DomainError("這次匯入已經處理過了")
    job.refresh_from_db()
    return job


def run_import(job: ImportJob, progress=lambda pct, note: None) -> dict:
    """背景任務呼叫：每列重新檢查（資料可能在預覽之後變了）再寫入。單列失敗不影響其他列。"""
    fmt = imports.get(job.format_key)
    user = job.uploaded_by
    applied, skipped, failed = 0, 0, []
    todo = [r for r in job.rows if not r["error"] and not r.get("unchanged")]
    for i, row in enumerate(todo):
        if i % 10 == 0:
            progress(int(i * 100 / max(len(todo), 1)), f"第 {i + 1}／{len(todo)} 列")
        result = _check(fmt, user, row["values"])
        if result["error"]:
            failed.append({"line": row["line"], "error": result["error"]})
            continue
        if result.get("unchanged"):
            skipped += 1
            continue
        try:
            with transaction.atomic():
                fmt.handler.apply(user, result["apply"])
            applied += 1
        except (ValueError, MissingPermission, Http404) as exc:
            failed.append({"line": row["line"], "error": str(exc)})
    summary = {"applied": applied, "skipped": skipped, "failed": failed}
    ImportJob.objects.filter(pk=job.pk).update(
        status=ImportJob.Status.APPLIED, summary=summary, applied_at=timezone.now()
    )
    return summary


def template_csv(fmt: imports.ImportFormat) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(fmt.header())
    for row in fmt.sample:
        writer.writerow([row.get(c.name, "") for c in fmt.columns])
    return ("\ufeff" + buffer.getvalue()).encode()


def jobs_for(user):
    return ImportJob.objects.filter(uploaded_by=user).select_related("task_run")
