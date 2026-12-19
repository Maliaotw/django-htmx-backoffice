from backoffice.foundation.core.apps import RegistryAppConfig


class CrmConfig(RegistryAppConfig):
    """客戶關係：從訂單算 RFM 分群、組客戶 360 頁要的跨模組資料。自己不存業務資料。"""

    default = True
    name = "backoffice.integration.crm"
    label = "crm"
    verbose_name = "客戶關係"
