"""Webhook 的寫入與派送。

流程：domain 的 service 呼叫 events.publish → 同一個交易寫 OutboxEvent（foundation/core/events.py）→
交易提交後 relay() 把每筆還沒派送的事件，對每個訂閱它的端點各開一筆 WebhookDelivery → attempt() 真的送出去。

- 至少送一次（at-least-once）：接收端要用事件編號去重，內建收件匣就是這樣做（receiver.py）。
- 搶單用條件式 UPDATE（next_attempt_at 往後推一段租約），不在打 HTTP 的時候握著資料列鎖。
- 失敗照退避時間重試，次數到了進失敗區（dead），可以手動重播：開一筆新的投遞，舊的留著當紀錄。
"""

from __future__ import annotations

import json
import time
from datetime import timedelta
from typing import Any, cast

import httpx
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from backoffice.foundation.accounts.permissions import authorize
from backoffice.foundation.core import audit, registry
from backoffice.foundation.core.models import OutboxEvent

from . import signing, urlsafety
from .models import WebhookDelivery, WebhookEndpoint, new_secret

BACKOFF_SECONDS = (30, 120, 600, 1800, 3600, 3600, 3600, 3600, 3600)
LEASE = timedelta(seconds=60)
TIMEOUT = httpx.Timeout(5.0, connect=3.0)
RELAY_BATCH = 200
TRANSPORT: httpx.BaseTransport | None = None  # 測試換成 MockTransport
USER_AGENT = "qingmu-webhooks/1"

Status = WebhookDelivery.Status


# ---------- 端點 ----------


def subscribable_events() -> list[tuple[str, str]]:
    return [(k, d.label) for k, d in sorted(registry.outbox_events().items()) if k != "webhook.ping"]


def self_url(endpoint: WebhookEndpoint) -> str:
    base = getattr(settings, "WEBHOOK_SELF_URL", "http://127.0.0.1:8000").rstrip("/")
    return f"{base}/hooks/inbox/{endpoint.pk}/"


def target_url(endpoint: WebhookEndpoint) -> str:
    return self_url(endpoint) if endpoint.is_builtin else endpoint.url


def _clean_events(events) -> list[str]:
    known = {k for k, _ in subscribable_events()}
    unknown = set(events) - known
    if unknown:
        raise ValueError(f"沒有這些事件：{'、'.join(sorted(unknown))}")
    return sorted(set(events))


def _snapshot(endpoint: WebhookEndpoint) -> dict:
    return {
        "name": endpoint.name,
        "url": endpoint.url,
        "events": endpoint.events,
        "is_active": endpoint.is_active,
    }


def save_endpoint(actor, endpoint: WebhookEndpoint | None, *, name: str, url: str, events, is_active: bool):
    authorize(actor, "webhooks.endpoint.manage")
    creating = endpoint is None
    endpoint = endpoint or WebhookEndpoint()
    before = _snapshot(endpoint)
    if not endpoint.is_builtin:
        try:
            urlsafety.check(url)
        except urlsafety.UnsafeURL as exc:
            raise ValueError(f"網址不能用：{exc}") from None
        endpoint.url = url
    endpoint.name = name
    endpoint.events = _clean_events(events)
    endpoint.is_active = is_active
    endpoint.save()
    after = _snapshot(endpoint)
    audit.record(
        actor,
        "Webhook.新增端點" if creating else "Webhook.修改端點",
        endpoint,
        changes=audit.diff(before, after) if not creating else {},
        category="setting",
    )
    return endpoint


def rotate_secret(actor, endpoint: WebhookEndpoint) -> str:
    authorize(actor, "webhooks.endpoint.manage")
    endpoint.secret = new_secret()
    endpoint.save(update_fields=["secret", "updated_at"])
    audit.record(actor, "Webhook.重新產生密鑰", endpoint, category="setting")
    return endpoint.secret


def delete_endpoint(actor, endpoint: WebhookEndpoint) -> None:
    authorize(actor, "webhooks.endpoint.manage")
    if endpoint.is_builtin:
        raise ValueError("內建收件匣不能刪，可以停用")
    audit.record(actor, "Webhook.刪除端點", endpoint, category="setting")
    endpoint.delete()


def simulate_failures(actor, endpoint: WebhookEndpoint, times: int = 3) -> WebhookEndpoint:
    """讓內建收件匣接下來幾次回 503，示範重試和失敗區。"""
    authorize(actor, "webhooks.delivery.replay")
    if not endpoint.is_builtin:
        raise ValueError("只有內建收件匣能模擬失敗")
    endpoint.fail_next = max(0, min(times, 10))
    endpoint.save(update_fields=["fail_next", "updated_at"])
    audit.record(actor, "Webhook.模擬失敗", endpoint, changes={"fail_next": [0, endpoint.fail_next]})
    return endpoint


@transaction.atomic
def send_ping(actor, endpoint: WebhookEndpoint) -> WebhookDelivery:
    authorize(actor, "webhooks.delivery.replay")
    event = OutboxEvent.objects.create(
        event="webhook.ping",
        payload={"endpoint": endpoint.name, "by": str(actor)},
        published_at=timezone.now(),
    )
    delivery = WebhookDelivery.objects.create(endpoint=endpoint, outbox_event=event)
    _schedule(delivery.pk)
    return delivery


