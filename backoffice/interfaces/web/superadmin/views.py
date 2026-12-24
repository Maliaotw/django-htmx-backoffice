"""超級管理員入口：系統總覽、權限矩陣（第 0 期基本版）、稽核紀錄、系統設定。

一般後台帳號再大也進不來（身分不同），超管也不吃一般 RBAC。
"""

from __future__ import annotations

import json
from collections import OrderedDict

from django import forms
from django.core import checks
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from backoffice.foundation.accounts.access import LOGIN, RequiredPermMixin
from backoffice.foundation.accounts.models import Permission, Role, User
from backoffice.foundation.accounts.services import roles as role_services
from backoffice.foundation.core import audit, catalog, errorlog
from backoffice.foundation.core.models import AuditLog
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.forms import StyledFormMixin
from backoffice.interfaces.web.shared.htmx import (
    Filter,
    HtmxListView,
    ModalFormView,
    done,
    no_content,
    toast,
    trigger,
)
from backoffice.platform.ai import gateway as ai_gateway
from backoffice.platform.sysconfig import services as sysconfig
from backoffice.platform.tasks.models import TaskRun


class OverviewView(RequiredPermMixin, TemplateView):
    required_perm = LOGIN
    menu = MenuItem("首頁", "系統總覽", icon="home", order=0)
    template_name = "superadmin/overview.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        since = timezone.now() - timezone.timedelta(hours=24)
        ctx.update(
            queued=TaskRun.objects.filter(status=TaskRun.Status.QUEUED).count(),
            running=TaskRun.objects.filter(status=TaskRun.Status.RUNNING).count(),
            failed_24h=TaskRun.objects.filter(status=TaskRun.Status.FAILED, created_at__gte=since).count(),
            check_messages=checks.run_checks(tags=["backoffice"]),
            user_counts=dict(User.objects.values_list("kind").annotate(n=Count("pk"))),
            recent_audit=AuditLog.objects.all()[:8],
            ai=ai_gateway.usage_summary(30),
        )
        return ctx


# ---------- 權限矩陣 ----------


def _matrix_context(request) -> dict:
    q = request.GET.get("q", "").strip().lower()
    category = request.GET.get("category", "")
    sensitive_only = request.GET.get("sensitive") == "1"
    roles = list(Role.objects.prefetch_related("permissions").annotate(n=Count("users")))
    perms = Permission.objects.filter(deprecated=False).annotate(n_roles=Count("roles"))
    if q:
        perms = [p for p in perms if q in p.code.lower() or q in p.name.lower()]
    if category:
        perms = [p for p in perms if p.category == category]
    if sensitive_only:
        perms = [p for p in perms if p.sensitive]
    grants = {f"{r.pk}|{p.code}" for r in roles for p in r.permissions.all()}
    # 依左側選單分組（和「我的權限」、角色頁同一份對應），群組名寫「選單群組 › 選單項目」
    groups: OrderedDict[str, list] = OrderedDict()
    for menu_group, rows in catalog.group_by_menu(perms):
        for labels, members in rows:
            groups[f"{menu_group} › {'、'.join(labels) or '其他功能'}"] = members
    return {
        "roles": roles,
        "groups": groups,
        "grants": grants,
        "categories": sorted({p.category for p in Permission.objects.filter(deprecated=False)}),
        "q": request.GET.get("q", ""),
        "category": category,
        "sensitive_only": sensitive_only,
        "version": role_services.matrix_version(),
        "undeclared": [m for m in checks.run_checks(tags=["backoffice"]) if m.id == "backoffice.E001"],
    }


class PermissionMatrixView(RequiredPermMixin, View):
    """列是權限碼、欄是角色。勾格子只改前端的待儲存清單；儲存時一次送出整批差異。"""

    required_perm = "accounts.role.edit"
    menu = MenuItem("設定", "權限矩陣", icon="grid", order=10)
    template_name = "superadmin/permissions.html"

    def get(self, request):
        template = self.template_name
        if request.headers.get("HX-Target") == "matrix-body":
            template += "#matrix"
        return render(request, template, _matrix_context(request))


