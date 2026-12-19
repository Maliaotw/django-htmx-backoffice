"""週期任務：任務宣告「讀哪個系統設定當執行時間」，beat 啟動時從系統設定組出排程，不寫死在程式。

beat 啟動指令：celery -A config beat -S backoffice.platform.tasks.schedule:SettingsScheduler
"""

from __future__ import annotations

from dataclasses import dataclass

from celery.beat import PersistentScheduler
from celery.schedules import crontab


@dataclass(frozen=True)
class Periodic:
    task_name: str
    hour_setting: str


PERIODIC: dict[str, Periodic] = {}


def periodic(*, hour_setting: str):
    def decorator(task):
        PERIODIC[task.name] = Periodic(task.name, hour_setting)
        return task

    return decorator


def build_schedule() -> dict:
    from backoffice.platform.sysconfig.services import get as setting

    return {
        p.task_name: {"task": p.task_name, "schedule": crontab(minute=0, hour=setting(p.hour_setting))}
        for p in PERIODIC.values()
    }


class SettingsScheduler(PersistentScheduler):
    def setup_schedule(self):
        self.app.conf.beat_schedule = {**self.app.conf.beat_schedule, **build_schedule()}
        super().setup_schedule()
