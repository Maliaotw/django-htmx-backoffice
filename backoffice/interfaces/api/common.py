"""API 共用零件：ETag／If-Match、Idempotency-Key、金額與參照的序列化。"""

from __future__ import annotations

import hashlib
import json

from django.core.cache import cache
from drf_spectacular.utils import OpenApiParameter
from rest_framework import serializers
from rest_framework.response import Response

from .exceptions import IdempotencyConflict, IdempotencyInProgress, PreconditionRequired

IDEMPOTENCY_TTL = 60 * 60 * 24
IDEMPOTENCY_PENDING_TTL = 60  # 佔位最多留 60 秒

IF_MATCH = OpenApiParameter(
    "If-Match", str, OpenApiParameter.HEADER, required=True, description="取自 GET 的 ETag"
)
IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    required=False,
    description="24 小時內重送回同一結果；同一把 key 還在處理時回 409",
)


def etag(version: int) -> str:
    return f'"{version}"'


def with_etag(response: Response, version: int) -> Response:
    response["ETag"] = etag(version)
    return response


def expected_version(request, *, required: bool = True) -> int | None:
    raw = request.headers.get("If-Match", "").strip()
    if not raw:
        if required:
            raise PreconditionRequired()
        return None
    raw = raw.removeprefix("W/").strip('"')
    try:
        return int(raw)
    except ValueError:
        return -1  # 格式不對就當版本不符（412）


def idempotent(request, compute):
    """同一個使用者用同一把 key 在 24 小時內重送，直接回第一次的結果；內容不同回 422。

    執行前先用 cache.add（Redis 的 SET NX）原子地佔位：同一把 key 同時進來好幾個請求，
    只有搶到佔位的那個會執行，其他的看到「處理中」回 409。
    執行失敗（4xx、5xx 或例外）就刪掉佔位，讓用戶端修正後用同一把 key 重送。
    佔位有逾時，執行到一半程式掛掉也不會永遠卡住這把 key。
    """
    key = request.headers.get("Idempotency-Key", "").strip()[:64]
    if not key:
        return compute()
    body_hash = hashlib.sha256(json.dumps(request.data, sort_keys=True, default=str).encode()).hexdigest()
    cache_key = f"bo:idem:{request.user.pk}:{key}"
    if not cache.add(cache_key, {"state": "pending", "hash": body_hash}, IDEMPOTENCY_PENDING_TTL):
        stored = cache.get(cache_key)
        if stored is None:  # 剛好在這之間被刪掉（前一個失敗了）：當成處理中，請用戶端再送一次
            raise IdempotencyInProgress()
        if stored["hash"] != body_hash:
            raise IdempotencyConflict()
        if stored.get("state") == "pending":
            raise IdempotencyInProgress()
        response = Response(stored["data"], status=stored["status"])
        for name, value in stored["headers"].items():
            response[name] = value
        response["Idempotent-Replayed"] = "true"
        return response
    try:
        response = compute()
    except BaseException:
        cache.delete(cache_key)
        raise
    if response.status_code < 400:
        headers = {h: response[h] for h in ("ETag", "Location") if h in response}
        cache.set(
            cache_key,
            {
                "state": "done",
                "hash": body_hash,
                "status": response.status_code,
                "data": response.data,
                "headers": headers,
            },
            IDEMPOTENCY_TTL,
        )
    else:
        cache.delete(cache_key)
    return response


class MoneyField(serializers.Field):
    """金額：字串小數加幣別，避免浮點誤差。"""

    def to_representation(self, value):
        return {"amount": f"{value:.2f}", "currency": "TWD"}


class RefSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
