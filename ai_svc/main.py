"""ai-svc 的 HTTP 介面。

- `POST /v1/tickets/classify`：工單分類。要帶 Django 簽的 JWT（60 秒內有效、audience 是 ai-svc）。
- `Idempotency-Key`：同一個鍵重送時直接回上次的結果，不再呼叫模型（逾時重試不會重複扣費）。
- `/healthz` 程序活著；`/readyz` 供應商載入完成；`/metrics` Prometheus 文字格式，只回應容器內部的連線。

啟動：`uvicorn ai_svc.main:app --host 127.0.0.1 --port 8100`（all-in-one 只綁 127.0.0.1，外面連不到）。
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import time
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from ai_contracts import JWT_AUDIENCE, JWT_ISSUER, Completion, TicketClassificationInput

from . import __version__, providers
from .idempotency import IdempotencyStore
from .metrics import Metrics
from .secrets import jwt_secret

app = FastAPI(title="晴木選物 ai-svc", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
metrics = Metrics()
idempotency = IdempotencyStore(max_items=int(os.environ.get("AI_SVC_IDEMPOTENCY_MAX", "2000")))
STARTED_AT = time.time()


def authenticate(authorization: str = Header(default="")) -> dict:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "缺少權杖")
    try:
        return jwt.decode(
            token,
            jwt_secret(),
            algorithms=["HS256"],
            audience=JWT_AUDIENCE,
            issuer=JWT_ISSUER,
            options={"require": ["exp", "iat", "aud", "iss"]},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "權杖已過期") from None
    except jwt.InvalidTokenError as exc:
        raise HTTPException(401, f"權杖無效：{type(exc).__name__}") from None


@app.middleware("http")
async def record_metrics(request: Request, call_next):
    started = time.monotonic()
    response = await call_next(request)
    if request.url.path.startswith("/v1/"):
        metrics.observe(request.url.path, response.status_code, time.monotonic() - started)
    return response


@app.get("/healthz")
def healthz():
    return {"ok": True, "version": __version__}


@app.get("/readyz")
def readyz():
    return {
        "ok": True,
        "providers": sorted(providers.PROVIDERS),
        "uptime_seconds": int(time.time() - STARTED_AT),
    }


@app.get("/metrics", response_class=PlainTextResponse)
def prometheus(request: Request):
    host = request.client.host if request.client else ""
    try:
        internal = ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
    except ValueError:
        internal = host == "testclient"
    if not internal:
        raise HTTPException(404)
    return metrics.render(idempotency)


@app.post("/v1/tickets/classify", response_model=Completion)
def classify_ticket(
    data: TicketClassificationInput,
    claims: Annotated[dict, Depends(authenticate)],
    idempotency_key: str = Header(default="", alias="Idempotency-Key"),
):
    if claims.get("sub") != "ticket_classification":
        raise HTTPException(403, "這個權杖不能用在工單分類")
    try:
        provider = providers.get(data.provider)
    except providers.UnknownProvider as exc:
        raise HTTPException(422, str(exc)) from None
    if not idempotency_key:
        return provider.classify_ticket(data).model_dump()
    fingerprint = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    with idempotency.lock(idempotency_key):
        previous = idempotency.get(idempotency_key)
        if previous is not None:
            if previous[0] != fingerprint:
                raise HTTPException(422, "同一個 Idempotency-Key 送了不同的內容")
            metrics.replays += 1
            return JSONResponse(previous[1], headers={"Idempotent-Replay": "true"})
        body = provider.classify_ticket(data).model_dump()
        idempotency.put(idempotency_key, fingerprint, body)
    return body
