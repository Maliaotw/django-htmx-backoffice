from backoffice.foundation.core import registry as r

r.permission(
    "webhooks.endpoint.manage",
    "管理 Webhook 端點",
    identity=r.SUPERADMIN,
    sensitive=True,
    module=__name__,
    description="新增、修改、刪除對外的 Webhook 網址，重新產生簽章密鑰",
)
r.permission(
    "webhooks.delivery.replay",
    "重播 Webhook",
    identity=r.SUPERADMIN,
    module=__name__,
    description="看投遞紀錄、把失敗的投遞再送一次、對內建收件匣送測試事件或模擬失敗",
)

r.outbox_event("webhook.ping", "測試事件", module=__name__)

r.setting(
    "webhooks.max_attempts",
    "Webhook 最多嘗試幾次",
    type="int",
    default=5,
    group="Webhook",
    min_value=1,
    max_value=10,
    module=__name__,
    help="第一次送出加上重試的總次數；都失敗就進失敗區，可以在 Webhook 頁手動重播。",
)
r.setting(
    "webhooks.sweep_every_minutes",
    "每幾分鐘補送一次",
    type="int",
    default=1,
    group="Webhook",
    min_value=1,
    max_value=60,
    module=__name__,
    help="補送沒被即時送出的事件，以及到時間該重試的投遞。",
)
