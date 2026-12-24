from backoffice.foundation.core import registry as r

M = __name__
r.permission("aftersales.ticket.view", "檢視工單", module=M)
r.permission("aftersales.ticket.create", "代客建立工單", module=M)
r.permission(
    "aftersales.ticket.edit",
    "修改工單分類、審核 AI 建議",
    module=M,
    description="改類型、子原因、急迫度、負責部門；轉待顧客回覆；送主管核准",
)
r.permission("aftersales.ticket.assign", "分派工單", module=M)
r.permission("aftersales.ticket.approve", "核准或駁回退換貨", sensitive=True, module=M)
r.permission("aftersales.ticket.close", "結案", module=M)
r.permission("aftersales.ticket.reply", "回覆顧客與內部備註", module=M, description="留言、上傳附件")
r.permission("portal.ticket.create", "申請售後與回覆客服", identity=r.PORTAL, module=M)

r.scope_rule("aftersales.ticket", department_field="department")

r.notification_type("aftersales.assigned", "工單指派給我", requires=("aftersales.ticket.view",), module=M)
r.notification_type(
    "aftersales.approval_requested", "核准請求", requires=("aftersales.ticket.approve",), module=M
)
r.notification_type("aftersales.sla_breached", "工單逾時", requires=("aftersales.ticket.view",), module=M)
r.notification_type("aftersales.customer_replied", "顧客回覆", requires=("aftersales.ticket.view",), module=M)
r.notification_type("aftersales.updated", "售後進度更新", audiences=(r.PORTAL,), module=M)
r.notification_type(
    "aftersales.flow",
    "退換貨進度（核准、驗收、退款）",
    requires=("aftersales.ticket.view", "inventory.return.inspect", "orders.refund.create"),
    module=M,
)

G = "售後"
r.setting(
    "aftersales.intake_department",
    "新工單先進哪個部門（部門代碼）",
    type="str",
    default="cs-1",
    group=G,
    module=M,
    help="AI 或客服確認分類後，再轉到建議的部門。",
)
for p, (first, resolve) in {1: (24, 120), 2: (8, 72), 3: (4, 48), 4: (1, 24)}.items():
    label = {1: "低", 2: "中", 3: "高", 4: "緊急"}[p]
    r.setting(
        f"aftersales.sla_first_response_hours_p{p}",
        f"急迫度「{label}」首次回覆時限（小時）",
        type="int",
        default=first,
        group=G,
        min_value=1,
        max_value=720,
        module=M,
    )
    r.setting(
        f"aftersales.sla_resolve_hours_p{p}",
        f"急迫度「{label}」結案時限（小時）",
        type="int",
        default=resolve,
        group=G,
        min_value=1,
        max_value=2160,
        module=M,
    )
r.setting(
    "aftersales.approval_threshold",
    "退款需主管核准的門檻（元）",
    type="int",
    default=3000,
    group=G,
    min_value=0,
    max_value=1_000_000,
    module=M,
    help="驗收後的退款金額超過這個數字，要有核准權的主管核准才會退。退換貨本身一律由主管核准。",
)
r.setting(
    "aftersales.return_window_days",
    "送達後幾天內可以申請退換貨",
    type="int",
    default=7,
    group=G,
    min_value=1,
    max_value=90,
    module=M,
)
r.setting(
    "aftersales.attachment_max_mb",
    "附件單檔上限（MB）",
    type="int",
    default=5,
    group=G,
    min_value=1,
    max_value=20,
    module=M,
)
r.setting(
    "aftersales.portal_daily_limit",
    "每位顧客每天最多開幾張工單",
    type="int",
    default=10,
    group=G,
    min_value=1,
    max_value=100,
    module=M,
    help="公開示範站防濫用。",
)
r.setting(
    "aftersales.sla_check_minutes",
    "多久檢查一次逾時（分鐘）",
    type="int",
    default=15,
    group=G,
    min_value=5,
    max_value=60,
    module=M,
    help="beat 啟動時讀取。",
)

r.outbox_event("ticket.created", "工單建立", module=M)
r.outbox_event("ticket.closed", "工單結案", module=M)
