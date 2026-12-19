from backoffice.foundation.core.apps import RegistryAppConfig


class SysconfigConfig(RegistryAppConfig):
    default = True
    name = "backoffice.platform.sysconfig"
    label = "sysconfig"
    verbose_name = "系統設定"
