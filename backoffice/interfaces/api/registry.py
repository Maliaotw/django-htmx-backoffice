from backoffice.foundation.core import registry as r

M = __name__
G = "API"
r.setting(
    "api.rate_anon",
    "未登入的限流（每分鐘、每個 IP）",
    type="int",
    default=30,
    group=G,
    min_value=1,
    max_value=10000,
    module=M,
)
r.setting(
    "api.rate_user",
    "一般讀寫的限流（每分鐘、每個權杖或 session）",
    type="int",
    default=120,
    group=G,
    min_value=1,
    max_value=10000,
    module=M,
)
r.setting(
    "api.rate_write",
    "寫入動作的限流（每分鐘、每位使用者）",
    type="int",
    default=30,
    group=G,
    min_value=1,
    max_value=10000,
    module=M,
)
r.setting(
    "api.rate_heavy",
    "AI 重跑等耗資源動作的限流（每小時）",
    type="int",
    default=20,
    group=G,
    min_value=1,
    max_value=10000,
    module=M,
)
r.setting(
    "api.token_max_days",
    "權杖最長有效天數",
    type="int",
    default=90,
    group=G,
    min_value=1,
    max_value=365,
    module=M,
)
