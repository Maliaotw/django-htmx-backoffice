from django.conf import settings
from django.db import models
from django.utils import timezone


class Setting(models.Model):
    """只存被改過的值；沒存的鍵用註冊表的預設值。"""

    key = models.CharField("設定鍵", max_length=100, primary_key=True)
    value = models.JSONField("值")
    updated_at = models.DateTimeField("更新時間", default=timezone.now)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = "系統設定"

    def __str__(self):
        return self.key
