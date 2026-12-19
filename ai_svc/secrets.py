"""JWT 的共用密鑰。

有設 `AI_SVC_JWT_SECRET` 就用它；沒設就從 `SECRET_KEY` 用 HMAC 推一把專用的鑰匙，
這樣 all-in-one 容器和 compose 不用多設一個變數，而且 Django 的 SECRET_KEY 本身不會出現在權杖裡。
Django 那邊（platform/ai/remote.py）用同一個函式。
"""

from __future__ import annotations

import hashlib
import hmac
import os


def jwt_secret(secret_key: str | None = None) -> str:
    explicit = os.environ.get("AI_SVC_JWT_SECRET")
    if explicit:
        return explicit
    base = secret_key if secret_key is not None else os.environ.get("SECRET_KEY", "")
    if not base:
        raise RuntimeError("ai-svc 需要 AI_SVC_JWT_SECRET 或 SECRET_KEY")
    return hmac.new(base.encode(), b"ai-svc-jwt-v1", hashlib.sha256).hexdigest()