class MatrixSaveView(RequiredPermMixin, View):
    required_perm = "accounts.role.edit"

    def _parse(self, request) -> list[role_services.Change]:
        try:
            raw = json.loads(request.POST.get("changes", "[]"))
            return [role_services.Change(str(c["role"]), str(c["code"]), bool(c["grant"])) for c in raw]
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("變更格式不正確") from exc

    def post(self, request):
        try:
            changes = self._parse(request)
        except ValueError as exc:
            return trigger(HttpResponse(status=400), {"toast": toast(str(exc), "error")})
        if not changes:
            return trigger(no_content(), {"toast": toast("沒有變更", "warning")})
        if request.POST.get("confirm") != "1":
            # 第一步：回確認 Modal，列出差異與受影響的人
            summary = role_services.preview(changes)
            roles = {str(r.pk): r for r in Role.objects.all()}
            perms = {p.code: p for p in Permission.objects.all()}
            rows = [(roles.get(c.role_id), perms.get(c.code), c.grant) for c in changes]
            return render(
                request,
                "superadmin/matrix_confirm.html",
                {
                    "rows": rows,
                    "summary": summary,
                    "changes_json": request.POST["changes"],
                    "version": request.POST.get("version", ""),
                },
            )
        try:
            result = role_services.apply_matrix(
                request.user,
                changes,
                reason=request.POST.get("reason", ""),
                version=request.POST.get("version", ""),
            )
        except role_services.StaleMatrix:
            return trigger(
                HttpResponse(status=412),
                {"toast": toast("別人剛剛存過權限矩陣，請重新載入；你勾的變更還保留在畫面上", "error")},
            )
        except ValueError as exc:
            return trigger(HttpResponse(status=422), {"toast": toast(str(exc), "error")})
        return done(f"已儲存，影響 {result['users']} 人", "matrix:saved")


class PermissionImpactView(RequiredPermMixin, View):
    """點一個碼：列出它開啟的選單、頁面（來自資源目錄）與用到它的角色。"""

    required_perm = "accounts.role.edit"

    def get(self, request, code):
        perm = Permission.objects.filter(code=code).first()
        roles = Role.objects.filter(permissions__code=code).annotate(n=Count("users"))
        return render(
            request,
            "superadmin/permission_impact.html",
            {
                "perm": perm,
                "code": code,
                "pages": catalog.pages_for_perm(code),
                "endpoints": [e for e in catalog.api_endpoints() if e.required_perm == code],
                "roles": roles,
            },
        )


class PermissionLookupView(RequiredPermMixin, View):
    """查使用者：輸入 Email 或姓名，列出這個人每個有效權限碼來自哪個角色、範圍多大。只讀。"""

    required_perm = "accounts.role.edit"
    template_name = "superadmin/permission_lookup.html"

    def get(self, request):
        from django.db.models import Q

        from backoffice.foundation.accounts.permissions import explain

        q = request.GET.get("q", "").strip()
        picked = None
        if user_id := request.GET.get("user"):
            try:
                picked = User.objects.filter(pk=user_id).first()
            except (ValueError, ValidationError):
                picked = None
        matches = []
        if q and picked is None:
            matches = list(
                User.objects.filter(Q(email__icontains=q) | Q(name__icontains=q)).select_related(
                    "department"
                )[:10]
            )
            if len(matches) == 1:
                picked = matches[0]
        context = {"q": q, "matches": matches, "picked": picked}
        if picked is not None:
            rows = explain(picked)
            groups: OrderedDict[str, list] = OrderedDict()
            for row in rows:
                groups.setdefault(row["perm"].category, []).append(row)
            context |= {
                "groups": groups,
                "count": len(rows),
                "roles": list(picked.roles.all()),
                "scope_labels": dict(Role.Scope.choices),
            }
        template = self.template_name
        if request.headers.get("HX-Target") == "lookup-result":
            template += "#result"
        return render(request, template, context)


class RoleForm(StyledFormMixin, forms.Form):
    name = forms.CharField(label="名稱", max_length=100)
    key = forms.SlugField(label="代碼", max_length=50, help_text="英文小寫與連字號")
    identity = forms.ChoiceField(label="身分", choices=[("console", "後台"), ("portal", "前台")])
    scope = forms.ChoiceField(label="資料範圍", choices=Role.Scope.choices)
    description = forms.CharField(label="說明", max_length=200, required=False)

    def clean_key(self):
        key = self.cleaned_data["key"]
        if Role.objects.filter(key=key).exists():
            raise forms.ValidationError("代碼已存在")
        return key