@transaction.atomic
def replay(actor, delivery: WebhookDelivery) -> WebhookDelivery:
    authorize(actor, "webhooks.delivery.replay")
    if delivery.status not in (Status.DEAD, Status.DELIVERED):
        raise ValueError("這筆還在送，等它送完或進失敗區再重播")
    new = WebhookDelivery.objects.create(
        endpoint=delivery.endpoint, outbox_event=delivery.outbox_event, replay_of=delivery
    )
    audit.record(
        actor,
        "Webhook.重播",
        new,
        target_repr=f"{delivery.outbox_event.event} → {delivery.endpoint.name}",
        reason=f"重播自 {delivery.pk}",
    )
    _schedule(new.pk)
    return new


# ---------- 派送 ----------


def _schedule(delivery_id) -> None:
    def kick():
        from .tasks import deliver

        cast(Any, deliver).delay(str(delivery_id))

    transaction.on_commit(kick)


def relay(limit: int = RELAY_BATCH) -> int:
    """把還沒派送的事件展開成投遞。SKIP LOCKED 讓兩個 worker 同時跑也不會重複展開。

    訂閱不回補：端點建立之前發生的事件不送給它。
    """
    endpoints = list(WebhookEndpoint.objects.filter(is_active=True))
    created = 0
    with transaction.atomic():
        batch = list(
            OutboxEvent.objects.select_for_update(skip_locked=True)
            .filter(published_at__isnull=True)
            .order_by("occurred_at")[:limit]
        )
        new = []
        for event in batch:
            for ep in endpoints:
                if event.event in ep.events and ep.created_at <= event.occurred_at:
                    new.append(WebhookDelivery(endpoint=ep, outbox_event=event))
        WebhookDelivery.objects.bulk_create(new)
        OutboxEvent.objects.filter(pk__in=[e.pk for e in batch]).update(published_at=timezone.now())
        for d in new:
            _schedule(d.pk)
        created = len(new)
    return created


def due_ids(limit: int = 100) -> list:
    return list(
        WebhookDelivery.objects.filter(
            status__in=(Status.PENDING, Status.RETRYING), next_attempt_at__lte=timezone.now()
        ).values_list("pk", flat=True)[:limit]
    )


def _claim(delivery_id) -> WebhookDelivery | None:
    now = timezone.now()
    claimed = WebhookDelivery.objects.filter(
        pk=delivery_id, status__in=(Status.PENDING, Status.RETRYING), next_attempt_at__lte=now
    ).update(next_attempt_at=now + LEASE)
    if not claimed:
        return None
    return WebhookDelivery.objects.select_related("endpoint", "outbox_event").get(pk=delivery_id)


def body_of(delivery: WebhookDelivery) -> bytes:
    event = delivery.outbox_event
    return json.dumps(
        {
            "id": str(event.pk),
            "type": event.event,
            "occurred_at": event.occurred_at.isoformat(),
            "data": event.payload,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()


def _post(delivery: WebhookDelivery) -> tuple[int | None, str]:
    endpoint = delivery.endpoint
    url = target_url(endpoint)
    if not endpoint.is_builtin:
        urlsafety.check(url)  # 每次送出前重新解析，擋 DNS rebinding
    body = body_of(delivery)
    ts = int(time.time())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "X-Qingmu-Event": delivery.outbox_event.event,
        "X-Qingmu-Event-Id": str(delivery.outbox_event_id),
        "X-Qingmu-Delivery": str(delivery.pk),
        "X-Qingmu-Timestamp": str(ts),
        "X-Qingmu-Signature": signing.sign(endpoint.secret, ts, body),
    }
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False, transport=TRANSPORT) as client:
        response = client.post(url, content=body, headers=headers)
    return response.status_code, "" if response.is_success else response.text[:200]


def attempt(delivery_id) -> WebhookDelivery | None:
    """送一次。2xx 算送達；其他回應碼、逾時、網址不安全都算失敗，照退避時間排下一次。"""
    from backoffice.platform.sysconfig.services import get as setting

    delivery = _claim(delivery_id)
    if delivery is None:
        return None
    started = time.monotonic()
    code: int | None = None
    try:
        code, error = _post(delivery)
    except urlsafety.UnsafeURL as exc:
        error = f"網址不能用：{exc}"
    except httpx.TimeoutException:
        error = "逾時"
    except httpx.HTTPError as exc:
        error = f"連線失敗：{type(exc).__name__}"
    delivery.attempts += 1
    delivery.last_status_code = code
    delivery.last_duration_ms = int((time.monotonic() - started) * 1000)
    delivery.last_error = error[:300]
    now = timezone.now()
    if code is not None and 200 <= code < 300:
        delivery.status = Status.DELIVERED
        delivery.delivered_at = now
        delivery.last_error = ""
    elif delivery.attempts >= int(setting("webhooks.max_attempts")):
        delivery.status = Status.DEAD
    else:
        delivery.status = Status.RETRYING
        delivery.next_attempt_at = now + timedelta(
            seconds=BACKOFF_SECONDS[min(delivery.attempts, len(BACKOFF_SECONDS)) - 1]
        )
    delivery.save(
        update_fields=[
            "status",
            "attempts",
            "next_attempt_at",
            "last_status_code",
            "last_error",
            "last_duration_ms",
            "delivered_at",
        ]
    )
    return delivery
