from backoffice.foundation.core.apps import RegistryAppConfig


class OrdersConfig(RegistryAppConfig):
    default = True
    name = "backoffice.domain.orders"
    label = "orders"
    verbose_name = "訂單"
