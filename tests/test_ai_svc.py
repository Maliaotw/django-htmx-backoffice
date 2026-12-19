"""ai-svc（FastAPI）與 Django 這一端的 RemoteLLMClient。

兩邊用同一份 ai_contracts；這裡直接把 FastAPI 應用接到 httpx 的 transport，不用開埠。
"""

import time

import httpx
import jwt
import pytest
from django.test import override_settings
from fastapi.testclient import TestClient

from ai_contracts import JWT_AUDIENCE, JWT_ISSUER, TicketClassification, TicketClassificationInput
from ai_svc import main as svc
from ai_svc.providers.fake import FakeLLMClient
from ai_svc.secrets import jwt_secret
from backoffice.platform.ai import gateway, remote
from backoffice.platform.ai.models import AICall

SECRET = "test-secret"  # config/settings/test.py 的 SECRET_KEY
BODY = {"subject": "杯子破了", "body": "收到的馬克杯破了，外盒也壓壞，我要退貨", "customer_type": "return"}


@pytest.fixture
def api():
    svc.idempotency._items.clear()
    svc.metrics.__init__()
    return TestClient(svc.app)


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", SECRET)
    monkeypatch.delenv("AI_SVC_JWT_SECRET", raising=False)
    monkeypatch.setattr(remote, "RETRY_BACKOFF", (0, 0))


def token(**over):
    now = int(time.time())
    claims = {
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": "ticket_classification",
        "iat": now,
        "exp": now + 60,
    }
    claims.update(over)
    return jwt.encode(claims, jwt_secret(SECRET), algorithm="HS256")


def post(api, *, tok=None, key="", body=BODY):
    headers = {"Authorization": f"Bearer {tok or token()}"}
    if key:
        headers["Idempotency-Key"] = key
    return api.post("/v1/tickets/classify", json=body, headers=headers)


# --- ai-svc 本身 ---


def test_contract_same_schema_both_sides(api):
    resp = post(api)
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "fake" and body["model"] == "fake-rules-v1"
    result = TicketClassification.model_validate(body["data"])  # Django 端用同一個 schema 驗
    assert result.sub_reason == "damaged" and result.type == "return"


@pytest.mark.parametrize(
    ("claims", "status", "message"),
    [
        ({"exp": int(time.time()) - 1}, 401, "過期"),
        ({"aud": "someone-else"}, 401, "InvalidAudience"),
        ({"iss": "attacker"}, 401, "InvalidIssuer"),
        ({"sub": "report_query"}, 403, "不能用在工單分類"),
    ],
)
def test_bad_tokens_are_rejected(api, claims, status, message):
    resp = post(api, tok=token(**claims))
    assert resp.status_code == status and message in resp.json()["detail"]


def test_token_signed_with_other_secret_is_rejected(api):
    now = int(time.time())
    forged = jwt.encode(
        {"iss": JWT_ISSUER, "aud": JWT_AUDIENCE, "sub": "ticket_classification", "iat": now, "exp": now + 60},
        "guessed",
        algorithm="HS256",
    )
    assert post(api, tok=forged).status_code == 401
    assert api.post("/v1/tickets/classify", json=BODY).status_code == 401


def test_token_lives_sixty_seconds():
    claims = jwt.decode(
        remote.sign("ticket_classification"), jwt_secret(SECRET), algorithms=["HS256"], audience="ai-svc"
    )
    assert claims["exp"] - claims["iat"] == 60


def test_idempotency_key_replays_without_calling_model_again(api, monkeypatch):
    calls = []
    original = FakeLLMClient.classify_ticket
    monkeypatch.setattr(
        FakeLLMClient, "classify_ticket", lambda self, d: calls.append(1) or original(self, d)
    )
    first = post(api, key="k-1")
    second = post(api, key="k-1")
    assert first.json() == second.json() and second.headers["Idempotent-Replay"] == "true"
    assert len(calls) == 1
    assert post(api, key="k-1", body={**BODY, "body": "別的內容"}).status_code == 422
    assert "ai_svc_idempotent_replays_total 1" in api.get("/metrics").text


def test_health_ready_and_metrics_are_internal_only(api):
    assert api.get("/healthz").json()["ok"] is True
    assert "fake" in api.get("/readyz").json()["providers"]
    post(api)
    text = api.get("/metrics").text
    assert 'ai_svc_requests_total{path="/v1/tickets/classify",status="200"} 1' in text
    assert "process_resident_memory_bytes" in text
    outside = TestClient(svc.app, client=("8.8.8.8", 5000))
    assert outside.get("/metrics").status_code == 404
    assert outside.get("/healthz").status_code == 200


