"""任務中心：我的任務（主管可切到部門）、進度輪詢、取消、重試、結果下載、執行日誌。"""

from django.contrib import messages
from django.http import FileResponse, Http404, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from backoffice.foundation.accounts.access import LOGIN, RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import Filter, HtmxListView, done, no_content, toast, trigger
from backoffice.platform.tasks import services
from backoffice.platform.tasks.jobs import demo_bulk_import, demo_report
from backoffice.platform.tasks.logs import reader
from backoffice.platform.tasks.models import TaskRun

RESULT_GONE = {
    "expired": "結果檔已經超過保留期限被清掉了，請重新執行這個任務產生新的檔案。",
    "missing": "結果檔已經不在了：服務重新部署或重啟時會清掉本機檔案。請重新執行這個任務產生新的檔案。",
}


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
        return trigger(no_content(), {"toast": toast("這個任務已經結束", "warning")})


class TaskRetryView(RequiredPermMixin, View):
    required_perm = LOGIN

    def post(self, request, pk):
        run = get_object_or_404(services.visible_runs(request.user, department=True), pk=pk)
        try:
            services.retry(request.user, run)
        except ValueError as exc:
            return trigger(no_content(), {"toast": toast(str(exc), "error")})
        return done(f"已重新排入：{run.display_name}", "tasks:changed")


class TaskDownloadView(RequiredPermMixin, View):
    """下載結果：重新檢查權限與期限。"""

    required_perm = LOGIN

    def get(self, request, pk):
        run = get_object_or_404(services.visible_runs(request.user, department=True), pk=pk)
        state = services.result_state(run)
        if state == "none":
            raise Http404("這個任務沒有結果檔")
        if state == "ok":
            try:
                handle = run.result_file.open("rb")
            except FileNotFoundError:  # 剛好在檢查和開檔之間被清掉
                state = "missing"
            else:
                return FileResponse(
                    handle, as_attachment=True, filename=run.result_file.name.rsplit("/", 1)[-1]
                )
        # 通知裡的連結可能很久之後才被點：不給錯誤頁，回到任務明細說明原因
        messages.warning(request, RESULT_GONE[state])
        return redirect("console:tasks:detail", pk=run.pk)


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


class DemoBulkImportView(RequiredPermMixin, View):
    """啟動「模擬大量匯入」：3 萬筆假資料，產生大量日誌、幾個錯誤列和錯誤報告，展示日誌分層。"""

    required_perm = LOGIN

    def post(self, request):
        run = services.submit(request.user, demo_bulk_import, owner=str(request.user.pk))
        response = done("已排入任務中心，正在打開任務明細", "tasks:changed")
        response["HX-Redirect"] = f"/console/tasks/{run.pk}/"
        return response


def _level(request) -> str:
    level = request.GET.get("level", "")
    return level if level in reader.FILTERS else ""


def _run(request, pk):
    return get_object_or_404(services.visible_runs(request.user, department=True, with_logs=True), pk=pk)


class TaskDetailView(RequiredPermMixin, View):
    """任務明細與執行日誌。

    執行中的日誌每 2 秒帶「上次看到的序號」拿新行（讀 Redis 尾段，不打資料庫）。
    """

    required_perm = LOGIN

    def get(self, request, pk):
        run = _run(request, pk)
        level = _level(request)
        batch = reader.recent(run, 0, level)
        first = min((e["s"] for e in batch.entries), default=0)
        ctx = {
            "run": run,
            "batch": batch,
            "level": level,
            "levels": (("", "全部"), ("warning", "警告以上"), ("error", "只看錯誤")),
            "earlier_before": first if first > 1 and run.log_chunks else 0,
            "result_state": services.result_state(run),
            "result_gone": RESULT_GONE,
        }
        template = (
            "console/tasks/detail.html#panel"
            if request.headers.get("HX-Request")
            else "console/tasks/detail.html"
        )
        return render(request, template, ctx)


class TaskLogView(RequiredPermMixin, View):
    """輪詢新的日誌行：回應全部是 OOB（接在後面的行、換掉輪詢器、更新摘要）；任務結束回 286 停止輪詢。"""

    required_perm = LOGIN

    def get(self, request, pk):
        run = _run(request, pk)
        try:
            after = max(0, int(request.GET.get("after", "0")))
        except ValueError:
            after = 0
        level = _level(request)
        batch = reader.recent(run, after, level)
        response = render(
            request, "console/tasks/detail.html#poll", {"run": run, "batch": batch, "level": level}
        )
        if not run.is_active:
            response.status_code = 286
            trigger(response, {"tasks:changed": {}})
        return response


class TaskLogEarlierView(RequiredPermMixin, View):
    """「載入更早的」：從完整日誌（gzip 分段）讀 before 之前的 200 行，只解壓需要的那一段。"""

    required_perm = LOGIN

    def get(self, request, pk):
        run = _run(request, pk)
        try:
            before = int(request.GET.get("before", "0"))
        except ValueError:
            before = 0
        level = _level(request)
        entries, more = reader.earlier(run, before, level) if before > 1 else ([], False)
        first = min((e["s"] for e in entries), default=before)
        return render(
            request,
            "console/tasks/detail.html#earlier",
            {"run": run, "entries": entries, "level": level, "earlier_before": first if more else 0},
        )


class TaskLogDownloadView(RequiredPermMixin, View):
    """下載完整日誌成 .txt：一段一段解壓、邊讀邊送，檔案再大也不會整個讀進記憶體。"""

    required_perm = LOGIN

    def get(self, request, pk):
        run = _run(request, pk)
        response = StreamingHttpResponse(reader.iter_text(run), content_type="text/plain; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="task-{run.pk}.log.txt"'
        return response
