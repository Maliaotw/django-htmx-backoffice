"""進貨單：列表、建立（草稿）、明細、下單、分批收貨入庫、取消。"""

from django.db.models import Count, F, Sum
from django.http import Http404
from django.shortcuts import redirect, render
from django.views import View
from django.views.generic import TemplateView

from backoffice.domain.catalog import selectors as catalog
from backoffice.domain.inventory import selectors, services
from backoffice.domain.inventory.models import PurchaseOrder, Warehouse
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import Filter, HtmxListView, ModalFormView, done

from ..stock.views import scope_label
from .forms import CancelForm, PurchaseHeaderForm

TABS = [
    ("", "全部"),
    ("draft", "草稿"),
    ("ordered,partial", "待入庫"),
    ("received", "已入庫"),
    ("cancelled", "已取消"),
]


class PurchaseListView(HtmxListView):
    required_perm = "inventory.po.view"
    menu = MenuItem("庫存", "進貨單", icon="truck", order=30)
    template_name = "console/purchases/list.html"
    search_fields = ("number", "supplier__name", "note")
    sort_fields = {"number": "number", "expected_at": "expected_at", "created_at": "created_at"}
    default_sort = "-created_at"
    changed_event = "purchases:changed"

    @property
    def filters(self):
        return (
            Filter(
                "warehouse",
                "倉庫",
                [(w.code, w.name) for w in selectors.warehouses(self.request.user, "inventory.po.view")],
                lookup="warehouse__code",
            ),
            Filter(
                "supplier", "供應商", [(s.code, s.name) for s in catalog.suppliers()], lookup="supplier__code"
            ),
        )

    def get_queryset(self):
        qs = selectors.purchase_orders(self.request.user).annotate(
            line_count=Count("lines"),
            ordered_qty=Sum("lines__quantity_ordered"),
            received_qty=Sum("lines__quantity_received"),
        )
        if tab := self.request.GET.get("tab", ""):
            qs = qs.filter(status__in=[s for s in tab.split(",") if s in PurchaseOrder.Status.values])
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        for po in ctx["rows"]:
            po.received_pct = round((po.received_qty or 0) / po.ordered_qty * 100) if po.ordered_qty else 0
        ctx.update(
            tabs=TABS,
            tab=self.request.GET.get("tab", ""),
            scope_label=scope_label(self.request.user, "inventory.po.view"),
        )
        return ctx


def _po(request, number) -> PurchaseOrder:
    po = selectors.purchase_orders(request.user).filter(number=number).first()
    if po is None:
        raise Http404
    return po


class PurchaseCreateView(RequiredPermMixin, View):
    """整頁表單：表頭加品項表（品項列用 Alpine 增減，送出時一次驗證）。"""

    required_perm = "inventory.po.edit"
    template_name = "console/purchases/create.html"

    def warehouses(self):
        return selectors.warehouses(self.request.user, "inventory.po.edit").filter(kind=Warehouse.Kind.NORMAL)

    def form(self, data=None):
        return PurchaseHeaderForm(data, warehouses=self.warehouses(), suppliers=catalog.suppliers())

    def render_page(self, form, lines, errors=(), status=200):
        skus = catalog.skus().filter(status="active").order_by("code")
        return render(
            self.request,
            self.template_name,
            {
                "form": form,
                "lines": lines,
                "line_errors": errors,
                "skus": skus,
                "prefill": self.request.GET.get("sku", ""),
            },
            status=status,
        )

    def get(self, request):
        sku = request.GET.get("sku", "")
        return self.render_page(self.form(), [{"sku": sku, "quantity": ""}])

    def post(self, request):
        form = self.form(request.POST)
        raw = list(zip(request.POST.getlist("line_sku"), request.POST.getlist("line_qty"), strict=False))
        lines_in, errors, echo = [], [], []
        skus = {s.code: s for s in catalog.skus().filter(code__in=[c for c, _ in raw if c])}
        for code, qty in raw:
            if not code and not qty:
                continue
            echo.append({"sku": code, "quantity": qty})
            sku = skus.get(code)
            try:
                n = int(qty)
            except ValueError:
                n = 0
            if sku is None:
                errors.append(f"找不到 SKU「{code}」")
            elif n <= 0:
                errors.append(f"{code} 的數量要大於 0")
            else:
                lines_in.append(services.POLineIn(sku, n))
        if not echo:
            errors.append("至少要有一個品項")
        if form.is_valid() and not errors:
            d = form.cleaned_data
            try:
                po = services.create_purchase_order(
                    request.user,
                    supplier=d["supplier"],
                    warehouse=self.warehouses().get(code=d["warehouse"]),
                    lines=lines_in,
                    expected_at=d["expected_at"],
                    note=d["note"],
                )
            except DomainError as exc:
                errors.append(str(exc))
            else:
                return redirect("console:purchases:detail", number=po.number)
        return self.render_page(form, echo or [{"sku": "", "quantity": ""}], errors, status=422)


