import time

from django.conf import settings
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.middleware import SessionMiddleware
from django.utils.cache import patch_vary_headers
from django.utils.http import http_date

from .realms import cookie_settings, realm_for_path


class RealmSessionMiddleware(SessionMiddleware):
    """依網址決定入口，每個入口用自己的 session cookie。

    前台登入的顧客 session 打不了後台，後台帳號的 session 也進不了超管。
    """

    def process_request(self, request):
        request.realm = realm_for_path(request.path_info)
        request.session = self.SessionStore(request.COOKIES.get(request.realm.cookie_name))

    def process_response(self, request, response):
        try:
            accessed = request.session.accessed
            modified = request.session.modified
            empty = request.session.is_empty()
        except AttributeError:
            return response
        name = request.realm.cookie_name
        opts = cookie_settings()
        if name in request.COOKIES and empty:
            response.delete_cookie(name, path=opts["path"], domain=opts["domain"], samesite=opts["samesite"])
            need_vary = True
        else:
            need_vary = accessed
            if (modified or settings.SESSION_SAVE_EVERY_REQUEST) and not empty:
                if request.session.get_expire_at_browser_close():
                    max_age = expires = None
                else:
                    max_age = request.session.get_expiry_age()
                    expires = http_date(time.time() + max_age)
                if response.status_code < 500:
                    try:
                        request.session.save()
                    except UpdateError as exc:
                        raise SessionInterrupted("session 在請求完成前被刪除") from exc
                    response.set_cookie(
                        name,
                        request.session.session_key,
                        max_age=max_age,
                        expires=expires,
                        **opts,
                    )
                    need_vary = True
        if need_vary:
            patch_vary_headers(response, ("Cookie",))
        return response


class DeviceSessionMiddleware:
    """放在 AuthenticationMiddleware 後面：裝置被登出或閒置太久，這個請求就當作沒登入。

    細節見 `services/devices.py`。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        realm = getattr(request, "realm", None)
        if realm is not None and user is not None and user.is_authenticated and user.identity == realm.key:
            from django.contrib.auth import logout

            from .services import devices

            if devices.check(request):
                logout(request)
        return self.get_response(request)


ME_PAGES = {"portal": "/me/profile/", "console": "/console/me/", "superadmin": "/superadmin/me/"}


class TwoFactorRequiredMiddleware:
    """`TWO_FACTOR_REQUIRED` 列出的入口，沒啟用雙重驗證就只能進個人資料頁（去設定）和登出。

    示範站（DEMO_MODE）一律不強制，訪客不會被擋在外面。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        realm = getattr(request, "realm", None)
        required = getattr(settings, "TWO_FACTOR_REQUIRED", set())
        user = getattr(request, "user", None)
        if (
            realm is not None
            and realm.key in required
            and not settings.DEMO_MODE
            and user is not None
            and user.is_authenticated
            and user.identity == realm.key
        ):
            from django.http import HttpResponse, HttpResponseRedirect

            from .services import two_factor

            me = ME_PAGES[realm.key]
            allowed = (me, f"{realm.prefix}logout/", "/accounts/logout/", "/static/")
            if not request.path_info.startswith(allowed) and not two_factor.is_enabled(user):
                target = f"{me}?tab=security"
                if request.headers.get("HX-Request"):
                    response = HttpResponse(status=200)
                    response["HX-Redirect"] = target
                    return response
                return HttpResponseRedirect(target)
        return self.get_response(request)
