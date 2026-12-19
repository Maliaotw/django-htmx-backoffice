from django.core.exceptions import PermissionDenied


class MissingPermission(PermissionDenied):
    """缺權限碼。403 頁和 API 錯誤會寫出缺哪個碼。"""

    def __init__(self, code: str):
        self.code = code
        super().__init__(f"缺少權限碼 {code}")


class WrongIdentity(PermissionDenied):
    """帳號身分不能進這個入口（例如後台帳號進超管）。"""
