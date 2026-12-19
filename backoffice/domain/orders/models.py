"""訂單（第 1 期只讀）：訂單、訂單行、出貨。付款只記狀態和金額，不串金流。"""

from django.db import models
from django.utils import timezone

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

    number = models.CharField("訂單編號", max_length=20, unique=True)
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="orders", verbose_name="客戶"
    )
    channel = models.CharField("通路", max_length=10, choices=Channel.choices, default=Channel.WEB)
    status = models.CharField(
        "狀態", max_length=20, choices=Status.choices, default=Status.PENDING_PAYMENT, db_index=True
    )
    payment_status = models.CharField(
        "付款狀態", max_length=10, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID
    )
    subtotal = models.DecimalField("小計", max_digits=12, decimal_places=2, default=0)
    shipping_fee = models.DecimalField("運費", max_digits=10, decimal_places=2, default=0)
    total = models.DecimalField("總計", max_digits=12, decimal_places=2, default=0)
    recipient_name = models.CharField("收件人", max_length=100, blank=True)
    recipient_phone = models.CharField("收件電話", max_length=20, blank=True)
    shipping_address = models.CharField("收件地址", max_length=200, blank=True)
    placed_at = models.DateTimeField("下單時間", default=timezone.now, db_index=True)
    paid_at = models.DateTimeField("付款時間", null=True, blank=True)
    shipped_at = models.DateTimeField("出貨時間", null=True, blank=True)
    completed_at = models.DateTimeField("完成時間", null=True, blank=True)
    cancelled_at = models.DateTimeField("取消時間", null=True, blank=True)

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

    class Meta:
        ordering = ["created_at", "sku_code"]
        verbose_name = "訂單行"

    def __str__(self):
        return f"{self.product_name} × {self.quantity}"

    @property
    def options_label(self) -> str:
        return " / ".join(str(v) for v in self.options.values())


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
