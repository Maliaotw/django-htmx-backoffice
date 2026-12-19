from django.db import models


class DemoState(models.Model):
    """示範資料最後一次重灌的時間（公開 demo 站每天重灌，休眠喚醒時也會檢查）。"""

    key = models.CharField(max_length=20, primary_key=True, default="default")
    last_reset_at = models.DateTimeField(null=True, blank=True)
    summary = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "示範資料狀態"

    def __str__(self):
        return f"示範資料 {self.last_reset_at}"
