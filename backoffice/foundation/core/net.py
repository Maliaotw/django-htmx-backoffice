"""從請求取用戶端 IP。

站在反向代理後面時，`REMOTE_ADDR` 是代理自己的位址，真正的用戶端 IP 在 `X-Forwarded-For`。
但 X-Forwarded-For 最左邊幾段是用戶端自己可以亂填的，只有「我們自己的代理加上去的那幾段」可信：
每經過一層代理會在最右邊加一段，所以有 N 層可信代理時，從右邊數來第 N 段就是用戶端 IP。

`TRUSTED_PROXY_COUNT`（設定、環境變數）就是 N：本機與 docker compose 是 0（直接看 REMOTE_ADDR），
Render 上預設 1。DRF 的 `NUM_PROXIES` 用同一個值，API 限流和登入防護看到的 IP 一致。
"""

from __future__ import annotations

from django.conf import settings


def client_ip(request) -> str:
    remote = request.META.get("REMOTE_ADDR", "") or ""
    hops = int(getattr(settings, "TRUSTED_PROXY_COUNT", 0) or 0)
    if hops <= 0:
        return remote
    forwarded = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    if not forwarded:
        return remote
    return forwarded[-min(hops, len(forwarded))]
