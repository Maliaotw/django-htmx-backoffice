"""模型供應商。每個供應商實作同一組方法，回傳 ai_contracts.Completion。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from ai_contracts import (
    Completion,
    ReplyDelta,
    ReplyDone,
    ReplyDraftInput,
    ReportQueryInput,
    TicketClassificationInput,
)

from .fake import FakeLLMClient
from .openai_compat import OpenAICompatClient


class Provider(Protocol):
    provider: str
    model: str

    def classify_ticket(self, data: TicketClassificationInput) -> Completion: ...

    def plan_report_query(self, data: ReportQueryInput) -> Completion: ...

    def stream_reply_draft(self, data: ReplyDraftInput) -> Iterator[ReplyDelta | ReplyDone]:
        """一段一段送草稿文字，最後一個是 ReplyDone（整份草稿與計費）。"""
        ...


PROVIDERS: dict[str, type] = {"fake": FakeLLMClient, "byo": OpenAICompatClient}


class UnknownProvider(ValueError):
    pass


def get(name: str, *, byo: tuple[str, str, str] | None = None) -> Provider:
    """byo 是 (供應商預設, 模型, 金鑰)，只有 name 是 "byo" 時用到。"""
    if name == "byo":
        if not byo or not all(byo):
            raise UnknownProvider("自備金鑰缺少供應商、模型或金鑰")
        try:
            return OpenAICompatClient(*byo)
        except ValueError as exc:
            raise UnknownProvider(str(exc)) from None
    try:
        return PROVIDERS[name]()
    except KeyError:
        raise UnknownProvider(f"不支援的 AI 供應商：{name}") from None
