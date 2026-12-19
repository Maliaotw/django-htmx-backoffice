"""每個端點宣告剛好一個權限碼（ViewSet 的 required_perms：action → 碼），HasPerm 讀權限註冊表檢查。

資料範圍不在這裡判斷：一律透過 selectors 取物件，不在範圍內就是 404。
"""

from rest_framework import exceptions, permissions

from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.registry import LOGIN, PUBLIC
from backoffice.platform.sysconfig.services import feature_enabled


def required_perm(view) -> str | None:
    perms = getattr(view, "required_perms", None)
    if isinstance(perms, str):
        return perms
    if perms is None:
        return None
    action = getattr(view, "action", None) or {"GET": "get", "POST": "post"}.get(view.request.method, "")
    return perms.get(action)


class HasPerm(permissions.BasePermission):
    def has_permission(self, request, view):
        code = required_perm(view)
        if code is None:
            raise MissingPermission("（未宣告）")
        if not feature_enabled(getattr(view, "feature", None)):
            raise exceptions.NotFound("這個功能目前關閉")
        if code == PUBLIC:
            return True
        user = request.user
        if not user or not user.is_authenticated:
            raise exceptions.NotAuthenticated("請先登入或帶上 API 權杖")
        expected = "customer" if getattr(view, "audience", "staff") == "portal" else "staff"
        if user.kind != expected:
            if expected == "customer":
                raise MissingPermission("（前台 API 只給顧客帳號用）")
            raise MissingPermission("（這個帳號沒有後台 API 權限）")
        if code != LOGIN and not has_perm(user, code):
            raise MissingPermission(code)
        return True
