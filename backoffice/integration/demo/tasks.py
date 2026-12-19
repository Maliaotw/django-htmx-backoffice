"""示範站每天重置：清掉訪客改過的資料與設定，重灌一份乾淨的示範資料。

重置會清空任務中心（TaskRun），所以這個任務刻意不用 TrackedTask，
否則它自己的執行紀錄會在執行途中被刪掉。結果寫在 DemoState.summary。
"""

import os

from celery import shared_task
from django.conf import settings

from backoffice.platform.tasks.schedule import periodic


def _customers() -> int:
    return int(os.environ.get("DEMO_CUSTOMERS", "2000"))


@shared_task(name="demo.reset", ignore_result=True)
def reset_demo(manual: bool = False, requested_by: str = ""):
    """每天排程跑（只在示範站註冊排程），或超管在「示範資料」頁手動觸發。正式環境一律不跑。"""
    env = getattr(settings, "ENVIRONMENT", "dev")
    if env == "prod" or (not manual and env != "demo"):
        return "略過：不是示範站"
    from backoffice.foundation.core import audit

    from . import reset

    stats = reset.seed_all(customers=_customers(), log=lambda m: None)
    # 重置會清掉所有稽核紀錄，所以完成後再記一筆，留下這次是誰觸發的
    who = f"（{requested_by} 手動觸發）" if manual and requested_by else "（每日排程）" if not manual else ""
    audit.record(None, "示範資料.重置完成", category="system", target_repr=f"示範資料{who}")
    return f"已重置：{stats}"


if getattr(settings, "ENVIRONMENT", "dev") == "demo":
    periodic(hour_setting="demo.reset_hour")(reset_demo)
