"""工單分類的輸入與輸出。模型回應不合 schema 就當失敗。"""

from typing import Literal

from pydantic import BaseModel, Field

TicketType = Literal["return", "exchange", "complaint", "inquiry"]
SubReason = Literal[
    "size",
    "defect",
    "wrong_item",
    "damaged",
    "missing",
    "not_as_described",
    "changed_mind",
    "late",
    "service",
    "payment",
    "usage",
    "order_status",
    "other",
]


class TicketClassificationInput(BaseModel):
    provider: str = Field(default="fake", description="要用哪個模型供應商；示範站只有 fake")
    subject: str = ""
    body: str
    customer_type: TicketType | None = Field(default=None, description="顧客自己選的類型")
    customer_tier: str = ""
    order_summary: str = ""
    departments: dict[str, str] = Field(default_factory=dict, description="可以建議的部門：代碼 → 名稱")


class TicketClassification(BaseModel):
    type: TicketType
    sub_reason: SubReason
    priority: int = Field(ge=1, le=4)
    department_code: str
    rationale: str = Field(max_length=300)
    confidence: float = Field(ge=0, le=1)