class RoleCreateView(ModalFormView):
    required_perm = "accounts.role.edit"
    form_class = RoleForm
    title = "建立角色"
    submit_label = "建立"
    changed_events = ("matrix:saved",)

    def form_valid(self, form):
        role_services.create_role(self.request.user, **form.cleaned_data)


# ---------- 稽核 ----------


class AuditListView(HtmxListView):
    required_perm = "accounts.audit.view"
    menu = MenuItem("設定", "稽核紀錄", icon="log", order=20)
    template_name = "superadmin/audit.html"
    search_fields = ("actor_label", "action", "target_repr", "reason")
    sort_fields = {"created_at": "created_at", "actor": "actor_label", "action": "action"}
    default_sort = "-created_at"
    filters = (
        Filter(
            "category",
            "分類",
            [
                ("permission", "權限變更"),
                ("data", "資料"),
                ("setting", "系統設定"),
                ("task", "任務"),
                ("login", "登入"),
                ("token", "API 權杖"),
            ],
        ),
    )

    def get_queryset(self):
        return AuditLog.objects.all()


# ---------- 錯誤紀錄 ----------


class ErrorLogView(RequiredPermMixin, TemplateView):
    """最近的伺服器錯誤（500 與背景程式的 ERROR log），記在 Redis，只留 50 筆。"""

    required_perm = LOGIN
    menu = MenuItem("平台", "錯誤紀錄", icon="alert", order=20)
    template_name = "superadmin/errors.html"

    def get_context_data(self, **kwargs):
        from datetime import datetime

        ctx = super().get_context_data(**kwargs)
        rows = []
        for e in errorlog.recent():
            rows.append({**e, "at": datetime.fromisoformat(e["at"])})
        ctx["rows"] = rows
        return ctx

    def post(self, request):
        errorlog.clear()
        audit.record(request.user, "系統.清除錯誤紀錄", category="setting")
        return trigger(no_content(), {"toast": toast("已清除錯誤紀錄"), "errors:changed": True})


# ---------- 系統設定 ----------


class SettingsEditView(RequiredPermMixin, View):
    """分組設定頁：每段各自一個表單、各自儲存、留稽核。"""

    required_perm = "sysconfig.setting.edit"
    menu = MenuItem("設定", "系統設定", icon="settings", order=30)
    template_name = "superadmin/settings.html"

    def get(self, request):
        return render(request, self.template_name, {"groups": sysconfig.grouped(), "errors": {}})

    def post(self, request):
        group = request.POST.get("group", "")
        keys = [d.key for g, items in sysconfig.grouped() if g == group for d, _ in items]
        values = {}
        for key in keys:
            definition = next(d for g, items in sysconfig.grouped() for d, _ in items if d.key == key)
            values[key] = (
                (request.POST.get(key) == "on") if definition.type == "bool" else request.POST.get(key, "")
            )
        try:
            changes = sysconfig.set_many(request.user, values)
        except sysconfig.InvalidSetting as exc:
            response = render(
                request,
                self.template_name + "#group",
                {
                    "group": group,
                    "items": [
                        (d, request.POST.get(d.key, v))
                        for g, items in sysconfig.grouped()
                        if g == group
                        for d, v in items
                    ],
                    "errors": getattr(exc, "errors", {}),
                },
                status=422,
            )
            return response
        return done(f"已儲存「{group}」，變更 {len(changes)} 項")


# ---------- 示範資料 ----------


