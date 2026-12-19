"""售後工單：工單、工單行、對話（顧客訊息與內部備註分開）、狀態歷程、附件、AI 建議與人工審核紀錄。"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from backoffice.foundation.core.models import TimeStampedModel, UUIDModel


class Ticket(TimeStampedModel):
    class Type(models.TextChoices):
        RETURN = "return", "退貨"
        EXCHANGE = "exchange", "換貨"
        COMPLAINT = "complaint", "客訴"
        INQUIRY = "inquiry", "詢問"

    class Status(models.TextChoices):
        NEW = "new", "新建"
        PENDING_ASSIGN = "pending_assign", "待分派"
        IN_PROGRESS = "in_progress", "處理中"
        AWAITING_CUSTOMER = "awaiting_customer", "待顧客回覆"
        APPROVED = "approved", "已核准"
        REJECTED = "rejected", "已駁回"
        # 核准後：等顧客寄回 → 倉庫驗收 → 退貨的話待退款
        AWAITING_RECEIPT = "awaiting_receipt", "待收貨"
        INSPECTED = "inspected", "已驗收"
        AWAITING_REFUND = "awaiting_refund", "待退款"
        CLOSED = "closed", "結案"

    class SubReason(models.TextChoices):
        SIZE = "size", "尺寸不合"
        DEFECT = "defect", "瑕疵／故障"
        WRONG_ITEM = "wrong_item", "寄錯商品"
        DAMAGED = "damaged", "運送破損"
        MISSING = "missing", "少件"
        NOT_AS_DESCRIBED = "not_as_described", "與描述不符"
        CHANGED_MIND = "changed_mind", "不想要了"
        LATE = "late", "配送延遲"
        SERVICE = "service", "服務態度"
        PAYMENT = "payment", "付款與發票"
        USAGE = "usage", "使用詢問"
        ORDER_STATUS = "order_status", "訂單進度"
        OTHER = "other", "其他"

    class Channel(models.TextChoices):
        PORTAL = "portal", "前台"
        CONSOLE = "console", "後台代建"
        API = "api", "API"

    OPEN = (Status.NEW, Status.PENDING_ASSIGN, Status.IN_PROGRESS, Status.AWAITING_CUSTOMER)
    PRIORITY_LABELS = {1: "低", 2: "中", 3: "高", 4: "緊急"}

    number = models.CharField("工單編號", max_length=20, unique=True)
    type = models.CharField("類型", max_length=20, choices=Type.choices, db_index=True)
    sub_reason = models.CharField("子原因", max_length=30, choices=SubReason.choices, blank=True)
    priority = models.PositiveSmallIntegerField("急迫度", null=True, blank=True)
    status = models.CharField(
        "狀態", max_length=20, choices=Status.choices, default=Status.NEW, db_index=True
    )
    classified = models.BooleanField("分類已由人確認", default=False)
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="tickets", verbose_name="客戶"
    )
    order = models.ForeignKey(
        "orders.Order",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="tickets",
        verbose_name="訂單",
    )
    subject = models.CharField("主旨", max_length=120)
    description = models.TextField("說明")
    channel = models.CharField("來源", max_length=10, choices=Channel.choices, default=Channel.PORTAL)
    department = models.ForeignKey(
        "accounts.Department",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="負責部門",
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_tickets",
        verbose_name="指派人",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    first_response_due = models.DateTimeField("首次回覆期限", null=True, blank=True)
    resolve_due = models.DateTimeField("結案期限", null=True, blank=True)
    first_responded_at = models.DateTimeField("首次回覆時間", null=True, blank=True)
    approval_requested_at = models.DateTimeField("送主管核准時間", null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField("核准或駁回時間", null=True, blank=True)
    decision_reason = models.TextField("駁回理由", blank=True)
    closed_at = models.DateTimeField("結案時間", null=True, blank=True)
    sla_breach_notified_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_customer_message_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField("版本", default=1)
    # 核准後的退換貨流程（由 integration/flows 填）
    return_receipt_number = models.CharField("退貨入庫單號", max_length=20, blank=True)
    exchange_order = models.ForeignKey(
        "orders.Order",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="exchange_tickets",
        verbose_name="換貨出貨單",
    )
    refund = models.ForeignKey(
        "orders.Refund",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="退款",
    )
    flow_note = models.CharField("流程狀況", max_length=200, blank=True, help_text="例如換貨庫存不足的原因")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "工單"
        indexes = [models.Index(fields=["status", "department"]), models.Index(fields=["assignee", "status"])]

    def __str__(self):
        return self.number

    @property
    def is_open(self) -> bool:
        return self.status in self.OPEN

    @property
    def priority_label(self) -> str:
        return self.PRIORITY_LABELS.get(self.priority or 0, "")

    @property
    def needs_decision(self) -> bool:
        return self.type in (self.Type.RETURN, self.Type.EXCHANGE)

    @property
    def due_at(self):
        """目前要追的期限：還沒首次回覆就看首次回覆，否則看結案。"""
        if not self.is_open:
            return None
        if self.first_responded_at is None and self.first_response_due:
            return min(self.first_response_due, self.resolve_due or self.first_response_due)
        return self.resolve_due

    @property
    def overdue(self) -> bool:
        due = self.due_at
        return bool(due and due < timezone.now())

    @property
    def refund_amount(self):
        return sum((line.refundable_amount for line in self.lines.all()), 0)

    @property
    def in_return_flow(self) -> bool:
        return self.status in (
            self.Status.AWAITING_RECEIPT,
            self.Status.INSPECTED,
            self.Status.AWAITING_REFUND,
        )


class TicketLine(UUIDModel):
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="lines")
    order_line = models.ForeignKey("orders.OrderLine", on_delete=models.PROTECT, related_name="ticket_lines")
    quantity = models.PositiveIntegerField("數量")
    reason = models.CharField("原因", max_length=200, blank=True)
    condition = models.CharField("商品狀況", max_length=100, blank=True)
    exchange_note = models.CharField("想換成", max_length=100, blank=True)
    exchange_sku = models.ForeignKey(
        "catalog.SKU",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="換成的 SKU",
        help_text="空白代表換同一個 SKU（例如瑕疵換新）",
    )
    received_good = models.PositiveIntegerField("驗收良品", null=True, blank=True)
    received_defect = models.PositiveIntegerField("驗收瑕疵", null=True, blank=True)

    class Meta:
        verbose_name = "工單品項"

    @property
    def amount(self):
        return self.order_line.unit_price * self.quantity

    @property
    def received_qty(self) -> int | None:
        if self.received_good is None:
            return None
        return self.received_good + (self.received_defect or 0)

    @property
    def missing_qty(self) -> int:
        if self.received_qty is None:
            return 0
        return max(self.quantity - self.received_qty, 0)

    @property
    def refundable_amount(self):
        """退款以實際收到的件數算；還沒驗收就用申請的件數估。"""
        qty = self.received_qty if self.received_qty is not None else self.quantity
        return self.order_line.unit_price * qty


class TicketMessage(UUIDModel):
    class Visibility(models.TextChoices):
        PUBLIC = "public", "回覆顧客"
        INTERNAL = "internal", "內部備註"

    class AuthorKind(models.TextChoices):
        CUSTOMER = "customer", "顧客"
        STAFF = "staff", "客服"
        SYSTEM = "system", "系統"

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="messages")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    author_kind = models.CharField(max_length=10, choices=AuthorKind.choices)
    visibility = models.CharField(max_length=10, choices=Visibility.choices, default=Visibility.PUBLIC)
    body = models.TextField("內容")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["created_at", "id"]
        verbose_name = "工單訊息"


def attachment_path(instance, filename):
    return f"tickets/{instance.ticket_id}/{instance.id}-{filename[-80:]}"


class TicketAttachment(UUIDModel):
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="attachments")
    message = models.ForeignKey(
        TicketMessage, null=True, blank=True, on_delete=models.SET_NULL, related_name="attachments"
    )
    file = models.FileField(upload_to=attachment_path)
    filename = models.CharField(max_length=200)
    size_bytes = models.PositiveIntegerField()
    content_type = models.CharField(max_length=100, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at"]
        verbose_name = "附件"


class TicketEvent(UUIDModel):
    """狀態歷程與重要動作。畫面時間軸、API 的 /events 都讀這張表；只增不改。"""

    class Kind(models.TextChoices):
        CREATED = "created", "建立"
        STATUS_CHANGED = "status_changed", "狀態變更"
        ASSIGNED = "assigned", "分派"
        CLASSIFIED = "classified", "修改分類"
        AI_SUGGESTED = "ai_suggested", "AI 建議"
        AI_REVIEWED = "ai_reviewed", "AI 建議審核"
        APPROVAL_REQUESTED = "approval_requested", "送主管核准"
        SLA_BREACHED = "sla_breached", "逾時"
        RETURN_EXPECTED = "return_expected", "等顧客寄回"
        EXCHANGE_CREATED = "exchange_created", "建立換貨出貨單"
        EXCHANGE_BLOCKED = "exchange_blocked", "換貨庫存不足"
        INSPECTED = "inspected", "倉庫驗收"
        REFUND_REQUESTED = "refund_requested", "申請退款"
        REFUNDED = "refunded", "已退款"
        REFUND_REJECTED = "refund_rejected", "退款被退回"

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=30, choices=Kind.choices)
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    channel = models.CharField(max_length=10, default="system")
    note = models.CharField(max_length=500, blank=True)
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["created_at", "id"]
        verbose_name = "工單歷程"


class AISuggestion(TimeStampedModel):
    """AI 對一張工單的建議（每張工單一筆，重跑會覆蓋）。AI 不直接改工單。"""

    class Status(models.TextChoices):
        PENDING = "pending", "產生中"
        READY = "ready", "可審核"
        FAILED = "failed", "失敗"
        REVIEWED = "reviewed", "已審核"
        UNAVAILABLE = "unavailable", "暫停使用"

    ticket = models.OneToOneField(Ticket, on_delete=models.CASCADE, related_name="ai")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    type = models.CharField(max_length=20, blank=True)
    sub_reason = models.CharField(max_length=30, blank=True)
    priority = models.PositiveSmallIntegerField(null=True, blank=True)
    department = models.ForeignKey(
        "accounts.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    rationale = models.CharField(max_length=300, blank=True)
    confidence = models.FloatField(null=True, blank=True)
    model = models.CharField(max_length=60, blank=True)
    task_run_id = models.UUIDField(null=True, blank=True)
    ai_call_id = models.UUIDField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True)
    generated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "AI 建議"

    FIELDS = ("type", "sub_reason", "priority", "department")

    def values(self) -> dict:
        return {
            "type": self.type,
            "sub_reason": self.sub_reason,
            "priority": self.priority,
            "department": str(self.department_id) if self.department_id else None,
        }


class AISuggestionReview(UUIDModel):
    """人員採納或修改 AI 建議的紀錄：準確率報表直接讀這張表。"""

    class Decision(models.TextChoices):
        ACCEPT = "accept", "全部採納"
        MODIFY = "modify", "修改後採用"
        IGNORE = "ignore", "忽略"

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="ai_reviews")
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    decision = models.CharField(max_length=10, choices=Decision.choices)
    suggested = models.JSONField(default=dict)
    final = models.JSONField(default=dict)
    confidence = models.FloatField(null=True, blank=True)
    model = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "AI 建議審核紀錄"
