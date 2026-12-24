"""客戶主檔：等級、聯絡資訊、標籤、目前的 RFM 分群；互動紀錄與每次分群的快照。"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from backoffice.foundation.core.fields import BlindIndexField, EncryptedCharField
from backoffice.foundation.core.models import SoftDeleteModel, TimeStampedModel, UUIDModel

from .segments import CHOICES as SEGMENT_CHOICES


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
    phone = EncryptedCharField("手機", max_length=20, blank=True, hash_field="phone_hash")
    # 手機的 HMAC 雜湊：加密後不能直接查，要用手機找人時查這個（foundation/core/crypto.py）
    phone_hash = BlindIndexField("手機雜湊", source="phone")
    city = models.CharField("縣市", max_length=20, blank=True)
    address = EncryptedCharField("地址", max_length=200, blank=True)
    tier = models.CharField("等級", max_length=10, choices=Tier.choices, default=Tier.REGULAR, db_index=True)
    tags = models.JSONField("標籤", default=list, blank=True)
    source_ref = models.CharField(
        "資料來源編號", max_length=40, blank=True, help_text="示範資料對應的公開資料客戶編號"
    )
    # 目前的分群：每晚重算時更新，方便列表篩選；歷次的分數在 SegmentSnapshot
    segment = models.CharField("分群", max_length=20, choices=SEGMENT_CHOICES, blank=True, db_index=True)
    segment_scored_at = models.DateTimeField("分群時間", null=True, blank=True)
    r_score = models.PositiveSmallIntegerField("R 分數", null=True, blank=True)
    f_score = models.PositiveSmallIntegerField("F 分數", null=True, blank=True)
    m_score = models.PositiveSmallIntegerField("M 分數", null=True, blank=True)

    class Meta:
        ordering = ["number"]
        verbose_name = "客戶"

    def __str__(self):
        return self.name

    def save(self, *args, update_fields=None, **kwargs):
        if update_fields is not None and "phone" in update_fields:
            update_fields = {*update_fields, "phone_hash"}  # 手機改了，雜湊要一起存
        super().save(*args, update_fields=update_fields, **kwargs)


class Interaction(TimeStampedModel):
    """互動紀錄：來電、去電、Email、業務拜訪、備註。只能新增，不改不刪（跟稽核一樣是歷史）。"""

    class Kind(models.TextChoices):
        CALL_IN = "call_in", "來電"
        CALL_OUT = "call_out", "去電"
        EMAIL = "email", "Email"
        VISIT = "visit", "業務拜訪"
        NOTE = "note", "備註"

    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name="interactions", verbose_name="客戶"
    )
    kind = models.CharField("類型", max_length=10, choices=Kind.choices)
    summary = models.CharField("摘要", max_length=120)
    body = models.TextField("內容", blank=True)
    occurred_at = models.DateTimeField("發生時間", default=timezone.now, db_index=True)
    follow_up_on = models.DateField("待追蹤日期", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="記錄人",
    )

    class Meta:
        ordering = ["-occurred_at"]
        verbose_name = "互動紀錄"

    def __str__(self):
        return f"{self.get_kind_display()}：{self.summary}"


class SegmentRun(UUIDModel):
    """一次 RFM 計算：何時、看多久的資料、各分群人數。"""

    computed_at = models.DateTimeField("計算時間", default=timezone.now, db_index=True)
    window_days = models.PositiveIntegerField("看幾天內的訂單")
    customers = models.PositiveIntegerField("有消費的客戶數", default=0)
    counts = models.JSONField("各分群人數", default=dict)
    task_run_id = models.UUIDField("任務", null=True, blank=True)

    class Meta:
        ordering = ["-computed_at"]
        verbose_name = "分群計算"

    def __str__(self):
        return f"{self.computed_at:%Y-%m-%d %H:%M}"


class SegmentSnapshot(UUIDModel):
    """某次計算時，一位客戶的 R、F、M 數值、分數與分群。"""

    run = models.ForeignKey(SegmentRun, on_delete=models.CASCADE, related_name="snapshots")
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="segment_snapshots")
    recency_days = models.PositiveIntegerField("距離最近一次下單（天）")
    frequency = models.PositiveIntegerField("下單次數")
    monetary = models.DecimalField("消費金額", max_digits=12, decimal_places=2)
    r_score = models.PositiveSmallIntegerField("R 分數")
    f_score = models.PositiveSmallIntegerField("F 分數")
    m_score = models.PositiveSmallIntegerField("M 分數")
    segment = models.CharField("分群", max_length=20, choices=SEGMENT_CHOICES, db_index=True)

    class Meta:
        ordering = ["-run__computed_at"]
        verbose_name = "分群快照"
        constraints = [models.UniqueConstraint(fields=["run", "customer"], name="segment_snapshot_once")]

    def __str__(self):
        return f"{self.customer_id} {self.segment}"


class TierChange(UUIDModel):
    """一次會員等級變動：每晚自動升級時寫一筆，客戶頁和會員等級頁用來顯示「什麼時候、為什麼升級」。"""

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="tier_changes")
    from_tier = models.CharField("原等級", max_length=10, choices=Customer.Tier.choices)
    to_tier = models.CharField("新等級", max_length=10, choices=Customer.Tier.choices)
    spend = models.DecimalField("近一年消費", max_digits=12, decimal_places=2)
    changed_at = models.DateTimeField("變動時間", default=timezone.now, db_index=True)
    task_run_id = models.UUIDField("任務", null=True, blank=True)

    class Meta:
        ordering = ["-changed_at"]
        verbose_name = "會員等級變動"

    def __str__(self):
        return f"{self.customer}：{self.get_from_tier_display()} → {self.get_to_tier_display()}"
