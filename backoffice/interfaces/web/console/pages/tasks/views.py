"""任務中心：我的任務（主管可切到部門）、進度輪詢、取消、重試、結果下載。"""

from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views import View

from backoffice.foundation.accounts.access import LOGIN, RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import Filter, HtmxListView, done, toast, trigger
from backoffice.platform.tasks import services
from backoffice.platform.tasks.jobs import demo_report
from backoffice.platform.tasks.models import TaskRun


def _visible(request):
    return services.visible_runs(request.user, department=request.GET.get("view") == "dept")


class TaskListView(HtmxListView):
    required_perm = LOGIN
    menu = MenuItem("平台", "任務中心", icon="tasks", order=10)
    template_name = "console/tasks/list.html"
    search_fields = ("display_name",)
    sort_fields = {"created_at": "created_at", "status": "status", "name": "display_name"}
    default_sort = "-created_at"
    filters = (Filter("status", "狀態", TaskRun.Status.choices),)
    changed_event = "tasks:changed"

    def get_queryset(self):
        return _visible(self.request)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_manage"] = has_perm(self.request.user, "tasks.run.manage")
        ctx["view"] = self.request.GET.get("view", "mine")
        return ctx


class TaskRowView(RequiredPermMixin, View):
    """執行中的列每 2 秒輪詢；結束時回 286 讓 htmx 停止輪詢。"""

    required_perm = LOGIN

    def get(self, request, pk):
        run = get_object_or_404(services.visible_runs(request.user, department=True), pk=pk)
        response = render(request, "console/tasks/list.html#row", {"run": run})
        if not run.is_active:
            response.status_code = 286
            trigger(response, {"tasks:changed": {}})
        return response


class TaskCancelView(RequiredPermMixin, View):
    required_perm = LOGIN

    def post(self, request, pk):
        run = get_object_or_404(services.visible_runs(request.user, department=True), pk=pk)
        if services.cancel(request.user, run):
            return done(f"已取消：{run.display_name}", "tasks:changed")
        return trigger(HttpResponse(status=204), {"toast": toast("這個任務已經結束", "warning")})


class TaskRetryView(RequiredPermMixin, View):
    required_perm = LOGIN

    def post(self, request, pk):
        run = get_object_or_404(services.visible_runs(request.user, department=True), pk=pk)
        try:
            services.retry(request.user, run)
        except ValueError as exc:
            return trigger(HttpResponse(status=204), {"toast": toast(str(exc), "error")})
        return done(f"已重新排入：{run.display_name}", "tasks:changed")


class TaskDownloadView(RequiredPermMixin, View):
    """下載結果：重新檢查權限與期限。"""

    required_perm = LOGIN

    def get(self, request, pk):
        run = get_object_or_404(services.visible_runs(request.user, department=True), pk=pk)
        if not services.result_available(run):
            raise Http404("結果檔不存在或已過期")
        return FileResponse(
            run.result_file.open("rb"), as_attachment=True, filename=run.result_file.name.rsplit("/", 1)[-1]
        )


class DemoTaskView(RequiredPermMixin, View):
    """啟動示範任務，展示進度條、取消、重試和完成通知。"""

    required_perm = LOGIN

    def post(self, request):
        fail = request.POST.get("fail") == "1"
        services.submit(
            request.user,
            demo_report,
            owner=str(request.user.pk),
            fail=fail,
            _display_name="示範：產生測試報表" + ("（會失敗）" if fail else ""),
        )
        return done("已排入任務中心", "tasks:changed")
