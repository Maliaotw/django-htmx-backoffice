"""客戶列表（分群、R／F 分數、消費區間篩選，可匯出單一分群名單）與客戶 360 頁、互動紀錄。

手機、Email、地址預設遮罩；看全文要權限，而且每次都寫稽核。
"""

from functools import cached_property

from django import forms
from django.db.models import Count, Max, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import render
from django.views import View
from django.views.generic import TemplateView

from backoffice.domain.aftersales.models import Ticket
from backoffice.domain.customers import segments, selectors, services
from backoffice.domain.customers.models import Customer, Interaction
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core.registry import MenuItem
from backoffice.integration.crm import overview
from backoffice.interfaces.web.shared.forms import StyledFormMixin
from backoffice.interfaces.web.shared.htmx import Filter, HtmxListView, ModalFormView, is_htmx
from backoffice.platform.sysconfig.services import feature_enabled

PAID = [Order.Status.PAID, Order.Status.PICKING, Order.Status.SHIPPED, Order.Status.COMPLETED]


SPEND_RANGES = (
    ("0-1000", "NT$1,000 以下"),
    ("1000-5000", "NT$1,000–5,000"),
    ("5000-20000", "NT$5,000–20,000"),
    ("20000-", "NT$20,000 以上"),
)
SCORES = tuple((str(i), str(i)) for i in range(1, 6))


def _spend_range(qs, values):
    cond = Q()
    for v in values:
        lo, _, hi = v.partition("-")
        part = Q(spent__gte=int(lo))
        if hi:
            part &= Q(spent__lt=int(hi))
        if lo == "0":
            part |= Q(spent__isnull=True)
        cond |= part
    return qs.filter(cond)


class CustomerListView(HtmxListView):
    required_perm = "customers.customer.view"
    menu = MenuItem("客戶", "客戶列表", icon="user", order=10)
    template_name = "console/customers/list.html"
    search_fields = ("name", "number", "city")
    sort_fields = {"name": "name", "spent": "spent", "orders": "order_count", "last": "last_order"}
    default_sort = "-spent"

    def search_extra(self, q):
        # 手機加密了不能模糊搜尋；輸入完整手機時改用雜湊欄位比對
        return selectors.phone_match(q)

    @property
    def can_segment(self) -> bool:
        return has_perm(self.request.user, "customers.segment.view")

    @cached_property
    def filters(self):
        found = [Filter("tier", "等級", Customer.Tier.choices)]
        if self.can_segment:
            found += [
                Filter("segment", "分群", segments.CHOICES),
                Filter("r", "R 分數", SCORES, lookup="r_score", coerce=int),
                Filter("f", "F 分數", SCORES, lookup="f_score", coerce=int),
            ]
        cities = (
            selectors.customers().exclude(city="").values_list("city", flat=True).distinct().order_by("city")
        )
        found += [
            Filter("city", "縣市", [(c, c) for c in cities]),
            Filter("spent", "累計消費", SPEND_RANGES, apply=_spend_range),
        ]
        return tuple(found)

    def get_queryset(self):
        # 每個數字各用一個子查詢：同時 join 訂單和工單會互相放大（3 張工單就把消費算成 3 倍）
        paid = Order.objects.filter(customer=OuterRef("pk"), status__in=PAID, kind=Order.Kind.SALE)
        per_customer = paid.order_by().values("customer")
        tickets = (
            Ticket.objects.filter(customer=OuterRef("pk"), status__in=Ticket.OPEN)
            .order_by()
            .values("customer")
        )
        return selectors.customers().annotate(
            order_count=Coalesce(Subquery(per_customer.annotate(n=Count("pk")).values("n")), 0),
            spent=Subquery(per_customer.annotate(s=Sum("total")).values("s")),
            last_order=Subquery(per_customer.annotate(m=Max("placed_at")).values("m")),
            open_tickets=Coalesce(Subquery(tickets.annotate(n=Count("pk")).values("n")), 0),
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        ctx["contacts"] = {c.pk: selectors.masked_contact(c) for c in ctx["rows"]}
        ctx["can_segment"] = self.can_segment
        # 只篩了一個分群：可以直接匯出這群的名單（走報表註冊表的「分群客戶名單」，背景產生）
        chosen = [v for v in self.request.GET.getlist("segment") if v in segments.BY_KEY]
        if (
            self.can_segment
            and len(chosen) == 1
            and has_perm(user, "dataio.export.run")
            and has_perm(user, "dataio.report.view")
            and feature_enabled("reports")
        ):
            ctx["export_segment"] = segments.get(chosen[0])
        return ctx


def _customer(number) -> Customer:
    customer = selectors.customers().filter(number=number).first()
    if customer is None:
        raise Http404
    return customer


TABS = (
    ("overview", "概覽", None),
    ("orders", "訂單", None),
    ("tickets", "工單", "aftersales.ticket.view"),
    ("interactions", "互動紀錄", "customers.interaction.view"),
    ("prices", "適用價格", "pricing.rule.view"),
)


class CustomerDetailView(RequiredPermMixin, TemplateView):
    """客戶 360：頁首、指標列、頁籤（概覽時間軸、訂單、工單、互動、適用價格）、右側聯絡資訊與分群說明。

    切頁籤用 htmx 只換頁籤內容（網址同步 ?tab=），直接打開網址也會停在那一頁籤。
    """

    required_perm = "customers.customer.view"
    template_name = "console/customers/detail.html"

    def get_template_names(self):
        if is_htmx(self.request) and self.request.headers.get("HX-Target") == "tab-panel":
            return [f"{self.template_name}#panel"]
        return [self.template_name]

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        customer = _customer(self.kwargs["number"])
        tabs = [(key, label) for key, label, perm in TABS if perm is None or has_perm(user, perm)]
        tab = self.request.GET.get("tab", "overview")
        if tab not in {k for k, _ in tabs}:
            tab = "overview"
        ov = overview.build(user, customer)
        ctx.update(
            ov=ov,
            customer=customer,
            contact=ov.contact,
            can_reveal=selectors.can_reveal(user),
            tabs=tabs,
            tab=tab,
            can_add_interaction=has_perm(user, "customers.interaction.create"),
        )
        return ctx


class InteractionForm(StyledFormMixin, forms.Form):
    kind = forms.ChoiceField(label="類型", choices=Interaction.Kind.choices)
    summary = forms.CharField(label="摘要", max_length=120, help_text="一句話說這次聯繫的重點")
    body = forms.CharField(label="內容", required=False, widget=forms.Textarea(attrs={"rows": 4}))
    occurred_at = forms.DateTimeField(
        label="發生時間",
        required=False,
        help_text="空白代表現在",
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M"],
    )
    follow_up_on = forms.DateField(
        label="待追蹤日期",
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )


class InteractionCreateView(ModalFormView):
    required_perm = "customers.interaction.create"
    form_class = InteractionForm
    submit_label = "新增"
    changed_events = ("customer:changed",)

    def get_object(self):
        return _customer(self.kwargs["number"])

    @property
    def title(self):
        return f"新增互動紀錄：{self.object.name}"

    def form_valid(self, form):
        d = form.cleaned_data
        services.add_interaction(
            self.request.user,
            self.object,
            kind=d["kind"],
            summary=d["summary"],
            body=d["body"],
            occurred_at=d["occurred_at"],
            follow_up_on=d["follow_up_on"],
        )

    def get_success_message(self):
        return "已新增互動紀錄"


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
