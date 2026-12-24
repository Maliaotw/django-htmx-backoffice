"""第 5 期：接真的 AI 模型，用訪客自己的金鑰（只存在這次登入、加密放快取）。"""

import json

import httpx
import pytest
from django.core.cache import cache
from django.test import Client, override_settings
from fastapi.testclient import TestClient

from ai_contracts import ReplyDraftInput, TicketClassificationInput
from ai_svc import main as svc
from ai_svc.providers import openai_compat
from ai_svc.providers.openai_compat import OpenAICompatClient, ProviderError
from backoffice.foundation.core.models import AuditLog
from backoffice.platform.ai import byo, gateway, remote
from backoffice.platform.ai.models import AICall
from tests.conftest import login_as

KEY = "AIzaTEST-secret-key-1234"
SECRET = "test-secret"
GOOD = {
    "type": "return",
    "sub_reason": "damaged",
    "priority": 3,
    "department_code": "cs-1",
    "rationale": "外盒壓壞、杯子破",
    "confidence": 0.9,
}


def fake_provider(*, status=200, content=None, stream_chunks=None, seen=None):
    """假的 OpenAI 相容供應商：記下收到的請求，回固定內容。"""

    def handler(request: httpx.Request):
        if seen is not None:
            seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": f"bad key {KEY}"}})
        body = json.loads(request.content)
        if body.get("stream"):
            lines = [
                f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n"
                for c in stream_chunks or []
            ]
            lines.append('data: {"choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 12}}\n\n')
            lines.append("data: [DONE]\n\n")
            return httpx.Response(200, text="".join(lines), headers={"content-type": "text/event-stream"})
        msg = content if content is not None else json.dumps(GOOD)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": msg}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20},
            },
        )

    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("AI_FAKE_STREAM_DELAY_MS", "0")
    monkeypatch.setenv("SECRET_KEY", SECRET)
    monkeypatch.delenv("AI_SVC_JWT_SECRET", raising=False)
    monkeypatch.setattr(remote, "RETRY_BACKOFF", (0, 0))


# ── 供應商 ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("preset", "model", "key", "message"),
    [
        ("evil", "m", KEY, "不支援"),
        ("gemini", "bad model!", KEY, "模型名稱"),
        ("gemini", "gemini-2.5-flash", "has space", "金鑰格式"),
        ("gemini", "gemini-2.5-flash", "", "金鑰格式"),
    ],
)
def test_validate_rejects_bad_input(preset, model, key, message):
    with pytest.raises(ValueError, match=message):
        openai_compat.validate(preset, model, key)


def test_only_preset_hosts_are_ever_called():
    seen: list = []
    client = OpenAICompatClient("groq", "llama-3.3-70b-versatile", KEY, transport=fake_provider(seen=seen))
    completion = client.classify_ticket(TicketClassificationInput(subject="杯子破了", body="破了"))
    req = seen[0]
    assert req.url.host == "api.groq.com" and req.url.path == "/openai/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(req.content)
    assert body["model"] == "llama-3.3-70b-versatile" and body["response_format"] == {"type": "json_object"}
    assert completion.data == GOOD and completion.input_tokens == 50 and completion.provider == "byo:groq"


def test_markdown_fenced_json_is_accepted():
    client = OpenAICompatClient(
        "gemini",
        "gemini-2.5-flash",
        KEY,
        transport=fake_provider(content=f"```json\n{json.dumps(GOOD)}\n```"),
    )
    assert client.classify_ticket(TicketClassificationInput(body="x")).data == GOOD


def test_bad_key_is_not_retryable_and_message_has_no_key():
    client = OpenAICompatClient("gemini", "gemini-2.5-flash", KEY, transport=fake_provider(status=401))
    with pytest.raises(ProviderError) as err:
        client.classify_ticket(TicketClassificationInput(body="x"))
    assert err.value.retryable is False and "金鑰無效" in str(err.value) and KEY not in str(err.value)


def test_stream_reply_draft_reads_sse_chunks():
    client = OpenAICompatClient(
        "gemini", "gemini-2.5-flash", KEY, transport=fake_provider(stream_chunks=["您好，", "很抱歉"])
    )
    *deltas, done = list(client.stream_reply_draft(ReplyDraftInput(body="破了")))
    assert [d.text for d in deltas] == ["您好，", "很抱歉"]
    assert done.text == "您好，很抱歉" and done.input_tokens == 30 and done.output_tokens == 12


# ── ai-svc：金鑰跟著標頭進來 ──────────────────────────


