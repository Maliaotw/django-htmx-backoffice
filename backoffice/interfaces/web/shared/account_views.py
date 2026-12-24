"""三個入口共用的頁面：通知、個人資料。版型由各入口的 shell 決定。"""

from __future__ import annotations

from django import forms
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views import View

from backoffice.foundation.accounts.access import LOGIN, RequiredPermMixin
from backoffice.foundation.accounts.models import Permission
from backoffice.foundation.accounts.permissions import effective_codes, grants
from backoffice.foundation.accounts.services import devices, two_factor
from backoffice.foundation.core import catalog, registry
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.registry import MenuItem
from backoffice.platform.notifications import services as notifications
from backoffice.platform.notifications.channels import CHANNELS

from .forms import StyledFormMixin
from .htmx import Filter, HtmxListView, done, no_content, toast, trigger


class NotificationListView(HtmxListView):
    required_perm = LOGIN
    menu = MenuItem("平台", "通知中心", icon="bell", order=20)
    template_name = "shared/notifications/list.html"
    sort_fields = {"created_at": "created_at"}
    default_sort = "-created_at"
    changed_event = "notifications:changed"

    @property
    def filters(self):
        types = registry.notification_types(self.request.user.identity)
        return (Filter("type", "類型", [(k, d.label) for k, d in types.items()]),)

    def get_queryset(self):
        qs = notifications.for_user(self.request.user)
        if self.request.GET.get("tab") == "unread":
            qs = qs.filter(read_at__isnull=True)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["type_labels"] = {k: d.label for k, d in registry.notification_types().items()}
        ctx["tab"] = self.request.GET.get("tab", "all")
        return ctx


class NotificationBellView(RequiredPermMixin, View):
    """鈴鐺：load 與每 30 秒輪詢，回未讀數；點開時回最近 8 則。"""

    required_perm = LOGIN

    def get(self, request):
        user = request.user
        if request.GET.get("panel"):
            items = notifications.for_user(user)[:8]
            return render(request, "shared/notifications/panel.html", {"items": items})
        return render(request, "shared/notifications/bell.html", {"unread": notifications.unread_count(user)})


class NotificationReadView(RequiredPermMixin, View):
    required_perm = LOGIN

    def post(self, request, pk=None):
        if pk is not None:
            n = get_object_or_404(notifications.for_user(request.user), pk=pk)
            notifications.mark_read(request.user, [n.pk])
            if n.url and request.POST.get("go"):
                response = no_content()
                response["HX-Redirect"] = n.url
                return response
            return done("已標為已讀", "notifications:changed")
        ids = request.POST.getlist("ids") or None
        count = notifications.mark_read(request.user, ids)
        return done(f"已將 {count} 則標為已讀", "notifications:changed", "batch:clear")


class ProfileForm(StyledFormMixin, forms.Form):
    name = forms.CharField(label="姓名", max_length=100)
    theme = forms.ChoiceField(
        label="主題", choices=[("system", "跟隨系統"), ("light", "亮色"), ("dark", "暗色")]
    )


class StyledPasswordForm(StyledFormMixin, PasswordChangeForm):
    pass


class ShippingForm(StyledFormMixin, forms.Form):
    """前台顧客的手機與收件地址（客戶資料，不是帳號資料）。"""

    phone = forms.CharField(label="手機", max_length=20, required=False, help_text="例如 0912-345-678")
    city = forms.CharField(label="縣市", max_length=20, required=False)
    address = forms.CharField(label="收件地址", max_length=200, required=False)


def notification_types_for(user) -> dict:
    """偏好頁只列這個人可能收到的通知：身分對、而且有它要的任一個權限碼（超管什麼都有）。"""
    codes = set(effective_codes(user))
    superadmin = getattr(user, "is_superadmin", False)
    return {
        k: d
        for k, d in registry.notification_types(user.identity).items()
        if not d.requires or superadmin or codes & set(d.requires)
    }


def _customer_of(user):
    from backoffice.domain.customers.selectors import for_user_account

    return for_user_account(user) if user.kind == user.Kind.CUSTOMER else None


# 個人資料頁的分頁籤；帳號安全相關的新設定（登入裝置、雙重驗證）放「登入與安全」
PROFILE_TABS = [
    ("profile", "基本資料"),
    ("notifications", "通知偏好"),
    ("permissions", "我的權限"),
    ("security", "登入與安全"),
]
# 後台人員多一個分頁：貼自己的免費金鑰，試用真的 AI 模型（只存在這次登入）
STAFF_TABS = [*PROFILE_TABS, ("ai", "AI 模型")]


