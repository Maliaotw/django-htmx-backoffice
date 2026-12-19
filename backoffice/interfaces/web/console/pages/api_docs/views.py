"""API 使用說明與個人存取權杖。Swagger 只管「有哪些端點」，這頁管「怎麼開始」。

權杖只能在畫面上建立和撤銷（避免「用權杖建權杖」）；明碼只在建立當下顯示一次。
"""

from django.conf import settings
from django.shortcuts import get_object_or_404, render
from django.views import View
from django.views.generic import TemplateView

from backoffice.foundation.accounts.access import LOGIN, RequiredPermMixin
from backoffice.foundation.accounts.models import PersonalAccessToken, User
from backoffice.foundation.accounts.permissions import effective_codes
from backoffice.foundation.accounts.services import tokens
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import toast, trigger
from backoffice.platform.sysconfig.services import get as setting

DEMO_TOKEN_USERS = [("agent@demo.test", "客服專員（客服一組）"), ("cs-lead@demo.test", "客服主管（客服部）")]


def demo_tokens() -> list[dict]:
    """公開示範站：印出每天重灌時發的展示權杖（唯讀加留言、採納 AI 建議）。"""
    if not settings.DEMO_MODE:
        return []
    from backoffice.integration.demo.models import DemoState

    state = DemoState.objects.filter(key="default").first()
    if state is None or state.last_reset_at is None:
        return []
    out = []
    for email, label in DEMO_TOKEN_USERS:
        user = User.objects.filter(email=email).first()
        token = PersonalAccessToken.objects.filter(user=user, is_demo=True).first() if user else None
        if token is not None and token.is_active:
            out.append(
                {
                    "label": label,
                    "plaintext": tokens.demo_plaintext(email, state.last_reset_at),
                    "token": token,
                }
            )
    return out


class ApiGuideView(RequiredPermMixin, TemplateView):
    required_perm = LOGIN
    menu = MenuItem("平台", "API 使用說明", icon="code", order=90)
    template_name = "console/api_docs/guide.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        ctx.update(
            base_url=self.request.build_absolute_uri("/api/v1/").rstrip("/"),
            demo_tokens=demo_tokens(),
            my_tokens=PersonalAccessToken.objects.filter(user=user, is_demo=False),
            presets=tokens.PRESETS,
            my_codes=sorted(effective_codes(user)),
            max_days=int(setting("api.token_max_days")),
        )
        return ctx


class TokenCreateView(RequiredPermMixin, View):
    required_perm = LOGIN

    def post(self, request):
        preset = request.POST.get("preset", "readonly")
        scopes = (
            tokens.PRESETS[preset][1] if preset in tokens.PRESETS else request.POST.get("scopes", "").split()
        )
        try:
            days = min(int(request.POST.get("days", "90")), int(setting("api.token_max_days")))
            token, plaintext = tokens.create_token(
                request.user, name=request.POST.get("name", ""), scopes=scopes, days=days
            )
        except (DomainError, ValueError) as exc:
            return trigger(
                render(request, "console/api_docs/_tokens.html", self.ctx(request), status=422),
                {"toast": toast(str(exc), "error")},
            )
        ctx = self.ctx(request)
        ctx.update(new_token=token, plaintext=plaintext)
        return trigger(
            render(request, "console/api_docs/_tokens.html", ctx),
            {"toast": toast("已建立權杖，明碼只顯示這一次")},
        )

    @staticmethod
    def ctx(request):
        return {
            "my_tokens": PersonalAccessToken.objects.filter(user=request.user, is_demo=False),
            "presets": tokens.PRESETS,
            "max_days": int(setting("api.token_max_days")),
        }


class TokenRevokeView(RequiredPermMixin, View):
    required_perm = LOGIN

    def post(self, request, pk):
        token = get_object_or_404(PersonalAccessToken, pk=pk, user=request.user)
        tokens.revoke(request.user, token)
        return trigger(
            render(request, "console/api_docs/_tokens.html", TokenCreateView.ctx(request)),
            {"toast": toast(f"已撤銷 {token.name}")},
        )