@override_settings(SECRET_KEY=SECRET)
def test_ai_svc_byo_needs_headers_and_calls_preset(monkeypatch):
    monkeypatch.setattr(openai_compat, "DEFAULT_TRANSPORT", fake_provider())
    api = TestClient(svc.app)
    body = {"provider": "byo", "subject": "杯子破了", "body": "破了"}
    auth = {"Authorization": f"Bearer {remote.sign('ticket_classification')}"}
    assert api.post("/v1/tickets/classify", json=body, headers=auth).status_code == 422
    headers = {**auth, "X-BYO-Preset": "gemini", "X-BYO-Model": "gemini-2.5-flash", "X-BYO-Key": KEY}
    resp = api.post("/v1/tickets/classify", json=body, headers=headers)
    assert resp.status_code == 200 and resp.json()["provider"] == "byo:gemini"
    evil = {**headers, "X-BYO-Preset": "http://169.254.169.254"}
    assert api.post("/v1/tickets/classify", json=body, headers=evil).status_code == 422


@override_settings(SECRET_KEY=SECRET)
def test_ai_svc_maps_provider_errors(monkeypatch):
    monkeypatch.setattr(openai_compat, "DEFAULT_TRANSPORT", fake_provider(status=401))
    api = TestClient(svc.app)
    headers = {
        "Authorization": f"Bearer {remote.sign('ticket_classification')}",
        "X-BYO-Preset": "gemini",
        "X-BYO-Model": "gemini-2.5-flash",
        "X-BYO-Key": KEY,
    }
    resp = api.post("/v1/tickets/classify", json={"provider": "byo", "body": "x"}, headers=headers)
    assert resp.status_code == 424 and "金鑰無效" in resp.json()["detail"]


# ── 金鑰保管 ──────────────────────────────────────────


def test_key_is_encrypted_in_cache_and_scoped_to_one_login(db, demo):
    agent = demo["agent"]
    cfg = byo.save(agent, "sess-1", preset="gemini", model="gemini-2.5-flash", key=KEY)
    raw = cache.get(byo._cache_key(agent, "sess-1"))
    assert KEY not in raw and raw.startswith("fe1:")
    assert byo.load(agent, "sess-1") == cfg and cfg.key_hint == "••••1234" and 110 <= cfg.minutes_left <= 120
    assert byo.load(agent, "sess-2") is None  # 另一次登入看不到
    assert byo.load(demo["manager"], "sess-1") is None  # 別人看不到
    byo.clear(agent, "sess-1")
    assert byo.load(agent, "sess-1") is None


def test_redact_hides_key():
    cfg = byo.ByoConfig("gemini", "m", KEY)
    assert byo.redact(f"error: bad key {KEY}", cfg) == "error: bad key ***"


# ── 閘道：用自己的金鑰，失敗退回假模型 ────────────────


@pytest.fixture
def own_key(monkeypatch):
    def use(transport):
        monkeypatch.setattr(openai_compat, "DEFAULT_TRANSPORT", transport)
        token = byo.activate(byo.ByoConfig("gemini", "gemini-2.5-flash", KEY))
        return token

    tokens = []
    yield lambda t: tokens.append(use(t))
    for t in tokens:
        byo.deactivate(t)


def test_gateway_uses_own_key(db, own_key):
    own_key(fake_provider())
    result = gateway.classify_ticket(TicketClassificationInput(subject="杯子破了", body="外盒壓壞"))
    assert result.classification.rationale == "外盒壓壞、杯子破"
    call = AICall.objects.get()
    assert call.provider == "byo:gemini" and call.model == "gemini-2.5-flash" and call.status == "ok"


def test_gateway_falls_back_to_fake_when_own_key_fails(db, own_key):
    own_key(fake_provider(status=401))
    result = gateway.classify_ticket(TicketClassificationInput(subject="杯子破了", body="收到的馬克杯破了"))
    assert result.classification.sub_reason == "damaged"  # 假模型的答案
    calls = list(AICall.objects.order_by("created_at"))
    assert [c.provider for c in calls] == ["byo:gemini", "fake"]
    assert calls[0].status == "error" and "金鑰無效" in calls[0].error and KEY not in calls[0].error


def test_gateway_falls_back_when_model_output_is_not_json(db, own_key):
    own_key(fake_provider(content="我覺得是退貨"))
    result = gateway.classify_ticket(TicketClassificationInput(body="收到的馬克杯破了"))
    assert result.classification is not None
    assert [c.status for c in AICall.objects.order_by("created_at")] == ["invalid", "ok"]


