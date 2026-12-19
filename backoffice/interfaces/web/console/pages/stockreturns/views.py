"""退貨驗收（倉庫）：售後核准退貨或換貨後會出現一張待收貨的單；包裹到了逐品項點良品、瑕疵，送出就入庫。"""

from django.db.models import Sum
from django.http import Http404
from django.shortcuts import redirect
from django.views.generic import TemplateView

from backoffice.domain.inventory import selectors, services
from backoffice.domain.inventory.models import ReturnReceipt
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import Filter, HtmxListView, is_htmx, toast, trigger

from ..stock.views import scope_label

CODE = "inventory.return.inspect"
TABS = [("awaiting", "待收貨"), ("inspected", "已驗收"), ("cancelled", "已取消"), ("all", "全部")]


class ReturnReceiptListView(HtmxListView):
    required_perm = CODE
    menu = MenuItem("庫存", "退貨驗收", icon="clipboard", order=35)
    template_name = "console/stockreturns/list.html"
    search_fields = ("number", "source_ref", "customer_label")
    sort_fields = {"number": "number", "created_at": "created_at"}
    default_sort = "-created_at"
    changed_event = "returns:changed"

    @property
    def filters(self):
        return (
            Filter(
                "warehouse",
                "倉庫",
                [(w.code, w.name) for w in selectors.warehouses(self.request.user, CODE)],
                lookup="warehouse__code",
            ),
        )

    def tab(self) -> str:
        tab = self.request.GET.get("tab", "awaiting")
        return tab if tab in dict(TABS) else "awaiting"

    def get_queryset(self):
        qs = selectors.return_receipts(self.request.user).annotate(expected=Sum("lines__quantity_expected"))
        if self.tab() != "all":
            qs = qs.filter(status=self.tab())
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(tabs=TABS, tab=self.tab(), scope_label=scope_label(self.request.user, CODE))
        return ctx


def _receipt(request, number) -> ReturnReceipt:
    receipt = selectors.return_receipts(request.user).filter(number=number).first()
    if receipt is None:
        raise Http404
    return receipt


class ReturnReceiptDetailView(RequiredPermMixin, TemplateView):
    """GET：驗收表。POST：送出驗收（每個品項的良品、瑕疵數）。"""

    required_perm = CODE
    template_name = "console/stockreturns/detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        receipt = kwargs.get("receipt") or _receipt(self.request, kwargs["number"])
        defect = selectors.defect_warehouse_for(receipt.warehouse)
        ctx.update(
            receipt=receipt,
            lines=list(receipt.lines.select_related("sku__product")),
            defect_warehouse=defect,
            can_inspect=receipt.status == ReturnReceipt.Status.AWAITING,
            error=kwargs.get("error", ""),
            posted=kwargs.get("posted", {}),
        )
        return ctx

    def post(self, request, number):
        receipt = _receipt(request, number)
        results, posted = {}, {}
        for line in receipt.lines.all():
            good = request.POST.get(f"good_{line.pk}", "").strip()
            defect = request.POST.get(f"defect_{line.pk}", "").strip()
            posted[line.pk] = (good, defect)
            results[str(line.pk)] = (good, defect)
        try:
            for good, defect in results.values():
                if any(v and not v.isdigit() for v in (good, defect)):
                    raise DomainError("數量請填 0 以上的整數")
            services.inspect_return(
                request.user,
                receipt,
                {k: (int(g or 0), int(d or 0)) for k, (g, d) in results.items()},
                note=request.POST.get("note", ""),
            )
        except DomainError as exc:
            ctx = self.get_context_data(number=number, receipt=receipt, error=str(exc), posted=posted)
            return self.render_to_response(ctx, status=422)
        if not is_htmx(request):
            return redirect("console:stockreturns:detail", number=number)
        response = self.render_to_response(self.get_context_data(number=number))
        return trigger(response, {"toast": toast(f"{receipt.number} 已驗收入庫，已通知客服")})
