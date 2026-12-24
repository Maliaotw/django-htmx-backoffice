"""Django 與 ai-svc 共用的資料格式（Pydantic）。

兩邊都 import 這一份：請求、回應的欄位一改，兩邊的測試會同時跑到，不會一邊改了另一邊不知道。
這個套件只放 schema，不放邏輯，也不 import Django 或 FastAPI。
"""

from .common import Completion, ErrorBody
from .replies import ConversationTurn, ReplyDelta, ReplyDone, ReplyDraftInput
from .reports import ParamSpec, ReportQueryInput, ReportQueryPlan, ReportSpec
from .tickets import SubReason, TicketClassification, TicketClassificationInput, TicketType

__all__ = [
    "Completion",
    "ConversationTurn",
    "ErrorBody",
    "ParamSpec",
    "ReplyDelta",
    "ReplyDone",
    "ReplyDraftInput",
    "ReportQueryInput",
    "ReportQueryPlan",
    "ReportSpec",
    "SubReason",
    "TicketClassification",
    "TicketClassificationInput",
    "TicketType",
]

JWT_AUDIENCE = "ai-svc"
JWT_ISSUER = "backoffice"
JWT_TTL_SECONDS = 60
