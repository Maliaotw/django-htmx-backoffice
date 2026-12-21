"""報表中心：列出你有權限的報表（讀報表註冊表），每張報表可選參數、看圖表與表格、交給背景匯出 CSV。

AI 分類準確率是第 1 期就有的專門頁，報表中心裡放連結。
"""

import json
from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView

from backoffice.domain.aftersales.selectors import ai_accuracy
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import no_content, toast, trigger
from backoffice.platform.dataio import asks, reports
from backoffice.platform.dataio import services as dataio
from backoffice.platform.dataio.reports import InvalidParams


class AIAccuracyView(RequiredPermMixin, TemplateView):
    """主管報表：各欄位採納率、最常被改的類別、信心分數與正確率的關係。資料直接讀 AISuggestionReview。"""

    required_perm = "ai.report.view"
    template_name = "console/reports/ai_accuracy.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        try:
            days = int(self.request.GET.get("days", "30"))
        except ValueError:
            days = 30
        days = days if days in (7, 30, 0) else 30
        data = ai_accuracy(self.request.user, days=days or None)
        buckets = data["confidence_buckets"]
        chart = {
            "xAxis": {
                "type": "category",
                "data": [f"{int(b['min'] * 100)}–{int(b['max'] * 100)}%" for b in buckets],
            },
            "yAxis": [{"type": "value", "name": "正確率 %", "max": 100}, {"type": "value", "name": "筆數"}],
            "tooltip": {"trigger": "axis"},
            "legend": {"data": ["正確率", "筆數"]},
            "palette": "ai",  # AI 相關的圖用紫色（亮暗主題各一組，app.js 換成實際顏色）
            "series": [
                {
                    "name": "正確率",
                    "type": "bar",
                    "data": [
                        round(b["accuracy"] * 100, 1) if b["accuracy"] is not None else None for b in buckets
                    ],
                },
                {"name": "筆數", "type": "line", "yAxisIndex": 1, "data": [b["count"] for b in buckets]},
            ],
        }
        ctx.update(data=data, days=days, chart_json=json.dumps(chart, ensure_ascii=False))
        return ctx


EXAMPLE_QUESTIONS = ("上個月退貨原因", "這週營收多少", "哪一類賣最好", "需喚回的客戶名單", "北倉有哪些快缺貨")


def report_url(query) -> str:
    """參數放在網址上：可以分享，也能直接在報表頁改條件。"""
    return (
        reverse("console:reports:detail", args=[query.report_key])
        + "?"
        + urlencode({**query.params, "ask": query.number})
    )


class AskView(RequiredPermMixin, View):
    """用中文問報表：回條件籤（「我會執行『…』，參數…」），按執行才打開報表。"""

    required_perm = "ai.report_query.run"
    feature = "reports"

    def post(self, request):
        try:
            query = asks.ask(request.user, request.POST.get("question", ""))
        except DomainError as exc:
            response = render(request, "console/reports/_ask_result.html", {"error": str(exc)}, status=422)
            return trigger(response, {"toast": toast(str(exc), "error")})
        ctx = {
            "query": query,
            **asks.describe(request.user, query),
            "has_reports": bool(reports.available(request.user)),
            "edit_url": report_url(query) if query.status == query.Status.PLANNED else "",
        }
        return render(request, "console/reports/_ask_result.html", ctx)


class AskRunView(RequiredPermMixin, View):
    """按「執行」：記下執行時間，轉到報表頁；報表頁用一般的 reports.run() 執行，權限再檢查一次。"""

    required_perm = "dataio.report.view"
    feature = "reports"

    def post(self, request, number):
        query = asks.get(request.user, number)
        asks.mark_executed(request.user, query)
        response = no_content()
        response["HX-Redirect"] = report_url(query)
        return response


class ReportCenterView(RequiredPermMixin, TemplateView):
    required_perm = "dataio.report.view"
    feature = "reports"
    menu = MenuItem("報表", "報表中心", icon="chart", order=0)
    template_name = "console/reports/center.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["groups"] = reports.grouped(self.request.user)
        ctx["show_ai"] = has_perm(self.request.user, "ai.report.view")
        ctx["examples"] = EXAMPLE_QUESTIONS
        ctx["can_ask"] = has_perm(self.request.user, "ai.report_query.run")
        return ctx


def _definition(user, key):
    try:
        definition = reports.get(key)
    except KeyError as exc:
        raise Http404 from exc
    if not definition.allowed(user):
        from backoffice.foundation.accounts.exceptions import MissingPermission

        raise MissingPermission(definition.perm)
    return definition


class ReportView(RequiredPermMixin, View):
    """報表頁：參數用一般的 GET 表單（網址可分享），結果是摘要數字、ECharts 圖和表格。"""

    required_perm = "dataio.report.view"
    feature = "reports"

    def get(self, request, key):
        definition = _definition(request.user, key)
        errors = []
        try:
            _, params, result = reports.run(request.user, key, request.GET)
        except InvalidParams as exc:
            errors.append(str(exc))
            _, params, result = reports.run(request.user, key, {})
        options = [(p, p.options(request.user)) for p in definition.params]
        return render(
            request,
            "console/reports/detail.html",
            {
                "definition": definition,
                "params": params,
                "options": options,
                "result": result,
                "table": result.table(),
                "chart_json": json.dumps(result.chart, ensure_ascii=False) if result.chart else "",
                "errors": errors,
                "can_export": has_perm(request.user, "dataio.export.run"),
                "asked": asks.find(request.user, request.GET.get("ask", "")),
                "scope_note": reports.scope_note(request.user, definition),
            },
            status=422 if errors else 200,
        )


class ExportView(RequiredPermMixin, View):
    required_perm = "dataio.export.run"
    feature = "reports"

    def post(self, request, key):
        definition = _definition(request.user, key)
        try:
            run = dataio.export_report(request.user, key, request.POST)
        except InvalidParams as exc:
            response = render(request, "console/reports/_export.html", {"error": str(exc)}, status=422)
            return trigger(response, {"toast": toast(str(exc), "error")})
        response = render(request, "console/reports/_export.html", {"run": run, "definition": definition})
        return trigger(
            response,
            {"toast": toast(f"已開始匯出「{definition.title}」，完成會通知你"), "tasks:changed": True},
        )
