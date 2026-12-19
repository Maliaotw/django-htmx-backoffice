from backoffice.foundation.core.apps import RegistryAppConfig


class CustomersConfig(RegistryAppConfig):
    default = True
    name = "backoffice.domain.customers"
    label = "customers"
    verbose_name = "客戶"
