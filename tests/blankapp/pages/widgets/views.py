from django.http import HttpResponse
from django.views import View

from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.core.registry import MenuItem
from backoffice.platform.sysconfig.services import get as setting


class WidgetListView(RequiredPermMixin, View):
    required_perm = "blankapp.widget.view"
    menu = MenuItem("庫存", "小工具", order=50)

    def get(self, request):
        return HttpResponse(setting("blankapp.greeting"))
