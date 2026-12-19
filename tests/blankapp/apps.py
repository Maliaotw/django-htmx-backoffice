from backoffice.foundation.core.apps import RegistryAppConfig


class BlankAppConfig(RegistryAppConfig):
    """驗收用的空白業務 app：只寫 registry.py 和一個頁面，平台的選單、權限、設定就都掛上了。"""

    default = True
    name = "tests.blankapp"
    label = "blankapp"
