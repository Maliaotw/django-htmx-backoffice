"""雙重驗證（TOTP，RFC 6238）。

- 密鑰：`pyotp.random_base32()`，用 Fernet 加密後存 `TwoFactor.secret_encrypted`。金鑰是 `TWO_FACTOR_KEY`，
  沒設就由 `SECRET_KEY` 導出。TOTP 的密鑰一定要能還原（伺服器要自己算碼），所以不能像密碼一樣只存雜湊。
- 啟用：先產生密鑰、顯示 QR code，使用者輸入一次正確的碼才算啟用，同時發 10 組備援碼（只存 SHA-256）。
- 驗證：容許前後各一個 30 秒時間窗的時鐘誤差；
  用過的時間窗記在 `last_used_step`，同一個碼不能用第二次（擋重放）。
  比對和寫入在 `select_for_update` 鎖住那一列的交易裡，兩個請求同時拿同一個碼也只會成功一個。
- 登入：密碼對了先發一張 5 分鐘的「挑戰」（Redis），輸入碼才真的登入；同一張挑戰錯 5 次就作廢，要重打密碼。
- 示範站的一鍵登入不走密碼，也就不走雙重驗證，訪客不會被擋在外面。
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time

import pyotp
import segno
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from backoffice.foundation.accounts.models import TwoFactor, User
from backoffice.foundation.core import audit
from backoffice.foundation.core.exceptions import DomainError

BACKUP_CODES = 10
CHALLENGE_TTL = 5 * 60
CHALLENGE_TRIES = 5
_B32 = "abcdefghijklmnopqrstuvwxyz234567"


def _fernet() -> Fernet:
    key = getattr(settings, "TWO_FACTOR_KEY", "") or ""
    if not key:
        digest = hashlib.sha256(f"two-factor:{settings.SECRET_KEY}".encode()).digest()
        key = base64.urlsafe_b64encode(digest).decode()
    return Fernet(key)


def _enabled_key(user_id) -> str:
    return f"bo:2fa:on:{user_id}"


def is_enabled(user) -> bool:
    key = _enabled_key(user.pk)
    state = cache.get(key)
    if state is None:
        state = TwoFactor.objects.filter(user=user, confirmed_at__isnull=False).exists()
        cache.set(key, state, 300)
    return bool(state)


def _secret(row: TwoFactor) -> str:
    return _fernet().decrypt(row.secret_encrypted.encode()).decode()


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _normalize(code: str) -> str:
    return "".join(code.split()).replace("-", "").lower()


def begin_setup(user) -> str:
    """產生新密鑰（尚未啟用）。已經啟用的要先停用。"""
    if is_enabled(user):
        raise DomainError("已經啟用雙重驗證")
    secret = pyotp.random_base32()
    TwoFactor.objects.update_or_create(
        user=user,
        defaults={
            "secret_encrypted": _fernet().encrypt(secret.encode()).decode(),
            "confirmed_at": None,
            "last_used_step": 0,
            "backup_code_hashes": [],
        },
    )
    return secret


def pending_secret(user) -> str | None:
    row = TwoFactor.objects.filter(user=user, confirmed_at__isnull=True).first()
    return _secret(row) if row else None


def qr_svg(user, secret: str, issuer: str) -> str:
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=issuer)
    return segno.make(uri, error="m").svg_inline(scale=4, dark="#000000", light="#ffffff")


def _match_step(secret: str, code: str) -> int | None:
    """碼對的話回它的時間窗編號；容許前後各一個窗。"""
    if not (len(code) == 6 and code.isdigit()):
        return None
    totp = pyotp.TOTP(secret)
    now = time.time()
    for offset in (0, -1, 1):
        at = int(now + offset * totp.interval)
        if secrets.compare_digest(totp.at(at), code):
            return at // totp.interval
    return None


@transaction.atomic
def confirm_setup(user, code: str) -> list[str]:
    row = TwoFactor.objects.select_for_update().filter(user=user, confirmed_at__isnull=True).first()
    if row is None:
        raise DomainError("請先產生 QR code")
    step = _match_step(_secret(row), _normalize(code))
    if step is None:
        raise DomainError("驗證碼不對，請確認手機時間正確後再輸入一次")
    codes = ["".join(secrets.choice(_B32) for _ in range(8)) for _ in range(BACKUP_CODES)]
    row.confirmed_at = timezone.now()
    row.last_used_step = step
    row.backup_code_hashes = [_hash_code(c) for c in codes]
    row.save(update_fields=["confirmed_at", "last_used_step", "backup_code_hashes", "updated_at"])
    cache.delete(_enabled_key(user.pk))
    audit.record(user, "雙重驗證.啟用", user, category="login")
    return [f"{c[:4]}-{c[4:]}" for c in codes]


@transaction.atomic
def verify(user, code: str) -> bool:
    row = TwoFactor.objects.select_for_update().filter(user=user, confirmed_at__isnull=False).first()
    if row is None:
        return False
    code = _normalize(code)
    step = _match_step(_secret(row), code)
    if step is not None:
        if step <= row.last_used_step:  # 這個碼（或更早的）已經用過
            return False
        row.last_used_step = step
        row.save(update_fields=["last_used_step", "updated_at"])
        return True
    hashed = _hash_code(code)
    if hashed in row.backup_code_hashes:
        row.backup_code_hashes = [h for h in row.backup_code_hashes if h != hashed]
        row.save(update_fields=["backup_code_hashes", "updated_at"])
        audit.record(
            user,
            "雙重驗證.使用備援碼",
            user,
            category="login",
            reason=f"剩 {len(row.backup_code_hashes)} 組",
        )
        return True
    return False


def disable(user, password: str) -> None:
    if not user.check_password(password):
        raise DomainError("密碼不正確")
    TwoFactor.objects.filter(user=user).delete()
    cache.delete(_enabled_key(user.pk))
    audit.record(user, "雙重驗證.停用", user, category="login")


def backup_codes_left(user) -> int:
    row = TwoFactor.objects.filter(user=user, confirmed_at__isnull=False).first()
    return len(row.backup_code_hashes) if row else 0


# ── 登入的第二步 ──


def start_challenge(user) -> str:
    token = secrets.token_urlsafe(24)
    cache.set(f"bo:2fa:ch:{token}", str(user.pk), CHALLENGE_TTL)
    return token


def challenge_user(token: str) -> User | None:
    pk = cache.get(f"bo:2fa:ch:{token}") if token else None
    return User.objects.filter(pk=pk, is_active=True).first() if pk else None


def challenge_failed(token: str) -> bool:
    """記一次錯誤；回 True 代表這張挑戰作廢了。"""
    key = f"bo:2fa:tries:{token}"
    cache.add(key, 0, CHALLENGE_TTL)
    if cache.incr(key) >= CHALLENGE_TRIES:
        end_challenge(token)
        return True
    return False


def end_challenge(token: str) -> None:
    cache.delete_many([f"bo:2fa:ch:{token}", f"bo:2fa:tries:{token}"])
