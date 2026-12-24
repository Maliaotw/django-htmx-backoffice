from backoffice.foundation.core import registry as r

r.permission(
    "ai.classify.run",
    "重新跑 AI 分類",
    module=__name__,
    description="手動重跑工單的 AI 建議（會花 API 費用）",
)
r.permission("ai.report.view", "看 AI 分類準確率", module=__name__)
r.permission(
    "ai.reply_draft.run",
    "產生 AI 回覆草稿",
    module=__name__,
    description="工單頁按「AI 草稿」，AI 一段一段寫出回覆草稿到輸入框，客服改完才送出（每按一次呼叫一次 AI）",
)
r.permission(
    "ai.report_query.run",
    "用中文問報表",
    module=__name__,
    description="在報表中心用中文問，AI 從你看得到的報表裡挑一份並帶好條件（每問一次呼叫一次 AI）",
)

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
    help="公開示範站只用假模型。有設 AI_SVC_URL 時由 ai-svc 呼叫供應商，否則在同一個程序裡跑。",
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
r.setting(
    "ai.remote_failures_to_pause",
    "ai-svc 連續失敗幾次就暫停呼叫",
    type="int",
    default=3,
    group="AI",
    min_value=1,
    max_value=20,
    module=__name__,
    help="連不上、逾時或 5xx 才算失敗。暫停期間工單照常由人處理。",
)
r.setting(
    "ai.remote_pause_seconds",
    "暫停呼叫 ai-svc 幾秒",
    type="int",
    default=60,
    group="AI",
    min_value=10,
    max_value=3600,
    module=__name__,
)
r.setting(
    "ai.reply_draft_timeout_seconds",
    "回覆草稿最多產生幾秒",
    type="int",
    default=30,
    group="AI",
    min_value=5,
    max_value=120,
    module=__name__,
    help="串流會佔住網站的一條執行緒，超過就停止；已經出來的文字保留在輸入框。",
)
