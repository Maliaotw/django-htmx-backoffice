"""客戶（第 1 期基本版）：列表與客戶頁。手機、Email、地址預設遮罩；看全文要權限，而且每次都寫稽核。"""

from django.db.models import Count, Max, Q, Sum
from django.http import Http404
from django.shortcuts import render
from django.views import View
from django.views.generic import TemplateView

from backoffice.domain.aftersales.models import Ticket
from backoffice.domain.aftersales.selectors import tickets_for
from backoffice.domain.customers import selectors, services
from backoffice.domain.customers.models import Customer
from backoffice.domain.orders.models import Order
from backoffice.domain.pricing import selectors as pricing
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import Filter, HtmxListView

PAID = [Order.Status.PAID, Order.Status.PICKING, Order.Status.SHIPPED, Order.Status.COMPLETED]


class CustomerListView(HtmxListView):
    required_perm = "customers.customer.view"
    menu = MenuItem("客戶", "客戶列表", icon="user", order=10)
    template_name = "console/customers/list.html"
    search_fields = ("name", "number", "city")
    sort_fields = {"name": "name", "spent": "spent", "orders": "order_count", "last": "last_order"}
    default_sort = "-spent"
    filters = (Filter("tier", "等級", Customer.Tier.choices),)

    def get_queryset(self):
        return selectors.customers().annotate(
            order_count=Count("orders", filter=Q(orders__status__in=PAID), distinct=True),
            spent=Sum("orders__total", filter=Q(orders__status__in=PAID)),
            last_order=Max("orders__placed_at"),
            open_tickets=Count("tickets", filter=Q(tickets__status__in=Ticket.OPEN), distinct=True),
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["contacts"] = {c.pk: selectors.masked_contact(c) for c in ctx["rows"]}
        return ctx


def _customer(number) -> Customer:
    customer = selectors.customers().filter(number=number).first()
    if customer is None:
        raise Http404
    return customer


class CustomerDetailView(RequiredPermMixin, TemplateView):
    required_perm = "customers.customer.view"
    template_name = "console/customers/detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        customer = _customer(self.kwargs["number"])
        orders = customer.orders.all().order_by("-placed_at")
        paid = orders.filter(status__in=PAID)
        stats = paid.aggregate(total=Sum("total"), n=Count("pk"), last=Max("placed_at"))
        returns = Ticket.objects.filter(customer=customer, type__in=["return", "exchange"]).count()
        ctx.update(
            customer=customer,
            contact=selectors.masked_contact(customer),
            can_reveal=selectors.can_reveal(user),
            stats=stats,
            avg=(stats["total"] / stats["n"]) if stats["n"] else None,
            return_rate=(returns / stats["n"] * 100) if stats["n"] else None,
            orders=orders[:20],
            tickets=tickets_for(user).filter(customer=customer)[:20]
            if has_perm(user, "aftersales.ticket.view")
            else None,
            price_rules=list(pricing.rules_for_customer(customer))
            if has_perm(user, "pricing.rule.view")
            else None,
        )
        return ctx


class RevealContactView(RequiredPermMixin, View):
    """按「顯示全文」：要 customers.pii.view，service 會寫一筆稽核。"""

    required_perm = "customers.pii.view"

    def post(self, request, number):
        customer = _customer(number)
        contact = services.reveal_pii(request.user, customer)
        return render(
            request,
            "console/customers/_contact.html",
            {"customer": customer, "contact": contact, "can_reveal": False},
        )
