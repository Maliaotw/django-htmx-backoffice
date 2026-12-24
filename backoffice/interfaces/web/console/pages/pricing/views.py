"""價格與折扣規則：列表、建立與修改（右邊即時試算）、核准、停用；會員等級一覽。"""

from __future__ import annotations

from django.db.models import Count
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views import View
from django.views.generic import TemplateView

from backoffice.domain.catalog import selectors as catalog
from backoffice.domain.catalog.models import SKU
from backoffice.domain.customers import selectors as customer_selectors
from backoffice.domain.customers import tiers as tier_rules
from backoffice.domain.customers.models import Customer
from backoffice.domain.pricing import selectors, services
from backoffice.domain.pricing.models import PriceRule
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.permissions import has_perm
from backoffice.foundation.core import audit
from backoffice.foundation.core.exceptions import DomainError, StaleVersion
from backoffice.foundation.core.registry import MenuItem
from backoffice.integration.crm.tasks import upgrade_tiers
from backoffice.interfaces.web.shared.htmx import (
    Filter,
    HtmxListView,
    ModalFormView,
    done,
    no_content,
    toast,
    trigger,
)
from backoffice.platform.sysconfig.services import get as setting
from backoffice.platform.tasks.services import submit

from .forms import PriceRuleForm, ReasonForm

S = PriceRule.Status
TABS = [
    ("active", "已核准", {"status": S.ACTIVE}),
    ("pending_approval", "待核准", {"status": S.PENDING}),
    ("draft", "草稿與退回", {"status__in": [S.DRAFT, S.REJECTED]}),
    ("disabled", "已停用", {"status": S.DISABLED}),
    ("all", "全部", {}),
]


class RuleListView(HtmxListView):
    required_perm = "pricing.rule.view"
    feature = "pricing"
    menu = MenuItem("價格", "價格與折扣規則", icon="tag", order=10)
    template_name = "console/pricing/list.html"
    search_fields = ("number", "name", "customer__name", "customer__number", "sku__code")
    sort_fields = {"priority": "priority", "number": "number", "starts_at": "starts_at"}
    default_sort = "priority"
    changed_event = "pricing:changed"
    filters = (Filter("kind", "類型", PriceRule.Kind.choices),)

    def tab(self) -> str:
        tab = self.request.GET.get("tab", "active")
        return tab if tab in {t[0] for t in TABS} else "active"

    def get_queryset(self):
        cond = next(c for key, _, c in TABS if key == self.tab())
        return selectors.rules().filter(**cond)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        counts = {
            key: selectors.rules().filter(**c).count() for key, _, c in TABS if key == "pending_approval"
        }
        ctx.update(
            tabs=[(key, label, counts.get(key)) for key, label, _ in TABS],
            tab=self.tab(),
            threshold=services.approval_percent(),
        )
        return ctx


def _rule(number) -> PriceRule:
    rule = selectors.rules().filter(number=number).first()
    if rule is None:
        raise Http404
    return rule


def _simulate_items(data):
    """試算面板的品項：sim_sku / sim_qty 兩個清單。"""
    codes = [c.strip().upper() for c in data.getlist("sim_sku")]
    qtys = data.getlist("sim_qty")
    skus = {
        s.code: s
        for s in SKU.objects.filter(code__in=[c for c in codes if c]).select_related("product__category")
    }
    items, errors = [], []
    for code, qty in zip(codes, qtys, strict=False):
        if not code:
            continue
        if code not in skus:
            errors.append(f"找不到 SKU「{code}」")
            continue
        n = int(qty) if str(qty).isdigit() and int(qty) > 0 else 1
        items.append((skus[code], n))
    return items, errors


class RuleEditView(RequiredPermMixin, View):
    """GET：建立或檢視／修改規則。POST：存草稿或送出（超過門檻自動送核准）。"""

    required_perm = "pricing.rule.view"
    feature = "pricing"
    template_name = "console/pricing/edit.html"

    def page(self, request, rule, form, status=200):
        user = request.user
        can_edit = has_perm(user, "pricing.rule.edit") and (rule is None or rule.status != S.PENDING)
        return render(
            request,
            self.template_name,
            {
                "rule": rule,
                "form": form,
                "can_edit": can_edit,
                "can_decide": rule is not None
                and rule.status == S.PENDING
                and has_perm(user, "pricing.rule.approve")
                and rule.created_by_id != user.pk,
                "own_pending": rule is not None
                and rule.status == S.PENDING
                and rule.created_by_id == user.pk,
                "can_disable": rule is not None
                and has_perm(user, "pricing.rule.edit")
                and rule.status in (S.ACTIVE, S.PENDING),
                "threshold": services.approval_percent(),
                "customers": Customer.objects.filter(tier__in=["business", "gold"]).order_by("number")[:300],
                "skus": catalog.skus().filter(status="active").order_by("code"),
                "sim_customer": rule.customer.number
                if rule and rule.customer_id
                else request.GET.get("customer", "").strip().upper(),
            },
            status=status,
        )

    def get(self, request, number=None):
        if number is None and not has_perm(request.user, "pricing.rule.edit"):
            raise MissingPermission("pricing.rule.edit")
        rule = _rule(number) if number else None
        if rule:
            form = PriceRuleForm(initial=PriceRuleForm.initial_for(rule))
        else:
            prefill = request.GET.get("customer", "").strip().upper()
            form = PriceRuleForm(initial={"customer": prefill, "kind": "customer"} if prefill else None)
        return self.page(request, rule, form)

    def post(self, request, number=None):
        if not has_perm(request.user, "pricing.rule.edit"):
            raise MissingPermission("pricing.rule.edit")
        rule = _rule(number) if number else None
        form = PriceRuleForm(request.POST)
        if not form.is_valid():
            return self.page(request, rule, form, status=422)
        submit = request.POST.get("action") != "draft"
        try:
            if rule is None:
                rule = services.create_rule(request.user, submit=submit, **form.rule_values())
            else:
                raw = request.POST.get("version", "")
                rule = services.update_rule(
                    request.user,
                    rule,
                    expected_version=int(raw) if raw.isdigit() else None,
                    submit=submit,
                    **form.rule_values(),
                )
        except StaleVersion as exc:
            form.add_error(None, f"{exc}，請重新整理再改")
            return self.page(request, rule, form, status=422)
        except DomainError as exc:
            form.add_error(None, str(exc))
            return self.page(request, rule, form, status=422)
        message = {
            S.ACTIVE: f"{rule.number} 已生效",
            S.PENDING: f"{rule.number} 折扣超過 {services.approval_percent()}%，已送營運主管核准",
        }.get(rule.status, f"{rule.number} 已存成草稿")
        response = HttpResponse("")
        response["HX-Redirect"] = f"/console/pricing/rules/{rule.number}/"
        return trigger(response, {"toast": toast(message)})