class PurchaseDetailView(RequiredPermMixin, TemplateView):
    required_perm = "inventory.po.view"
    template_name = "console/purchases/detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        po = _po(self.request, kwargs["number"])
        lines = po.lines.select_related("sku__product").annotate(
            outstanding_qty=F("quantity_ordered") - F("quantity_received")
        )
        user = self.request.user
        totals = po.lines.aggregate(o=Sum("quantity_ordered"), r=Sum("quantity_received"))
        ctx.update(
            po=po,
            lines=lines,
            receipts=po.receipts.select_related("received_by").prefetch_related("lines__po_line__sku"),
            received_pct=round((totals["r"] or 0) / totals["o"] * 100) if totals["o"] else 0,
            can_edit=has_perm(user, "inventory.po.edit"),
            can_receive=has_perm(user, "inventory.po.receive"),
            can_view_cost=catalog.can_view_cost(user),
            total_cost=sum(line.unit_cost * line.quantity_ordered for line in lines),
        )
        return ctx


class PlaceOrderView(RequiredPermMixin, View):
    required_perm = "inventory.po.edit"

    def post(self, request, number):
        po = _po(request, number)
        try:
            services.place_order(request.user, po)
        except DomainError as exc:
            return done(str(exc), level="error")
        return done(f"{po.number} 已下單，等供應商到貨後收貨入庫", "purchases:changed")


class ReceiveView(RequiredPermMixin, View):
    """收貨入庫 Modal：逐行填實收數量，可以分批收。"""

    required_perm = "inventory.po.receive"
    template_name = "console/purchases/receive.html"

    def render_modal(self, po, values=None, error="", status=200):
        lines = po.lines.select_related("sku__product").annotate(
            outstanding_qty=F("quantity_ordered") - F("quantity_received")
        )
        values = values or {}
        rows = [(line, values.get(str(line.pk), line.outstanding_qty)) for line in lines]
        return render(
            self.request, self.template_name, {"po": po, "rows": rows, "error": error}, status=status
        )

    def get(self, request, number):
        return self.render_modal(_po(request, number))

    def post(self, request, number):
        po = _po(request, number)
        values = {k.removeprefix("qty_"): v for k, v in request.POST.items() if k.startswith("qty_")}
        try:
            quantities = {k: int(v or 0) for k, v in values.items()}
            receipt = services.receive(request.user, po, quantities, note=request.POST.get("note", ""))
        except ValueError as exc:
            message = str(exc) if isinstance(exc, DomainError) else "數量要是整數"
            return self.render_modal(po, values, message, status=422)
        total = sum(line.quantity for line in receipt.lines.all())
        po.refresh_from_db()
        return done(
            f"已收貨 {total} 件（{receipt.number}），{po.get_status_display()}；庫存與異動紀錄已更新",
            "purchases:changed",
            "stock:changed",
        )


class CancelView(ModalFormView):
    required_perm = "inventory.po.edit"
    form_class = CancelForm
    submit_label = "取消進貨單"
    changed_events = ("purchases:changed",)

    def get_object(self):
        return _po(self.request, self.kwargs["number"])

    @property
    def title(self):
        return f"取消 {self.object.number}"

    def form_valid(self, form):
        services.cancel_purchase_order(self.request.user, self.object, reason=form.cleaned_data["reason"])

    def get_success_message(self):
        return f"{self.object.number} 已取消"
