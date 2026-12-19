from backoffice.foundation.core.apps import RegistryAppConfig


class CatalogConfig(RegistryAppConfig):
    default = True
    name = "backoffice.domain.catalog"
    label = "catalog"
    verbose_name = "商品"
