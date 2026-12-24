"""客服回覆草稿的輸入與串流事件。草稿只回到客服的輸入框，客服改完才送出。"""

from typing import Literal

from pydantic import BaseModel, Field

from .tickets import SubReason, TicketType


class ConversationTurn(BaseModel):
    role: Literal["customer", "staff"]
    text: str = Field(max_length=2000)


class ReplyDraftInput(BaseModel):
    provider: str = Field(default="fake", description="要用哪個模型供應商")
    subject: str = ""
    body: str = Field(description="顧客最初的描述（已遮罩電話與 Email）")
    ticket_type: TicketType | None = None
    sub_reason: SubReason | None = None
    order_summary: str = ""
    conversation: list[ConversationTurn] = Field(
        default_factory=list, max_length=12, description="最近幾則對話，舊的在前"
    )
    staff_name: str = Field(default="", max_length=40, description="署名用；空的就署名「晴木選物客服」")


class ReplyDelta(BaseModel):
    """串流中的一段文字。"""

    text: str


class ReplyDone(BaseModel):
    """串流結束：整份草稿與計費資訊（和 Completion 同樣的欄位）。"""

    text: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0)
    model: str
    provider: str
