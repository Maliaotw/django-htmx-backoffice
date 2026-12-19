from django.conf import settings

from backoffice.platform.sysconfig.registry import FEATURES
from backoffice.platform.sysconfig.services import feature_enabled
from backoffice.platform.sysconfig.services import get as setting

from . import menu
from .docs_views import help_url


def shell(request):
    realm = getattr(request, "realm", None)
    user = getattr(request, "user", None)
    ctx = {
        "realm": realm,
        "realm_shell": f"shell/{realm.key}.html" if realm else "base.html",
        "shop_name": setting("general.shop_name"),
        "demo_mode": settings.DEMO_MODE,
        "default_theme": setting("appearance.default_theme"),
        "features": {name: feature_enabled(name) for name, _, _ in FEATURES},
        "help_url": help_url(request),
    }
    if realm and user is not None and user.is_authenticated and user.identity == realm.key:
        ctx["menu_groups"] = menu.build(request, realm.key)
        ctx["breadcrumb"] = menu.breadcrumb(realm.label, ctx["menu_groups"])
        ctx["user_theme"] = user.theme
    return ctx
