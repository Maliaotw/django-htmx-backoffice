"""庫存與進銷存：倉庫、每 SKU 每倉的庫存水位、異動流水帳、進貨單與入庫、盤點。

規則：數量只能經過 services 改。每筆異動寫一列 StockMovement，並在同一個交易裡
用 select_for_update 更新 StockLevel；流水帳是唯一的真相，StockLevel 是它的結存。
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from backoffice.foundation.core.models import TimeStampedModel, UUIDModel


class Warehouse(TimeStampedModel):
    class Kind(models.TextChoices):
        NORMAL = "normal", "一般倉"
        DEFECT = "defect", "瑕疵倉"

    code = models.CharField("代碼", max_length=20, unique=True)
    name = models.CharField("名稱", max_length=50)
    kind = models.CharField("類型", max_length=10, choices=Kind.choices, default=Kind.NORMAL)
    department = models.ForeignKey(
        "accounts.Department", on_delete=models.PROTECT, related_name="+", verbose_name="負責部門"
    )
    is_active = models.BooleanField("使用中", default=True)
    sort_order = models.PositiveSmallIntegerField("排序", default=0)

    class Meta:
        ordering = ["sort_order", "code"]
        verbose_name = "倉庫"

    def __str__(self):
        return self.name

    @property
    def sellable(self) -> bool:
        return self.kind == self.Kind.NORMAL


class StockLevel(TimeStampedModel):
    """每 SKU 每倉一列：在庫、已保留（訂單未出貨）、安全庫存。可用 = 在庫 − 已保留。"""

    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="+", verbose_name="SKU")
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="levels", verbose_name="倉庫"
    )
    on_hand = models.IntegerField("在庫", default=0)
    reserved = models.IntegerField("已保留", default=0)
    safety_stock = models.PositiveIntegerField("安全庫存", default=0)
    low_notified_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["warehouse__sort_order", "sku__code"]
        verbose_name = "庫存水位"
        constraints = [
            models.UniqueConstraint(fields=["sku", "warehouse"], name="uniq_stock_level"),
            models.CheckConstraint(condition=models.Q(on_hand__gte=0), name="stock_on_hand_not_negative"),
            models.CheckConstraint(condition=models.Q(reserved__gte=0), name="stock_reserved_not_negative"),
        ]

    def __str__(self):
        return f"{self.sku_id}@{self.warehouse_id}"

    @property
    def available(self) -> int:
        return self.on_hand - self.reserved

    @property
    def is_low(self) -> bool:
        return self.safety_stock > 0 and self.available < self.safety_stock


class StockMovement(UUIDModel):
    """異動流水帳：只增不改不刪。quantity 是在庫的變動，reserved_delta 是保留量的變動。"""

    class Type(models.TextChoices):
        OPENING = "opening", "期初"
        PURCHASE_RECEIPT = "purchase_receipt", "進貨入庫"
        SALE_RESERVE = "sale_reserve", "銷售預留"
        RESERVE_RELEASE = "reserve_release", "預留釋放"
        SHIPMENT = "shipment", "出貨"
        RETURN_RECEIPT = "return_receipt", "退貨入庫"
        DEFECT_TRANSFER = "defect_transfer", "瑕疵轉倉"
        TRANSFER_OUT = "transfer_out", "調撥轉出"
        TRANSFER_IN = "transfer_in", "調撥轉入"
        STOCKTAKE = "stocktake", "盤點差異"
        ADJUSTMENT = "adjustment", "手動調整"

    class Reason(models.TextChoices):
        DAMAGED = "damaged", "破損報廢"
        LOST = "lost", "遺失"
        FOUND = "found", "盤盈找回"
        SAMPLE = "sample", "樣品領用"
        CORRECTION = "correction", "前次登錄錯誤"
        OTHER = "other", "其他"

    created_at = models.DateTimeField("時間", default=timezone.now, db_index=True)
    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="+", verbose_name="SKU")
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="movements", verbose_name="倉庫"
    )
    type = models.CharField("類型", max_length=20, choices=Type.choices, db_index=True)
    quantity = models.IntegerField("在庫變動", default=0)
    reserved_delta = models.IntegerField("保留變動", default=0)
    on_hand_after = models.IntegerField("異動後在庫")
    reserved_after = models.IntegerField("異動後保留", default=0)
    reason = models.CharField("原因", max_length=20, choices=Reason.choices, blank=True)
    note = models.CharField("備註", max_length=200, blank=True)
    source_type = models.CharField("來源單據類型", max_length=30, blank=True)
    source_ref = models.CharField("來源單據編號", max_length=40, blank=True, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "庫存異動"
        indexes = [models.Index(fields=["sku", "warehouse", "created_at"])]

    def __str__(self):
        return f"{self.get_type_display()} {self.quantity:+d}"


class PurchaseOrder(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "草稿"
        ORDERED = "ordered", "已下單"
        PARTIAL = "partial", "部分入庫"
        RECEIVED = "received", "已入庫"
        CANCELLED = "cancelled", "已取消"

    OPEN = (Status.ORDERED, Status.PARTIAL)

    number = models.CharField("進貨單號", max_length=20, unique=True)
    supplier = models.ForeignKey(
        "catalog.Supplier", on_delete=models.PROTECT, related_name="+", verbose_name="供應商"
    )
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="purchase_orders", verbose_name="入庫倉"
    )
    status = models.CharField(
        "狀態", max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True
    )
    expected_at = models.DateField("預計到貨", null=True, blank=True)
    note = models.CharField("備註", max_length=200, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    ordered_at = models.DateTimeField("下單時間", null=True, blank=True)
    received_at = models.DateTimeField("全部入庫時間", null=True, blank=True)
    version = models.PositiveIntegerField("版本", default=1)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "進貨單"

    def __str__(self):
        return self.number

    @property
    def is_open(self) -> bool:
        return self.status in self.OPEN


class PurchaseOrderLine(TimeStampedModel):
    purchase_order = models.ForeignKey(
        PurchaseOrder, on_delete=models.CASCADE, related_name="lines", verbose_name="進貨單"
    )
    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="+", verbose_name="SKU")
    quantity_ordered = models.PositiveIntegerField("訂購量")
    quantity_received = models.PositiveIntegerField("已收量", default=0)
    unit_cost = models.DecimalField("進價", max_digits=10, decimal_places=2, default=0)

    class Meta:
        ordering = ["created_at"]
        verbose_name = "進貨單品項"
        constraints = [
            models.UniqueConstraint(fields=["purchase_order", "sku"], name="uniq_po_line_sku"),
        ]

    def __str__(self):
        return f"{self.sku_id} × {self.quantity_ordered}"

    @property
    def outstanding(self) -> int:
        return max(self.quantity_ordered - self.quantity_received, 0)


class GoodsReceipt(TimeStampedModel):
    """一次收貨：一張進貨單可以分批收。"""

    number = models.CharField("收貨單號", max_length=20, unique=True)
    purchase_order = models.ForeignKey(
        PurchaseOrder, on_delete=models.PROTECT, related_name="receipts", verbose_name="進貨單"
    )
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="+", verbose_name="倉庫")
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    note = models.CharField("備註", max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "收貨紀錄"

    def __str__(self):
        return self.number


class GoodsReceiptLine(UUIDModel):
    receipt = models.ForeignKey(GoodsReceipt, on_delete=models.CASCADE, related_name="lines")
    po_line = models.ForeignKey(PurchaseOrderLine, on_delete=models.PROTECT, related_name="receipt_lines")
    quantity = models.PositiveIntegerField("實收數量")

    class Meta:
        verbose_name = "收貨品項"


class StockCount(TimeStampedModel):
    """盤點：建單時凍結系統數 → 填實盤數 → 送審 → 核准後依差異調整。"""

    class Status(models.TextChoices):
        COUNTING = "counting", "盤點中"
        REVIEW = "review", "待審核"
        APPROVED = "approved", "已調整"
        CANCELLED = "cancelled", "已取消"

    number = models.CharField("盤點單號", max_length=20, unique=True)
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="stock_counts", verbose_name="倉庫"
    )
    category = models.ForeignKey(
        "catalog.Category",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="分類",
    )
    status = models.CharField(
        "狀態", max_length=10, choices=Status.choices, default=Status.COUNTING, db_index=True
    )
    note = models.CharField("備註", max_length=200, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    submitted_at = models.DateTimeField("送審時間", null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    approved_at = models.DateTimeField("核准時間", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "盤點單"

    def __str__(self):
        return self.number


class StockCountLine(UUIDModel):
    stock_count = models.ForeignKey(StockCount, on_delete=models.CASCADE, related_name="lines")
    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="+", verbose_name="SKU")
    system_quantity = models.IntegerField("系統數（建單時）")
    counted_quantity = models.PositiveIntegerField("實盤數", null=True, blank=True)
    counted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["sku__code"]
        verbose_name = "盤點品項"
        constraints = [models.UniqueConstraint(fields=["stock_count", "sku"], name="uniq_count_line_sku")]

    @property
    def difference(self) -> int | None:
        if self.counted_quantity is None:
            return None
        return self.counted_quantity - self.system_quantity


class ReturnReceipt(TimeStampedModel):
    """退貨入庫單：售後核准退貨或換貨後建立，倉管收到包裹時逐品項驗收（良品回原倉、瑕疵進瑕疵倉）。

    庫存不認得工單，只記來源單據編號；驗收完發 return_receipt.inspected，由 integration/flows 通知售後。
    """

    class Status(models.TextChoices):
        AWAITING = "awaiting", "待收貨"
        INSPECTED = "inspected", "已驗收"
        CANCELLED = "cancelled", "已取消"

    number = models.CharField("退貨入庫單號", max_length=20, unique=True)
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="return_receipts", verbose_name="收貨倉"
    )
    status = models.CharField(
        "狀態", max_length=10, choices=Status.choices, default=Status.AWAITING, db_index=True
    )
    kind_label = models.CharField("類型", max_length=10, blank=True)
    source_type = models.CharField("來源單據類型", max_length=30, default="ticket")
    source_ref = models.CharField("來源單據編號", max_length=30, db_index=True)
    customer_label = models.CharField("寄件人", max_length=100, blank=True)
    note = models.CharField("驗收備註", max_length=200, blank=True)
    inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    inspected_at = models.DateTimeField("驗收時間", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "退貨入庫單"

    def __str__(self):
        return self.number


class ReturnReceiptLine(UUIDModel):
    receipt = models.ForeignKey(ReturnReceipt, on_delete=models.CASCADE, related_name="lines")
    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="+", verbose_name="SKU")
    quantity_expected = models.PositiveIntegerField("應收數量")
    good_qty = models.PositiveIntegerField("良品", default=0)
    defect_qty = models.PositiveIntegerField("瑕疵", default=0)
    line_ref = models.CharField("來源品項編號", max_length=40, blank=True)

    class Meta:
        ordering = ["sku__code"]
        verbose_name = "退貨入庫品項"

    @property
    def missing_qty(self) -> int:
        return max(self.quantity_expected - self.good_qty - self.defect_qty, 0)