class AIKeyForm(StyledFormMixin, forms.Form):
    preset = forms.ChoiceField(label="供應商")
    model = forms.CharField(
        label="模型",
        max_length=80,
        widget=forms.TextInput(attrs={"list": "ai-models", "autocomplete": "off"}),
    )
    key = forms.CharField(
        label="金鑰",
        max_length=300,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "off"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from backoffice.platform.ai import byo

        self.fields["preset"].choices = [(p.key, p.label) for p in byo.PRESETS.values()]

    def clean(self):
        from ai_svc.providers.openai_compat import validate

        data = super().clean()
        if not self.errors:
            try:
                validate(data["preset"], data["model"].strip(), data["key"].strip())
            except ValueError as exc:
                self.add_error(None, str(exc))
        return data


class ProfileView(RequiredPermMixin, View):
    """個人資料、主題、修改密碼、通知偏好，以及「我的權限」唯讀清單。"""

    required_perm = LOGIN
    template_name = "shared/profile.html"

    def context(self, **extra):
        user = self.request.user
        types = notification_types_for(user)
        prefs = {k: notifications.channels_for(user, k) for k in types}
        codes = effective_codes(user)
        scope_labels = {"own_dept": "只看本部門", "dept_tree": "本部門與下層", "all": "全部"}
        if user.identity == registry.PORTAL:
            # 顧客沒有部門：前台的碼一律只看得到自己的資料
            scope_labels = dict.fromkeys(scope_labels, "只看自己的")
        # 只有宣告了部門範圍規則的模組，資料才真的依部門切；其他模組（訂單、商品、客戶…）不寫範圍，
        # 因為有些動作還會受別的碼的範圍限制（例如出貨要看得到那個倉庫），寫「全部」也不對
        dept_scoped = {
            label.split(".")[0] for label, rule in registry.scope_rules().items() if rule.department_field
        }

        def scope_label(code):
            if getattr(user, "is_superadmin", False):
                return ""
            if user.identity != registry.PORTAL and code.split(".")[0] not in dept_scoped:
                return ""
            return scope_labels.get(grants(user).get(code), "")

        my_perms = [(p, scope_label(p.code)) for p in Permission.objects.filter(code__in=codes)]
        # 依左側選單分組：一眼看得出每個碼管的是哪個選單
        my_perm_sections = catalog.group_by_menu(my_perms, code=lambda row: row[0].code)
        tab = self.request.GET.get("tab", "")
        tabs = PROFILE_TABS if user.identity == registry.PORTAL else STAFF_TABS
        customer = _customer_of(user)
        shipping_form = extra.pop("shipping_form", None)
        if customer is not None and shipping_form is None:
            shipping_form = ShippingForm(
                initial={"phone": customer.phone, "city": customer.city, "address": customer.address}
            )
        return {
            "shipping_form": shipping_form,
            "profile_form": ProfileForm(initial={"name": user.name, "theme": user.theme}),
            "password_form": StyledPasswordForm(user),
            "types": types,
            "prefs": prefs,
            "channels": CHANNELS,
            "my_perms": my_perms,
            "my_perm_sections": my_perm_sections,
            "profile_tabs": tabs,
            "tab": tab if tab in dict(tabs) else "profile",
            **self.ai_context(extra.pop("ai_form", None)),
            "roles": user.roles.all(),
            "tf_enabled": two_factor.is_enabled(user),
            "tf_backup_left": two_factor.backup_codes_left(user),
            "devices": [
                (d, devices.describe(d.user_agent), str(d.pk) == self.request.session.get(devices.DEVICE_KEY))
                for d in devices.active_for(user)
            ],
            **extra,
        }

    def ai_context(self, form=None) -> dict:
        from backoffice.platform.ai import byo

        user = self.request.user
        if user.identity == registry.PORTAL:
            return {}
        return {
            "ai_key": byo.load(user, self.request.session.session_key),
            "ai_form": form or AIKeyForm(initial={"preset": "gemini", "model": "gemini-2.5-flash"}),
            "ai_presets": list(byo.PRESETS.values()),
            "ai_ttl_hours": byo.TTL_SECONDS // 3600,
        }

    def ai_key(self, request, section):
        from backoffice.platform.ai import byo, gateway

        user = request.user
        if user.identity == registry.PORTAL:
            raise Http404
        if not request.session.session_key:
            request.session.save()
        if section == "ai_key_clear":
            byo.clear(user, request.session.session_key)
            response = render(request, self.template_name + "#aikey", self.context())
            return trigger(response, {"toast": toast("已清除金鑰，AI 改回示範的假模型")})
        form = AIKeyForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name + "#aikey", self.context(ai_form=form), status=422)
        cfg = byo.save(
            user,
            request.session.session_key,
            preset=form.cleaned_data["preset"],
            model=form.cleaned_data["model"],
            key=form.cleaned_data["key"],
        )
        ok, message = gateway.test_own_key(cfg)
        if not ok:
            byo.clear(user, request.session.session_key)
            form = AIKeyForm(initial={"preset": cfg.preset, "model": cfg.model})
            ctx = self.context(ai_form=form, ai_error=message)
            return render(request, self.template_name + "#aikey", ctx, status=422)
        response = render(request, self.template_name + "#aikey", self.context())
        return trigger(response, {"toast": toast(message)})

    def get(self, request):
        return render(request, self.template_name, self.context())

    def post(self, request):
        user = request.user
        section = request.POST.get("section")
        if section == "profile":
            form = ProfileForm(request.POST)
            if form.is_valid():
                user.name = form.cleaned_data["name"]
                user.theme = form.cleaned_data["theme"]
                user.save(update_fields=["name", "theme"])
                return trigger(
                    no_content(),
                    {"toast": toast("已更新個人資料"), "theme:set": {"theme": user.theme}},
                )
            return render(
                request, self.template_name + "#profile", self.context(profile_form=form), status=422
            )
        if section == "password":
            form = StyledPasswordForm(user, request.POST)
            if form.is_valid():
                form.save()
                update_session_auth_hash(request, form.user)
                devices.revoke_others(request, devices.LoginSession.EndReason.PASSWORD)
                return done("密碼已更新，其他裝置已登出")
            return render(
                request, self.template_name + "#password", self.context(password_form=form), status=422
            )
        if section == "shipping" and _customer_of(user) is not None:
            from backoffice.domain.customers import services as customer_services

            form = ShippingForm(request.POST)
            if form.is_valid():
                try:
                    customer_services.update_own_contact(user, **form.cleaned_data)
                except DomainError as exc:
                    form.add_error(None, str(exc))
                else:
                    return done("已更新手機與收件地址")
            return render(
                request, self.template_name + "#shipping", self.context(shipping_form=form), status=422
            )
        if section in ("ai_key_save", "ai_key_clear"):
            return self.ai_key(request, section)
        if section and section.startswith("2fa_"):
            return self.two_factor(request, section)
        if section == "device_revoke":
            devices.revoke(user, request.POST.get("device"))
            return render(request, self.template_name + "#devices", self.context())
        if section == "device_revoke_others":
            count = devices.revoke_others(request)
            response = render(request, self.template_name + "#devices", self.context())
            return trigger(response, {"toast": toast(f"已登出其他 {count} 台裝置")})
        if section == "notifications":
            prefs = {k: request.POST.getlist(f"pref_{k}") for k in notification_types_for(request.user)}
            notifications.set_preferences(user, prefs)
            return done("已更新通知偏好")
        return HttpResponse(status=400)

    def _tf_render(self, status=200, **extra):
        if extra.get("tf_secret"):
            from backoffice.platform.sysconfig.services import get as setting

            extra["tf_qr"] = two_factor.qr_svg(
                self.request.user, extra["tf_secret"], setting("general.shop_name")
            )
        return render(self.request, self.template_name + "#twofactor", self.context(**extra), status=status)

    def two_factor(self, request, section):
        """雙重驗證：產生 QR code → 輸入一次驗證碼啟用（顯示備援碼）→ 要停用得輸入密碼。"""
        user = request.user
        try:
            if section == "2fa_begin":
                return self._tf_render(tf_secret=two_factor.begin_setup(user))
            if section == "2fa_confirm":
                codes = two_factor.confirm_setup(user, request.POST.get("code", ""))
                return self._tf_render(tf_backup_codes=codes)
            if section == "2fa_disable":
                two_factor.disable(user, request.POST.get("password", ""))
                return trigger(self._tf_render(), {"toast": toast("已停用雙重驗證")})
        except DomainError as exc:
            pending = two_factor.pending_secret(user) if section == "2fa_confirm" else None
            return self._tf_render(422, tf_secret=pending, tf_error=str(exc))
        return HttpResponse(status=400)
