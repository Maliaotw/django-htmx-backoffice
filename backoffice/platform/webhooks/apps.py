from backoffice.foundation.core.apps import RegistryAppConfig


class WebhooksConfig(RegistryAppConfig):
    default = True
    name = "backoffice.platform.webhooks"
    label = "webhooks"
    verbose_name = "Webhook"

    def ready(self):
        super().ready()
        from . import handlers  # noqa: F401
