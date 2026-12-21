"""前台（顧客）：我的訂單、訂單明細、申請售後、我的客服工單。資料範圍是「顧客本人」。"""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Sum
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import RedirectView, TemplateView

from backoffice.domain.aftersales import selectors as tickets
from backoffice.domain.aftersales import services as aftersales
from backoffice.domain.aftersales.models import Ticket, TicketAttachment
from backoffice.domain.customers import tiers as tier_rules
from backoffice.domain.customers.models import Customer
from backoffice.domain.customers.selectors import for_user_account
from backoffice.domain.orders import selectors as orders
from backoffice.domain.orders.models import Order
from backoffice.domain.pricing import selectors as pricing
from backoffice.domain.pricing.models import PriceRule
from backoffice.foundation.accounts.access import PUBLIC, RequiredPermMixin
from backoffice.foundation.core.exceptions import DomainError
from backoffice.platform.sysconfig.services import get as setting

CUSTOMER_TYPES = [("exchange", "換貨"), ("return", "退貨"), ("complaint", "客訴"), ("inquiry", "詢問")]
STEPS = [("placed", "已成立"), ("shipped", "已出貨"), ("delivered", "已送達")]


class HomeView(RequiredPermMixin, RedirectView):
    """網站首頁：登入的顧客到會員首頁，沒登入的到登入頁（由 /me/ 的權限檢查導過去）。"""

    required_perm = PUBLIC
    url = "/me/"


OPEN_TICKET = (
    *Ticket.OPEN,
    Ticket.Status.APPROVED,
    Ticket.Status.AWAITING_RECEIPT,
    Ticket.Status.INSPECTED,
    Ticket.Status.AWAITING_REFUND,
)

# 顧客看到的優惠名稱：不露出後台的分群名稱（顧客不需要知道自己被分在「需喚回」）
OFFER_TITLES = {
    PriceRule.Kind.CUSTOMER: "你的專屬優惠",
    PriceRule.Kind.SEGMENT: "會員回饋優惠",
    PriceRule.Kind.QUANTITY: "多件優惠",
}


def _offer(rule: PriceRule, customer) -> dict:
    if rule.kind == PriceRule.Kind.TIER:
        title = f"{customer.get_tier_display()}會員優惠"
    else:
        title = OFFER_TITLES.get(rule.kind, "優惠")
    if rule.sku_id:
        what = rule.sku.product.name
    elif rule.category_id:
        what = rule.category.name
    else:
        what = "全館商品"
    conditions = [f"同品項 {rule.min_qty} 件以上"] if rule.min_qty > 1 else []
    if rule.ends_at:
        conditions.append(f"到 {timezone.localtime(rule.ends_at):%Y/%m/%d}")
    return {"title": title, "what": what, "discount": rule.discount_label, "conditions": conditions}


PAID = (Order.Status.PAID, Order.Status.PICKING, Order.Status.SHIPPED, Order.Status.COMPLETED)


def _upgrade(customer) -> dict | None:
    """近一年消費與下一級門檻；已經是最高等級或企業客戶就不顯示。"""
    found = tier_rules.next_tier(customer.tier)
    if found is None:
        return None
    upper, threshold = found
    since = timezone.now() - timedelta(days=365)
    spent = (
        Order.objects.filter(
            customer=customer, kind=Order.Kind.SALE, status__in=PAID, paid_at__gte=since
        ).aggregate(s=Sum("total"))["s"]
        or 0
    )
    return {
        "label": dict(Customer.Tier.choices)[upper],
        "spent": spent,
        "threshold": threshold,
        "remaining": max(threshold - spent, 0),
        "percent": min(100, int(spent * 100 / threshold)),
    }


def _greeting() -> str:
    hour = timezone.localtime().hour
    return "早安" if hour < 11 else "午安" if hour < 18 else "晚安"


