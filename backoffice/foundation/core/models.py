from django.conf import settings
from django.db import models
from django.utils import timezone

from .ids import uuid7


class UUIDModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)

    class Meta:
        abstract = True


class TimeStampedModel(UUIDModel):
    created_at = models.DateTimeField("建立時間", default=timezone.now, editable=False)
    updated_at = models.DateTimeField("更新時間", auto_now=True)

    class Meta:
        abstract = True


class SoftDeleteQuerySet(models.QuerySet):
    def alive(self):
        return self.filter(deleted_at__isnull=True)

    def dead(self):
        return self.filter(deleted_at__isnull=False)


class AliveManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    def get_queryset(self):
        return super().get_queryset().alive()


class SoftDeleteModel(TimeStampedModel):
    """軟刪除：預設 manager 濾掉已刪除；all_objects 看得到全部，超管可還原。"""

    deleted_at = models.DateTimeField("刪除時間", null=True, blank=True, editable=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
    )

    objects = AliveManager()
    all_objects = models.Manager.from_queryset(SoftDeleteQuerySet)()

    class Meta:
        abstract = True

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None


class AuditLog(UUIDModel):
    """誰、何時、對什麼、改了哪些欄位（前後值）。只由 core.audit 寫入。"""

    class Channel(models.TextChoices):
        WEB = "web", "畫面"
        API = "api", "API"
        SYSTEM = "system", "系統"

    created_at = models.DateTimeField("時間", default=timezone.now, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="操作者",
    )
    actor_label = models.CharField("操作者名稱", max_length=200, blank=True)
    category = models.CharField("分類", max_length=50, db_index=True, default="data")
    action = models.CharField("動作", max_length=100)
    target_type = models.CharField("對象類型", max_length=100, blank=True)
    target_id = models.CharField("對象編號", max_length=64, blank=True)
    target_repr = models.CharField("對象", max_length=200, blank=True)
    changes = models.JSONField("變更內容", default=dict, blank=True)
    reason = models.TextField("原因", blank=True)
    channel = models.CharField(max_length=10, choices=Channel.choices, default=Channel.SYSTEM)
    ip = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "稽核紀錄"
        indexes = [models.Index(fields=["target_type", "target_id"])]

    def __str__(self):
        return f"{self.actor_label} {self.action} {self.target_repr}"


class Sequence(models.Model):
    """給人看的流水編號（例如 T-20261219-0007）：每個鍵一列，取號時鎖住這一列。"""

    key = models.CharField(max_length=50, primary_key=True)
    value = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "流水號"

    def __str__(self):
        return f"{self.key}={self.value}"


class OutboxEvent(UUIDModel):
    """交易式 outbox：業務資料和「發生了什麼事」在同一個交易裡寫進資料庫。

    交易回滾就兩個都不存在；交易成功，事件一定在這張表等著被派送（webhook 等），不會「改了資料卻漏發事件」。
    只有在 registry 宣告成 outbox_event 的事件才寫進來。
    """

    event = models.CharField("事件", max_length=60, db_index=True)
    payload = models.JSONField("內容", default=dict)
    occurred_at = models.DateTimeField("發生時間", default=timezone.now, db_index=True)
    published_at = models.DateTimeField("已派送", null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["occurred_at"]
        verbose_name = "outbox 事件"
        indexes = [models.Index(fields=["published_at", "occurred_at"], name="outbox_pending_idx")]

    def __str__(self):
        return f"{self.event} {self.occurred_at:%Y-%m-%d %H:%M:%S}"
