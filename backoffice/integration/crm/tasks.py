"""每晚重算客戶分群。也可以從分群頁手動觸發（任務中心看得到進度）。"""

from celery import shared_task

from backoffice.platform.tasks.base import TrackedTask
from backoffice.platform.tasks.schedule import periodic

from . import rfm


@periodic(hour_setting="customers.rfm_hour")
@shared_task(
    bind=True,
    base=TrackedTask,
    name="customers.compute_segments",
    display_name="重算客戶分群（RFM）",
    non_reentrant=True,
)
def compute_segments(self):
    self.progress(10, "讀取訂單")
    run = rfm.recompute(task_run_id=self.run_record.pk if self.run_record else None)
    return {"customers": run.customers, **run.counts}
