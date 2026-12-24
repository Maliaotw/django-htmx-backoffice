"""第 5 期：交易式 outbox + Webhook（簽章、重試、失敗區、重播、接收端去重）。"""

import json
import socket
from datetime import timedelta
from typing import Any

import httpx
import pytest
from django.db import transaction
from django.test import Client, override_settings
from django.utils import timezone

from backoffice.foundation.core import events
from backoffice.foundation.core.models import AuditLog, OutboxEvent
from backoffice.platform.webhooks import services, signing, urlsafety
from backoffice.platform.webhooks.models import InboxMessage, WebhookDelivery, WebhookEndpoint
from tests.conftest import login_as

HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
S = WebhookDelivery.Status


@pytest.fixture
def inbox_transport(monkeypatch, db):
    """把送往內建收件匣的 HTTP 請求轉給 Django 測試用 Client，等於真的打到 /hooks/inbox/。"""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        headers = {k: v for k, v in request.headers.items() if k.lower().startswith("x-qingmu-")}
        response = Client().post(
            request.url.path, data=request.content, content_type="application/json", headers=headers
        )
        return httpx.Response(response.status_code, content=response.content)

    monkeypatch.setattr(services, "TRANSPORT", httpx.MockTransport(handler))
    return calls


@pytest.fixture
def builtin(db):
    return WebhookEndpoint.objects.create(
        name="內建收件匣", is_builtin=True, events=["order.paid", "order.shipped", "ticket.created"]
    )


def _event(name="order.paid", **payload):
    return OutboxEvent.objects.create(event=name, payload=payload or {"order_id": "o-1"})


# ── 簽章 ──────────────────────────────────────────────


def test_signature_roundtrip_and_tamper():
    body = b'{"id":"1"}'
    sig = signing.sign("whsec_x", 1_700_000_000, body)
    assert sig.startswith("sha256=")
    assert signing.verify("whsec_x", "1700000000", body, sig, now=1_700_000_010)
    assert not signing.verify("whsec_x", "1700000000", b'{"id":"2"}', sig, now=1_700_000_010)
    assert not signing.verify("whsec_y", "1700000000", body, sig, now=1_700_000_010)
    assert not signing.verify("whsec_x", "1700000000", body, sig, now=1_700_000_000 + 301)  # 太舊，擋重放
    assert not signing.verify("whsec_x", "abc", body, sig)


# ── 網址安全（SSRF）──────────────────────────────────


def _resolve(ip):
    return lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "100.64.0.1"])
def test_internal_addresses_are_rejected(monkeypatch, ip):
    monkeypatch.setattr(socket, "getaddrinfo", _resolve(ip))
    with pytest.raises(urlsafety.UnsafeURL):
        urlsafety.check("https://hooks.example.com/x")


def test_url_rules(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _resolve("93.184.216.34"))
    urlsafety.check("https://hooks.example.com/x")
    with pytest.raises(urlsafety.UnsafeURL, match="https"):
        urlsafety.check("http://hooks.example.com/x")
    with pytest.raises(urlsafety.UnsafeURL, match="帳號密碼"):
        urlsafety.check("https://u:p@hooks.example.com/x")


# ── outbox：和資料在同一個交易 ──────────────────────


def test_publish_writes_outbox_only_for_declared_events(db):
    events.publish("order.paid", order_id="o-1")
    events.publish("accounts.user_created", user_id="u-1")  # 沒宣告成對外事件
    assert list(OutboxEvent.objects.values_list("event", "payload")) == [("order.paid", {"order_id": "o-1"})]


def test_rollback_drops_the_outbox_row(db):
    with pytest.raises(RuntimeError), transaction.atomic():
        events.publish("order.paid", order_id="o-1")
        raise RuntimeError("付款寫入失敗")
    assert not OutboxEvent.objects.exists()


