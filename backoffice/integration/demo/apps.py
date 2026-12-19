from backoffice.foundation.core.apps import RegistryAppConfig


class DemoConfig(RegistryAppConfig):
    """示範資料：組織、帳號、商品、客戶、訂單、工單。整合層，所以可以用所有業務 app 的 service。"""

    default = True
    name = "backoffice.integration.demo"
    label = "demo"
    verbose_name = "示範資料"

    def ready(self):
        super().ready()
        from . import tasks  # noqa: F401  示範站每天重置
