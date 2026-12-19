"""盤點：建盤點單（凍結系統數）→ 盤點表（大字大輸入框，手機也能用）→ 送審 → 差異審核 → 核准調整。"""

from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.utils.html import format_html
from django.views import View
from django.views.generic import TemplateView

from backoffice.domain.inventory import selectors, services
from backoffice.domain.inventory.models import StockCount
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import (
    Filter,
    HtmxListView,
    ModalFormView,
    done,
    is_htmx,
    no_content,
)

from ..stock.views import scope_label
from .forms import OptionalReasonForm, ReasonForm, StockCountCreateForm


class StockCountListView(HtmxListView):
    required_perm = "inventory.stocktake.view"
    menu = MenuItem("庫存", "盤點", icon="clipboard", order=40)
    template_name = "console/stocktakes/list.html"
    search_fields = ("number", "note")
    sort_fields = {"number": "number", "created_at": "created_at"}
    default_sort = "-created_at"
    changed_event = "stocktakes:changed"

    @property
    def filters(self):
        return (
            Filter(
                "warehouse",
                "倉庫",
                [
                    (w.code, w.name)
                    for w in selectors.warehouses(self.request.user, "inventory.stocktake.view")
                ],
                lookup="warehouse__code",
            ),
            Filter("status", "狀態", StockCount.Status.choices),
        )

    def get_queryset(self):
        return selectors.stock_counts(self.request.user).prefetch_related("lines")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        for c in ctx["rows"]:
            lines = list(c.lines.all())
            c.total_lines = len(lines)
            c.counted_lines = sum(1 for line in lines if line.counted_quantity is not None)
            c.diff_lines = sum(1 for line in lines if line.difference)
        ctx["scope_label"] = scope_label(self.request.user, "inventory.stocktake.view")
        return ctx


def _count(request, number) -> StockCount:
    count = selectors.stock_counts(request.user).filter(number=number).first()
    if count is None:
        raise Http404
    return count


class StockCountCreateView(ModalFormView):
    required_perm = "inventory.stocktake.edit"
    form_class = StockCountCreateForm
    title = "建立盤點單"
    submit_label = "建立並開始盤點"

    def warehouses(self):
        return selectors.warehouses(self.request.user, "inventory.stocktake.edit")

    def get_form_kwargs(self):
        return {"warehouses": self.warehouses()}

    def form_valid(self, form):
        d = form.cleaned_data
        self.created = services.create_stock_count(
            self.request.user,
            warehouse=self.warehouses().get(code=d["warehouse"]),
            category=d["category"],
            note=d["note"],
        )

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        if response.get("HX-Reswap") == "none" and getattr(self, "created", None):
            # 建好直接進盤點表
            out = no_content()
            out["HX-Redirect"] = f"/console/stocktakes/{self.created.number}/"
            return out
        return response


class StockCountDetailView(RequiredPermMixin, TemplateView):
    """GET：依狀態顯示盤點表或差異審核。POST（htmx）：存一列實盤數，回「已存」。"""

    required_perm = "inventory.stocktake.view"
    template_name = "console/stocktakes/detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        count = _count(self.request, kwargs["number"])
        lines = list(count.lines.select_related("sku__product"))
        user = self.request.user
        ctx.update(
            count=count,
            lines=lines,
            counted=sum(1 for line in lines if line.counted_quantity is not None),
            diffs=[line for line in lines if line.difference],
            net=sum(line.difference or 0 for line in lines),
            can_edit=has_perm(user, "inventory.stocktake.edit")
            and count.status == StockCount.Status.COUNTING,
            can_approve=has_perm(user, "inventory.stocktake.approve")
            and count.status == StockCount.Status.REVIEW,
            can_cancel=has_perm(user, "inventory.stocktake.edit")
            and count.status in (StockCount.Status.COUNTING, StockCount.Status.REVIEW),
        )
        return ctx

    def post(self, request, number):
        if not has_perm(request.user, "inventory.stocktake.edit"):
            raise MissingPermission("inventory.stocktake.edit")
        count = _count(request, number)
        line_id = request.POST.get("line", "")
        raw = request.POST.get("counted", "").strip()
        try:
            if raw and not raw.isdigit():
                raise DomainError("請填 0 以上的整數")
            services.record_counts(request.user, count, {line_id: raw})
        except DomainError as exc:
            return HttpResponse(format_html('<span class="text-error">{}</span>', exc), status=422)
        if not is_htmx(request):
            return redirect("console:stocktakes:detail", number=number)
        counted = count.lines.filter(counted_quantity__isnull=False).count()
        total = count.lines.count()
        return HttpResponse(
            format_html(
                '<span class="text-success">{}</span>'
                '<span id="count-progress" hx-swap-oob="true">已盤 {} / {}</span>',
                "已存" if raw else "已清除",
                counted,
                total,
            )
        )


class SubmitView(RequiredPermMixin, View):
    required_perm = "inventory.stocktake.edit"

    def post(self, request, number):
        count = _count(request, number)
        try:
            services.submit_stock_count(request.user, count)
        except DomainError as exc:
            return done(str(exc), level="error")
        return done(f"{count.number} 已送審，主管核准後才會調整庫存", "stocktakes:changed")


class ApproveView(RequiredPermMixin, View):
    required_perm = "inventory.stocktake.approve"

    def post(self, request, number):
        count = _count(request, number)
        try:
            result = services.approve_stock_count(request.user, count)
        except DomainError as exc:
            return done(str(exc), level="error")
        return done(
            f"已核准 {count.number}：調整 {result['adjusted']} 個品項，淨差 {result['net']:+d} 件",
            "stocktakes:changed",
            "stock:changed",
        )


class ReturnView(ModalFormView):
    required_perm = "inventory.stocktake.approve"
    form_class = ReasonForm
    submit_label = "退回重盤"
    changed_events = ("stocktakes:changed",)

    def get_object(self):
        return _count(self.request, self.kwargs["number"])

    @property
    def title(self):
        return f"退回 {self.object.number} 重盤"

    def form_valid(self, form):
        services.return_stock_count(self.request.user, self.object, reason=form.cleaned_data["reason"])

    def get_success_message(self):
        return f"{self.object.number} 已退回，盤點人可以修改數量後再送審"


class CancelView(ModalFormView):
    required_perm = "inventory.stocktake.edit"
    form_class = OptionalReasonForm
    submit_label = "取消盤點單"
    changed_events = ("stocktakes:changed",)

    def get_object(self):
        return _count(self.request, self.kwargs["number"])

    @property
    def title(self):
        return f"取消 {self.object.number}（不會調整庫存）"

    def form_valid(self, form):
        services.cancel_stock_count(self.request.user, self.object, reason=form.cleaned_data["reason"])

    def get_success_message(self):
        return f"{self.object.number} 已取消"
