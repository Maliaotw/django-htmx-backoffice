"""AI 閘道：業務 app 只呼叫這裡。負責供應商切換、個資遮罩、schema 驗證、每日成本上限和呼叫紀錄。

AI 一律是「建議」：這裡只回傳結構化結果，不碰任何業務資料。
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Sum
from django.utils import timezone
from pydantic import ValidationError

from backoffice.foundation.accounts.models import User
from backoffice.foundation.core import context
from backoffice.foundation.core.pii import scrub_text
from backoffice.platform.notifications.services import notify
from backoffice.platform.sysconfig.services import get as setting

from . import byo, remote
from .clients import get_client, is_byo
from .models import AICall
from .schemas import (
    ReplyDone,
    ReplyDraftInput,
    ReportQueryInput,
    ReportQueryPlan,
    TicketClassification,
    TicketClassificationInput,
)


class AIUnavailable(Exception):
    """AI 關閉或超過今日額度：業務流程照常由人處理。"""


class AIBusy(Exception):
    """同一個人已經有一條回覆草稿在產生：web 只有幾條執行緒，一人一次一條。"""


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


def _invoke(purpose, method: str, data, schema, *, target_type="", target_id="", task_run_id=None):
    """共用的呼叫流程：額度、斷路器、呼叫、schema 驗證、紀錄。回傳 (結果或 None, AICall)。

    用訪客自備金鑰的真模型失敗（金鑰錯、額度用完、輸出不合格式）時，記下那一筆，再用假模型跑一次，
    畫面一樣有建議可看；兩筆 AICall 都留著，看得出是哪一家出錯。
    """
    _check_budget(purpose, target_type, target_id, task_run_id)
    client = get_client(setting("ai.provider"))
    parsed, call = _attempt(client, purpose, method, data, schema, target_type, target_id, task_run_id)
    if is_byo(client) and call.status != AICall.Status.OK:
        parsed, call = _attempt(
            get_client(setting("ai.provider"), use_byo=False),
            purpose,
            method,
            data,
            schema,
            target_type,
            target_id,
            task_run_id,
        )
    return parsed, call


def _attempt(client, purpose, method, data, schema, target_type, target_id, task_run_id):
    remote_client = isinstance(client, remote.RemoteLLMClient)
    own_key = is_byo(client)
    if remote_client and not own_key and remote.breaker_open():
        AICall.objects.create(
            purpose=purpose,
            provider=client.provider,
            model=client.model,
            status=AICall.Status.BLOCKED,
            error="AI 服務連續失敗，暫停呼叫中",
            target_type=target_type,
            target_id=target_id,
            task_run_id=task_run_id,
        )
        raise AIUnavailable("AI 服務暫時無法使用")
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
    parsed = None
    exc_seen: Exception | None = None
    try:
        completion = getattr(client, method)(data)
        call.model = completion.model
        call.input_tokens, call.output_tokens = completion.input_tokens, completion.output_tokens
        call.cost_usd = Decimal(str(completion.cost_usd))
        try:
            parsed = schema.model_validate(completion.data)
            call.status = AICall.Status.OK
        except ValidationError as exc:
            call.status = AICall.Status.INVALID
            call.error = str(exc)[:2000]
    except Exception as exc:  # 供應商錯誤：記下來，交給呼叫端決定重試
        exc_seen = exc
        call.status = AICall.Status.ERROR
        call.error = f"{type(exc).__name__}: {exc}"[:2000]
    if remote_client and not own_key:
        # 只有連線層的失敗算進斷路器；模型回了不合格式的內容，服務本身是好的
        # 自備金鑰的錯通常是那一家供應商或那把金鑰的問題，不讓它暫停所有人的 AI
        if call.status == AICall.Status.ERROR and getattr(exc_seen, "retryable", True):
            remote.record_failure()
        else:
            remote.record_success()
    call.error = byo.redact(call.error, byo.active())
    call.duration_ms = int((time.monotonic() - started) * 1000)
    call.save()
    return parsed, call


def classify_ticket(
    data: TicketClassificationInput, *, target_type: str = "", target_id: str = "", task_run_id=None
) -> Result:
    # 送出前遮罩電話與 Email
    data = data.model_copy(update={"subject": scrub_text(data.subject), "body": scrub_text(data.body)})
    classification, call = _invoke(
        "ticket_classification",
        "classify_ticket",
        data,
        TicketClassification,
        target_type=target_type,
        target_id=target_id,
        task_run_id=task_run_id,
    )
    return Result(classification, call)


@dataclass
class PlanResult:
    plan: ReportQueryPlan | None
    call: AICall


def plan_report_query(data: ReportQueryInput, *, target_id: str = "") -> PlanResult:
    """只回模型的提案（選哪份報表、參數）；報表是否存在、有沒有權限、參數合不合法由呼叫端再驗。"""
    data = data.model_copy(update={"question": scrub_text(data.question)})
    plan, call = _invoke(
        "report_query",
        "plan_report_query",
        data,
        ReportQueryPlan,
        target_type="report_query",
        target_id=target_id,
    )
    return PlanResult(plan, call)


# ── 回覆草稿（串流）──────────────────────────────────


def _stream_lock_key(user) -> str:
    return f"bo:ai:reply-draft:{user.pk}"


def open_reply_draft(
    data: ReplyDraftInput, *, user, target_type: str = "", target_id: str = ""
) -> Iterator[dict]:
    """先檢查額度、斷路器、一人一條的鎖，都過了才回一個產生器；產生器一段一段吐事件：

    `{"type": "delta", "text": …}`，最後是 `{"type": "done", "text": 整份}`
    或 `{"type": "error", "message": …}`。
    不管正常結束、出錯、逾時或使用者中途離開，產生器收尾時都會寫一筆 AICall 並放掉鎖。
    """
    _check_budget("reply_draft", target_type, target_id, None)
    client = get_client(setting("ai.provider"))
    remote_client = isinstance(client, remote.RemoteLLMClient)
    if remote_client and not is_byo(client) and remote.breaker_open():
        raise AIUnavailable("AI 服務暫時無法使用")
    limit = int(setting("ai.reply_draft_timeout_seconds"))
    if not cache.add(_stream_lock_key(user), 1, timeout=limit + 15):
        raise AIBusy("你已經有一份草稿在產生，等它完成或按停止")
    scrubbed = data.model_copy(
        update={
            "subject": scrub_text(data.subject),
            "body": scrub_text(data.body),
            "order_summary": scrub_text(data.order_summary),
            "conversation": [t.model_copy(update={"text": scrub_text(t.text)}) for t in data.conversation],
        }
    )
    meta = {
        "target_type": target_type,
        "target_id": target_id,
        "request_id": context.current().request_id,  # 串流跑在 view 回傳之後，先記下來
        "key": byo.active(),  # 同上：middleware 的脈絡在串流時已經還原了
    }
    return _reply_events(client, scrubbed, user=user, limit=limit, meta=meta)


def _new_call(client, meta) -> AICall:
    return AICall(
        purpose="reply_draft",
        provider=client.provider,
        model=client.model,
        target_type=meta["target_type"],
        target_id=meta["target_id"],
        request_id=meta["request_id"],
        status=AICall.Status.ERROR,
        error="使用者中途離開",
    )


def _reply_events(client, data, *, user, limit: int, meta: dict) -> Iterator[dict]:
    try:
        own_key = is_byo(client)
        failed_early = yield from _one_stream(
            client, data, limit=limit, meta=meta, quiet_early_failure=own_key
        )
        if failed_early:
            # 自備金鑰的模型一個字都還沒回就失敗：改用假模型，客服一樣拿得到草稿
            fallback = get_client(setting("ai.provider"), use_byo=False)
            yield {"type": "notice", "message": "你的模型沒有回應，這份草稿改用示範的假模型產生"}
            yield from _one_stream(fallback, data, limit=limit, meta=meta, quiet_early_failure=False)
    finally:
        cache.delete(_stream_lock_key(user))


def _one_stream(client, data, *, limit: int, meta: dict, quiet_early_failure: bool):
    """跑一次串流、寫一筆 AICall。

    回傳 True 表示一個字都沒出來就失敗，而且沒有對畫面送錯誤（交給呼叫端改用別的模型）。
    """
    call = _new_call(client, meta)
    remote_client = isinstance(client, remote.RemoteLLMClient)
    own_key = is_byo(client)
    started = time.monotonic()
    pieces: list[str] = []
    failed_early = False
    try:
        for item in client.stream_reply_draft(data):
            if time.monotonic() - started > limit:
                call.error = f"超過 {limit} 秒，停止產生"
                yield {"type": "error", "message": f"產生超過 {limit} 秒，已停止；已經出來的文字保留在輸入框"}
                return False
            if isinstance(item, ReplyDone):
                call.model = item.model
                call.input_tokens, call.output_tokens = item.input_tokens, item.output_tokens
                call.cost_usd = Decimal(str(item.cost_usd))
                call.status, call.error = AICall.Status.OK, ""
                yield {"type": "done", "text": item.text}
            else:
                pieces.append(item.text)
                yield {"type": "delta", "text": item.text}
        if call.status != AICall.Status.OK:
            call.error = "串流沒有正常結束"
            yield {"type": "error", "message": "AI 沒有回完整的草稿，請再試一次"}
    except Exception as exc:  # 供應商錯誤：記下來，畫面顯示訊息，客服照常自己打
        call.status = AICall.Status.ERROR
        call.error = f"{type(exc).__name__}: {exc}"[:2000]
        if remote_client and not own_key and getattr(exc, "retryable", True):
            remote.record_failure()
        if quiet_early_failure and not pieces:
            failed_early = True
        else:
            yield {"type": "error", "message": "AI 暫時無法產生草稿，請自己回覆或稍後再試"}
    finally:
        if remote_client and not own_key and call.status == AICall.Status.OK:
            remote.record_success()
        if call.status != AICall.Status.OK and pieces and not call.output_tokens:
            call.output_tokens = max(1, len("".join(pieces)) // 2)
        call.error = byo.redact(call.error, meta.get("key"))
        call.duration_ms = int((time.monotonic() - started) * 1000)
        call.save()
    return failed_early


def test_own_key(cfg: byo.ByoConfig) -> tuple[bool, str]:
    """貼上金鑰後試打一次（用一句固定的工單分類），回 (成功嗎, 給畫面看的訊息)。

    不退回假模型，會寫一筆 AICall（purpose=byo_test）。
    """
    sample = TicketClassificationInput(subject="杯子破了", body="收到的馬克杯破了，外盒也壓壞，想退貨")
    token = byo.activate(cfg)
    try:
        client = get_client(setting("ai.provider"))
        parsed, call = _attempt(
            client, "byo_test", "classify_ticket", sample, TicketClassification, "", "", None
        )
    finally:
        byo.deactivate(token)
    if parsed is not None:
        return True, f"連線成功：{cfg.label} 把測試工單判成「{parsed.sub_reason}」"
    reason = call.error.split(": ", 1)[-1] if call.error else "沒有回應"
    if call.status == AICall.Status.INVALID:
        reason = "模型有回應，但格式不合（換一個模型試試）"
    return False, f"連線失敗：{reason[:200]}"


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
        "service": service_status(),
        "enabled": setting("ai.enabled"),
    }


def service_status() -> dict | None:
    """ai-svc 的狀態：沒設 AI_SVC_URL（同一個程序跑假模型）時回 None。"""
    client = get_client(setting("ai.provider"))
    if not isinstance(client, remote.RemoteLLMClient):
        return None
    return {**client.ready(), "paused": remote.breaker_open(), "url": client.base_url}
