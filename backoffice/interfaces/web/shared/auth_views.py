"""登入：三個入口共用一個登入頁，但 session 分開。

在 /accounts/login/ 用後台帳號登入時，不會在前台留下 session，而是發一張 60 秒、
只能用一次的簽章票，轉到後台的 /console/auth/handoff/ 由後台自己建立 session。
"""

from __future__ import annotations

import secrets

from django import forms
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.core import signing
from django.core.cache import cache
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from backoffice.foundation.accounts.access import LOGIN, PUBLIC, RequiredPermMixin
from backoffice.foundation.accounts.models import User
from backoffice.foundation.accounts.realms import REALMS, realm_for_user
from backoffice.foundation.accounts.services import login_guard, two_factor
from backoffice.foundation.accounts.services.users import touch_login
from backoffice.foundation.core import audit
from backoffice.foundation.core.net import client_ip

from .forms import StyledFormMixin
from .htmx import is_htmx, no_content

HANDOFF_SALT = "backoffice.realm-handoff"
HANDOFF_TTL = 60

DEMO_ACCOUNTS = [
    ("customer", "顧客", "看自己的訂單、申請售後", "customer@demo.test"),
    ("agent", "客服專員", "處理指派給我的工單、退款", "agent@demo.test"),
    ("cs_lead", "客服主管", "分派、核准退換貨與大額退款", "cs-lead@demo.test"),
    ("warehouse", "倉管", "北倉的庫存、進貨、退貨驗收、出貨", "warehouse@demo.test"),
    ("purchaser", "採購", "進貨單、各倉庫存、低庫存補貨", "purchaser@demo.test"),
    ("sales", "業務", "客戶、建立專屬價、代客下單", "sales@demo.test"),
    ("ops", "營運主管", "核准大折扣、看價格規則", "ops@demo.test"),
    ("manager", "店長", "看全部報表與人員、核准盤點", "manager@demo.test"),
    ("superadmin", "超級管理員", "權限矩陣、稽核、系統設定", "superadmin@demo.test"),
]


class LoginForm(StyledFormMixin, forms.Form):
    email = forms.EmailField(
        label="Email", widget=forms.EmailInput(attrs={"autocomplete": "username", "autofocus": True})
    )
    password = forms.CharField(
        label="密碼", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"})
    )


def _redirect(request, url: str) -> HttpResponse:
    if is_htmx(request):
        response = no_content()
        response["HX-Redirect"] = url
        return response
    return HttpResponseRedirect(url)


def _safe_next(request, realm) -> str:
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if (
        nxt
        and nxt.startswith(realm.prefix)
        and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()})
    ):
        return nxt
    return realm.home


def _complete_login(request, user: User) -> HttpResponse:
    """同一個入口就直接登入；不同入口就交給那個入口建立 session。"""
    target = realm_for_user(user)
    if target.key == request.realm.key:
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        touch_login(user)
        return _redirect(request, _safe_next(request, target))
    nonce = secrets.token_urlsafe(16)
    cache.set(f"bo:handoff:{nonce}", str(user.pk), HANDOFF_TTL)
    token = signing.dumps({"u": str(user.pk), "n": nonce}, salt=HANDOFF_SALT)
    handoff = "/accounts/handoff/" if target.key == "portal" else f"{target.prefix}auth/handoff/"
    return _redirect(request, f"{handoff}?t={token}")


