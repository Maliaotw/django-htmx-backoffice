from backoffice.foundation.core.apps import RegistryAppConfig


class AftersalesConfig(RegistryAppConfig):
    default = True
    name = "backoffice.domain.aftersales"
    label = "aftersales"
    verbose_name = "售後"

    def ready(self):
        super().ready()
        from . import tasks  # noqa: F401  註冊背景任務與事件
