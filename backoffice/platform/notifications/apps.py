from backoffice.foundation.core.apps import RegistryAppConfig


class NotificationsConfig(RegistryAppConfig):
    default = True
    name = "backoffice.platform.notifications"
    label = "notifications"
    verbose_name = "通知中心"

    def ready(self):
        super().ready()
        from . import handlers  # noqa: F401
