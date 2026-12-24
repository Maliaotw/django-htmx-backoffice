"""Webhook 簽章：HMAC-SHA256(密鑰, "時間戳.內容")，和 Stripe 同一種做法。

- 時間戳放進簽章，接收端拒絕太舊的請求，擋重放攻擊。
- 比對用 hmac.compare_digest，不讓人從回應時間猜出簽章。
"""

from __future__ import annotations

import hashlib
import hmac
import time

TOLERANCE_SECONDS = 300


def sign(secret: str, timestamp: int, body: bytes) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify(secret: str, timestamp: str, body: bytes, signature: str, *, now: float | None = None) -> bool:
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((now if now is not None else time.time()) - ts) > TOLERANCE_SECONDS:
        return False
    return hmac.compare_digest(sign(secret, ts, body), signature or "")
