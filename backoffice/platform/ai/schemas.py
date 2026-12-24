"""AI 的資料格式放在 ai_contracts（Django 與 ai-svc 共用），這裡只轉出來給業務 app 用。"""

from ai_contracts import (
    ConversationTurn,
    ParamSpec,
    ReplyDelta,
    ReplyDone,
    ReplyDraftInput,
    ReportQueryInput,
    ReportQueryPlan,
    ReportSpec,
    TicketClassification,
    TicketClassificationInput,
)

__all__ = [
    "ConversationTurn",
    "ParamSpec",
    "ReplyDelta",
    "ReplyDone",
    "ReplyDraftInput",
    "ReportQueryInput",
    "ReportQueryPlan",
    "ReportSpec",
    "TicketClassification",
    "TicketClassificationInput",
]
