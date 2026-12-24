"""內建收件匣：示範「接收端」該做的三件事。

1. 先驗簽章（含時間戳，太舊的拒收），驗不過回 401，不存。
2. 用事件編號去重：同一個事件再收到（重試、重播）只把「重複收到」加一，回 200，不重複處理。
3. 處理要快：只存起來就回 200，真正的工作丟背景（這裡沒有後續工作）。
"""

from __future__ import annotations

import json

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from . import signing
from .models import InboxMessage, WebhookEndpoint


def receive(endpoint_id, headers, body: bytes) -> tuple[int, dict]:
    endpoint = WebhookEndpoint.objects.filter(pk=endpoint_id, is_builtin=True).first()
    if endpoint is None:
        return 404, {"error": "not_found"}
    if not signing.verify(
        endpoint.secret, headers.get("X-Qingmu-Timestamp", ""), body, headers.get("X-Qingmu-Signature", "")
    ):
        return 401, {"error": "bad_signature"}
    # 模擬失敗：簽章對了才算數，免得任何人打這個網址就能把示範弄壞
    with transaction.atomic():
        failing = WebhookEndpoint.objects.filter(pk=endpoint.pk, fail_next__gt=0).update(
            fail_next=F("fail_next") - 1
        )
    if failing:
        return 503, {"error": "simulated_failure"}
    try:
        data = json.loads(body)
    except ValueError:
        return 400, {"error": "bad_json"}
    event_id = str(data.get("id", ""))[:64]
    delivery_id = headers.get("X-Qingmu-Delivery", "")[:64]
    try:
        with transaction.atomic():
            InboxMessage.objects.create(
                endpoint=endpoint,
                event_id=event_id,
                last_delivery_id=delivery_id,
                event=str(data.get("type", ""))[:60],
                body=data,
                signature_ok=True,
            )
    except IntegrityError:
        InboxMessage.objects.filter(endpoint=endpoint, event_id=event_id).update(
            duplicates=F("duplicates") + 1, last_delivery_id=delivery_id, received_at=timezone.now()
        )
        return 200, {"ok": True, "duplicate": True}
    return 200, {"ok": True}
