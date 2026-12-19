from backoffice.foundation.core import registry as r

r.permission("blankapp.widget.view", "檢視小工具", module=__name__)
r.setting("blankapp.greeting", "小工具問候語", type="str", default="你好", group="小工具", module=__name__)
r.notification_type("blankapp.widget_ready", "小工具完成", module=__name__)
