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
    "tasks.log_max_lines",
    "每個任務最多存幾行完整日誌",
    type="int",
    default=5000,
    group="任務",
    min_value=100,
    max_value=200000,
    help=(
        "超過的行只出現在即時畫面和最後 200 行；下載的檔案會寫「略過 N 行」。"
        "每行最多 2,000 字，只存 INFO 以上。"
    ),
)
r.setting(
    "tasks.log_retention_days",
    "完整日誌保留天數",
    type="int",
    default=7,
    group="任務",
    min_value=1,
    max_value=90,
    help="過期後刪掉完整日誌檔，任務明細仍保留行數、錯誤數和最後 200 行。",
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
r.setting(
    "tasks.stale_queued_minutes",
    "排隊超過幾分鐘還沒開始，就當作遺失（分鐘）",
    type="int",
    default=15,
    group="任務",
    min_value=5,
    max_value=1440,
    help="服務重新啟動或佇列被清空時，排隊中的任務不會再被執行；超過這個時間就標成失敗並通知建立者，可以按重試。",
)
r.setting(
    "tasks.stale_running_minutes",
    "執行超過幾分鐘沒有結束，就當作中斷（分鐘）",
    type="int",
    default=60,
    group="任務",
    min_value=10,
    max_value=1440,
    help="背景程式被重啟時執行到一半的任務會停在「執行中」；超過這個時間就標成失敗。",
)
r.setting(
    "tasks.recover_every_minutes",
    "每幾分鐘檢查一次遺失的任務",
    type="int",
    default=15,
    group="任務",
    min_value=5,
    max_value=120,
    help="beat 啟動時讀取。開機時也會檢查一次。",
)