class SimulateView(RequiredPermMixin, View):
    """規則編輯頁右邊的試算：用表單上還沒存的規則加上現有規則算一次，回價格明細。"""

    required_perm = "pricing.quote.run"
    feature = "pricing"

    def post(self, request):
        number = request.POST.get("sim_customer", "").strip().upper()
        customer = Customer.objects.filter(number=number).first() if number else None
        items, errors = _simulate_items(request.POST)
        draft = None
        form = PriceRuleForm(request.POST)
        if form.is_valid():
            draft = PriceRule(number=request.POST.get("rule_number") or "（這條規則）", **form.rule_values())
            draft.status = S.ACTIVE
        else:
            errors.append("左邊的規則還沒填完整，先用現有的規則算")
        existing = request.POST.get("rule_number", "")
        quote = None
        if items:
            quote = services.quote(
                customer, items, extra_rules=[draft] if draft else [], exclude=[existing] if existing else []
            )
        return render(
            request,
            "console/pricing/_simulate.html",
            {
                "quote": quote,
                "errors": errors,
                "customer": customer,
                "draft": draft,
                "show_cost": catalog.can_view_cost(request.user),
            },
        )


class ApproveView(RequiredPermMixin, View):
    required_perm = "pricing.rule.approve"
    feature = "pricing"

    def post(self, request, number):
        rule = services.approve_rule(request.user, _rule(number))
        response = HttpResponse("")
        response["HX-Refresh"] = "true"
        return trigger(response, {"toast": toast(f"{rule.number} 已核准，開始生效")})


class RejectView(ModalFormView):
    required_perm = "pricing.rule.approve"
    feature = "pricing"
    form_class = ReasonForm
    submit_label = "退回"
    changed_events = ("pricing:changed",)

    def get_object(self):
        return _rule(self.kwargs["number"])

    @property
    def title(self):
        return f"退回 {self.object.number}"

    def form_valid(self, form):
        services.reject_rule(self.request.user, self.object, reason=form.cleaned_data["reason"])

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        if "modal:close" in response.get("HX-Trigger", ""):  # done() 成功
            out = HttpResponse("")
            out["HX-Refresh"] = "true"
            return out
        return response


class DisableView(RequiredPermMixin, View):
    required_perm = "pricing.rule.edit"
    feature = "pricing"

    def post(self, request, number):
        rule = _rule(number)
        try:
            services.disable_rule(request.user, rule)
        except DomainError as exc:
            return done(str(exc), level="error")
        response = HttpResponse("")
        response["HX-Refresh"] = "true"
        return response


class TierView(RequiredPermMixin, TemplateView):
    required_perm = "pricing.rule.view"
    feature = "pricing"
    menu = MenuItem("價格", "會員等級", icon="users", order=20)
    template_name = "console/pricing/tiers.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        counts = dict(Customer.objects.values_list("tier").annotate(n=Count("pk")).values_list("tier", "n"))
        active = list(services.active_rules().filter(kind=PriceRule.Kind.TIER))
        rows = []
        for value, label in Customer.Tier.choices:
            rules = [r for r in active if r.tier == value]
            rows.append({"value": value, "label": label, "count": counts.get(value, 0), "rules": rules})
        ctx.update(
            rows=rows,
            upgrade=tier_rules.rules_text(),
            changes=customer_selectors.recent_tier_changes(10),
            upgrade_hour=setting("customers.tier_upgrade_hour"),
            can_upgrade=has_perm(self.request.user, "customers.tier.recompute"),
            can_view_customer=has_perm(self.request.user, "customers.customer.view"),
        )
        return ctx


class TierUpgradeView(RequiredPermMixin, View):
    """手動檢查會員等級升級：交給任務中心（同一時間只跑一份），結果和每晚的排程一樣。"""

    required_perm = "customers.tier.recompute"
    feature = "pricing"

    def post(self, request):
        run = submit(request.user, upgrade_tiers, _display_name="會員等級自動升級")
        audit.record(request.user, "會員等級.手動升級", run, category="task", target_repr="手動執行")
        return trigger(
            no_content(),
            {"toast": toast("已開始檢查會員等級，完成會通知你"), "tasks:changed": True},
        )
