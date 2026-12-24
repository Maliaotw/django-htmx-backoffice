from backoffice.foundation.core import registry as r

M = __name__
r.permission("inventory.stock.view", "檢視庫存與異動紀錄", module=M)
r.permission(
    "inventory.stock.adjust",
    "調整庫存",
    sensitive=True,
    module=M,
    description="手動增減在庫數量（原因必填）、設定安全庫存",
)
r.permission("inventory.stock.transfer", "倉庫間調撥", module=M)
r.permission("inventory.po.view", "檢視進貨單", module=M)
r.permission("inventory.po.edit", "建立與下單進貨單", module=M, description="建草稿、改品項、下單、取消")
r.permission("inventory.po.receive", "收貨入庫", module=M)
r.permission("inventory.return.inspect", "退貨驗收", module=M, description="良品回庫、瑕疵品進瑕疵倉")
r.permission("inventory.stocktake.view", "檢視盤點單", module=M)
r.permission("inventory.stocktake.edit", "建立盤點單與填寫實盤數", module=M)
r.permission("inventory.stocktake.approve", "核准盤點差異並調整庫存", sensitive=True, module=M)

# 範圍跟著倉庫的負責部門走：北倉的倉管只看得到北倉
for model in ("stocklevel", "stockmovement", "purchaseorder", "stockcount", "returnreceipt"):
    r.scope_rule(f"inventory.{model}", department_field="warehouse__department")
r.scope_rule("inventory.warehouse", department_field="department")

r.notification_type("inventory.low_stock", "低於安全庫存", requires=("inventory.stock.view",), module=M)
r.notification_type("inventory.po_received", "進貨入庫完成", requires=("inventory.po.view",), module=M)
r.notification_type(
    "inventory.stocktake_review", "盤點待審核", requires=("inventory.stocktake.approve",), module=M
)
r.notification_type(
    "inventory.return_expected", "有退貨要寄回", requires=("inventory.return.inspect",), module=M
)

G = "庫存"
r.setting(
    "inventory.low_stock_hour",
    "每天幾點檢查低庫存（0–23）",
    type="int",
    default=7,
    group=G,
    min_value=0,
    max_value=23,
    module=M,
    help="beat 啟動時讀取。低於安全庫存的 SKU 通知倉管與採購，並列出建議採購量。",
)
r.setting(
    "inventory.reorder_cover_days",
    "建議採購量要撐幾天的銷量",
    type="int",
    default=30,
    group=G,
    min_value=7,
    max_value=120,
    module=M,
    help="建議量 = 近 30 天日均銷量 × 天數 + 安全庫存 − 可用 − 在途，最少補到安全庫存。",
)
r.setting(
    "inventory.adjust_limit",
    "單次手動調整的數量上限",
    type="int",
    default=200,
    group=G,
    min_value=1,
    max_value=100_000,
    module=M,
    help="超過上限要改用盤點，留下完整的盤點紀錄。",
)
