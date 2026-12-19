from importlib import import_module, util

from django.apps import AppConfig


class RegistryAppConfig(AppConfig):
    """所有本專案 app 的基底：ready() 時載入同層的 registry.py。

    registry.py 在 import 時向各註冊表宣告權限碼、系統設定、通知類型、資料範圍規則等，
    新業務 app 只要寫 registry.py 就能掛上平台功能，不用改平台程式。
    """

    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        module_name = f"{self.name}.registry"
        if util.find_spec(module_name) is not None:
            import_module(module_name)


class CoreConfig(RegistryAppConfig):
    default = True
    name = "backoffice.foundation.core"
    label = "core"
    verbose_name = "核心"

    def ready(self):
        super().ready()
        from . import checks  # noqa: F401  註冊 system checks
