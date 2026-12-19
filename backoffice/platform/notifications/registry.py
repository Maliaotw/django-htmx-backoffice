from backoffice.foundation.core import registry as r

r.notification_type("system.announcement", "系統公告", audiences=(r.PORTAL, r.CONSOLE, r.SUPERADMIN))
r.scope_rule("notifications.notification", owner_field="recipient")

r.setting(
    "notifications.email_enabled",
    "啟用 Email 通知",
    type="bool",
    default=False,
    group="通知",
    help="第 0 期只做介面：寄信會寫進 log（開發環境印在主控台）。",
)
