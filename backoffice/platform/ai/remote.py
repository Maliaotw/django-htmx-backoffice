"""呼叫 ai-svc 的 LLMClient。

- 每次呼叫簽一張 60 秒的 JWT（audience ai-svc、subject 是用途）。
  密鑰和 ai-svc 用同一個推法（ai_svc/secrets.py）。
- 每次呼叫一個 Idempotency-Key，逾時或 5xx 重送時沿用，所以 ai-svc 不會呼叫模型兩次。
- 逾時、連不上、5xx 最多重送 2 次；4xx 是請求本身的問題，不重送。
- 連續失敗太多次就暫停呼叫一段時間（斷路器），期間工單照常由人處理，不讓每張工單都等逾時。
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator

import httpx
import jwt
from django.conf import settings
from django.core.cache import cache

from ai_contracts import (
    JWT_AUDIENCE,
    JWT_ISSUER,
    JWT_TTL_SECONDS,
    Completion,
    ReplyDelta,
    ReplyDone,
    ReplyDraftInput,
    ReportQueryInput,
    TicketClassificationInput,
)
from ai_svc.secrets import jwt_secret
from backoffice.platform.sysconfig.services import get as setting

RETRY_BACKOFF = (0.2, 0.6)
TIMEOUT = httpx.Timeout(8.0, connect=2.0)
# 串流：每一段之間最多等 10 秒，整條由 gateway 限制在 ai.reply_draft_timeout_seconds 內
STREAM_TIMEOUT = httpx.Timeout(10.0, connect=2.0)
BREAKER_KEY = "bo:ai:breaker"
DEFAULT_TRANSPORT: httpx.BaseTransport | None = None  # 測試時換成直接打 ASGI 應用


class RemoteError(Exception):
    def __init__(self, message: str, *, status: int | None = None, retryable: bool = True):
        super().__init__(message)
        self.status, self.retryable = status, retryable


def sign(purpose: str, *, now: int | None = None) -> str:
    now = int(time.time()) if now is None else now
    claims = {
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": purpose,
        "iat": now,
        "exp": now + JWT_TTL_SECONDS,
    }
    return jwt.encode(claims, jwt_secret(settings.SECRET_KEY), algorithm="HS256")


# 斷路器：狀態放在 Redis，web 與 worker 共用


def breaker_open() -> bool:
    state = cache.get(BREAKER_KEY) or {}
    return state.get("paused_until", 0) > time.time()


def record_success() -> None:
    cache.delete(BREAKER_KEY)


def record_failure() -> None:
    state = cache.get(BREAKER_KEY) or {"failures": 0, "paused_until": 0}
    state["failures"] += 1
    if state["failures"] >= setting("ai.remote_failures_to_pause"):
        state = {"failures": 0, "paused_until": time.time() + setting("ai.remote_pause_seconds")}
    cache.set(BREAKER_KEY, state, timeout=3600)


class RemoteLLMClient:
    provider = "ai-svc"

    def __init__(
        self, base_url: str, model_provider: str, *, transport: httpx.BaseTransport | None = None, byo=None
    ):
        self.base_url = base_url.rstrip("/")
        self.model_provider = model_provider
        self.byo = byo  # 自備金鑰：每次請求用標頭帶給 ai-svc（只走容器內部的 127.0.0.1）
        self.model = f"ai-svc/{model_provider}" if byo is None else f"{byo.preset}/{byo.model}"
        self._transport = transport or DEFAULT_TRANSPORT
        self.last_attempts = 0

    def _post(self, path: str, purpose: str, payload: dict) -> Completion:
        key = str(uuid.uuid4())
        last: RemoteError | None = None
        with httpx.Client(base_url=self.base_url, timeout=TIMEOUT, transport=self._transport) as http:
            for attempt in range(len(RETRY_BACKOFF) + 1):
                self.last_attempts = attempt + 1
                if attempt:
                    time.sleep(RETRY_BACKOFF[attempt - 1])
                try:
                    # 每次重送都重新簽：第一次逾時後，舊權杖可能剩不到幾秒
                    headers = {
                        "Authorization": f"Bearer {sign(purpose)}",
                        "Idempotency-Key": key,
                        **self._byo_headers(),
                    }
                    resp = http.post(path, json=payload, headers=headers)
                except httpx.TransportError as exc:
                    last = RemoteError(f"連不上 ai-svc：{type(exc).__name__}")
                    continue
                if resp.status_code >= 500:
                    last = RemoteError(f"ai-svc 回 {resp.status_code}", status=resp.status_code)
                    continue
                if resp.status_code >= 400:
                    is_json = resp.headers.get("content-type", "").startswith("application/json")
                    detail = resp.json().get("detail", "") if is_json else resp.text[:200]
                    message = f"ai-svc 拒絕：{resp.status_code} {detail}"
                    raise RemoteError(message, status=resp.status_code, retryable=False)
                return Completion.model_validate(resp.json())
        assert last is not None
        raise last

    def _byo_headers(self) -> dict:
        if self.byo is None:
            return {}
        return {"X-BYO-Preset": self.byo.preset, "X-BYO-Model": self.byo.model, "X-BYO-Key": self.byo.key}

    def classify_ticket(self, data: TicketClassificationInput) -> Completion:
        payload = data.model_copy(update={"provider": self.model_provider}).model_dump(mode="json")
        completion = self._post("/v1/tickets/classify", "ticket_classification", payload)
        self.model = completion.model
        return completion

    def plan_report_query(self, data: ReportQueryInput) -> Completion:
        payload = data.model_copy(update={"provider": self.model_provider}).model_dump(mode="json")
        completion = self._post("/v1/report-query/plan", "report_query", payload)
        self.model = completion.model
        return completion

    def stream_reply_draft(self, data: ReplyDraftInput) -> Iterator[ReplyDelta | ReplyDone]:
        """讀 ai-svc 的 SSE。串流開始後不重送（已經送出的字收不回來），連線失敗直接丟 RemoteError。"""
        payload = data.model_copy(update={"provider": self.model_provider}).model_dump(mode="json")
        headers = {
            "Authorization": f"Bearer {sign('reply_draft')}",
            "Accept": "text/event-stream",
            **self._byo_headers(),
        }
        try:
            with (
                httpx.Client(
                    base_url=self.base_url, timeout=STREAM_TIMEOUT, transport=self._transport
                ) as http,
                http.stream("POST", "/v1/tickets/reply-draft/stream", json=payload, headers=headers) as resp,
            ):
                if resp.status_code >= 400:
                    resp.read()
                    raise RemoteError(
                        f"ai-svc 回 {resp.status_code}",
                        status=resp.status_code,
                        retryable=resp.status_code >= 500,
                    )
                event = ""
                for line in resp.iter_lines():
                    if line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: "):
                        body = json.loads(line[6:])
                        if event == "delta":
                            yield ReplyDelta.model_validate(body)
                        elif event == "done":
                            done = ReplyDone.model_validate(body)
                            self.model = done.model
                            yield done
                        elif event == "error":
                            raise RemoteError(
                                f"ai-svc 產生草稿失敗：{body.get('detail', '')}", retryable=False
                            )
        except httpx.TransportError as exc:
            raise RemoteError(f"連不上 ai-svc：{type(exc).__name__}") from exc

    def ready(self) -> dict:
        """給超管概覽頁看 ai-svc 的狀態；連不上回 ok False，不丟錯。"""
        try:
            with httpx.Client(base_url=self.base_url, timeout=2.0, transport=self._transport) as http:
                resp = http.get("/readyz")
                return {"ok": resp.status_code == 200, **(resp.json() if resp.status_code == 200 else {})}
        except httpx.HTTPError as exc:
            return {"ok": False, "error": type(exc).__name__}
