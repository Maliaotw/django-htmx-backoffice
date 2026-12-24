"""LLMClient 介面與實作。業務程式只認這個介面，不知道背後是同一個程序還是 ai-svc。

- 有設 `AI_SVC_URL`：用 `RemoteLLMClient` 呼叫 ai-svc（示範站、compose）。
- 沒設：在同一個程序裡直接用 ai-svc 的假模型規則（測試、本機不想多開一個服務時）。
- 這個人有貼自備金鑰（byo.active()）時，供應商換成 OpenAI 相容的真模型；背景任務沒有這個脈絡，照舊用假模型。
灌示範資料一律走同一個程序，因為要一次產生幾百筆歷史建議，而且開機灌資料時 ai-svc 還沒起來。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from django.conf import settings

from ai_contracts import (
    Completion,
    ReplyDelta,
    ReplyDone,
    ReplyDraftInput,
    ReportQueryInput,
    TicketClassificationInput,
)
from ai_svc.providers.fake import SUB_REASON_LABELS, FakeLLMClient

__all__ = ["SUB_REASON_LABELS", "Completion", "FakeLLMClient", "LLMClient", "get_client", "is_byo"]


def is_byo(client) -> bool:
    """這個 client 是不是用訪客自己的金鑰（失敗時要退回假模型，而且不算進 ai-svc 的斷路器）。"""
    return getattr(client, "byo", None) is not None or str(getattr(client, "provider", "")).startswith("byo:")


class LLMClient(Protocol):
    provider: str
    model: str

    def classify_ticket(self, data: TicketClassificationInput) -> Completion: ...

    def plan_report_query(self, data: ReportQueryInput) -> Completion: ...

    def stream_reply_draft(self, data: ReplyDraftInput) -> Iterator[ReplyDelta | ReplyDone]: ...


def get_client(provider: str, *, use_byo: bool = True) -> LLMClient:
    from . import byo

    cfg = byo.active() if use_byo else None
    if getattr(settings, "AI_SVC_URL", ""):
        from .remote import RemoteLLMClient

        return RemoteLLMClient(settings.AI_SVC_URL, "byo" if cfg else provider, byo=cfg)
    if cfg is not None:
        from ai_svc.providers.openai_compat import OpenAICompatClient

        return OpenAICompatClient(cfg.preset, cfg.model, cfg.key)
    if provider == "fake":
        return FakeLLMClient()
    raise ValueError(f"不支援的 AI 供應商：{provider}")