class MemberHomeView(RequiredPermMixin, TemplateView):
    """會員首頁：等級、我現在有的優惠、進行中的售後、最近的訂單。"""

    required_perm = "portal.order.view"
    template_name = "portal/home.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        customer = for_user_account(self.request.user)
        ctx["customer"] = customer
        ctx["greeting"] = _greeting()
        if customer is None:
            return ctx
        rules = [
            r for r in pricing.applicable_to(customer) if r.kind != PriceRule.Kind.QUANTITY or r.min_qty > 1
        ]
        ctx["offers"] = [_offer(r, customer) for r in rules]
        ctx["open_tickets"] = list(
            tickets.for_customer(customer).filter(status__in=OPEN_TICKET).order_by("-created_at")[:5]
        )
        ctx["recent_orders"] = list(orders.for_customer(customer).order_by("-placed_at")[:3])
        ctx["order_count"] = orders.for_customer(customer).count()
        ctx["upgrade"] = _upgrade(customer)
        return ctx


def _customer(request):
    customer = for_user_account(request.user)
    if customer is None:
        raise Http404("這個帳號還沒有客戶資料")
    return customer


def _can_apply(order) -> bool:
    shipment = getattr(order, "shipment", None)
    if shipment is None or shipment.delivered_at is None:
        return False
    return timezone.now() - shipment.delivered_at <= timedelta(
        days=int(setting("aftersales.return_window_days"))
    )


def _step(order) -> int:
    shipment = getattr(order, "shipment", None)
    if shipment and shipment.delivered_at:
        return 3
    if order.shipped_at:
        return 2
    return 1


class MyOrdersView(RequiredPermMixin, TemplateView):
    required_perm = "portal.order.view"
    template_name = "portal/orders.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        customer = for_user_account(self.request.user)
        rows = list(orders.for_customer(customer).order_by("-placed_at")[:30])
        open_by_order = {}
        for t in tickets.for_customer(customer).filter(status__in=OPEN_TICKET):
            open_by_order.setdefault(t.order_id, t)
        ctx["orders"] = [
            {"order": o, "ticket": open_by_order.get(o.pk), "can_apply": _can_apply(o)} for o in rows
        ]
        return ctx


class OrderDetailView(RequiredPermMixin, TemplateView):
    required_perm = "portal.order.view"
    template_name = "portal/order_detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        order = get_object_or_404(orders.for_customer(_customer(self.request)), number=self.kwargs["number"])
        ctx.update(
            order=order,
            shipment=getattr(order, "shipment", None),
            step=_step(order),
            steps=STEPS,
            can_apply=_can_apply(order),
            window_days=int(setting("aftersales.return_window_days")),
            tickets=tickets.for_customer(order.customer).filter(order=order),
        )
        return ctx


CONDITIONS = ("未使用、吊牌還在", "已拆封試用", "有瑕疵或損壞")


class ApplyView(RequiredPermMixin, View):
    """申請售後：選品項與數量 → 選類型、原因、說明、照片 → 確認。三步在同一頁，前一步填的不會不見。"""

    required_perm = "portal.ticket.create"
    template_name = "portal/apply.html"

    def get_order(self, request, number):
        return get_object_or_404(orders.for_customer(_customer(request)), number=number)

    def render_form(self, request, order, errors=None, data=None, status=200):
        data = data or {}
        can_return = _can_apply(order)
        # 只回填合法的類型（這個值會放進 Alpine 的 x-data）；不能退換的訂單從客訴開始
        allowed = [v for v, _ in CUSTOMER_TYPES if can_return or v not in ("return", "exchange")]
        initial_type = data.get("type") if data.get("type") in allowed else allowed[0]
        rows = []
        for line in order.lines.all():
            try:
                qty = int(data.get(f"qty_{line.pk}", 0) or 0)
            except ValueError:
                qty = 0
            rows.append(
                {
                    "line": line,
                    "qty": qty,
                    "qty_choices": range(min(line.quantity, 3) + 1),
                    "condition": data.get(f"condition_{line.pk}", ""),
                    "exchange": data.get(f"exchange_{line.pk}", ""),
                }
            )
        return render(
            request,
            self.template_name,
            {
                "order": order,
                "rows": rows,
                "conditions": CONDITIONS,
                "types": CUSTOMER_TYPES,
                "can_return": can_return,
                "initial_type": initial_type,
                "errors": errors or [],
                "data": data or {},
                "window_days": int(setting("aftersales.return_window_days")),
            },
            status=status,
        )

    def get(self, request, number):
        return self.render_form(request, self.get_order(request, number))

    def post(self, request, number):
        order = self.get_order(request, number)
        kind = request.POST.get("type", "")
        lines = []
        for line in order.lines.all():
            try:
                qty = int(request.POST.get(f"qty_{line.pk}", "0") or 0)
            except ValueError:
                qty = 0
            if qty > 0:
                lines.append(
                    aftersales.LineIn(
                        line,
                        qty,
                        reason=request.POST.get("reason", "")[:200],
                        condition=request.POST.get(f"condition_{line.pk}", "")[:100],
                        exchange_note=request.POST.get(f"exchange_{line.pk}", "")[:100],
                    )
                )
        try:
            with transaction.atomic():
                ticket = self._create(request, order, kind, lines)
        except DomainError as exc:
            return self.render_form(request, order, errors=[str(exc)], data=request.POST, status=422)
        return redirect("portal:ticket-detail", number=ticket.number)

    def _create(self, request, order, kind, lines):
        ticket = aftersales.create_ticket(
            request.user,
            customer=order.customer,
            order=order,
            type=kind,
            subject=request.POST.get("subject", ""),
            description=request.POST.get("description", ""),
            lines=lines if kind in ("return", "exchange") else [],
        )
        for upload in request.FILES.getlist("photos")[:5]:
            aftersales.add_attachment(request.user, ticket, upload)
        return ticket


