from django.views.generic import RedirectView, TemplateView

from backoffice.foundation.accounts.access import LOGIN, PUBLIC, RequiredPermMixin


class HomeView(RequiredPermMixin, RedirectView):
    required_perm = PUBLIC
    url = "/me/orders/"


class MyOrdersView(RequiredPermMixin, TemplateView):
    """我的訂單。訂單模組在第 1 期加入；第 0 期先顯示空狀態。"""

    required_perm = LOGIN
    template_name = "portal/orders.html"
