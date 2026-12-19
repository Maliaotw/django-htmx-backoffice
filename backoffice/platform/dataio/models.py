from django.conf import settings
from django.db import models
from django.utils import timezone

from backoffice.foundation.core.ids import uuid7


class ImportJob(models.Model):
    """一次 CSV 匯入：上傳後先存預覽，使用者按套用才交給背景任務寫入。"""

    class Status(models.TextChoices):
        PREVIEW = "preview", "待確認"
        QUEUED = "queued", "套用中"
        APPLIED = "applied", "已套用"
        FAILED = "failed", "失敗"
        DISCARDED = "discarded", "已放棄"

    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    number = models.CharField("編號", max_length=20, unique=True)
    format_key = models.CharField("格式", max_length=60)
    filename = models.CharField("檔名", max_length=200)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", verbose_name="上傳者"
    )
    status = models.CharField("狀態", max_length=20, choices=Status.choices, default=Status.PREVIEW)
    total_rows = models.PositiveIntegerField("筆數", default=0)
    valid_rows = models.PositiveIntegerField("可套用", default=0)
    error_rows = models.PositiveIntegerField("有錯", default=0)
    unchanged_rows = models.PositiveIntegerField("沒變動", default=0)
    rows = models.JSONField("逐列結果", default=list, blank=True)
    summary = models.JSONField("套用結果", default=dict, blank=True)
    task_run = models.ForeignKey(
        "tasks.TaskRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField("上傳時間", default=timezone.now)
    applied_at = models.DateTimeField("套用時間", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "匯入"

    def __str__(self):
        return self.number

    @property
    def format(self):
        from .imports import all_formats

        return all_formats().get(self.format_key)

    @property
    def format_title(self) -> str:
        fmt = self.format
        return fmt.title if fmt else self.format_key
