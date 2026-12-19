from django.conf import settings
from django.db import models
from django.utils import timezone

from backoffice.foundation.core.ids import uuid7


class TaskRun(models.Model):
    """任務中心的一筆執行紀錄。畫面、API、通知看的都是這一筆。"""

    class Status(models.TextChoices):
        QUEUED = "queued", "排隊中"
        RUNNING = "running", "執行中"
        SUCCEEDED = "succeeded", "完成"
        FAILED = "failed", "失敗"
        CANCELLED = "cancelled", "已取消"

    ACTIVE = (Status.QUEUED, Status.RUNNING)

    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    task_name = models.CharField("任務", max_length=200)
    display_name = models.CharField("名稱", max_length=200)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="task_runs",
        verbose_name="建立者",
    )
    department = models.ForeignKey(
        "accounts.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    status = models.CharField(
        "狀態", max_length=20, choices=Status.choices, default=Status.QUEUED, db_index=True
    )
    progress = models.PositiveSmallIntegerField("進度", default=0)
    progress_note = models.CharField(max_length=200, blank=True)
    params = models.JSONField("參數", default=dict, blank=True)
    result = models.JSONField("結果", default=dict, blank=True)
    result_file = models.FileField("結果檔", upload_to="task-results/%Y/%m/", blank=True)
    error = models.TextField("錯誤", blank=True)
    retries = models.PositiveSmallIntegerField("重試次數", default=0)
    cost = models.DecimalField("成本", max_digits=10, decimal_places=4, null=True, blank=True)
    celery_task_id = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField("建立時間", default=timezone.now, db_index=True)
    started_at = models.DateTimeField("開始時間", null=True, blank=True)
    finished_at = models.DateTimeField("結束時間", null=True, blank=True)
    duration_ms = models.PositiveIntegerField("耗時（毫秒）", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "任務"

    def __str__(self):
        return self.display_name

    @property
    def is_active(self) -> bool:
        return self.status in self.ACTIVE

    @property
    def duration_display(self) -> str:
        if self.duration_ms is None:
            return ""
        seconds = self.duration_ms / 1000
        return f"{seconds:.1f} 秒" if seconds < 60 else f"{int(seconds // 60)} 分 {int(seconds % 60)} 秒"
