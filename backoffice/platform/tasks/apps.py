from backoffice.foundation.core.apps import RegistryAppConfig


class TasksConfig(RegistryAppConfig):
    default = True
    name = "backoffice.platform.tasks"
    label = "tasks"
    verbose_name = "任務中心"

    def ready(self):
        super().ready()
        from . import jobs  # noqa: F401  註冊平台自己的任務