class LoginView(RequiredPermMixin, View):
    required_perm = PUBLIC
    template_name = "auth/login.html"

    def render(self, form, status=200, wait=0, challenge="", code_error="", notice=""):
        template = self.template_name + ("#form" if is_htmx(self.request) else "")
        return render(
            self.request,
            template,
            {
                "form": form,
                "wait": wait,
                "challenge": challenge,
                "code_error": code_error,
                "notice": notice,
                "demo_accounts": DEMO_ACCOUNTS if settings.DEMO_MODE else [],
                "next": self.request.POST.get("next") or self.request.GET.get("next", ""),
            },
            status=status,
        )

    def get(self, request):
        user = request.user
        if user.is_authenticated and user.identity == request.realm.key:
            return HttpResponseRedirect(request.realm.home)
        return self.render(LoginForm())

    def post(self, request):
        if "challenge" in request.POST:
            return self.second_step(request)
        form = LoginForm(request.POST)
        if not form.is_valid():
            return self.render(form, 422)
        email = form.cleaned_data["email"].lower()
        ip = client_ip(request)
        wait = login_guard.begin(email, ip)  # 原子地先算一次嘗試，再比對密碼
        if wait:
            form.add_error(None, "嘗試太多次，請稍後再試")
            return self.render(form, 429, wait=wait)
        user = authenticate(request, username=email, password=form.cleaned_data["password"])
        if user is None:
            login_guard.failed(email, ip)
            form.add_error(None, "Email 或密碼不正確")
            return self.render(form, 422)
        if two_factor.is_enabled(user):  # 密碼對了，還要手機上的驗證碼
            return self.render(None, challenge=two_factor.start_challenge(user))
        login_guard.succeeded(user)
        return _complete_login(request, user)

    def second_step(self, request):
        """雙重驗證：輸入驗證器 App 的 6 位數，或一組備援碼。"""
        token = request.POST.get("challenge", "")
        user = two_factor.challenge_user(token)
        if user is None:
            return self.render(LoginForm(), 400, notice="驗證時間已過，請重新輸入密碼")
        if two_factor.verify(user, request.POST.get("code", "")):
            two_factor.end_challenge(token)
            login_guard.succeeded(user)
            return _complete_login(request, user)
        audit.record(None, "登入.雙重驗證失敗", user, category="login")
        if two_factor.challenge_failed(token):
            form = LoginForm(initial={"email": user.email})
            return self.render(form, 422, notice="驗證碼錯太多次，請重新輸入密碼")
        return self.render(None, 422, challenge=token, code_error="驗證碼不對，或已經用過")


class DemoLoginView(RequiredPermMixin, View):
    """示範模式的一鍵登入。正式環境開著會被 system check 擋下。"""

    required_perm = PUBLIC

    def post(self, request, key: str):
        if not settings.DEMO_MODE:
            raise Http404
        email = {k: e for k, _, _, e in DEMO_ACCOUNTS}.get(key)
        user = User.objects.filter(email=email, is_active=True).first() if email else None
        if user is None:
            raise Http404("找不到示範帳號，請先執行 manage.py seed_demo")
        return _complete_login(request, user)


class HandoffView(RequiredPermMixin, View):
    required_perm = PUBLIC

    def get(self, request):
        try:
            data = signing.loads(request.GET.get("t", ""), salt=HANDOFF_SALT, max_age=HANDOFF_TTL)
        except signing.BadSignature as exc:
            raise Http404 from exc
        key = f"bo:handoff:{data['n']}"
        if cache.get(key) != data["u"]:
            raise Http404
        cache.delete(key)  # 只能用一次
        user = User.objects.filter(pk=data["u"], is_active=True).first()
        if user is None or realm_for_user(user).key != request.realm.key:
            raise Http404
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        touch_login(user)
        return HttpResponseRedirect(request.realm.home)


class LogoutView(RequiredPermMixin, View):
    required_perm = LOGIN

    def post(self, request):
        logout(request)
        return _redirect(request, REALMS[request.realm.key].login_url)


class RegisterForm(StyledFormMixin, forms.Form):
    name = forms.CharField(label="姓名", max_length=100)
    email = forms.EmailField(label="Email")
    password = forms.CharField(
        label="密碼", min_length=10, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"})
    )

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("這個 Email 已經註冊過")
        return email


class RegisterView(RequiredPermMixin, View):
    """顧客註冊（只建前台帳號）。"""

    required_perm = PUBLIC
    template_name = "auth/register.html"

    def get(self, request):
        return render(request, self.template_name, {"form": RegisterForm()})

    def post(self, request):
        form = RegisterForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form}, status=422)
        user = User.objects.create_user(
            email=form.cleaned_data["email"],
            password=form.cleaned_data["password"],
            name=form.cleaned_data["name"],
            kind=User.Kind.CUSTOMER,
        )
        return _complete_login(request, user)
