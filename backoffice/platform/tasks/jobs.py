"""平台自己的任務：示範任務（給任務中心展示進度、取消、下載）與每日清理。"""

from __future__ import annotations

import csv
import io
import time

from celery import shared_task
from django.core.files.base import ContentFile
from django.utils import timezone

from .base import TrackedTask
from .models import TaskRun
from .schedule import periodic


@shared_task(
    bind=True,
    base=TrackedTask,
    name="tasks.demo_report",
    display_name="示範：產生測試報表",
    non_reentrant=True,
    lock_params=("owner",),
)
def demo_report(self, rows: int = 50, seconds: float = 6.0, owner: str = "", fail: bool = False):
    """分 10 段跑，每段回報進度；最後產生一個 CSV 結果檔。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["序號", "項目", "數值"])
    for step in range(10):
        time.sleep(seconds / 10)
        self.progress(step * 10, f"處理第 {step + 1} 段")
        if fail and step == 5:
            raise RuntimeError("示範用的失敗")
    for i in range(rows):
        writer.writerow([i + 1, f"項目 {i + 1}", (i * 37) % 101])
    run = self.run_record
    if run is not None:
        name = f"demo-report-{timezone.localtime():%Y%m%d-%H%M%S}.csv"
        run.result_file.save(name, ContentFile(("\ufeff" + buffer.getvalue()).encode()), save=True)
    return {"rows": rows}


@periodic(hour_setting="tasks.purge_hour")
@shared_task(
    bind=True,
    base=TrackedTask,
    name="tasks.purge_results",
    display_name="清理過期的任務結果檔",
    non_reentrant=True,
)
def purge_results(self):
    from .services import result_expires_at

    purged = 0
    qs = TaskRun.objects.exclude(result_file="").exclude(finished_at=None)
    for run in qs.iterator():
        expires = result_expires_at(run)
        if expires and expires <= timezone.now():
            run.result_file.delete(save=True)
            purged += 1
    return {"purged": purged}


@periodic(every_minutes_setting="tasks.recover_every_minutes")
@shared_task(
    bind=True,
    base=TrackedTask,
    name="tasks.recover_stale",
    display_name="檢查遺失的任務",
    non_reentrant=True,
)
def recover_stale(self):
    from .services import recover_stale as recover

    return recover()
