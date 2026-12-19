from django.views.generic import TemplateView

from backoffice.foundation.accounts.access import LOGIN, RequiredPermMixin
from backoffice.foundation.accounts.permissions import effective_codes
from backoffice.foundation.core.registry import MenuItem
from backoffice.platform.notifications.services import unread_count
from backoffice.platform.tasks.models import TaskRun


class DashboardView(RequiredPermMixin, TemplateView):
    """儀表板。第 0 期放平台卡片；業務卡片依權限出現，從第 1 期開始加。"""

    required_perm = LOGIN
    menu = MenuItem("首頁", "儀表板", icon="home", order=0)
    template_name = "console/dashboard.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        mine = TaskRun.objects.filter(owner=user)
        ctx.update(
            running=mine.filter(status__in=TaskRun.ACTIVE).count(),
            failed=mine.filter(status=TaskRun.Status.FAILED).count(),
            unread=unread_count(user),
            perm_count=len(effective_codes(user)),
            recent_runs=mine[:5],
        )
        return ctx
