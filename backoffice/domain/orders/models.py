"""訂單（第 1 期只讀）：訂單、訂單行、出貨。付款只記狀態和金額，不串金流。"""

from django.db import models
from django.utils import timezone

from backoffice.foundation.core.fields import EncryptedCharField
from backoffice.foundation.core.models import TimeStampedModel


class Order(TimeStampedModel):
    class Status(models.TextChoices):
        PENDING_PAYMENT = "pending_payment", "待付款"
        PAID = "paid", "已付款"
        PICKING = "picking", "揀貨中"
        SHIPPED = "shipped", "已出貨"
        COMPLETED = "completed", "已完成"
        CANCELLED = "cancelled", "已取消"

    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "未付款"
        PAID = "paid", "已付款"
        REFUNDED = "refunded", "已退款"

    class Channel(models.TextChoices):
        WEB = "web", "官網"
        APP = "app", "App"
        PHONE = "phone", "電話訂購"

    class Kind(models.TextChoices):
        SALE = "sale", "一般訂單"
        EXCHANGE = "exchange", "換貨出貨"

    number = models.CharField("訂單編號", max_length=20, unique=True)
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="orders", verbose_name="客戶"
    )
    channel = models.CharField("通路", max_length=10, choices=Channel.choices, default=Channel.WEB)
    kind = models.CharField("類型", max_length=10, choices=Kind.choices, default=Kind.SALE, db_index=True)
    source_ref = models.CharField("來源單據", max_length=30, blank=True, help_text="換貨出貨單記工單編號")
    status = models.CharField(
        "狀態", max_length=20, choices=Status.choices, default=Status.PENDING_PAYMENT, db_index=True
    )
    payment_status = models.CharField(
        "付款狀態", max_length=10, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID
    )
    subtotal = models.DecimalField("小計", max_digits=12, decimal_places=2, default=0)
    discount_total = models.DecimalField("折扣合計", max_digits=12, decimal_places=2, default=0)
    shipping_fee = models.DecimalField("運費", max_digits=10, decimal_places=2, default=0)
    total = models.DecimalField("總計", max_digits=12, decimal_places=2, default=0)
    recipient_name = models.CharField("收件人", max_length=100, blank=True)
    recipient_phone = EncryptedCharField("收件電話", max_length=20, blank=True)
    shipping_address = EncryptedCharField("收件地址", max_length=200, blank=True)
    placed_at = models.DateTimeField("下單時間", default=timezone.now, db_index=True)
    paid_at = models.DateTimeField("付款時間", null=True, blank=True)
    shipped_at = models.DateTimeField("出貨時間", null=True, blank=True)
    completed_at = models.DateTimeField("完成時間", null=True, blank=True)
    cancelled_at = models.DateTimeField("取消時間", null=True, blank=True)
    payment_method = models.CharField("付款方式", max_length=30, blank=True)
    note = models.CharField("備註", max_length=200, blank=True)
    created_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="建單人員",
        help_text="代客下單的客服或業務；顧客自己下的單是空白",
    )

    class Meta:
        ordering = ["-placed_at"]
        verbose_name = "訂單"

    def __str__(self):
        return self.number


class OrderLine(TimeStampedModel):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines", verbose_name="訂單")
    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="+", verbose_name="SKU")
    sku_code = models.CharField("SKU 代碼", max_length=60)
    product_name = models.CharField("商品名稱", max_length=200)
    options = models.JSONField("規格", default=dict, blank=True)
    quantity = models.PositiveIntegerField("數量")
    unit_price = models.DecimalField("單價", max_digits=10, decimal_places=2)
    line_total = models.DecimalField("小計", max_digits=12, decimal_places=2)
    list_price = models.DecimalField("原價", max_digits=10, decimal_places=2, null=True, blank=True)
    pricing = models.JSONField(
        "價格說明", default=list, blank=True, help_text="下單當下為什麼是這個價（一行一步）"
    )

    class Meta:
        ordering = ["created_at", "sku_code"]
        verbose_name = "訂單行"

    def __str__(self):
        return f"{self.product_name} × {self.quantity}"

    @property
    def options_label(self) -> str:
        return " / ".join(str(v) for v in self.options.values())

    @property
    def discounted(self) -> bool:
        return self.list_price is not None and self.list_price > self.unit_price


class Refund(TimeStampedModel):
    """退款：只記金額和狀態，不串金流。超過門檻的要主管核准才執行。"""

    class Status(models.TextChoices):
        PENDING_APPROVAL = "pending_approval", "待主管核准"
        REFUNDED = "refunded", "已退款"
        REJECTED = "rejected", "已退回"

    number = models.CharField("退款編號", max_length=20, unique=True)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="refunds", verbose_name="訂單")
    amount = models.DecimalField("金額", max_digits=12, decimal_places=2)
    status = models.CharField("狀態", max_length=20, choices=Status.choices, db_index=True)
    source_ref = models.CharField("來源單據", max_length=30, blank=True)
    reason = models.CharField("原因", max_length=200, blank=True)
    requested_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField("核准或退回時間", null=True, blank=True)
    decision_reason = models.CharField("退回原因", max_length=200, blank=True)
    refunded_at = models.DateTimeField("退款時間", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "退款"

    def __str__(self):
        return self.number


class Shipment(TimeStampedModel):
    class Status(models.TextChoices):
        PREPARING = "preparing", "準備中"
        IN_TRANSIT = "in_transit", "配送中"
        DELIVERED = "delivered", "已送達"

    order = models.OneToOneField(
        Order, on_delete=models.CASCADE, related_name="shipment", verbose_name="訂單"
    )
    carrier = models.CharField("物流商", max_length=50)
    tracking_no = models.CharField("追蹤碼", max_length=50, blank=True)
    status = models.CharField("狀態", max_length=20, choices=Status.choices, default=Status.PREPARING)
    shipped_at = models.DateTimeField("出貨時間", null=True, blank=True)
    delivered_at = models.DateTimeField("送達時間", null=True, blank=True)

    class Meta:
        verbose_name = "出貨"

    def __str__(self):
        return f"{self.carrier} {self.tracking_no}"
