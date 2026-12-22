"""商品主檔：分類（樹狀）、商品、SKU。其他 app 一律以 SKU 為單位。"""

from decimal import Decimal

from django.db import models

from backoffice.foundation.core.models import SoftDeleteModel, TimeStampedModel


class Category(TimeStampedModel):
    code = models.SlugField("代碼", max_length=50, unique=True)
    name = models.CharField("名稱", max_length=100)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children", verbose_name="上層"
    )
    path = models.CharField(max_length=300, editable=False, db_index=True, default="/")
    sort_order = models.PositiveIntegerField("排序", default=0)

    class Meta:
        ordering = ["path", "sort_order"]
        verbose_name = "分類"

    def __str__(self):
        return self.name

    @property
    def depth(self) -> int:
        return self.path.strip("/").count("/")

    def save(self, *args, **kwargs):
        parent_path = self.parent.path if self.parent_id else "/"
        self.path = f"{parent_path}{self.code}/"
        super().save(*args, **kwargs)


class Product(SoftDeleteModel):
    code = models.CharField("商品代碼", max_length=40, unique=True)
    name = models.CharField("名稱", max_length=200)
    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="products", verbose_name="分類"
    )
    brand = models.CharField("品牌", max_length=100, blank=True)
    description = models.TextField("說明", blank=True)

    class Meta:
        ordering = ["code"]
        verbose_name = "商品"

    def __str__(self):
        return self.name


class SKU(SoftDeleteModel):
    class Status(models.TextChoices):
        ACTIVE = "active", "上架"
        INACTIVE = "inactive", "下架"
        DRAFT = "draft", "草稿"

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="skus", verbose_name="商品")
    code = models.CharField("SKU", max_length=60, unique=True)
    options = models.JSONField("規格", default=dict, blank=True)
    barcode = models.CharField("條碼", max_length=32, blank=True)
    list_price = models.DecimalField("牌價", max_digits=10, decimal_places=2)
    cost = models.DecimalField("成本", max_digits=10, decimal_places=2, default=Decimal("0"))
    status = models.CharField(
        "狀態", max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True
    )
    version = models.PositiveIntegerField("版本", default=1)  # 樂觀鎖：每次修改加 1，API 當 ETag

    class Meta:
        ordering = ["code"]
        verbose_name = "SKU"

    def __str__(self):
        return f"{self.product.name}（{self.options_label}）" if self.options else self.product.name

    @property
    def options_label(self) -> str:
        return " / ".join(str(v) for v in self.options.values())

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE


class Supplier(TimeStampedModel):
    """供應商：採購單的對象。"""

    code = models.CharField("代碼", max_length=20, unique=True)
    name = models.CharField("名稱", max_length=100)
    contact = models.CharField("聯絡人", max_length=100, blank=True)
    lead_days = models.PositiveSmallIntegerField("平均交期（天）", default=7)
    is_active = models.BooleanField("往來中", default=True)

    class Meta:
        ordering = ["code"]
        verbose_name = "供應商"

    def __str__(self):
        return self.name
