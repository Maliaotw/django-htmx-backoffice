from django.db import models
from django.utils import timezone

from backoffice.foundation.core.models import UUIDModel


class AICall(UUIDModel):
    """每一次呼叫模型的紀錄：用途、模型、token、估算成本、耗時、結果、錯誤、關聯物件。"""

    class Status(models.TextChoices):
        OK = "ok", "成功"
        INVALID = "invalid", "輸出不合格式"
        ERROR = "error", "錯誤"
        BLOCKED = "blocked", "超過額度，未呼叫"

    created_at = models.DateTimeField("時間", default=timezone.now, db_index=True)
    purpose = models.CharField("用途", max_length=50, db_index=True)
    provider = models.CharField("供應商", max_length=30)
    model = models.CharField("模型", max_length=60)
    input_tokens = models.PositiveIntegerField("輸入 token", default=0)
    output_tokens = models.PositiveIntegerField("輸出 token", default=0)
    cost_usd = models.DecimalField("估算成本（美元）", max_digits=10, decimal_places=6, default=0)
    duration_ms = models.PositiveIntegerField("耗時（毫秒）", default=0)
    status = models.CharField("結果", max_length=10, choices=Status.choices)
    error = models.TextField("錯誤", blank=True)
    target_type = models.CharField("關聯類型", max_length=100, blank=True)
    target_id = models.CharField("關聯編號", max_length=64, blank=True)
    task_run_id = models.UUIDField("任務", null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "AI 呼叫紀錄"

    def __str__(self):
        return f"{self.purpose} {self.model} {self.status}"
