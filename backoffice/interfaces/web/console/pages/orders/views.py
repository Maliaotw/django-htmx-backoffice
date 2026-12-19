"""訂單：列表、明細、倉庫出貨。退款從售後工單發起，訂單頁只顯示紀錄。"""

from django.db.models import Q
from django.http import Http404, HttpResponse
from django.views import View
from django.views.generic import TemplateView

from backoffice.domain.aftersales.selectors import tickets_for
from backoffice.domain.orders import selectors
from backoffice.domain.orders.models import Order
from backoffice.domain.orders.services import CARRIERS
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.registry import MenuItem
from backoffice.integration.flows import services as flows
from backoffice.interfaces.web.shared.htmx import Filter, HtmxListView

TABS = [
    ("", "全部"),
    ("pending_payment", "待付款"),
    ("paid,picking", "待出貨"),
    ("shipped", "已出貨"),
    ("completed", "已完成"),
    ("cancelled", "已取消"),
    ("aftersales", "售後中"),
]


class OrderListView(HtmxListView):
    required_perm = "orders.order.view"
    menu = MenuItem("訂單", "訂單列表", icon="cart", order=10)
    template_name = "console/orders/list.html"
    search_fields = ("number", "customer__name", "customer__email")
    sort_fields = {"placed_at": "placed_at", "total": "total", "number": "number"}
    default_sort = "-placed_at"
    changed_event = "orders:changed"
    filters = (
        Filter("payment", "付款狀態", Order.PaymentStatus.choices, lookup="payment_status"),
        Filter("channel", "通路", Order.Channel.choices),
    )

    def get_queryset(self):
        qs = selectors.orders()
        tab = self.request.GET.get("tab", "")
        if tab == "aftersales":
            qs = qs.filter(
                tickets__status__in=["new", "pending_assign", "in_progress", "awaiting_customer"]
            ).distinct()
        elif tab:
            qs = qs.filter(status__in=[s for s in tab.split(",") if s in Order.Status.values])
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["tabs"] = TABS
        ctx["tab"] = self.request.GET.get("tab", "")
        return ctx


class OrderDetailView(RequiredPermMixin, TemplateView):
    required_perm = "orders.order.view"
    template_name = "console/orders/detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        order = selectors.order_detail().filter(number=self.kwargs["number"]).first()
        if order is None:
            raise Http404
        user = self.request.user
        if order.kind == order.Kind.EXCHANGE:
            first = ("建立換貨出貨單", f"來源工單 {order.source_ref}，{order.lines.count()} 項")
        else:
            first = ("下單", f"{order.get_channel_display()}，{order.lines.count()} 項")
        history = [(order.placed_at, *first)]
        for when, label in [
            (order.paid_at, "付款完成"),
            (order.shipped_at, "出貨"),
            (getattr(getattr(order, "shipment", None), "delivered_at", None), "送達"),
            (order.completed_at, "完成"),
            (order.cancelled_at, "取消"),
        ]:
            if when:
                history.append((when, label, ""))
        refunds = list(order.refunds.all())
        for r in refunds:
            when = r.refunded_at or r.created_at
            history.append((when, f"退款 {r.number}", f"{r.amount:,.0f} 元，{r.get_status_display()}"))
        ctx.update(
            order=order,
            refunds=refunds,
            source_ticket=(
                tickets_for(user).filter(number=order.source_ref).first()
                if order.source_ref and has_perm(user, "aftersales.ticket.view")
                else None
            ),
            can_ship=has_perm(user, "orders.order.ship")
            and order.status in (Order.Status.PAID, Order.Status.PICKING),
            carriers=CARRIERS,
            shipment=getattr(order, "shipment", None),
            tickets=tickets_for(user).filter(order=order) if has_perm(user, "aftersales.ticket.view") else [],
            history=sorted(history, key=lambda h: h[0]),
            other_orders=selectors.orders().filter(customer=order.customer).exclude(pk=order.pk)[:5],
        )
        return ctx


class ShipView(RequiredPermMixin, View):
    """倉庫出貨：訂單轉已出貨，保留量同時轉成出貨（同一個交易）。"""

    required_perm = "orders.order.ship"

    def post(self, request, number):
        order = selectors.order_detail().filter(number=number).first()
        if order is None:
            raise Http404
        carrier = request.POST.get("carrier", CARRIERS[0])
        flows.ship_order(request.user, order, carrier=carrier if carrier in CARRIERS else CARRIERS[0])
        response = HttpResponse("")
        response["HX-Refresh"] = "true"
        return response


