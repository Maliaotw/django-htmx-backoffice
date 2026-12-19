"""模型供應商。每個供應商實作同一組方法，回傳 ai_contracts.Completion。"""

from __future__ import annotations

from typing import Protocol

from ai_contracts import Completion, ReportQueryInput, TicketClassificationInput

from .fake import FakeLLMClient


class Provider(Protocol):
    provider: str
    model: str

    def classify_ticket(self, data: TicketClassificationInput) -> Completion: ...

    def plan_report_query(self, data: ReportQueryInput) -> Completion: ...


PROVIDERS: dict[str, type] = {"fake": FakeLLMClient}


class UnknownProvider(ValueError):
    pass


def get(name: str) -> Provider:
    try:
        return PROVIDERS[name]()
    except KeyError:
        raise UnknownProvider(f"不支援的 AI 供應商：{name}") from None
