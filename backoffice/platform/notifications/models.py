from django.conf import settings
from django.db import models
from django.utils import timezone

from backoffice.foundation.core.ids import uuid7


class Notification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    type = models.CharField("類型", max_length=100, db_index=True)
    title = models.CharField("標題", max_length=200)
    body = models.CharField("說明", max_length=500, blank=True)
    url = models.CharField("連結", max_length=500, blank=True)
    created_at = models.DateTimeField("時間", default=timezone.now, db_index=True)
    read_at = models.DateTimeField("已讀時間", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "通知"
        indexes = [models.Index(fields=["recipient", "read_at"])]

    def __str__(self):
        return self.title

    @property
    def is_read(self) -> bool:
        return self.read_at is not None


class NotificationPreference(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notification_prefs"
    )
    type = models.CharField("類型", max_length=100)
    channels = models.JSONField("管道", default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "type"], name="uniq_pref")]

    def __str__(self):
        return f"{self.user} {self.type}"
