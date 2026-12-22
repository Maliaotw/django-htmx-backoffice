"""從請求取用戶端 IP。

站在反向代理後面時，`REMOTE_ADDR` 是代理自己的位址，真正的用戶端 IP 在 `X-Forwarded-For`。
但 X-Forwarded-For 最左邊幾段是用戶端自己可以亂填的，只有「我們自己的代理加上去的那幾段」可信：
每經過一層代理會在最右邊加一段，所以有 N 層可信代理時，從右邊數來第 N 段就是用戶端 IP。

`TRUSTED_PROXY_COUNT`（設定、環境變數）就是 N：本機與 docker compose 是 0（直接看 REMOTE_ADDR），
Render 上預設 2（Cloudflare 加 Render）。
API 限流（`interfaces/api/throttling.py`）也用這個函式，和登入防護看到的 IP 一致。

平台內部的轉送（例如 Render 的負載平衡）會在最右邊再加一段內網位址（10.x 之類）。這種段落用戶端加不上去
（它只能填在左邊），所以先把最右邊連續的內網位址拿掉，再數可信代理。少了這一步，所有人都會變成同一個內網 IP，
登入防護的 IP 層一觸發就鎖住所有人。
"""

from __future__ import annotations

import ipaddress

from django.conf import settings

# 平台內部的位址：RFC 1918、CGNAT、loopback、link-local、IPv6 ULA。
# 不用 ipaddress 的 is_private，因為它把文件用的 203.0.113.0/24 這些也算進去。
_INTERNAL = [
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
]


def _internal(value: str) -> bool:
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return False
    return any(addr in net for net in _INTERNAL if net.version == addr.version)


def client_ip(request) -> str:
    remote = request.META.get("REMOTE_ADDR", "") or ""
    hops = int(getattr(settings, "TRUSTED_PROXY_COUNT", 0) or 0)
    if hops <= 0:
        return remote
    forwarded = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    if not forwarded:
        return remote
    trimmed = list(forwarded)
    while len(trimmed) > 1 and _internal(trimmed[-1]):
        trimmed.pop()
    if trimmed and not _internal(trimmed[-1]):
        forwarded = trimmed
    return forwarded[-min(hops, len(forwarded))]
