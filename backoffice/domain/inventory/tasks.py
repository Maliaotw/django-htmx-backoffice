"""庫存的背景任務：每天檢查低於安全庫存的 SKU。"""

from celery import shared_task

from backoffice.platform.tasks.base import TrackedTask
from backoffice.platform.tasks.schedule import periodic

from . import services


@periodic(hour_setting="inventory.low_stock_hour")
@shared_task(
    bind=True,
    base=TrackedTask,
    name="inventory.check_low_stock",
    display_name="檢查低庫存",
    non_reentrant=True,
)
def check_low_stock(self):
    return services.check_low_stock()