def test_unknown_provider_is_a_client_error(api):
    resp = post(api, body={**BODY, "provider": "gpt-99"})
    assert resp.status_code == 422 and "不支援" in resp.json()["detail"]


# --- Django 端：RemoteLLMClient ---


def asgi_transport():
    return TestClient(svc.app)._transport


def test_remote_client_round_trip():
    client = remote.RemoteLLMClient("http://ai-svc", "fake", transport=asgi_transport())
    completion = client.classify_ticket(TicketClassificationInput(**BODY))
    assert completion.provider == "fake" and client.model == "fake-rules-v1"


def scripted(statuses):
    """依序回這些狀態碼；最後一個之後都回 200。記下每次的 Idempotency-Key 和權杖。"""
    seen = []
    ok = TestClient(svc.app)

    def handler(request: httpx.Request):
        seen.append(request.headers)
        if len(seen) <= len(statuses):
            status = statuses[len(seen) - 1]
            if status == "timeout":
                raise httpx.ReadTimeout("slow", request=request)
            return httpx.Response(status, json={"detail": "nope"})
        resp = ok.post(request.url.path, content=request.content, headers=dict(request.headers))
        return httpx.Response(resp.status_code, json=resp.json())

    return httpx.MockTransport(handler), seen


def test_timeouts_and_5xx_are_retried_with_the_same_idempotency_key():
    transport, seen = scripted(["timeout", 503])
    client = remote.RemoteLLMClient("http://ai-svc", "fake", transport=transport)
    assert client.classify_ticket(TicketClassificationInput(**BODY)).provider == "fake"
    assert len(seen) == 3 and len({h["idempotency-key"] for h in seen}) == 1


def test_4xx_is_not_retried():
    transport, seen = scripted([422])
    client = remote.RemoteLLMClient("http://ai-svc", "fake", transport=transport)
    with pytest.raises(remote.RemoteError) as err:
        client.classify_ticket(TicketClassificationInput(**BODY))
    assert len(seen) == 1 and err.value.retryable is False and err.value.status == 422


def test_gives_up_after_three_tries():
    transport, seen = scripted([502, 502, 502])
    client = remote.RemoteLLMClient("http://ai-svc", "fake", transport=transport)
    with pytest.raises(remote.RemoteError, match="502"):
        client.classify_ticket(TicketClassificationInput(**BODY))
    assert len(seen) == 3


# --- 閘道接上 ai-svc：紀錄與斷路器 ---


@override_settings(AI_SVC_URL="http://ai-svc")
def test_gateway_records_ai_svc_as_provider(db, monkeypatch):
    monkeypatch.setattr(remote, "DEFAULT_TRANSPORT", asgi_transport())
    result = gateway.classify_ticket(TicketClassificationInput(**BODY), target_type="ticket", target_id="T1")
    call = result.call
    assert result.classification.sub_reason == "damaged"
    assert call.provider == "ai-svc" and call.model == "fake-rules-v1" and call.status == "ok"


@override_settings(AI_SVC_URL="http://ai-svc")
def test_breaker_pauses_calls_after_repeated_failures(db, monkeypatch):
    from django.core.cache import cache

    cache.delete(remote.BREAKER_KEY)
    transport, seen = scripted(["timeout"] * 9)
    monkeypatch.setattr(remote, "DEFAULT_TRANSPORT", transport)
    data = TicketClassificationInput(**BODY)
    for _ in range(3):  # 預設連續 3 次失敗就暫停
        assert gateway.classify_ticket(data).call.status == "error"
    tries = len(seen)
    with pytest.raises(gateway.AIUnavailable):
        gateway.classify_ticket(data)
    assert len(seen) == tries  # 暫停期間不再打 ai-svc
    blocked = AICall.objects.get(status="blocked")
    assert "暫停" in blocked.error and blocked.provider == "ai-svc"
    assert gateway.service_status()["paused"] is True
    cache.delete(remote.BREAKER_KEY)


@override_settings(AI_SVC_URL="http://ai-svc")
def test_client_errors_do_not_trip_the_breaker(db, monkeypatch):
    from django.core.cache import cache

    cache.delete(remote.BREAKER_KEY)
    transport, _ = scripted([422] * 5)
    monkeypatch.setattr(remote, "DEFAULT_TRANSPORT", transport)
    for _ in range(4):
        gateway.classify_ticket(TicketClassificationInput(**BODY))
    assert not remote.breaker_open()


@override_settings(AI_SVC_URL="http://127.0.0.1:9")  # 沒有人在聽的埠
def test_overview_shows_ai_svc_down(db, demo, client):
    from tests.conftest import login_as

    login_as(client, demo["superadmin"], "superadmin")
    page = client.get("/superadmin/").content.decode()
    assert "AI 服務（ai-svc）" in page and "連不上" in page
