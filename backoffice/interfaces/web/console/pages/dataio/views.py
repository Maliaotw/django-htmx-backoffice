"""匯入匯出：下載範本 → 上傳 CSV → 看逐列預覽（哪些會改、哪些有錯）→ 按套用交給背景任務。

匯出在報表中心按「匯出 CSV」，這頁列出你最近的匯出，方便回去下載。
"""

from __future__ import annotations

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views import View

from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import toast, trigger
from backoffice.platform.dataio import imports
from backoffice.platform.dataio import services as dataio
from backoffice.platform.dataio.models import ImportJob
from backoffice.platform.tasks.models import TaskRun
from backoffice.platform.tasks.services import result_available

PERM = "dataio.import.run"


def _context(request, **extra):
    user = request.user
    exports = TaskRun.objects.filter(owner=user, task_name="dataio.export_report")[:10]
    return {
        "formats": imports.available(user),
        "jobs": dataio.jobs_for(user)[:20],
        "exports": [(run, result_available(run)) for run in exports],
        **extra,
    }


class DataHomeView(RequiredPermMixin, View):
    required_perm = PERM
    feature = "dataio"
    menu = MenuItem("平台", "匯入匯出", icon="upload", order=15)

    def get(self, request):
        return render(request, "console/dataio/home.html", _context(request))


class TemplateDownloadView(RequiredPermMixin, View):
    required_perm = PERM
    feature = "dataio"

    def get(self, request, key):
        try:
            fmt = imports.get(key)
        except KeyError as exc:
            raise Http404 from exc
        response = HttpResponse(dataio.template_csv(fmt), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{key.replace(".", "-")}-template.csv"'
        return response


class UploadView(RequiredPermMixin, View):
    required_perm = PERM
    feature = "dataio"

    def post(self, request):
        upload = request.FILES.get("file")
        key = request.POST.get("format", "")
        errors = []
        if key not in imports.all_formats():
            errors.append("請選擇匯入格式")
        if upload is None:
            errors.append("請選一個 CSV 檔")
        if not errors:
            try:
                job = dataio.create_import(request.user, key, upload.name, upload.read())
            except DomainError as exc:
                errors.append(str(exc))
            else:
                return redirect("console:dataio:import", number=job.number)
        ctx = _context(request, errors=errors, selected=key)
        return render(request, "console/dataio/home.html", ctx, status=422)


def _job(request, number) -> ImportJob:
    job = dataio.jobs_for(request.user).filter(number=number).first()
    if job is None:
        raise Http404
    return job


class ImportDetailView(RequiredPermMixin, View):
    """預覽與結果。套用中時這個區塊每 2 秒自己更新一次（htmx 輪詢），套用完就停。"""

    required_perm = PERM
    feature = "dataio"

    def get(self, request, number):
        job = _job(request, number)
        template = (
            "console/dataio/_status.html"
            if request.headers.get("HX-Request")
            else "console/dataio/import.html"
        )
        return render(request, template, {"job": job, "run": job.task_run})


class ApplyView(RequiredPermMixin, View):
    required_perm = PERM
    feature = "dataio"

    def post(self, request, number):
        job = _job(request, number)
        try:
            job = dataio.apply_import(request.user, job)
        except DomainError as exc:
            response = render(request, "console/dataio/_status.html", {"job": job, "run": job.task_run})
            return trigger(response, {"toast": toast(str(exc), "error")})
        response = render(request, "console/dataio/_status.html", {"job": job, "run": job.task_run})
        return trigger(response, {"toast": toast(f"開始套用 {job.valid_rows} 列，完成會通知你")})


class DiscardView(RequiredPermMixin, View):
    required_perm = PERM
    feature = "dataio"

    def post(self, request, number):
        job = _job(request, number)
        try:
            dataio.discard_import(request.user, job)
        except DomainError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"已放棄 {job.number}，沒有改到任何資料")
        response = HttpResponse("")
        response["HX-Redirect"] = "/console/data/"
        return response
