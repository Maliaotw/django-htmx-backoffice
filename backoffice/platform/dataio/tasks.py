"""匯出報表、套用匯入的背景任務。進度、取消、結果檔下載與完成通知都由任務中心處理。"""

from __future__ import annotations

from celery import shared_task
from django.core.files.base import ContentFile
from django.utils import timezone

from backoffice.platform.tasks.base import TrackedTask

from . import reports
from .models import ImportJob


@shared_task(bind=True, base=TrackedTask, name="dataio.export_report", display_name="匯出報表")
def export_report(self, key: str, params: dict | None = None):
    run = self.run_record
    user = run.owner if run else None
    if user is None:
        raise RuntimeError("匯出要有建立者，才知道資料範圍")
    self.progress(10, "查詢中")
    definition, _, result = reports.run(user, key, params or {})
    self.progress(80, "產生檔案")
    name = f"{key.replace('.', '-')}-{timezone.localtime():%Y%m%d-%H%M%S}.csv"
    run.result_file.save(name, ContentFile(reports.to_csv(result)), save=True)
    return {"rows": len(result.rows), "report": definition.title}


@shared_task(bind=True, base=TrackedTask, name="dataio.apply_import", display_name="套用匯入")
def apply_import(self, job_id: str):
    from .services import run_import

    job = ImportJob.objects.select_related("uploaded_by").get(pk=job_id)
    try:
        summary = run_import(job, self.progress)
    except Exception:
        ImportJob.objects.filter(pk=job.pk).update(status=ImportJob.Status.FAILED)
        raise
    return {"applied": summary["applied"], "skipped": summary["skipped"], "failed": len(summary["failed"])}
