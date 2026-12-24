"""第 5 期：AI 客服回覆草稿，用 SSE 一段一段送到輸入框；客服改完才送出。"""

import json
from typing import Any

import httpx
import pytest
from django.core.cache import cache
from django.test import Client, override_settings
from fastapi.testclient import TestClient

from ai_contracts import ConversationTurn, ReplyDelta, ReplyDone, ReplyDraftInput
from ai_svc import main as svc
from ai_svc.providers import fake_reply
from ai_svc.secrets import jwt_secret
from backoffice.domain.aftersales.models import Ticket, TicketMessage
from backoffice.platform.ai import gateway, remote
from backoffice.platform.ai.models import AICall
from tests.conftest import login_as

SECRET = "test-secret"
DATA = ReplyDraftInput(
    subject="杯子破了",
    body="收到的馬克杯破了，外盒也壓壞，電話 0912-345-678，email a@b.com",
    ticket_type="return",
    sub_reason="damaged",
    staff_name="陳小美",
)
HX: dict[str, Any] = {"HTTP_ACCEPT": "text/event-stream"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("AI_FAKE_STREAM_DELAY_MS", "0")
    monkeypatch.setenv("SECRET_KEY", SECRET)
    monkeypatch.delenv("AI_SVC_JWT_SECRET", raising=False)


def events(body: str) -> list[dict]:
    out = []
    for block in body.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data: "):
                out.append(json.loads(line[6:]))
    return out


# ── 假模型 ────────────────────────────────────────────


def test_fake_reply_follows_sub_reason_and_signs_with_staff_name():
    text = fake_reply.compose(DATA)
    assert text.startswith("您好") and "照片" in text and text.endswith("陳小美")
    later = DATA.model_copy(
        update={"conversation": [ConversationTurn(role="customer", text="補充：盒子也濕了")]}
    )
    assert "補充的說明" in fake_reply.compose(later)


def test_fake_stream_pieces_add_up_to_the_draft():
    items = list(fake_reply.stream(DATA, model="m", provider="p"))
    *deltas, done = items
    assert len(deltas) > 10 and all(isinstance(d, ReplyDelta) for d in deltas)
    assert isinstance(done, ReplyDone) and "".join(d.text for d in deltas) == done.text


# ── ai-svc 端點 ───────────────────────────────────────


def _token(sub="reply_draft"):
    return remote.sign(sub) if sub == "reply_draft" else _other(sub)


def _other(sub):
    import time

    import jwt

    from ai_contracts import JWT_AUDIENCE, JWT_ISSUER

    now = int(time.time())
    claims = {"iss": JWT_ISSUER, "aud": JWT_AUDIENCE, "sub": sub, "iat": now, "exp": now + 60}
    return jwt.encode(claims, jwt_secret(SECRET), algorithm="HS256")


@override_settings(SECRET_KEY=SECRET)
def test_ai_svc_streams_sse_and_checks_purpose():
    api = TestClient(svc.app)
    headers = {"Authorization": f"Bearer {_token()}"}
    resp = api.post("/v1/tickets/reply-draft/stream", json=DATA.model_dump(mode="json"), headers=headers)
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/event-stream")
    assert "event: delta" in resp.text and "event: done" in resp.text
    wrong = {"Authorization": f"Bearer {_other('ticket_classification')}"}
    resp = api.post("/v1/tickets/reply-draft/stream", json=DATA.model_dump(mode="json"), headers=wrong)
    assert resp.status_code == 403


@override_settings(SECRET_KEY=SECRET)
def test_remote_client_reads_the_stream():
    client = remote.RemoteLLMClient("http://ai-svc", "fake", transport=TestClient(svc.app)._transport)
    *deltas, done = list(client.stream_reply_draft(DATA))
    assert isinstance(done, ReplyDone) and "".join(d.text for d in deltas) == done.text
    assert client.model == "fake-rules-v1"


def test_remote_client_raises_on_error_event():
    def handler(request):
        return httpx.Response(
            200,
            text='event: error\ndata: {"detail": "boom"}\n\n',
            headers={"content-type": "text/event-stream"},
        )

    client = remote.RemoteLLMClient("http://ai-svc", "fake", transport=httpx.MockTransport(handler))
    with pytest.raises(remote.RemoteError, match="boom"):
        list(client.stream_reply_draft(DATA))


# ── 閘道：遮罩、紀錄、一人一條、逾時 ──────────────────


class Spy:
    provider, model = "fake", "spy"

    def __init__(self, items=None, fail=None):
        self.items, self.fail, self.seen = items, fail, None

    def stream_reply_draft(self, data):
        self.seen = data
        yield ReplyDelta(text="您好")
        if self.fail:
            raise self.fail
        yield from self.items or [
            ReplyDone(text="您好", input_tokens=5, output_tokens=2, cost_usd=0, model="spy", provider="fake")
        ]


def test_gateway_masks_pii_records_the_call_and_releases_the_lock(db, demo, monkeypatch):
    spy = Spy()
    monkeypatch.setattr(gateway, "get_client", lambda name: spy)
    out = list(gateway.open_reply_draft(DATA, user=demo["agent"], target_type="ticket", target_id="T1"))
    assert [e["type"] for e in out] == ["delta", "done"]
    assert "0912" not in spy.seen.body and "a@b.com" not in spy.seen.body
    call = AICall.objects.get(purpose="reply_draft")
    assert call.status == "ok" and call.input_tokens == 5 and call.target_id == "T1"
    assert cache.get(gateway._stream_lock_key(demo["agent"])) is None


def test_gateway_allows_one_stream_per_person(db, demo, monkeypatch):
    monkeypatch.setattr(gateway, "get_client", lambda name: Spy())
    first = gateway.open_reply_draft(DATA, user=demo["agent"])
    next(first)
    with pytest.raises(gateway.AIBusy):
        gateway.open_reply_draft(DATA, user=demo["agent"])
    first.close()  # 使用者離開頁面：產生器被關掉，也要寫紀錄並放鎖
    call = AICall.objects.get(purpose="reply_draft")
    assert call.status == "error" and "中途離開" in call.error
    list(gateway.open_reply_draft(DATA, user=demo["agent"]))  # 放鎖之後可以再產生


def test_gateway_turns_provider_failure_into_an_error_event(db, demo, monkeypatch):
    monkeypatch.setattr(gateway, "get_client", lambda name: Spy(fail=RuntimeError("down")))
    out = list(gateway.open_reply_draft(DATA, user=demo["agent"]))
    assert out[-1]["type"] == "error" and "自己回覆" in out[-1]["message"]
    call = AICall.objects.get(purpose="reply_draft")
    assert call.status == "error" and "down" in call.error


def test_gateway_stops_after_the_time_limit(db, demo, monkeypatch):
    clock = iter([0.0, 0.0, 100.0, 100.0, 100.0, 100.0])
    monkeypatch.setattr(gateway.time, "monotonic", lambda: next(clock, 100.0))
    many = [ReplyDelta(text="字")] * 3
    monkeypatch.setattr(gateway, "get_client", lambda name: Spy(items=many))
    out = list(gateway.open_reply_draft(DATA, user=demo["agent"]))
    assert out[-1]["type"] == "error" and "30 秒" in out[-1]["message"]
    assert "超過 30 秒" in AICall.objects.get(purpose="reply_draft").error


def test_gateway_respects_ai_switch(db, demo):
    from backoffice.platform.sysconfig import services as sysconfig

    sysconfig.set_many(demo["superadmin"], {"ai.enabled": False})
    with pytest.raises(gateway.AIUnavailable):
        gateway.open_reply_draft(DATA, user=demo["agent"])


# ── 畫面 ──────────────────────────────────────────────


@pytest.fixture
def ticket(demo, shop):
    t = Ticket.objects.create(
        number="T-20261224-0001",
        customer=shop["recent_line"].order.customer,
        order=shop["recent_line"].order,
        type="return",
        sub_reason="damaged",
        subject="杯子破了",
        description="收到的時候杯子破了，聯絡我 0912-345-678",
        department=demo["agent"].department,
    )
    TicketMessage.objects.create(
        ticket=t, author_kind="staff", visibility="internal", body="內部：這位常客訴"
    )
    return t


def test_workbench_shows_ai_draft_button_only_with_permission(demo, ticket):
    url = f"/console/tickets/{ticket.number}/"
    assert "AI 草稿" in login_as(Client(), demo["agent"]).get(url).content.decode()
    assert "AI 草稿" not in login_as(Client(), demo["manager"]).get(url).content.decode()


def test_reply_draft_streams_and_never_sends_internal_notes(demo, ticket, monkeypatch):
    seen = {}
    real = gateway.open_reply_draft

    def spy(data, **kw):
        seen["data"] = data
        return real(data, **kw)

    monkeypatch.setattr(gateway, "open_reply_draft", spy)
    c = login_as(Client(), demo["agent"])
    resp = c.post(f"/console/tickets/{ticket.number}/reply-draft/", **HX)
    assert resp.status_code == 200 and resp["Content-Type"].startswith("text/event-stream")
    assert resp.streaming
    body = b"".join(resp.streaming_content).decode()  # type: ignore[attr-defined]
    out = events(body)
    assert out[0]["type"] == "delta" and out[-1]["type"] == "done"
    assert "".join(e["text"] for e in out if e["type"] == "delta") == out[-1]["text"]
    assert all("內部" not in t.text for t in seen["data"].conversation)
    assert AICall.objects.filter(purpose="reply_draft", target_id=str(ticket.pk), status="ok").exists()
    assert ticket.messages.count() == 1  # 只產生草稿，沒有送出任何訊息


def test_reply_draft_permissions_and_closed_ticket(demo, ticket):
    url = f"/console/tickets/{ticket.number}/reply-draft/"
    assert login_as(Client(), demo["manager"]).post(url).status_code == 403
    Ticket.objects.filter(pk=ticket.pk).update(status=Ticket.Status.CLOSED)
    assert login_as(Client(), demo["agent"]).post(url).status_code == 409


def test_reply_draft_busy_returns_429(demo, ticket):
    cache.add(gateway._stream_lock_key(demo["agent"]), 1, timeout=60)
    resp = login_as(Client(), demo["agent"]).post(f"/console/tickets/{ticket.number}/reply-draft/")
    assert resp.status_code == 429 and "已經有一份草稿" in resp.json()["message"]