def test_relay_fans_out_to_subscribers_without_backfill(db, builtin, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _resolve("93.184.216.34"))
    other = WebhookEndpoint.objects.create(
        name="ERP", url="https://erp.example.com/h", events=["ticket.created"]
    )
    WebhookEndpoint.objects.filter(pk=builtin.pk).update(created_at=timezone.now() - timedelta(hours=1))
    old = _event("ticket.created")
    old.occurred_at = other.created_at - timedelta(seconds=1)
    old.save()
    paid = _event("order.paid")
    ticket = _event("ticket.created")
    assert services.relay() == 4  # paid→內建；ticket→內建、ERP；舊的 ticket→內建（ERP 建立前的不回補）
    pairs = set(WebhookDelivery.objects.values_list("outbox_event_id", "endpoint_id"))
    assert pairs == {
        (paid.pk, builtin.pk),
        (ticket.pk, builtin.pk),
        (ticket.pk, other.pk),
        (old.pk, builtin.pk),
    }
    assert not OutboxEvent.objects.filter(published_at__isnull=True).exists()
    assert services.relay() == 0  # 再跑一次不會重複展開


# ── 送出、接收端驗簽章與去重 ────────────────────────


def test_delivery_reaches_inbox_signed_and_dedupes(builtin, inbox_transport, run_on_commit):
    event = _event("order.paid", order_id="o-9")
    run_on_commit(services.relay)  # eager：交易提交後馬上送
    delivery = WebhookDelivery.objects.get()
    assert delivery.status == S.DELIVERED and delivery.attempts == 1 and delivery.last_status_code == 200
    request = inbox_transport[0]
    assert request.headers["X-Qingmu-Event"] == "order.paid"
    assert request.headers["X-Qingmu-Signature"].startswith("sha256=")
    body = json.loads(request.content)
    assert body == {
        "id": str(event.pk),
        "type": "order.paid",
        "occurred_at": body["occurred_at"],
        "data": {"order_id": "o-9"},
    }
    msg = InboxMessage.objects.get()
    assert msg.signature_ok and msg.event_id == str(event.pk) and msg.duplicates == 0

    # 重播：新的投遞、同一個事件 → 收件匣只把「重複」加一
    from backoffice.foundation.accounts.models import User

    admin = User.objects.create_superuser(email="root@example.com", password="pw-123456789")
    run_on_commit(services.replay, admin, delivery)
    assert WebhookDelivery.objects.filter(replay_of=delivery, status=S.DELIVERED).exists()
    msg.refresh_from_db()
    assert msg.duplicates == 1 and InboxMessage.objects.count() == 1
    assert AuditLog.objects.filter(action="Webhook.重播").exists()


def test_inbox_rejects_bad_signature_and_unknown_endpoint(builtin):
    c = Client()
    body = b'{"id":"1","type":"order.paid"}'
    url = f"/hooks/inbox/{builtin.pk}/"
    r = c.post(
        url,
        data=body,
        content_type="application/json",
        headers={"X-Qingmu-Timestamp": "1", "X-Qingmu-Signature": "sha256=00"},
    )
    assert r.status_code == 401
    r = c.post(
        "/hooks/inbox/00000000-0000-7000-8000-000000000000/", data=body, content_type="application/json"
    )
    assert r.status_code == 404
    assert c.get(url).status_code == 405
    assert not InboxMessage.objects.exists()


def test_retry_with_backoff_until_delivered(builtin, inbox_transport, run_on_commit):
    builtin.fail_next = 3
    builtin.save()
    _event("order.shipped")
    run_on_commit(services.relay)
    d = WebhookDelivery.objects.get()
    assert d.status == S.RETRYING and d.attempts == 1 and d.last_status_code == 503
    assert timedelta(seconds=25) < d.next_attempt_at - timezone.now() < timedelta(seconds=35)
    assert services.attempt(d.pk) is None  # 還沒到時間，搶不到

    for _ in range(4):
        WebhookDelivery.objects.filter(pk=d.pk).update(next_attempt_at=timezone.now())
        services.attempt(d.pk)
    d.refresh_from_db()
    # 前 3 次 503，第 4 次成功（預設最多 5 次）
    assert d.status == S.DELIVERED and d.attempts == 4


def test_gives_up_after_max_attempts(builtin, inbox_transport, run_on_commit):
    builtin.fail_next = 10
    builtin.save()
    _event("order.paid")
    run_on_commit(services.relay)
    d = WebhookDelivery.objects.get()
    for _ in range(10):
        WebhookDelivery.objects.filter(pk=d.pk).update(next_attempt_at=timezone.now())
        services.attempt(d.pk)
    d.refresh_from_db()
    assert d.status == S.DEAD and d.attempts == 5
    assert not InboxMessage.objects.exists()


