"""登入裝置管理與閒置逾時。

- 每次登入（`user_logged_in` 訊號）建一列 `LoginSession`，把它的 id 放進 session。
  session key 本身是秘密，不存資料庫。
- 中介層每個請求檢查這一列還在不在：先看 Redis 的 `bo:dev:<id>`（存活 "1"、結束 "0"，5 分鐘），
  沒有才查資料庫。被結束的裝置下一個請求就登出。撤銷以資料庫為準，Redis 清掉也不會復活。
- 閒置逾時：session 裡記最後活動時間，超過 `SESSION_IDLE_TIMEOUT[入口]` 就登出
  （後台 8 小時、超管 1 小時，前台不限）。最後活動時間每 5 分鐘才寫一次，不讓每個請求都寫 session 和資料庫。
- 這個功能上線前就登入的 session 沒有裝置 id，第一次經過中介層時補建一列。
"""

from __future__ import annotations

import re
import time
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils import timezone

from backoffice.foundation.accounts.models import LoginSession
from backoffice.foundation.core import audit
from backoffice.foundation.core.net import client_ip

DEVICE_KEY = "_bo_device"
LAST_SEEN_KEY = "_bo_last_seen"
TOUCH_EVERY = 5 * 60
CACHE_TTL = 5 * 60


def _cache_key(device_id) -> str:
    return f"bo:dev:{device_id}"


def start(request, user) -> LoginSession:
    realm = getattr(getattr(request, "realm", None), "key", "") or user.identity
    row = LoginSession.objects.create(
        user=user,
        realm=realm,
        user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:300],
        ip=client_ip(request) or None,
    )
    request.session[DEVICE_KEY] = str(row.pk)
    request.session[LAST_SEEN_KEY] = time.time()
    cache.set(_cache_key(row.pk), "1", CACHE_TTL)
    return row


def _is_alive(device_id: str) -> bool:
    state = cache.get(_cache_key(device_id))
    if state is None:
        alive = LoginSession.objects.filter(pk=device_id, ended_at__isnull=True).exists()
        cache.set(_cache_key(device_id), "1" if alive else "0", CACHE_TTL)
        return alive
    return state == "1"


def _end(qs, reason: str) -> list[str]:
    ids = [str(pk) for pk in qs.filter(ended_at__isnull=True).values_list("pk", flat=True)]
    if ids:
        LoginSession.objects.filter(pk__in=ids).update(ended_at=timezone.now(), end_reason=reason)
        cache.set_many({_cache_key(i): "0" for i in ids}, CACHE_TTL)
    return ids


def check(request) -> str | None:
    """中介層呼叫。回 None 代表可以繼續；回結束原因代表這個 session 要登出。"""
    session = request.session
    device_id = session.get(DEVICE_KEY)
    if device_id is None:
        start(request, request.user)  # 上線前就登入的 session
        return None
    if not _is_alive(device_id):
        return LoginSession.EndReason.REVOKED
    now = time.time()
    last = session.get(LAST_SEEN_KEY, now)
    limit = settings.SESSION_IDLE_TIMEOUT.get(request.realm.key)
    if limit and now - last > limit:
        _end(LoginSession.objects.filter(pk=device_id), LoginSession.EndReason.IDLE)
        return LoginSession.EndReason.IDLE
    if now - last >= TOUCH_EVERY:
        session[LAST_SEEN_KEY] = now
        LoginSession.objects.filter(pk=device_id).update(last_seen_at=timezone.now())
    return None


def end_current(request, reason: str = LoginSession.EndReason.LOGOUT) -> None:
    device_id = request.session.get(DEVICE_KEY)
    if device_id:
        _end(LoginSession.objects.filter(pk=device_id), reason)


def active_for(user):
    """還在用的裝置。超過 session 有效期還沒動過的也不算（那個 session 已經過期了）。"""
    cutoff = timezone.now() - timedelta(seconds=settings.SESSION_COOKIE_AGE)
    return LoginSession.objects.filter(user=user, ended_at__isnull=True, last_seen_at__gte=cutoff)


def revoke(actor, device_id) -> None:
    try:
        row = LoginSession.objects.filter(pk=device_id, user=actor).first()
    except ValidationError as exc:  # 亂填的 id
        raise Http404 from exc
    if row is None:
        raise Http404
    if _end(LoginSession.objects.filter(pk=row.pk), LoginSession.EndReason.REVOKED):
        audit.record(actor, "登入裝置.登出", row, category="login", reason=describe(row.user_agent))


def revoke_others(request, reason: str = LoginSession.EndReason.REVOKED) -> int:
    current = request.session.get(DEVICE_KEY)
    ended = _end(LoginSession.objects.filter(user=request.user).exclude(pk=current), reason)
    if ended and reason == LoginSession.EndReason.REVOKED:
        audit.record(
            request.user,
            "登入裝置.登出其他裝置",
            request.user,
            category="login",
            reason=f"登出 {len(ended)} 台",
        )
    return len(ended)


def end_all(user, reason: str = LoginSession.EndReason.PASSWORD) -> int:
    return len(_end(LoginSession.objects.filter(user=user), reason))


_BROWSERS = (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
_SYSTEMS = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("Macintosh", "macOS"),
    ("Linux", "Linux"),
)


def describe(user_agent: str) -> str:
    """把 User-Agent 簡化成「Chrome · macOS」。只為了讓人認得出是哪台，不求精確。"""
    ua = user_agent or ""
    browser = next((name for key, name in _BROWSERS if key in ua), "")
    system = next((name for key, name in _SYSTEMS if re.search(key, ua)), "")
    return " · ".join(p for p in (browser, system) if p) or "不明的瀏覽器"
