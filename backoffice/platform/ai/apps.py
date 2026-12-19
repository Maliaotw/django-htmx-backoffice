from backoffice.foundation.core.apps import RegistryAppConfig


class AIConfig(RegistryAppConfig):
    default = True
    name = "backoffice.platform.ai"
    label = "ai"
    verbose_name = "AI 閘道"