def test_timeout_and_unsafe_url_are_failures(db, monkeypatch):
    def boom(request):
        raise httpx.ReadTimeout("slow", request=request)

    monkeypatch.setattr(services, "TRANSPORT", httpx.MockTransport(boom))
    monkeypatch.setattr(socket, "getaddrinfo", _resolve("93.184.216.34"))
    ep = WebhookEndpoint.objects.create(name="ERP", url="https://erp.example.com/h", events=["order.paid"])
    d = WebhookDelivery.objects.create(endpoint=ep, outbox_event=_event())
    services.attempt(d.pk)
    d.refresh_from_db()
    assert d.status == S.RETRYING and d.last_error == "逾時"

    monkeypatch.setattr(socket, "getaddrinfo", _resolve("10.0.0.8"))  # DNS 改指向內網
    WebhookDelivery.objects.filter(pk=d.pk).update(next_attempt_at=timezone.now())
    services.attempt(d.pk)
    d.refresh_from_db()
    assert "內網" in d.last_error


def test_claim_is_exclusive(builtin):
    d = WebhookDelivery.objects.create(endpoint=builtin, outbox_event=_event())
    assert services._claim(d.pk) is not None
    assert services._claim(d.pk) is None  # 另一個 worker 同時拿，拿不到（租約 60 秒）


def test_order_transition_end_to_end(builtin, inbox_transport, run_on_commit):
    """domain 照常發事件，就會經 outbox 送到收件匣：交易提交後的 relay 由 handlers 觸發。"""
    run_on_commit(events.publish, "order.paid", order_id="o-77")
    msg = InboxMessage.objects.get()
    assert msg.event == "order.paid" and msg.body["data"] == {"order_id": "o-77"}


def test_sweep_picks_up_missed_and_due(builtin, inbox_transport):
    _event("order.paid")
    from backoffice.platform.webhooks.tasks import sweep

    sweep()
    assert WebhookDelivery.objects.get().status == S.DELIVERED


# ── 超級管理員畫面 ────────────────────────────────


def test_superadmin_page_ping_and_simulate(demo, builtin, inbox_transport, run_on_commit):
    c = Client()
    login_as(c, demo["superadmin"], "superadmin")
    r = c.get("/superadmin/webhooks/")
    assert r.status_code == 200 and "內建收件匣" in r.content.decode()
    r = run_on_commit(c.post, f"/superadmin/webhooks/endpoints/{builtin.pk}/ping/", **HX)
    assert r.status_code == 200
    assert InboxMessage.objects.filter(event="webhook.ping").exists()
    c.post(f"/superadmin/webhooks/endpoints/{builtin.pk}/fail/", **HX)
    builtin.refresh_from_db()
    assert builtin.fail_next == 3
    page = c.get("/superadmin/webhooks/?status=delivered").content.decode()
    assert "webhook.ping" in page and "簽章正確" in page


def test_manage_rejects_internal_url_and_is_readonly_on_demo(demo, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _resolve("127.0.0.1"))
    c = Client()
    login_as(c, demo["superadmin"], "superadmin")
    data = {"name": "我的", "url": "https://evil.example.com/", "events": ["order.paid"], "is_active": "on"}
    r = c.post("/superadmin/webhooks/endpoints/new/", data, **HX)
    assert r.status_code == 422 and "內網" in r.content.decode()
    monkeypatch.setattr(socket, "getaddrinfo", _resolve("93.184.216.34"))
    assert c.post("/superadmin/webhooks/endpoints/new/", data, **HX).status_code == 200
    ep = WebhookEndpoint.objects.get(name="我的")
    assert ep.events == ["order.paid"] and ep.secret.startswith("whsec_")
    with override_settings(DEMO_READONLY=True):
        r = c.post("/superadmin/webhooks/endpoints/new/", {**data, "name": "又一個"}, **HX)
        assert "示範" in json.loads(r["HX-Trigger"])["toast"]["message"]  # 跳說明，不建立
    assert not WebhookEndpoint.objects.filter(name="又一個").exists()


def test_secret_is_encrypted_at_rest(builtin):
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("select secret from webhooks_webhookendpoint where id = %s", [builtin.pk])
        raw = cur.fetchone()[0]
    assert raw.startswith("fe1:") and builtin.secret not in raw
