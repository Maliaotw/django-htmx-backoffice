from django.conf import settings

from backoffice.platform.sysconfig.registry import FEATURES
from backoffice.platform.sysconfig.services import feature_enabled
from backoffice.platform.sysconfig.services import get as setting

from . import menu
from .docs_views import help_url

# 前台會員選單：(url 名稱, 文字, 也算在這一項的子頁)；目前頁加 aria-current 並標色
PORTAL_NAV = (
    ("me", "會員首頁", ()),
    ("orders", "我的訂單", ("order-detail", "apply")),
    ("tickets", "客服工單", ("ticket-detail", "contact")),
    ("notifications", "通知", ()),
    ("profile", "個人資料", ()),
)


def shell(request):
    realm = getattr(request, "realm", None)
    user = getattr(request, "user", None)
    ctx = {
        "realm": realm,
        "realm_shell": f"shell/{realm.key}.html" if realm else "base.html",
        "shop_name": setting("general.shop_name"),
        "demo_mode": settings.DEMO_MODE,
        "demo_readonly": getattr(settings, "DEMO_READONLY", False),
        "default_theme": setting("appearance.default_theme"),
        "features": {name: feature_enabled(name) for name, _, _ in FEATURES},
        "help_url": help_url(request),
        "portal_nav": PORTAL_NAV,
    }
    if realm and user is not None and user.is_authenticated and user.identity == realm.key:
        ctx["menu_groups"] = menu.build(request, realm.key)
        ctx["breadcrumb"] = menu.breadcrumb(realm.label, ctx["menu_groups"])
        ctx["user_theme"] = user.theme
    if settings.DEMO_MODE and user is not None and user.is_authenticated:
        from .auth_views import DEMO_ACCOUNTS

        ctx["demo_accounts"] = [(key, label, desc) for key, label, desc, _ in DEMO_ACCOUNTS]
        ctx["demo_current"] = next((label for _, label, _, email in DEMO_ACCOUNTS if email == user.email), "")
    return ctx
