"""訂單（第 1 期只讀）：列表、明細。出貨、取消、退款與手動建單在第 2 期。"""

from django.db.models import Q
from django.http import Http404
from django.views.generic import TemplateView

from backoffice.domain.aftersales.selectors import tickets_for
from backoffice.domain.orders import selectors
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.registry import MenuItem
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
        history = [(order.placed_at, "下單", f"{order.get_channel_display()}，{order.lines.count()} 項")]
        for when, label in [
            (order.paid_at, "付款完成"),
            (order.shipped_at, "出貨"),
            (getattr(getattr(order, "shipment", None), "delivered_at", None), "送達"),
            (order.completed_at, "完成"),
            (order.cancelled_at, "取消"),
        ]:
            if when:
                history.append((when, label, ""))
        ctx.update(
            order=order,
            shipment=getattr(order, "shipment", None),
            tickets=tickets_for(user).filter(order=order) if has_perm(user, "aftersales.ticket.view") else [],
            history=sorted(history, key=lambda h: h[0]),
            other_orders=selectors.orders().filter(customer=order.customer).exclude(pk=order.pk)[:5],
        )
        return ctx


__all__ = ["OrderDetailView", "OrderListView", "Q"]