@override_settings(AI_SVC_URL="http://ai-svc", SECRET_KEY=SECRET)
def test_own_key_failures_do_not_trip_the_breaker(db, own_key, monkeypatch):
    cache.delete(remote.BREAKER_KEY)
    monkeypatch.setattr(remote, "DEFAULT_TRANSPORT", TestClient(svc.app)._transport)
    own_key(fake_provider(status=500))
    for _ in range(4):
        gateway.classify_ticket(TicketClassificationInput(body="收到的馬克杯破了"))
    assert not remote.breaker_open()
    assert AICall.objects.filter(provider="ai-svc", status="error").exists()  # 有記錄失敗
    assert AICall.objects.filter(status="ok").count() == 4  # 每次都退回假模型拿到結果
    cache.delete(remote.BREAKER_KEY)


def test_reply_draft_stream_falls_back_before_first_word(db, demo, own_key):
    own_key(fake_provider(status=429))
    events = list(
        gateway.open_reply_draft(ReplyDraftInput(body="破了", sub_reason="damaged"), user=demo["agent"])
    )
    types = [e["type"] for e in events]
    assert types[0] == "notice" and types[-1] == "done" and "error" not in types
    assert [c.provider for c in AICall.objects.order_by("created_at")] == ["byo:gemini", "fake"]


def test_reply_draft_uses_own_key_stream(db, demo, own_key):
    own_key(fake_provider(stream_chunks=["您好", "，已收到"]))
    events = list(gateway.open_reply_draft(ReplyDraftInput(body="破了"), user=demo["agent"]))
    assert [e["text"] for e in events if e["type"] == "delta"] == ["您好", "，已收到"]
    assert AICall.objects.get().provider == "byo:gemini"


# ── 畫面 ──────────────────────────────────────────────


def _session_key(c, realm="console"):
    from backoffice.foundation.accounts.realms import REALMS

    return c.cookies[REALMS[realm].cookie_name].value


def test_profile_ai_tab_only_for_staff(demo):
    assert "AI 模型" in login_as(Client(), demo["agent"]).get("/console/me/?tab=ai").content.decode()
    c = login_as(Client(), demo["customer"], "portal")
    page = c.get("/me/profile/")
    assert page.status_code == 200 and "AI 模型" not in page.content.decode()
    assert c.post("/me/profile/", {"section": "ai_key_save"}).status_code == 404


def test_save_tests_the_key_and_stores_it_for_this_login(demo, monkeypatch):
    monkeypatch.setattr(openai_compat, "DEFAULT_TRANSPORT", fake_provider())
    c = login_as(Client(), demo["agent"])
    form = {"section": "ai_key_save", "preset": "gemini", "model": "gemini-2.5-flash", "key": KEY}
    resp = c.post("/console/me/", form, HTTP_HX_REQUEST="true")
    assert (
        resp.status_code == 200 and "連線成功" in json.loads(resp.headers["HX-Trigger"])["toast"]["message"]
    )
    html = resp.content.decode()
    assert "使用中" in html and "••••1234" in html and KEY not in html
    # 之後同一次登入的 AI 呼叫走自己的金鑰
    assert byo.load(demo["agent"], _session_key(c)) is not None
    # 金鑰沒有寫進資料庫
    assert not AICall.objects.filter(error__contains=KEY).exists()
    assert not AuditLog.objects.filter(changes__icontains=KEY).exists()
    resp = c.post("/console/me/", {"section": "ai_key_clear"}, HTTP_HX_REQUEST="true")
    assert "已清除" in json.loads(resp.headers["HX-Trigger"])["toast"]["message"]
    assert byo.load(demo["agent"], _session_key(c)) is None


def test_save_rejects_a_key_that_does_not_work(demo, monkeypatch):
    monkeypatch.setattr(openai_compat, "DEFAULT_TRANSPORT", fake_provider(status=401))
    c = login_as(Client(), demo["agent"])
    form = {"section": "ai_key_save", "preset": "gemini", "model": "gemini-2.5-flash", "key": KEY}
    resp = c.post("/console/me/", form, HTTP_HX_REQUEST="true")
    assert (
        resp.status_code == 422
        and "連線失敗" in resp.content.decode()
        and "金鑰無效" in resp.content.decode()
    )
    assert KEY not in resp.content.decode()
    assert byo.load(demo["agent"], _session_key(c)) is None


def test_logout_drops_the_key(demo, monkeypatch):
    monkeypatch.setattr(openai_compat, "DEFAULT_TRANSPORT", fake_provider())
    c = login_as(Client(), demo["agent"])
    c.post(
        "/console/me/",
        {"section": "ai_key_save", "preset": "gemini", "model": "gemini-2.5-flash", "key": KEY},
    )
    session_key = _session_key(c)
    c.post("/console/logout/")
    assert byo.load(demo["agent"], session_key) is None
