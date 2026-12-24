from backoffice.foundation.core import registry as r

r.permission("customers.customer.view", "檢視客戶", module=__name__)
r.permission(
    "customers.pii.view",
    "看客戶個資全文",
    sensitive=True,
    module=__name__,
    description="電話、Email、地址顯示全文；每次查看都寫稽核",
)
r.permission(
    "customers.segment.view", "看客戶分群", module=__name__, description="分群頁、RFM 熱度圖、依分群篩客戶"
)
r.permission(
    "customers.interaction.view",
    "看客戶互動紀錄",
    module=__name__,
    description="來電、去電、Email、業務拜訪、備註",
)
r.permission("customers.interaction.create", "新增客戶互動紀錄", module=__name__)

G = "客戶"
r.setting(
    "customers.rfm_hour",
    "每天幾點重算客戶分群（0–23）",
    type="int",
    default=3,
    group=G,
    min_value=0,
    max_value=23,
    module=__name__,
    help="beat 啟動時讀取。依最近購買、購買次數、消費金額替每位客戶打 1–5 分並分群。",
)
r.setting(
    "customers.rfm_window_days",
    "分群看幾天內的訂單",
    type="int",
    default=365,
    group=G,
    min_value=30,
    max_value=1095,
    module=__name__,
    help="只算這段期間內已付款的一般訂單；期間內沒消費的客戶不分群。",
)
r.setting(
    "customers.rfm_keep_runs",
    "保留幾次分群紀錄",
    type="int",
    default=14,
    group=G,
    min_value=2,
    max_value=90,
    module=__name__,
    help="客戶頁用來顯示「上次在哪一群」；更舊的快照會刪掉。",
)
r.permission(
    "customers.segment.recompute",
    "手動重算客戶分群",
    module=__name__,
    description="平常每晚自動重算；手動重算交給任務中心",
)
r.permission(
    "customers.tier.recompute",
    "手動執行會員等級升級",
    module=__name__,
    description="平常每晚自動依近一年消費升級；手動執行交給任務中心",
)
r.setting(
    "customers.tier_upgrade_hour",
    "每天幾點檢查會員等級升級（0–23）",
    type="int",
    default=5,
    group=G,
    min_value=0,
    max_value=23,
    module=__name__,
    help="beat 啟動時讀取。依近一年已付款的消費替客戶升級，只升不降；企業客戶不參與。",
)
r.notification_type("customers.tier_upgraded", "會員等級升級", audiences=(r.PORTAL,), module=__name__)
r.outbox_event("customer.tier_upgraded", "會員等級升級", module=__name__)
