"""個人存取權杖（PAT）。明碼只在建立當下回傳一次；資料庫只存雜湊。

- scope 就是權限碼，可用萬用字元：aftersales.*、*.view。
- 每次請求重算「角色的碼 ∩ scope」，所以人被拔掉角色，權杖當下就跟著失去權限。
- 超級管理員不能建立權杖；第 1 期只開放後台人員。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
from fnmatch import fnmatchcase

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from backoffice.foundation.core import audit
from backoffice.foundation.core.exceptions import DomainError

from ..models import PersonalAccessToken, User
from ..permissions import effective_codes

PREFIX = "bo_pat_"
MAX_DAYS = 365
PRESETS = {
    "readonly": ("唯讀全部", ["*.view"]),
    "tickets": (
        "工單處理",
        ["aftersales.*", "catalog.*.view", "orders.order.view", "customers.customer.view"],
    ),
}


def _hash(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode()).hexdigest()


def scope_matches(code: str, scopes) -> bool:
    return any(fnmatchcase(code, pattern) for pattern in scopes)


def _clean_scopes(user, scopes) -> list[str]:
    scopes = sorted({s.strip() for s in scopes if s and s.strip()})
    if not scopes:
        raise DomainError("至少要選一個 scope")
    mine = effective_codes(user)
    for pattern in scopes:
        if not any(fnmatchcase(code, pattern) for code in mine):
            raise DomainError(f"scope「{pattern}」不包含你目前擁有的任何權限碼")
    return scopes


def _issue(
    user, *, name, scopes, expires_at, plaintext=None, is_demo=False
) -> tuple[PersonalAccessToken, str]:
    plaintext = plaintext or PREFIX + secrets.token_urlsafe(32)
    token = PersonalAccessToken.objects.create(
        user=user,
        name=name[:100],
        prefix=plaintext[len(PREFIX) : len(PREFIX) + 8],
        token_hash=_hash(plaintext),
        scopes=list(scopes),
        expires_at=expires_at,
        is_demo=is_demo,
    )
    return token, plaintext


@transaction.atomic
def create_token(actor, *, name: str, scopes, days: int = 90) -> tuple[PersonalAccessToken, str]:
    if actor.kind != User.Kind.STAFF:
        raise DomainError("只有後台人員可以建立 API 權杖")
    if not name.strip():
        raise DomainError("請幫權杖取個名字")
    if not 1 <= int(days) <= MAX_DAYS:
        raise DomainError(f"有效天數要在 1 到 {MAX_DAYS} 天之間")
    scopes = _clean_scopes(actor, scopes)
    token, plaintext = _issue(
        actor, name=name.strip(), scopes=scopes, expires_at=timezone.now() + timedelta(days=int(days))
    )
    audit.record(actor, "API 權杖.建立", token, category="token", changes={"scopes": [None, scopes]})
    return token, plaintext


@transaction.atomic
def revoke(actor, token: PersonalAccessToken) -> None:
    if token.user_id != actor.pk and not actor.is_superadmin:
        raise DomainError("只能撤銷自己的權杖")
    if token.revoked_at:
        return
    token.revoked_at = timezone.now()
    token.save(update_fields=["revoked_at", "updated_at"])
    audit.record(actor, "API 權杖.撤銷", token, category="token")


def authenticate(plaintext: str) -> PersonalAccessToken | None:
    if not plaintext.startswith(PREFIX):
        return None
    token = PersonalAccessToken.objects.select_related("user").filter(token_hash=_hash(plaintext)).first()
    if token is None or not token.is_active:
        return None
    return token


def touch(token: PersonalAccessToken, ip: str | None) -> None:
    """只更新最後使用時間（一分鐘最多一次），不每次寫稽核。"""
    now = timezone.now()
    if token.last_used_at and now - token.last_used_at < timedelta(minutes=1) and token.last_used_ip == ip:
        return
    PersonalAccessToken.objects.filter(pk=token.pk).update(last_used_at=now, last_used_ip=ip)


# ---------- 公開示範站的展示權杖 ----------

DEMO_TOKEN_SCOPES = ["*.view", "aftersales.ticket.reply", "aftersales.ticket.edit"]


def demo_plaintext(email: str, issued_at) -> str:
    """示範權杖的明碼由 SECRET_KEY 和重灌時間推出來，不需要存明碼；每次重灌就換一把。"""
    digest = hmac.new(
        settings.SECRET_KEY.encode(), f"demo-token:{email}:{issued_at.isoformat()}".encode(), "sha256"
    )
    return PREFIX + digest.hexdigest()[:43]


def issue_demo_token(user, issued_at) -> PersonalAccessToken:
    PersonalAccessToken.objects.filter(user=user, is_demo=True).delete()
    token, _ = _issue(
        user,
        name="示範站公開權杖（唯讀加留言、採納 AI 建議）",
        scopes=DEMO_TOKEN_SCOPES,
        expires_at=issued_at + timedelta(days=2),
        plaintext=demo_plaintext(user.email, issued_at),
        is_demo=True,
    )
    return token
