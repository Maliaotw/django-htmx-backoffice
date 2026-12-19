"""報表（第 1 期只有 AI 分類準確率；報表註冊表與報表中心在第 2 期）。"""

import json

from django.views.generic import TemplateView

from backoffice.domain.aftersales.selectors import ai_accuracy
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.core.registry import MenuItem


class AIAccuracyView(RequiredPermMixin, TemplateView):
    """主管報表：各欄位採納率、最常被改的類別、信心分數與正確率的關係。資料直接讀 AISuggestionReview。"""

    required_perm = "ai.report.view"
    menu = MenuItem("報表", "AI 分類準確率", icon="chart", order=10)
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
