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
        # 可瀏覽 API（瀏覽器打開 API 網址）會用「複製出來的 POST／PATCH 請求」試探要不要畫表單；
        # 那只是試探，不能用一般的 403 例外（會讓整頁變成錯誤頁），改回 DRF 的例外讓它把表單藏起來。
        original = getattr(getattr(request, "_request", None), "method", request.method)
        if request.method != original:
            try:
                return self._check(request, view)
            except MissingPermission as exc:
                raise exceptions.PermissionDenied(str(exc)) from exc
        return self._check(request, view)

    def _check(self, request, view):
        code = required_perm(view)
        if code is None and hasattr(view, "action_map") and getattr(view, "action", None) is None:
            # ViewSet 沒有這個方法（例如可瀏覽 API 試探能不能顯示 POST 表單）：回 405，不是「沒宣告權限碼」
            raise exceptions.MethodNotAllowed(request.method)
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
