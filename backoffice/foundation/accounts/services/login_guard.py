"""登入防暴力破解。計數放 cache（正式環境是 Redis），兩層：

- **帳號**：同一個 Email 連續 5 次沒有成功就鎖，不分 IP（擋輪換 IP 猜同一個人）。
  每次嘗試在比對密碼「之前」先原子遞增（cache.incr），所以同時送 10 個猜測也只有 5 個拿去比對；
  登入成功就歸零。鎖定時間逐次加長：1 分、5 分、15 分（24 小時內累計）。
  帳號層用短鎖不用長鎖，因為攻擊者故意輸錯就能讓真正的使用者整天進不來。
- **IP**：同一個 IP 15 分鐘內失敗 20 次就鎖 15 分鐘，不分帳號（擋拿外洩密碼一個個帳號試的撞庫）。
  只算失敗，公司共用出口 IP 的正常登入不會被算進去。

被鎖時一律回同一句話，不透露帳號存不存在。登入成功、失敗、鎖定都寫稽核（分類 login），不記密碼。
"""

from __future__ import annotations

import hashlib
import time

from django.core.cache import cache

from backoffice.foundation.core import audit

ACCOUNT_LIMIT = 5
ACCOUNT_WINDOW = 15 * 60
ACCOUNT_LOCKS = (60, 5 * 60, 15 * 60)  # 第 1、2、3 次以上鎖定的秒數
STRIKE_WINDOW = 24 * 60 * 60
IP_LIMIT = 20
IP_WINDOW = 15 * 60
IP_LOCK = 15 * 60


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:24]  # key 裡不放明文 Email


def _acct(email: str, kind: str) -> str:
    return f"bo:login:{kind}:{_h(email.strip().lower())}"


def _ip(ip: str, kind: str) -> str:
    return f"bo:login:ip-{kind}:{_h(ip or '-')}"


def _incr(key: str, ttl: int) -> int:
    cache.add(key, 0, ttl)  # 不存在才建立，計時從第一次開始
    try:
        return cache.incr(key)
    except ValueError:  # 剛好在 add 和 incr 之間過期
        cache.add(key, 0, ttl)
        return cache.incr(key)


def _remaining(key: str) -> int:
    until = cache.get(key)
    return max(0, int(until - time.time())) if until else 0


def _lock(key: str, seconds: int) -> int:
    cache.set(key, time.time() + seconds, seconds)
    return seconds


def begin(email: str, ip: str, *, actor_label: str = "") -> int:
    """要比對密碼之前呼叫。回 0 代表可以比對；大於 0 是還要等幾秒。"""
    wait = max(_remaining(_acct(email, "lock")), _remaining(_ip(ip, "lock")))
    if wait:
        return wait
    attempts = _incr(_acct(email, "attempts"), ACCOUNT_WINDOW)
    if attempts <= ACCOUNT_LIMIT:
        return 0
    strikes = _incr(_acct(email, "strikes"), STRIKE_WINDOW)
    seconds = _lock(_acct(email, "lock"), ACCOUNT_LOCKS[min(strikes, len(ACCOUNT_LOCKS)) - 1])
    cache.delete(_acct(email, "attempts"))
    audit.record(
        None,
        "登入.鎖定",
        category="login",
        target_repr=email[:200],
        reason=f"帳號連續 {ACCOUNT_LIMIT} 次沒有成功，鎖 {seconds} 秒",
    )
    return seconds


def failed(email: str, ip: str) -> None:
    audit.record(None, "登入.失敗", category="login", target_repr=email[:200])
    if _incr(_ip(ip, "failures"), IP_WINDOW) >= IP_LIMIT:
        cache.delete(_ip(ip, "failures"))
        _lock(_ip(ip, "lock"), IP_LOCK)
        audit.record(
            None,
            "登入.鎖定",
            category="login",
            target_repr=email[:200],
            reason=f"同一個 IP 失敗 {IP_LIMIT} 次，鎖 {IP_LOCK} 秒",
        )


def succeeded(user) -> None:
    cache.delete(_acct(user.email, "attempts"))
    audit.record(user, "登入.成功", user, category="login")


def clear_account_lock(email: str) -> None:
    """測試與超管手動解鎖用：拿掉鎖，保留累計次數（下一次鎖得更久）。"""
    cache.delete(_acct(email, "lock"))
    cache.delete(_acct(email, "attempts"))
