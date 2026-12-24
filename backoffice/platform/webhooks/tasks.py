"""Webhook 的背景任務。不用 TrackedTask：一分鐘一次的派送塞進任務中心只會洗版，投遞紀錄本身就是日誌。"""

from celery import shared_task

from backoffice.platform.tasks.schedule import periodic

from . import services


@shared_task(name="webhooks.deliver", ignore_result=True)
def deliver(delivery_id: str):
    services.attempt(delivery_id)


@shared_task(name="webhooks.relay", ignore_result=True)
def relay():
    services.relay()


@periodic(every_minutes_setting="webhooks.sweep_every_minutes")
@shared_task(name="webhooks.sweep", ignore_result=True)
def sweep():
    """補送：交易提交後的即時派送如果沒跑到（worker 重啟、Redis 清空），這裡會接手。"""
    services.relay()
    for pk in services.due_ids():
        services.attempt(pk)
