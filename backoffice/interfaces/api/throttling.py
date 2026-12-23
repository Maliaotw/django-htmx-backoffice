"""限流：計數放 cache（正式環境是 Redis），上限在系統設定裡可調。超過回 429 帶 Retry-After。"""

from rest_framework.throttling import SimpleRateThrottle

from backoffice.foundation.core.net import client_ip
from backoffice.platform.sysconfig.services import get as setting

SAFE = ("GET", "HEAD", "OPTIONS")


class _SettingThrottle(SimpleRateThrottle):
    setting_key = ""
    period = "min"

    def get_rate(self):
        return f"{int(setting(self.setting_key))}/{self.period}"

    def get_ident(self, request):
        """和登入防護同一套取法（跳過平台內網位址），不用 DRF 的 NUM_PROXIES。"""
        return client_ip(request) or super().get_ident(request)

    def __init__(self):  # 每次請求重讀設定（設定本身有快取）
        self.rate = self.get_rate()
        self.num_requests, self.duration = self.parse_rate(self.rate)


class AnonThrottle(_SettingThrottle):
    scope = "anon"
    setting_key = "api.rate_anon"

    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            return None
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class UserThrottle(_SettingThrottle):
    scope = "user"
    setting_key = "api.rate_user"

    def get_cache_key(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return None
        ident = f"token:{request.auth.pk}" if getattr(request.auth, "pk", None) else f"user:{request.user.pk}"
        return self.cache_format % {"scope": self.scope, "ident": ident}


class WriteThrottle(_SettingThrottle):
    scope = "write"
    setting_key = "api.rate_write"

    def get_cache_key(self, request, view):
        if request.method in SAFE or not (request.user and request.user.is_authenticated):
            return None
        return self.cache_format % {"scope": self.scope, "ident": request.user.pk}


class HeavyThrottle(_SettingThrottle):
    """用在 view.heavy_actions 列出的 action（AI 重跑）。"""

    scope = "heavy"
    setting_key = "api.rate_heavy"
    period = "hour"

    def get_cache_key(self, request, view):
        if (
            getattr(view, "action", None) not in getattr(view, "heavy_actions", ())
            or not request.user.is_authenticated
        ):
            return None
        return self.cache_format % {"scope": self.scope, "ident": request.user.pk}
