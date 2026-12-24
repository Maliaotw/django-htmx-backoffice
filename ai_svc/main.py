"""ai-svc 的 HTTP 介面。

- `POST /v1/tickets/classify`：工單分類。
- `POST /v1/report-query/plan`：用中文問報表，回選哪份報表與參數（不碰資料）。
- `POST /v1/tickets/reply-draft/stream`：客服回覆草稿，用 SSE 一段一段送（`delta` 事件），
  最後一個 `done` 帶整份草稿與計費。
- 全部都要帶 Django 簽的 JWT（60 秒內有效、audience 是 ai-svc、subject 是用途）。
- `Idempotency-Key`：同一個鍵重送時直接回上次的結果，不再呼叫模型（逾時重試不會重複扣費）。
- `/healthz` 程序活著；`/readyz` 供應商載入完成；`/metrics` Prometheus 文字格式，只回應容器內部的連線。

啟動：`uvicorn ai_svc.main:app --host 127.0.0.1 --port 8100`（all-in-one 只綁 127.0.0.1，外面連不到）。
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import time
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from ai_contracts import (
    JWT_AUDIENCE,
    JWT_ISSUER,
    Completion,
    ReplyDone,
    ReplyDraftInput,
    ReportQueryInput,
    TicketClassificationInput,
)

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


class Byo:
    """自備金鑰的三個標頭；只有 provider 是 byo 時才看。金鑰不進 log、不存。"""

    def __init__(
        self,
        x_byo_preset: str = Header(default=""),
        x_byo_model: str = Header(default=""),
        x_byo_key: str = Header(default=""),
    ):
        self.preset, self.model, self.key = x_byo_preset, x_byo_model, x_byo_key


def _provider(name: str, byo: Byo):
    try:
        return providers.get(name, byo=(byo.preset, byo.model, byo.key))
    except providers.UnknownProvider as exc:
        raise HTTPException(422, str(exc)) from None


def _run(purpose: str, method: str, data, claims: dict, idempotency_key: str, byo: Byo):
    if claims.get("sub") != purpose:
        raise HTTPException(403, f"這個權杖不能用在{PURPOSES[purpose]}")
    provider = _provider(data.provider, byo)
    call = getattr(provider, method)
    if data.provider == "byo":
        # 自備金鑰不做 Idempotency 快取：快取的鍵不含金鑰，換了金鑰卻拿到舊結果會很難懂
        return _call_byo(call, data)
    if not idempotency_key:
        return call(data).model_dump()
    fingerprint = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    with idempotency.lock(idempotency_key):
        previous = idempotency.get(idempotency_key)
        if previous is not None:
            if previous[0] != fingerprint:
                raise HTTPException(422, "同一個 Idempotency-Key 送了不同的內容")
            metrics.replays += 1
            return JSONResponse(previous[1], headers={"Idempotent-Replay": "true"})
        body = call(data).model_dump()
        idempotency.put(idempotency_key, fingerprint, body)
    return body


def _call_byo(call, data):
    from .providers.openai_compat import ProviderError

    try:
        return call(data).model_dump()
    except ProviderError as exc:
        raise HTTPException(502 if exc.retryable else 424, str(exc)) from None


PURPOSES = {"ticket_classification": "工單分類", "report_query": "報表問答", "reply_draft": "回覆草稿"}


@app.post("/v1/tickets/classify", response_model=Completion)
def classify_ticket(
    data: TicketClassificationInput,
    claims: Annotated[dict, Depends(authenticate)],
    byo: Annotated[Byo, Depends()],
    idempotency_key: str = Header(default="", alias="Idempotency-Key"),
):
    return _run("ticket_classification", "classify_ticket", data, claims, idempotency_key, byo)


@app.post("/v1/report-query/plan", response_model=Completion)
def plan_report_query(
    data: ReportQueryInput,
    claims: Annotated[dict, Depends(authenticate)],
    byo: Annotated[Byo, Depends()],
    idempotency_key: str = Header(default="", alias="Idempotency-Key"),
):
    """只回「選哪份報表、參數是什麼」，不碰資料；Django 會再驗一次報表與參數。"""
    return _run("report_query", "plan_report_query", data, claims, idempotency_key, byo)


def sse(event: str, payload: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


@app.post("/v1/tickets/reply-draft/stream")
def stream_reply_draft(
    data: ReplyDraftInput, claims: Annotated[dict, Depends(authenticate)], byo: Annotated[Byo, Depends()]
):
    """回覆草稿用 SSE 串流。沒有 Idempotency-Key：草稿每次重產都可以不一樣，Django 那邊一人一次只能開一條。"""
    if claims.get("sub") != "reply_draft":
        raise HTTPException(403, f"這個權杖不能用在{PURPOSES['reply_draft']}")
    provider = _provider(data.provider, byo)

    def events():
        try:
            for item in provider.stream_reply_draft(data):
                if isinstance(item, ReplyDone):
                    yield sse("done", item.model_dump())
                else:
                    yield sse("delta", item.model_dump())
        except Exception as exc:  # 串流已經開始，只能用事件告訴對方失敗
            yield sse("error", {"detail": f"{type(exc).__name__}: {exc}"[:300]})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
