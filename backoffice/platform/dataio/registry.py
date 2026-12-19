from backoffice.foundation.core import registry as r

r.permission("dataio.report.view", "開報表中心", description="看得到報表中心；每張報表另外看各自的權限碼")
r.permission(
    "dataio.export.run",
    "匯出報表",
    description="把報表結果交給背景任務產生 CSV，到任務中心下載",
)
r.permission(
    "dataio.import.run",
    "批次匯入",
    sensitive=True,
    description="上傳 CSV 批次修改資料；每種格式另外看各自的權限碼（例如改售價要 catalog.sku.edit）",
)
r.scope_rule("dataio.importjob", owner_field="uploaded_by")
r.scope_rule("dataio.reportquery", owner_field="user")

r.setting(
    "dataio.import_max_rows",
    "一次匯入的最多筆數",
    type="int",
    default=500,
    group="匯入匯出",
    min_value=10,
    max_value=5000,
    help="超過就請使用者拆成幾個檔案；免費主機的記憶體有限。",
)
r.setting(
    "dataio.ask_daily_limit",
    "每人每天可以用中文問報表幾次",
    type="int",
    default=30,
    group="匯入匯出",
    min_value=1,
    max_value=500,
    help="每問一次就呼叫一次 AI；接真模型時會花 API 費用。",
)
