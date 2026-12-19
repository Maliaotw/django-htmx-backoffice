"""把權限不足與身分不符轉成 403 頁（寫出缺哪個碼）；htmx 請求改回 Toast，不整頁出錯。"""

from django.shortcuts import render

from backoffice.foundation.accounts.exceptions import MissingPermission, WrongIdentity
from backoffice.foundation.core.exceptions import DomainError

from .htmx import is_htmx, toast, trigger


class HtmxErrorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, MissingPermission | WrongIdentity):
            code = getattr(exception, "code", "")
            message = f"缺少權限碼 {code}" if code else str(exception)
            if is_htmx(request):
                response = render(
                    request, "errors/403_fragment.html", {"code": code, "message": message}, status=403
                )
                return trigger(response, {"toast": toast(message, "error")})
            return render(request, "errors/403.html", {"code": code, "message": message}, status=403)
        if isinstance(exception, DomainError) and is_htmx(request):
            # 業務規則擋下（狀態不對、版本過期、欄位不合）：不換畫面，跳錯誤 Toast
            from django.http import HttpResponse

            return trigger(HttpResponse(status=204), {"toast": toast(str(exception), "error")})
        return None