class DemoDataView(RequiredPermMixin, View):
    """示範站的資料狀態與手動重置。重置在背景跑（清掉訪客改過的資料、設定與權杖，重灌一份）。"""

    required_perm = LOGIN
    menu = MenuItem("設定", "示範資料", icon="refresh", order=40)
    template_name = "superadmin/demo.html"
    COOLDOWN = 10 * 60

    def context(self):
        from django.conf import settings

        from backoffice.domain.aftersales.models import Ticket
        from backoffice.domain.customers.models import Customer
        from backoffice.domain.orders.models import Order
        from backoffice.integration.demo.models import DemoState

        state = DemoState.objects.filter(key="default").first()
        return {
            "allowed": settings.DEMO_MODE and getattr(settings, "ENVIRONMENT", "dev") != "prod",
            "state": state,
            "summary": (state.summary if state else {}) or {},
            "counts": {
                "客戶": Customer.objects.count(),
                "訂單": Order.objects.count(),
                "工單": Ticket.objects.count(),
                "進行中的工單": Ticket.objects.filter(status__in=Ticket.OPEN).count(),
            },
            "reset_hour": sysconfig.get("demo.reset_hour"),
        }

    def get(self, request):
        return render(request, self.template_name, self.context())

    def post(self, request):
        from django.core.cache import cache

        from backoffice.foundation.core import audit
        from backoffice.integration.demo.tasks import reset_demo

        if not self.context()["allowed"]:
            return trigger(no_content(), {"toast": toast("正式環境不能重置示範資料", "error")})
        if not cache.add("bo:demo:reset-lock", 1, self.COOLDOWN):
            return trigger(no_content(), {"toast": toast("10 分鐘內已經重置過，請稍後再試", "warning")})
        audit.record(request.user, "示範資料.手動重置", category="system", target_repr="示範資料")
        reset_demo.delay(manual=True, requested_by=request.user.name)
        return trigger(
            no_content(),
            {"toast": toast("已排入重置，約 1 分鐘後完成；完成後所有人都要重新登入")},
        )


# ---------- 功能開關 ----------


def _feature_cards():
    from backoffice.platform.sysconfig.registry import FEATURES

    pages = catalog.pages()
    endpoints = catalog.api_endpoints()
    cards = []
    for name, label, help_text in FEATURES:
        controlled = [p for p in pages if p.feature == name]
        cards.append(
            {
                "name": name,
                "label": label,
                "help": help_text,
                "on": sysconfig.feature_enabled(name),
                "menus": sorted({f"{p.menu.group}／{p.menu.label}" for p in controlled if p.menu}),
                "page_count": len(controlled),
                "api_count": sum(1 for e in endpoints if e.feature == name),
            }
        )
    return cards


class FeaturesView(RequiredPermMixin, View):
    """功能開關：關掉的功能選單消失、網址和 API 回 404。AI 的開關與成本上限也放這頁，方便一起看。"""

    required_perm = "sysconfig.setting.edit"
    menu = MenuItem("設定", "功能開關", icon="toggle", order=25)
    template_name = "superadmin/features.html"

    def context(self):
        ai = [(d, v) for g, items in sysconfig.grouped() for d, v in items if d.key.startswith("ai.")]
        return {"cards": _feature_cards(), "ai_settings": ai}

    def get(self, request):
        return render(request, self.template_name, self.context())


class FeatureToggleView(RequiredPermMixin, View):
    required_perm = "sysconfig.setting.edit"

    def post(self, request, name):
        from backoffice.platform.sysconfig.registry import FEATURES

        if name not in {n for n, _, _ in FEATURES}:
            from django.http import Http404

            raise Http404
        on = request.POST.get("on") == "1"
        sysconfig.set_many(request.user, {f"features.{name}": on})
        card = next(c for c in _feature_cards() if c["name"] == name)
        response = render(request, "superadmin/features.html#card", {"card": card})
        return trigger(response, {"toast": toast(f"已{'開啟' if on else '關閉'}「{card['label']}」")})


# ---------- Webhook ----------


