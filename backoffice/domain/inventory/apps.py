from backoffice.foundation.core.apps import RegistryAppConfig


class InventoryConfig(RegistryAppConfig):
    default = True
    name = "backoffice.domain.inventory"
    label = "inventory"
    verbose_name = "庫存"
