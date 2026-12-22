"""忘記密碼。

- 重設連結用 Django 的 `PasswordResetTokenGenerator`：token 是用使用者目前的密碼雜湊、最後登入時間和產生時間
  算出來的 HMAC，不存資料庫。改過密碼（包括用這條連結改）或登入過一次，舊連結就失效；
  有效期由 `PASSWORD_RESET_TIMEOUT` 決定（30 分鐘）。
- 申請時不論 Email 存不存在都回同一句話，不能拿來查帳號。
- 限流：同一個 Email 一小時最多寄 3 封（超過就默默不寄，回應不變）；同一個 IP 一小時 10 次（超過回 429）。
- 重設成功：清掉登入鎖定、寫稽核；可選擇同時撤銷這個帳號所有 API 權杖。
  其他裝置的 session 會因為密碼雜湊改變而自動失效（Django 的 session auth hash）。
"""

from __future__ import annotations

import hashlib

from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

from backoffice.foundation.accounts.models import PersonalAccessToken, User
from backoffice.foundation.accounts.services import devices, login_guard
from backoffice.foundation.core import audit

EMAIL_LIMIT = 3
IP_LIMIT = 10
WINDOW = 60 * 60


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def _incr(key: str) -> int:
    cache.add(key, 0, WINDOW)
    try:
        return cache.incr(key)
    except ValueError:  # 剛好過期
        cache.add(key, 0, WINDOW)
        return cache.incr(key)


def ip_allowed(ip: str) -> bool:
    """同一個 IP 一小時 10 次。先遞增再比，同時送也不會多算。"""
    return _incr(f"bo:pwreset:ip:{_h(ip or '-')}") <= IP_LIMIT


def request_reset(email: str) -> tuple[User, str, str] | None:
    """回 (使用者, uidb64, token)；帳號不存在、停用或這個 Email 寄太多次就回 None。呼叫端回應要一樣。"""
    email = email.strip().lower()
    if _incr(f"bo:pwreset:email:{_h(email)}") > EMAIL_LIMIT:
        return None
    user = User.objects.filter(email__iexact=email, is_active=True).first()
    if user is None or not user.has_usable_password():
        return None
    audit.record(user, "密碼.申請重設", user, category="login", target_repr=user.email)
    return user, urlsafe_base64_encode(force_bytes(user.pk)), default_token_generator.make_token(user)


def check_link(uidb64: str, token: str) -> User | None:
    try:
        pk = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.filter(pk=pk, is_active=True).first()
    except (ValueError, TypeError, OverflowError, ValidationError):  # 亂填的 uid
        return None
    if user is None or not default_token_generator.check_token(user, token):
        return None
    return user


@transaction.atomic
def complete_reset(user: User, new_password: str, *, revoke_tokens: bool) -> int:
    """設新密碼。回撤銷了幾把 API 權杖。"""
    user.set_password(new_password)
    user.save(update_fields=["password"])
    revoked = 0
    if revoke_tokens:
        revoked = PersonalAccessToken.objects.filter(user=user, revoked_at__isnull=True).update(
            revoked_at=timezone.now()
        )
    devices.end_all(user)  # session 本來就會因為密碼雜湊改變而失效；這裡讓裝置清單也跟著結束
    login_guard.clear_account_lock(user.email)
    audit.record(
        user,
        "密碼.重設",
        user,
        category="login",
        target_repr=user.email,
        reason=f"同時撤銷 {revoked} 把 API 權杖" if revoke_tokens else "沒有撤銷 API 權杖",
    )
    return revoked
