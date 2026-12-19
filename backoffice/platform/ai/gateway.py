"""AI 閘道：業務 app 只呼叫這裡。負責供應商切換、個資遮罩、schema 驗證、每日成本上限和呼叫紀錄。

AI 一律是「建議」：這裡只回傳結構化結果，不碰任何業務資料。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone
from pydantic import ValidationError

from backoffice.foundation.accounts.models import User
from backoffice.foundation.core import context
from backoffice.foundation.core.pii import scrub_text
from backoffice.platform.notifications.services import notify
from backoffice.platform.sysconfig.services import get as setting

from .clients import get_client
from .models import AICall
from .schemas import TicketClassification, TicketClassificationInput


class AIUnavailable(Exception):
    """AI 關閉或超過今日額度：業務流程照常由人處理。"""


@dataclass
class Result:
    classification: TicketClassification | None
    call: AICall


def spent_today() -> Decimal:
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    total = AICall.objects.filter(created_at__gte=start).aggregate(s=Sum("cost_usd"))["s"]
    return total or Decimal("0")


def _check_budget(purpose: str, target_type: str, target_id: str, task_run_id) -> None:
    if not setting("ai.enabled"):
        raise AIUnavailable("AI 功能已關閉")
    cap = Decimal(str(setting("ai.daily_cost_cap_usd")))
    if spent_today() >= cap:
        AICall.objects.create(
            purpose=purpose,
            provider=setting("ai.provider"),
            model="",
            status=AICall.Status.BLOCKED,
            error="超過今日成本上限",
            target_type=target_type,
            target_id=target_id,
            task_run_id=task_run_id,
        )
        recipients = User.objects.filter(kind=User.Kind.SUPERADMIN, is_active=True)
        notify(
            recipients,
            "ai.budget_exceeded",
            "AI 今日額度已用完",
            f"已花 {spent_today()} 美元，今天先停用 AI 建議。",
        )
        raise AIUnavailable("超過今日成本上限")


def classify_ticket(
    data: TicketClassificationInput, *, target_type: str = "", target_id: str = "", task_run_id=None
) -> Result:
    purpose = "ticket_classification"
    _check_budget(purpose, target_type, target_id, task_run_id)
    # 送出前遮罩電話與 Email
    data = data.model_copy(update={"subject": scrub_text(data.subject), "body": scrub_text(data.body)})
    client = get_client(setting("ai.provider"))
    started = time.monotonic()
    call = AICall(
        purpose=purpose,
        provider=client.provider,
        model=client.model,
        target_type=target_type,
        target_id=target_id,
        task_run_id=task_run_id,
        request_id=context.current().request_id,
    )
    classification = None
    try:
        completion = client.classify_ticket(data)
        call.input_tokens, call.output_tokens = completion.input_tokens, completion.output_tokens
        call.cost_usd = Decimal(str(completion.cost_usd))
        try:
            classification = TicketClassification.model_validate(completion.data)
            call.status = AICall.Status.OK
        except ValidationError as exc:
            call.status = AICall.Status.INVALID
            call.error = str(exc)[:2000]
    except Exception as exc:  # 供應商錯誤：記下來，交給呼叫端決定重試
        call.status = AICall.Status.ERROR
        call.error = f"{type(exc).__name__}: {exc}"[:2000]
    call.duration_ms = int((time.monotonic() - started) * 1000)
    call.save()
    return Result(classification, call)


def usage_summary(days: int = 30) -> dict:
    since = timezone.now() - timezone.timedelta(days=days)
    qs = AICall.objects.filter(created_at__gte=since)
    agg = qs.aggregate(cost=Sum("cost_usd"), tokens_in=Sum("input_tokens"), tokens_out=Sum("output_tokens"))
    return {
        "calls": qs.count(),
        "ok": qs.filter(status=AICall.Status.OK).count(),
        "failed": qs.exclude(status=AICall.Status.OK).count(),
        "cost": agg["cost"] or Decimal("0"),
        "tokens_in": agg["tokens_in"] or 0,
        "tokens_out": agg["tokens_out"] or 0,
        "today_cost": spent_today(),
        "cap": Decimal(str(setting("ai.daily_cost_cap_usd"))),
        "provider": setting("ai.provider"),
        "enabled": setting("ai.enabled"),
    }
