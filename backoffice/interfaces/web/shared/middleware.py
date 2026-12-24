"""把權限不足與身分不符轉成 403 頁（寫出缺哪個碼）；htmx 請求改回 Toast，不整頁出錯。"""

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.http import HttpResponse
from django.shortcuts import render

from backoffice.foundation.accounts.exceptions import DemoReadOnly, MissingPermission, WrongIdentity
from backoffice.foundation.core.exceptions import DomainError

from .htmx import is_htmx, no_content, toast, trigger


class HtmxErrorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if settings.DEMO_MODE and isinstance(exception, ObjectDoesNotExist):
            # 示範資料重置時整批換掉：讀到一半的頁面會找不到剛剛還在的資料。這是預期中的，不是 500
            from backoffice.integration.demo.reset import reset_in_progress

            if reset_in_progress():
                message = "示範資料正在重置，大約 1 分鐘後重新整理就好"
                if is_htmx(request):
                    response = trigger(HttpResponse(status=503), {"toast": toast(message, "warning")})
                else:
                    response = render(request, "errors/demo_resetting.html", {"message": message}, status=503)
                response["Retry-After"] = "30"
                return response
        if isinstance(exception, DemoReadOnly):
            # 示範站唯讀：不是權限不夠，所以 htmx 只跳說明 Toast、畫面不換；整頁請求用 403 頁寫原因
            if is_htmx(request):
                return trigger(no_content(), {"toast": toast(str(exception), "warning")})
            return render(request, "errors/403.html", {"code": "", "message": str(exception)}, status=403)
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

            return trigger(no_content(), {"toast": toast(str(exception), "error")})
        return None


class FeatureGateMiddleware:
    """超管關掉的功能：view 宣告了 feature = "<名稱>" 且開關關著，就回 404（選單也不出現）。

    API 不走這裡（/api/ 由 DRF 的權限類別判斷，回 problem+json）。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        from django.http import Http404

        from backoffice.platform.sysconfig.services import feature_enabled

        if request.path.startswith("/api/"):
            return None
        view = getattr(view_func, "view_class", view_func)
        if not feature_enabled(getattr(view, "feature", None)):
            raise Http404("這個功能目前關閉")
        return None


class AIKeyMiddleware:
    """這次登入貼過自備金鑰的後台人員：這個請求裡的 AI 呼叫改用他的真模型（platform/ai/byo.py）。

    前台顧客不適用。背景任務沒有請求，自然不會用到別人的金鑰。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from backoffice.foundation.core.registry import PORTAL
        from backoffice.platform.ai import byo

        user = getattr(request, "user", None)
        cfg = None
        if user is not None and user.is_authenticated and user.identity != PORTAL:
            cfg = byo.load(user, request.session.session_key)
        token = byo.activate(cfg)
        try:
            return self.get_response(request)
        finally:
            byo.deactivate(token)
