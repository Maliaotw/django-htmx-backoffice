"""Webhook：訂閱端點、每一次投遞、內建的接收端收件匣。

一筆 outbox 事件對每個訂閱它的端點各產生一筆投遞（WebhookDelivery）；投遞失敗依退避時間重試，
超過次數進「失敗區」（dead），可以一鍵重播（產生一筆新的投遞，舊的留著當紀錄）。
"""

from __future__ import annotations

import secrets

from django.db import models
from django.utils import timezone

from backoffice.foundation.core.fields import EncryptedCharField
from backoffice.foundation.core.models import OutboxEvent, TimeStampedModel, UUIDModel


def new_secret() -> str:
    return f"whsec_{secrets.token_urlsafe(24)}"


class WebhookEndpoint(TimeStampedModel):
    name = models.CharField("名稱", max_length=60)
    url = models.URLField("網址", max_length=300, blank=True, help_text="內建收件匣留空，由系統產生")
    secret = EncryptedCharField("簽章密鑰", max_length=200, default=new_secret)
    events = models.JSONField("訂閱的事件", default=list)
    is_active = models.BooleanField("啟用", default=True)
    is_builtin = models.BooleanField(
        "內建收件匣", default=False, help_text="送到本站的 /hooks/inbox/，示範用，看得到簽章驗證與冪等"
    )
    fail_next = models.PositiveSmallIntegerField(
        "模擬失敗次數", default=0, help_text="內建收件匣接下來幾次回 503，用來示範重試與失敗區"
    )

    class Meta:
        ordering = ["name"]
        verbose_name = "Webhook 端點"

    def __str__(self):
        return self.name


class WebhookDelivery(UUIDModel):
    class Status(models.TextChoices):
        PENDING = "pending", "等待送出"
        RETRYING = "retrying", "等待重試"
        DELIVERED = "delivered", "已送達"
        DEAD = "dead", "失敗區"

    endpoint = models.ForeignKey(WebhookEndpoint, on_delete=models.CASCADE, related_name="deliveries")
    outbox_event = models.ForeignKey(OutboxEvent, on_delete=models.CASCADE, related_name="deliveries")
    status = models.CharField(
        "狀態", max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    attempts = models.PositiveSmallIntegerField("已嘗試", default=0)
    next_attempt_at = models.DateTimeField("下次嘗試", default=timezone.now, db_index=True)
    last_status_code = models.PositiveSmallIntegerField("最後回應碼", null=True, blank=True)
    last_error = models.CharField("最後錯誤", max_length=300, blank=True)
    last_duration_ms = models.PositiveIntegerField("最後耗時（毫秒）", default=0)
    delivered_at = models.DateTimeField("送達時間", null=True, blank=True)
    replay_of = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="replays",
        verbose_name="重播自",
    )
    created_at = models.DateTimeField("建立時間", default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Webhook 投遞"
        indexes = [models.Index(fields=["status", "next_attempt_at"], name="webhook_due_idx")]

    def __str__(self):
        return f"{self.outbox_event.event} → {self.endpoint}"


class InboxMessage(UUIDModel):
    """內建接收端收到的 webhook。

    同一個事件編號只存一次（接收端冪等）：重試、重播再送一次，只把「重複收到」加一。
    """

    endpoint = models.ForeignKey(WebhookEndpoint, on_delete=models.CASCADE, related_name="inbox")
    event_id = models.CharField("事件編號", max_length=64)
    last_delivery_id = models.CharField("最後一次投遞編號", max_length=64, blank=True)
    event = models.CharField("事件", max_length=60)
    body = models.JSONField("內容", default=dict)
    signature_ok = models.BooleanField("簽章正確", default=False)
    duplicates = models.PositiveIntegerField("重複收到", default=0)
    received_at = models.DateTimeField("收到時間", default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-received_at"]
        verbose_name = "收件匣訊息"
        constraints = [models.UniqueConstraint(fields=["endpoint", "event_id"], name="inbox_once")]

    def __str__(self):
        return f"{self.event} {self.event_id}"
