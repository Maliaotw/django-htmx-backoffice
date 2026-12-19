"""客戶主檔（第 1 期基本版）：等級、聯絡資訊、標籤；RFM 分群與互動紀錄在第 3 期。"""

from django.conf import settings
from django.db import models

from backoffice.foundation.core.models import SoftDeleteModel


class Customer(SoftDeleteModel):
    class Tier(models.TextChoices):
        REGULAR = "regular", "一般"
        SILVER = "silver", "銀卡"
        GOLD = "gold", "金卡"
        BUSINESS = "business", "企業客戶"

    number = models.CharField("客戶編號", max_length=20, unique=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="customer",
        verbose_name="前台帳號",
    )
    name = models.CharField("姓名", max_length=100)
    email = models.EmailField("Email", blank=True)
    phone = models.CharField("手機", max_length=20, blank=True)
    city = models.CharField("縣市", max_length=20, blank=True)
    address = models.CharField("地址", max_length=200, blank=True)
    tier = models.CharField("等級", max_length=10, choices=Tier.choices, default=Tier.REGULAR, db_index=True)
    tags = models.JSONField("標籤", default=list, blank=True)
    source_ref = models.CharField(
        "資料來源編號", max_length=40, blank=True, help_text="示範資料對應的公開資料客戶編號"
    )

    class Meta:
        ordering = ["number"]
        verbose_name = "客戶"

    def __str__(self):
        return self.name
