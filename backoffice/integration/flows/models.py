from django.db import models
from django.utils import timezone


class ProcessedEvent(models.Model):
    """已處理的事件：handler 重跑（重送、重試）時看到這筆就跳過，流程本身不存業務資料。"""

    key = models.CharField(max_length=120, primary_key=True)
    created_at = models.DateTimeField(default=timezone.now)
    result = models.CharField(max_length=200, blank=True)

    class Meta:
        verbose_name = "已處理事件"

    def __str__(self):
        return self.key
