"""view 的權限宣告與檢查。每個 view 都要宣告 required_perm（system check 會擋）。

- 權限碼字串：例如 "accounts.user.view"
- LOGIN：只需登入這個入口
- PUBLIC：不需登入
"""

from __future__ import annotations

from functools import wraps
from urllib.parse import urlencode

from django.http import HttpResponse, HttpResponseRedirect

from backoffice.foundation.core.registry import LOGIN, PUBLIC

from .exceptions import MissingPermission, WrongIdentity
from .permissions import has_perm

__all__ = ["LOGIN", "PUBLIC", "RequiredPermMixin", "check_access", "requires"]


def _login_redirect(request):
    url = f"{request.realm.login_url}?{urlencode({'next': request.get_full_path()})}"
    if request.headers.get("HX-Request"):
        response = HttpResponse(status=401)
        response["HX-Redirect"] = url
        return response
    return HttpResponseRedirect(url)


def check_access(request, code: str | None):
    """回傳 None 表示放行，否則回傳要給使用者的回應（或丟出 403）。"""
    if code is None:
        raise MissingPermission("（未宣告）")
    if code == PUBLIC:
        return None
    user = request.user
    if not user.is_authenticated:
        return _login_redirect(request)
    if user.identity != request.realm.key:
        raise WrongIdentity(f"這個帳號不能進{request.realm.label}")
    if code != LOGIN and not has_perm(user, code):
        raise MissingPermission(code)
    return None


class RequiredPermMixin:
    required_perm: str | None = None
    menu = None

    def get_required_perm(self) -> str | None:
        return self.required_perm

    def dispatch(self, request, *args, **kwargs):
        denied = check_access(request, self.get_required_perm())
        if denied is not None:
            return denied
        return super().dispatch(request, *args, **kwargs)


def requires(code: str, *, menu=None):
    """function view 用的裝飾器。"""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            denied = check_access(request, code)
            if denied is not None:
                return denied
            return view(request, *args, **kwargs)

        wrapper.required_perm = code
        wrapper.menu = menu
        return wrapper

    return decorator