class ContactView(RequiredPermMixin, View):
    """沒有對應訂單的問題（例如訂購前詢問、客訴）。"""

    required_perm = "portal.ticket.create"

    def get(self, request):
        return render(request, "portal/contact.html", {"types": CUSTOMER_TYPES[2:]})

    def post(self, request):
        customer = _customer(request)
        try:
            ticket = aftersales.create_ticket(
                request.user,
                customer=customer,
                type=request.POST.get("type", "inquiry"),
                subject=request.POST.get("subject", ""),
                description=request.POST.get("description", ""),
            )
        except DomainError as exc:
            return render(
                request,
                "portal/contact.html",
                {"types": CUSTOMER_TYPES[2:], "errors": [str(exc)], "data": request.POST},
                status=422,
            )
        return redirect("portal:ticket-detail", number=ticket.number)


class MyTicketsView(RequiredPermMixin, TemplateView):
    required_perm = "portal.ticket.create"
    template_name = "portal/tickets.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["tickets"] = tickets.for_customer(for_user_account(self.request.user)).order_by("-created_at")[
            :50
        ]
        return ctx


def _my_ticket(request, number) -> Ticket:
    return get_object_or_404(tickets.for_customer(_customer(request)), number=number)


class TicketDetailView(RequiredPermMixin, View):
    required_perm = "portal.ticket.create"
    template_name = "portal/ticket_detail.html"

    def render_page(self, request, ticket, errors=None, status=200):
        return render(
            request,
            self.template_name,
            {
                "ticket": ticket,
                "messages_list": tickets.public_timeline(ticket),
                "errors": errors or [],
                "attachments": ticket.attachments.filter(message__isnull=True)
                | ticket.attachments.filter(message__visibility="public"),
            },
            status=status,
        )

    def get(self, request, number):
        return self.render_page(request, _my_ticket(request, number))

    def post(self, request, number):
        ticket = _my_ticket(request, number)
        try:
            with transaction.atomic():
                files = [
                    aftersales.add_attachment(request.user, ticket, f)
                    for f in request.FILES.getlist("files")[:5]
                ]
                aftersales.customer_reply(
                    request.user, ticket, body=request.POST.get("body", ""), attachments=files
                )
        except DomainError as exc:
            return self.render_page(request, ticket, errors=[str(exc)], status=422)
        return redirect("portal:ticket-detail", number=number)


class AttachmentView(RequiredPermMixin, View):
    required_perm = "portal.ticket.create"

    def get(self, request, pk):
        att = get_object_or_404(TicketAttachment.objects.select_related("ticket__customer", "message"), pk=pk)
        if att.ticket.customer.user_id != request.user.pk or (
            att.message and att.message.visibility != "public"
        ):
            raise Http404
        return FileResponse(att.file.open("rb"), filename=att.filename, content_type=att.content_type)
