from backoffice.foundation.core.apps import RegistryAppConfig


class FlowsConfig(RegistryAppConfig):
    default = True
    name = "backoffice.integration.flows"
    label = "flows"
    verbose_name = "跨模組流程"

    def ready(self):
        super().ready()
        from . import handlers  # noqa: F401  訂閱事件
