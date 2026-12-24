from backoffice.foundation.core import registry as r

M = __name__
G = "定價"
r.permission("pricing.rule.view", "檢視價格與折扣規則", module=M)
r.permission(
    "pricing.rule.edit",
    "建立與修改價格規則",
    module=M,
    description="超過核准門檻的折扣送出後要營運主管核准才生效",
)
r.permission(
    "pricing.rule.approve",
    "核准價格規則",
    sensitive=True,
    module=M,
    description="核准或退回超過門檻的折扣；不能核准自己建立的規則",
)
r.permission("pricing.quote.run", "報價試算", module=M, description="代客下單與規則試算時算出價格與原因")

r.setting(
    "pricing.approval_percent",
    "折扣超過幾 % 要營運主管核准",
    type="int",
    default=10,
    group=G,
    min_value=0,
    max_value=50,
    help="10 代表比 9 折更低（例如 85 折）就要核准",
    module=M,
)
r.setting("pricing.shipping_fee", "運費（元）", type="int", default=80, group=G, min_value=0, module=M)
r.setting(
    "pricing.free_shipping_over",
    "滿多少免運（元）",
    type="int",
    default=1500,
    group=G,
    min_value=0,
    module=M,
)

r.notification_type("pricing.rule_approval", "價格規則待核准", requires=("pricing.rule.approve",), module=M)
r.notification_type("pricing.rule_decided", "價格規則核准結果", requires=("pricing.rule.edit",), module=M)
