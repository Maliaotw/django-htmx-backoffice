from backoffice.foundation.core import registry as r

r.permission("tasks.run.manage", "管理部門的任務", description="看部門內所有人的任務，並可取消、重試")
r.scope_rule("tasks.taskrun", department_field="department")
r.notification_type("tasks.finished", "任務完成", audiences=(r.CONSOLE, r.SUPERADMIN))
r.notification_type("tasks.failed", "任務失敗", audiences=(r.CONSOLE, r.SUPERADMIN))

r.setting(
    "tasks.result_retention_days",
    "結果檔保留天數",
    type="int",
    default=7,
    group="任務",
    min_value=1,
    max_value=90,
)
r.setting(
    "tasks.purge_hour",
    "每天清理過期結果的時間（點）",
    type="int",
    default=3,
    group="任務",
    min_value=0,
    max_value=23,
    help="beat 啟動時讀取；改了要重啟 beat。",
)
