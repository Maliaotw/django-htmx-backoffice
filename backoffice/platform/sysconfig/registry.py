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
