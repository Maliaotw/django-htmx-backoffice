from backoffice.foundation.core.apps import RegistryAppConfig


class PricingConfig(RegistryAppConfig):
    default = True
    name = "backoffice.domain.pricing"
    label = "pricing"
    verbose_name = "定價與折扣"
