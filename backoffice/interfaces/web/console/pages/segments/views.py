"""客戶分群：各分群卡片（人數、佔比、平均消費）、R×F 熱度圖、分群規則說明。點卡片或格子跳到篩好的客戶列表。"""

from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from backoffice.domain.customers import segments, selectors
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core import audit
from backoffice.foundation.core.registry import MenuItem
from backoffice.integration.crm.tasks import compute_segments
from backoffice.interfaces.web.shared.htmx import toast, trigger
from backoffice.platform.tasks.services import submit


class SegmentsView(RequiredPermMixin, TemplateView):
    required_perm = "customers.segment.view"
    menu = MenuItem("客戶", "客戶分群", icon="chart", order=20)
    template_name = "console/segments/index.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        run = selectors.latest_run()
        grid = selectors.rf_heatmap(run)
        base = reverse("console:customers:list")
        cells = [
            {"r": 5 - ri, "f": fi + 1, "n": n, "url": f"{base}?r={5 - ri}&f={fi + 1}"}
            for ri, row in enumerate(grid)
            for fi, n in enumerate(row)
        ]
        top = max([c["n"] for c in cells] or [0]) or 1
        for c in cells:
            # 0–4 五級深淺，給 template 挑背景色；格子本身是連結
            c["level"] = 0 if c["n"] == 0 else max(1, -(-c["n"] * 4 // top))  # 1–4，最多人的格子最深
        rows = [cells[i * 5 : i * 5 + 5] for i in range(5)]
        ctx.update(
            run=run,
            cards=selectors.segment_overview(run),
            heat_rows=rows,
            definitions=segments.SEGMENTS,
            can_recompute=has_perm(self.request.user, "customers.segment.recompute"),
            customers_url=base,
        )
        return ctx


class RecomputeView(RequiredPermMixin, View):
    """手動重算：交給任務中心（同一時間只跑一份）。"""

    required_perm = "customers.segment.recompute"

    def post(self, request):
        run = submit(request.user, compute_segments, _display_name="重算客戶分群（RFM）")
        audit.record(request.user, "客戶分群.重算", run, category="task", target_repr="手動重算")
        return trigger(
            HttpResponse(status=204),
            {
                "toast": toast(f"已開始重算分群（{timezone.localtime():%H:%M}），完成會通知你"),
                "tasks:changed": True,
            },
        )
