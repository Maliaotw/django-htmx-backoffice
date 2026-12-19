"""價格規則：客戶專屬價、等級折扣、數量級距。試算只看規則與商品主檔，不認得訂單。

折扣一律用「打幾折」存（percent_off = 15 代表 85 折），讓業務、主管、顧客看到的說法都一樣。
超過門檻的折扣（系統設定 pricing.approval_percent）建立後要營運主管核准才會生效。
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from backoffice.foundation.core.models import TimeStampedModel


class PriceRule(TimeStampedModel):
    class Kind(models.TextChoices):
        CUSTOMER = "customer", "客戶專屬價"
        TIER = "tier", "等級折扣"
        QUANTITY = "quantity", "數量級距"
        SEGMENT = "segment", "分群活動"

    class Status(models.TextChoices):
        DRAFT = "draft", "草稿"
        PENDING = "pending_approval", "待核准"
        ACTIVE = "active", "已核准"
        REJECTED = "rejected", "已退回"
        DISABLED = "disabled", "已停用"

    number = models.CharField("規則編號", max_length=20, unique=True)
    name = models.CharField("名稱", max_length=80)
    kind = models.CharField("類型", max_length=10, choices=Kind.choices)
    status = models.CharField(
        "狀態", max_length=20, choices=Status.choices, default=Status.DRAFT, db_index=True
    )
    percent_off = models.DecimalField(
        "折扣（%）", max_digits=5, decimal_places=2, help_text="15 代表打 85 折；只能 0.5 到 50"
    )
    customer = models.ForeignKey(
        "customers.Customer",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="price_rules",
        verbose_name="客戶",
    )
    tier = models.CharField("適用等級", max_length=10, blank=True)
    segment = models.CharField(
        "適用分群", max_length=20, blank=True, help_text="依客戶目前的 RFM 分群套用；分群每晚重算"
    )
    category = models.ForeignKey(
        "catalog.Category",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="商品分類",
        help_text="空白代表全部商品；選大分類會包含底下的小分類",
    )
    sku = models.ForeignKey(
        "catalog.SKU", null=True, blank=True, on_delete=models.PROTECT, related_name="+", verbose_name="SKU"
    )
    min_qty = models.PositiveIntegerField("同一品項至少幾件", default=1)
    starts_at = models.DateTimeField("開始", default=timezone.now)
    ends_at = models.DateTimeField("結束", null=True, blank=True)
    priority = models.PositiveSmallIntegerField("優先序", default=100, help_text="數字小的先算")
    stackable = models.BooleanField(
        "可疊加", default=False, help_text="可疊加的規則在最優惠的那條之後再打折；不可疊加的只取最優惠的一條"
    )
    note = models.CharField("說明", max_length=200, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.CharField("退回原因", max_length=200, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["priority", "number"]
        verbose_name = "價格規則"
        constraints = [
            models.CheckConstraint(
                condition=Q(percent_off__gt=0) & Q(percent_off__lte=50), name="pricing_rule_percent_range"
            ),
        ]

    def __str__(self):
        return f"{self.name}（{self.discount_label}）"

    @property
    def multiplier(self) -> Decimal:
        return (Decimal("100") - self.percent_off) / Decimal("100")

    @property
    def discount_label(self) -> str:
        """15 → 85 折、5 → 95 折、12.5 → 87.5 折。"""
        rate = Decimal("100") - self.percent_off
        text = f"{rate.normalize():f}"
        if text.endswith("0") and "." not in text:
            text = text[:-1]
        return f"{text} 折"

    @property
    def target_label(self) -> str:
        if self.kind == self.Kind.CUSTOMER and self.customer_id:
            who = self.customer.name
        elif self.kind == self.Kind.TIER:
            from backoffice.domain.customers.models import Customer

            who = dict(Customer.Tier.choices).get(self.tier, self.tier) + "會員"
        elif self.kind == self.Kind.SEGMENT:
            from backoffice.domain.customers.segments import label

            who = f"「{label(self.segment)}」分群"
        else:
            who = "所有客戶"
        what = self.sku.code if self.sku_id else (self.category.name if self.category_id else "全部商品")
        qty = f"，同品項 {self.min_qty} 件以上" if self.min_qty > 1 else ""
        return f"{who}・{what}{qty}"

    def state_label(self, now=None) -> str:
        now = now or timezone.now()
        if self.status != self.Status.ACTIVE:
            return self.get_status_display()
        if self.starts_at > now:
            return "排程中"
        if self.ends_at and self.ends_at <= now:
            return "已過期"
        return "生效中"
