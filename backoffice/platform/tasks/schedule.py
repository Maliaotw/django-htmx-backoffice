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
    hour_setting: str = ""
    every_minutes_setting: str = ""


PERIODIC: dict[str, Periodic] = {}


def periodic(*, hour_setting: str = "", every_minutes_setting: str = ""):
    """每天在某個整點跑（hour_setting），或每 N 分鐘跑一次（every_minutes_setting）。"""
    if bool(hour_setting) == bool(every_minutes_setting):
        raise ValueError("hour_setting 和 every_minutes_setting 要剛好給一個")

    def decorator(task):
        PERIODIC[task.name] = Periodic(task.name, hour_setting, every_minutes_setting)
        return task

    return decorator


def build_schedule() -> dict:
    from backoffice.platform.sysconfig.services import get as setting

    schedule = {}
    for p in PERIODIC.values():
        if p.hour_setting:
            when = crontab(minute=0, hour=setting(p.hour_setting))
        else:
            when = crontab(minute=f"*/{int(setting(p.every_minutes_setting))}")
        schedule[p.task_name] = {"task": p.task_name, "schedule": when}
    return schedule


class SettingsScheduler(PersistentScheduler):
    def setup_schedule(self):
        self.app.conf.beat_schedule = {**self.app.conf.beat_schedule, **build_schedule()}
        super().setup_schedule()
