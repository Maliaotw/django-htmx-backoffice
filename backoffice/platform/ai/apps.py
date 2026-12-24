from backoffice.foundation.core.apps import RegistryAppConfig


class AIConfig(RegistryAppConfig):
    default = True
    name = "backoffice.platform.ai"
    label = "ai"
    verbose_name = "AI 閘道"

    def ready(self):
        super().ready()
        from .byo import connect_signals

        connect_signals()
