from backoffice.foundation.core import registry as r

r.permission(
    "ai.classify.run",
    "重新跑 AI 分類",
    module=__name__,
    description="手動重跑工單的 AI 建議（會花 API 費用）",
)
r.permission("ai.report.view", "看 AI 分類準確率", module=__name__)

r.notification_type("ai.budget_exceeded", "AI 額度用完", audiences=(r.SUPERADMIN,), module=__name__)

r.setting(
    "ai.enabled",
    "啟用 AI 建議",
    type="bool",
    default=True,
    group="AI",
    module=__name__,
    help="關掉後工單照常由人處理；AI 永遠不會自動改資料，這一項沒有開關。",
)
r.setting(
    "ai.provider",
    "AI 供應商",
    type="choice",
    default="fake",
    group="AI",
    choices=(("fake", "假模型（規則，免費）"),),
    module=__name__,
    help="公開示範站只用假模型；真模型的介面已定，第 3 期由 ai-svc 提供。",
)
r.setting(
    "ai.daily_cost_cap_usd",
    "每日成本上限（美元）",
    type="decimal",
    default="1.00",
    group="AI",
    module=__name__,
    help="超過就停用 AI 建議並通知超級管理員。",
)
r.setting(
    "ai.min_confidence",
    "信心度高於多少才顯示建議（%）",
    type="int",
    default=0,
    group="AI",
    min_value=0,
    max_value=100,
    module=__name__,
)
