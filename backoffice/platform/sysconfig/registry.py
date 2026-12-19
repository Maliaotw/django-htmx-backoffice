from backoffice.foundation.core import registry as r

r.permission("sysconfig.setting.view", "檢視系統設定", description="後台的系統設定頁（唯讀）")
r.permission("sysconfig.setting.edit", "修改系統設定", identity=r.SUPERADMIN, sensitive=True)

r.setting("general.shop_name", "商店名稱", type="str", default="晴木選物", group="一般")
r.setting(
    "general.timezone",
    "時區",
    type="choice",
    default="Asia/Taipei",
    group="一般",
    choices=(("Asia/Taipei", "台北（UTC+8）"),),
)
r.setting(
    "general.currency", "幣別", type="choice", default="TWD", group="一般", choices=(("TWD", "新台幣 TWD"),)
)
r.setting(
    "appearance.default_theme",
    "預設主題",
    type="choice",
    default="system",
    group="外觀",
    choices=(("system", "跟隨系統"), ("light", "亮色"), ("dark", "暗色")),
)

# 功能開關：關掉時選單不出現、網址與 API 回 404。
# 每個 view／ViewSet 用 feature = "<名稱>" 宣告屬於哪個功能。
FEATURES = (
    ("pricing", "價格規則與代客下單", "價格選單、建立價格規則、代客下單頁與相關 API"),
    ("reports", "報表中心", "報表中心、各報表頁、報表 CSV 匯出與報表 API"),
    ("dataio", "批次匯入", "匯入匯出頁（CSV 批次改售價、安全庫存）與匯入 API"),
    ("portal_api", "前台 API", "/api/v1/portal/ 底下給顧客 App 用的訂單、工單端點"),
)
for _name, _label, _help in FEATURES:
    r.setting(f"features.{_name}", _label, type="bool", default=True, group="功能開關", help=_help)
