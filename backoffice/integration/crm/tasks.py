"""每晚重算客戶分群、檢查會員等級升級。兩者都可以從畫面手動觸發（任務中心看得到進度）。"""

import logging

from celery import shared_task

from backoffice.platform.tasks.base import TrackedTask
from backoffice.platform.tasks.schedule import periodic

from . import rfm, tiers

logger = logging.getLogger(__name__)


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


@periodic(hour_setting="customers.tier_upgrade_hour")
@shared_task(
    bind=True,
    base=TrackedTask,
    name="customers.upgrade_tiers",
    display_name="會員等級自動升級",
    non_reentrant=True,
)
def upgrade_tiers(self):
    self.progress(10, "計算近一年消費")
    changes = tiers.upgrade(task_run_id=self.run_record.pk if self.run_record else None)
    result = tiers.summary(changes)
    logger.info("升級 %d 位客戶：%s", result["upgraded"], result["by_tier"] or "無")
    return result