# ---------- 代客下單 ----------


def _customer(number):
    from backoffice.domain.customers.models import Customer

    number = (number or "").strip().upper()
    return Customer.objects.filter(number=number).first() if number else None


def _items(data):
    from backoffice.domain.catalog.models import SKU

    codes = [c.strip().upper() for c in data.getlist("line_sku")]
    qtys = data.getlist("line_qty")
    skus = {
        s.code: s
        for s in SKU.objects.filter(
            code__in=[c for c in codes if c], status=SKU.Status.ACTIVE
        ).select_related("product__category")
    }
    items, errors, echo = [], [], []
    for code, qty in zip(codes, qtys, strict=False):
        if not code:
            continue  # 沒填 SKU 的列（例如預設那一列）當作空的
        echo.append({"sku": code, "quantity": qty})
        n = int(qty) if str(qty).isdigit() else 0
        if code not in skus:
            errors.append(f"找不到上架中的 SKU「{code}」")
        elif n <= 0:
            errors.append(f"{code} 的數量要大於 0")
        else:
            items.append((skus[code], n))
    return items, errors, echo


class OrderCreateView(RequiredPermMixin, View):
    """代客下單：左邊客戶、品項、收件與付款；右邊價格明細（每次改動都重算，寫出套用了哪些規則）。"""

    required_perm = "orders.order.create"
    feature = "pricing"
    template_name = "console/orders/create.html"

    def page(self, request, *, customer=None, echo=None, errors=(), values=None, status=200):
        from django.shortcuts import render

        from backoffice.domain.catalog import selectors as catalog
        from backoffice.domain.customers.models import Customer
        from backoffice.domain.orders.services import PAYMENT_METHODS

        values = values or {}
        return render(
            request,
            self.template_name,
            {
                "customer": customer,
                "lines": echo or [{"sku": "", "quantity": "1"}],
                "errors": errors,
                "values": values,
                "payment_methods": PAYMENT_METHODS,
                "customers": Customer.objects.filter(tier__in=["business", "gold"]).order_by("number")[:300],
                "skus": catalog.skus().filter(status="active").order_by("code"),
            },
            status=status,
        )

    def get(self, request):
        return self.page(request, customer=_customer(request.GET.get("customer")))

    def post(self, request):
        customer = _customer(request.POST.get("customer"))
        items, errors, echo = _items(request.POST)
        values = {
            k: request.POST.get(k, "")
            for k in ("recipient_name", "recipient_phone", "shipping_address", "payment_method", "note")
        }
        if customer is None:
            errors.insert(0, "找不到這個客戶編號")
        if not items and not errors:
            errors.append("至少要一個品項")
        if not errors:
            try:
                order = flows.place_order(request.user, customer=customer, items=items, **values)
            except DomainError as exc:
                errors.append(str(exc))
            else:
                from django.contrib import messages
                from django.shortcuts import redirect

                messages.success(request, f"已建立訂單 {order.number}，庫存已預留，等倉庫出貨")
                return redirect("console:orders:detail", number=order.number)
        return self.page(request, customer=customer, echo=echo, errors=errors, values=values, status=422)


class QuoteView(RequiredPermMixin, View):
    """代客下單右邊的價格明細：客戶或品項一改就 hx-post 過來重算。"""

    required_perm = "pricing.quote.run"
    feature = "pricing"

    def post(self, request):
        from django.shortcuts import render

        from backoffice.domain.catalog import selectors as catalog

        customer = _customer(request.POST.get("customer"))
        items, errors, _ = _items(request.POST)
        quote = warehouse = stock = None
        if items:
            quote, warehouse, stock = flows.quote_with_stock(customer, items)
            for line in quote.lines:
                line.available = stock.get(line.sku.pk, 0)
        return render(
            request,
            "console/orders/_quote.html",
            {
                "quote": quote,
                "customer": customer,
                "warehouse": warehouse,
                "errors": errors,
                "show_cost": catalog.can_view_cost(request.user),
            },
        )


__all__ = ["OrderCreateView", "OrderDetailView", "OrderListView", "Q", "QuoteView", "ShipView"]
