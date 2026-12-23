from django.core.exceptions import PermissionDenied


class MissingPermission(PermissionDenied):
    """缺權限碼。403 頁和 API 錯誤會寫出缺哪個碼。"""

    def __init__(self, code: str):
        self.code = code
        super().__init__(f"缺少權限碼 {code}")


class WrongIdentity(PermissionDenied):
    """帳號身分不能進這個入口（例如後台帳號進超管）。"""


class DemoReadOnly(PermissionDenied):
    """公開示範站（DEMO_READONLY）不開放改全站設定：功能開關、系統設定、角色與人員。

    有權限碼也一樣擋，因為示範站所有訪客共用同一份設定，一個人關掉功能，下一個人看到的就是壞掉的站。
    """

    def __init__(self, code: str):
        self.code = code
        super().__init__("示範站不開放修改這項設定，大家共用同一份示範資料；本機用 docker compose 起來就能改")