class WebhookEndpointForm(StyledFormMixin, forms.Form):
    name = forms.CharField(label="名稱", max_length=60)
    url = forms.URLField(
        label="網址", max_length=300, required=False, help_text="只接受 https，不能是內網位址"
    )
    events = forms.MultipleChoiceField(label="訂閱的事件", widget=forms.CheckboxSelectMultiple)
    is_active = forms.BooleanField(label="啟用", required=False, initial=True)

    def __init__(self, *args, builtin: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        from backoffice.platform.webhooks import services as webhooks

        self.fields["events"].choices = webhooks.subscribable_events()
        if builtin:
            del self.fields["url"]

    def clean(self):
        data = super().clean()
        if "url" in self.fields and not data.get("url") and not self.errors.get("url"):
            self.add_error("url", "請填網址")
        return data


class WebhooksView(RequiredPermMixin, View):
    """對外事件：每個端點的投遞狀態、失敗區重播、內建收件匣收到什麼。"""

    required_perm = "webhooks.delivery.replay"
    menu = MenuItem("設定", "Webhook", icon="code", order=27)
    template_name = "superadmin/webhooks.html"

    def get(self, request):
        from backoffice.platform.webhooks import selectors
        from backoffice.platform.webhooks.models import WebhookDelivery

        status = request.GET.get("status", "")
        if status not in WebhookDelivery.Status.values:
            status = ""
        endpoints = list(selectors.endpoints())
        ctx = {
            "endpoints": endpoints,
            "deliveries": selectors.deliveries(status),
            "inbox": selectors.inbox(),
            "status": status,
            "statuses": WebhookDelivery.Status.choices,
            "waiting": sum(e.n_waiting for e in endpoints),
        }
        return render(request, self.template_name, ctx)


class WebhookEndpointFormView(ModalFormView):
    required_perm = "webhooks.endpoint.manage"
    form_class = WebhookEndpointForm
    submit_label = "儲存"
    changed_events = ("webhooks:changed",)

    def get_object(self):
        from django.shortcuts import get_object_or_404

        from backoffice.platform.webhooks.models import WebhookEndpoint

        pk = self.kwargs.get("pk")
        return get_object_or_404(WebhookEndpoint, pk=pk) if pk else None

    @property
    def title(self):
        return f"修改「{self.object}」" if self.object else "新增 Webhook 端點"

    def get_form(self, data=None):
        obj = self.object
        initial = {"events": [], "is_active": True}
        if obj:
            initial = {"name": obj.name, "url": obj.url, "events": obj.events, "is_active": obj.is_active}
        return self.form_class(data=data, initial=initial, builtin=bool(obj and obj.is_builtin))

    def form_valid(self, form):
        from backoffice.platform.webhooks import services as webhooks

        data = form.cleaned_data
        webhooks.save_endpoint(
            self.request.user,
            self.object,
            name=data["name"],
            url=data.get("url", ""),
            events=data["events"],
            is_active=data["is_active"],
        )


class WebhookEndpointActionView(RequiredPermMixin, View):
    """端點上的按鈕：送測試事件、模擬失敗（只看重播權限）；重新產生密鑰、刪除（要管理權限）。"""

    required_perm = "webhooks.delivery.replay"

    def post(self, request, pk, action):
        from django.http import Http404
        from django.shortcuts import get_object_or_404

        from backoffice.platform.webhooks import services as webhooks
        from backoffice.platform.webhooks.models import WebhookEndpoint

        endpoint = get_object_or_404(WebhookEndpoint, pk=pk)
        try:
            if action == "ping":
                webhooks.send_ping(request.user, endpoint)
                message = f"已送一筆測試事件給「{endpoint}」"
            elif action == "fail":
                webhooks.simulate_failures(request.user, endpoint, 3)
                message = "收件匣接下來 3 次會回 503，看投遞怎麼重試"
            elif action == "rotate":
                webhooks.rotate_secret(request.user, endpoint)
                message = "已換新的簽章密鑰，接收端要一起更新"
            elif action == "delete":
                webhooks.delete_endpoint(request.user, endpoint)
                message = f"已刪除「{endpoint}」"
            else:
                raise Http404
        except ValueError as exc:
            return trigger(no_content(), {"toast": toast(str(exc), "error")})
        return trigger(no_content(), {"toast": toast(message), "webhooks:changed": {}})


class WebhookReplayView(RequiredPermMixin, View):
    required_perm = "webhooks.delivery.replay"

    def post(self, request, pk):
        from django.shortcuts import get_object_or_404

        from backoffice.platform.webhooks import services as webhooks
        from backoffice.platform.webhooks.models import WebhookDelivery

        delivery = get_object_or_404(WebhookDelivery, pk=pk)
        try:
            webhooks.replay(request.user, delivery)
        except ValueError as exc:
            return trigger(no_content(), {"toast": toast(str(exc), "error")})
        done_toast = toast("已重新送出，結果看下面的投遞紀錄")
        return trigger(no_content(), {"toast": done_toast, "webhooks:changed": {}})
