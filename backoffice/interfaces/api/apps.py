from backoffice.foundation.core.apps import RegistryAppConfig


class ApiConfig(RegistryAppConfig):
    default = True
    name = "backoffice.interfaces.api"
    label = "api"
    verbose_name = "REST API"

    def ready(self):
        super().ready()
        from . import checks, schema  # noqa: F401
