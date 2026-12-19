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


class ReportQuery(models.Model):
    """用中文問報表：問題、模型提案（哪份報表與參數）、Django 驗過之後的結果。

    模型只能從這個人看得到的報表裡選；選了清單外的報表或不合法的參數，在這裡就被擋下或改回預設。
    執行時走跟手動打開報表同一個 reports.run()，權限再檢查一次。
    """

    class Status(models.TextChoices):
        PLANNED = "planned", "已找到報表"
        UNANSWERABLE = "unanswerable", "沒有能回答的報表"
        REJECTED = "rejected", "AI 選了不能用的報表"
        UNAVAILABLE = "unavailable", "AI 暫時無法使用"
        FAILED = "failed", "AI 回覆不合格式"

    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    number = models.CharField("編號", max_length=20, unique=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+", verbose_name="提問者"
    )
    question = models.CharField("問題", max_length=300)
    status = models.CharField("結果", max_length=20, choices=Status.choices)
    report_key = models.CharField("報表", max_length=60, blank=True)
    params = models.JSONField("參數", default=dict, blank=True)
    dropped = models.JSONField("改回預設的參數", default=list, blank=True)
    rationale = models.CharField("理由", max_length=200, blank=True)
    confidence = models.FloatField("信心度", default=0)
    alternatives = models.JSONField("相近的報表", default=list, blank=True)
    error = models.CharField("錯誤", max_length=300, blank=True)
    ai_call_id = models.UUIDField("AI 呼叫紀錄", null=True, blank=True)
    created_at = models.DateTimeField("提問時間", default=timezone.now)
    executed_at = models.DateTimeField("執行時間", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "報表提問"

    def __str__(self):
        return self.number
