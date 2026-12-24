"""送 webhook 前檢查網址：不讓人把端點設成內網（SSRF）。

只收 https；主機名稱解析出來的每個位址都不能是內網、loopback、link-local
（例如雲端的 metadata 169.254.169.254）。
每次送出前都重新解析一次，擋 DNS rebinding（設定時是公網，送的時候改指向內網）。
內建收件匣的網址由系統產生（WEBHOOK_SELF_URL），不走這個檢查。
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from django.conf import settings


class UnsafeURL(ValueError):
    pass


def check(url: str) -> None:
    parts = urlsplit(url)
    allow_http = getattr(settings, "WEBHOOK_ALLOW_INSECURE", False)
    if parts.scheme != "https" and not (allow_http and parts.scheme == "http"):
        raise UnsafeURL("只接受 https 網址")
    if not parts.hostname:
        raise UnsafeURL("網址沒有主機名稱")
    if parts.username or parts.password:
        raise UnsafeURL("網址不能帶帳號密碼")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
    except socket.gaierror:
        raise UnsafeURL("找不到這個主機") from None
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if not addr.is_global or addr.is_multicast:
            raise UnsafeURL("不能送到內網或保留位址")
