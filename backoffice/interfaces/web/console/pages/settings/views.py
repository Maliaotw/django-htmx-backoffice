from django.views.generic import TemplateView

from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.core.registry import MenuItem
from backoffice.platform.sysconfig.services import grouped


class SettingsView(RequiredPermMixin, TemplateView):
    """後台看得到系統設定但不能改（唯讀）；修改在超級管理員入口。"""

    required_perm = "sysconfig.setting.view"
    menu = MenuItem("設定", "系統設定", icon="settings", order=10)
    template_name = "console/settings.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["groups"] = grouped()
        ctx["readonly"] = True
        return ctx
