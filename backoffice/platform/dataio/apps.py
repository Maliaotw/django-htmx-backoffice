from backoffice.foundation.core.apps import RegistryAppConfig


class DataioConfig(RegistryAppConfig):
    default = True
    name = "backoffice.platform.dataio"
    label = "dataio"
    verbose_name = "報表與匯入匯出"

    def ready(self):
        super().ready()
        from . import tasks  # noqa: F401  註冊匯出與匯入的背景任務
