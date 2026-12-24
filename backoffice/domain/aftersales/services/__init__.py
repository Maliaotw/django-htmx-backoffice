"""工單的寫入動作。狀態轉換只走這裡；畫面、API、前台都只呼叫這些函式。

每個函式開頭 authorize()：碼和部門範圍一起檢查（不在範圍內 → 404）。
每次變更 version + 1，API 用它當 ETag；帶了 expected_version 而不符就丟 StaleVersion（412）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.models import Department, User
from backoffice.foundation.accounts.permissions import authorize, has_perm
from backoffice.foundation.accounts.scoping import scoped
from backoffice.foundation.core import audit, context, events
from backoffice.foundation.core.exceptions import DomainError, InvalidTransition, StaleVersion
from backoffice.foundation.core.ids import next_number
from backoffice.platform.notifications.services import notify
from backoffice.platform.sysconfig.services import get as setting

from ..models import AISuggestion, AISuggestionReview, Ticket, TicketEvent, TicketLine, TicketMessage

S = Ticket.Status
CLASSIFY_FIELDS = ("type", "sub_reason", "priority", "department")


@dataclass
class LineIn:
    order_line: object
    quantity: int
    reason: str = ""
    condition: str = ""
    exchange_note: str = ""


# ---------- 小工具 ----------


def _channel() -> str:
    return context.current().channel or "system"


def _lock(ticket: Ticket, expected_version: int | None = None) -> Ticket:
    locked = Ticket.objects.select_for_update().get(pk=ticket.pk)
    if expected_version is not None and locked.version != expected_version:
        raise StaleVersion("別人剛改過這張工單，請重新載入後再試")
    return locked


def _save(ticket: Ticket, *fields: str) -> None:
    ticket.version += 1
    ticket.save(update_fields=[*fields, "version", "updated_at"])


def _event(ticket, kind, actor=None, *, from_status="", to_status="", note="", data=None) -> TicketEvent:
    return TicketEvent.objects.create(
        ticket=ticket,
        kind=kind,
        actor=actor if getattr(actor, "pk", None) else None,
        from_status=from_status,
        to_status=to_status,
        note=note[:500],
        data=data or {},
        channel=_channel(),
    )


def _move(ticket: Ticket, to: str, actor, *, allowed: Iterable[str], note: str = "") -> str:
    if ticket.status not in allowed:
        raise InvalidTransition(f"工單目前是「{ticket.get_status_display()}」，不能改成「{S(to).label}」")
    before = ticket.status
    ticket.status = to
    _event(ticket, TicketEvent.Kind.STATUS_CHANGED, actor, from_status=before, to_status=to, note=note)
    return before


def sla_hours(priority: int | None) -> tuple[int, int]:
    p = priority or 2
    return (
        int(setting(f"aftersales.sla_first_response_hours_p{p}")),
        int(setting(f"aftersales.sla_resolve_hours_p{p}")),
    )


def _apply_sla(ticket: Ticket) -> None:
    first, resolve = sla_hours(ticket.priority)
    ticket.first_response_due = ticket.created_at + timedelta(hours=first)
    ticket.resolve_due = ticket.created_at + timedelta(hours=resolve)
    ticket.sla_breach_notified_at = None


def intake_department() -> Department | None:
    return Department.objects.filter(code=setting("aftersales.intake_department")).first()


def _approvers(ticket: Ticket) -> list[User]:
    people = User.objects.filter(kind=User.Kind.STAFF, is_active=True)
    return [
        p
        for p in people
        if has_perm(p, "aftersales.ticket.approve")
        and scoped(p, Ticket.objects.filter(pk=ticket.pk), "aftersales.ticket.approve").exists()
    ]


def _ticket_url(ticket: Ticket) -> str:
    return f"/console/tickets/{ticket.number}/"


def _portal_url(ticket: Ticket) -> str:
    return f"/me/tickets/{ticket.number}/"


def _notify_customer(ticket: Ticket, title: str, body: str = "") -> None:
    user = ticket.customer.user
    if user is not None and user.is_active:
        notify([user], "aftersales.updated", title, body, _portal_url(ticket))


# ---------- 建立 ----------


def _validate_lines(order, ticket_type: str, lines: list[LineIn]) -> None:
    needs_lines = ticket_type in (Ticket.Type.RETURN, Ticket.Type.EXCHANGE)
    if needs_lines and not lines:
        raise DomainError("退貨或換貨要選至少一個品項")
    seen = set()
    for line in lines:
        if order is None or line.order_line.order_id != order.pk:
            raise DomainError("品項不屬於這張訂單")
        if line.order_line.pk in seen:
            raise DomainError("同一個品項只能選一次")
        seen.add(line.order_line.pk)
        if not 1 <= line.quantity <= line.order_line.quantity:
            raise DomainError(
                f"「{line.order_line.product_name}」數量要在 1 到 {line.order_line.quantity} 之間"
            )


def _check_return_window(order, ticket_type: str) -> None:
    if ticket_type not in (Ticket.Type.RETURN, Ticket.Type.EXCHANGE):
        return
    shipment = getattr(order, "shipment", None)
    delivered = shipment.delivered_at if shipment else None
    if delivered is None:
        raise DomainError("訂單還沒送達，不能申請退換貨；可以改選「詢問」或「客訴」")
    days = int(setting("aftersales.return_window_days"))
    if timezone.now() - delivered > timedelta(days=days):
        raise DomainError(f"已超過送達後 {days} 天的退換貨期限")


@transaction.atomic
def create_ticket(
    actor,
    *,
    customer,
    order=None,
    type: str,
    subject: str,
    description: str,
    lines: list[LineIn] | None = None,
) -> Ticket:
    lines = list(lines or [])
    if type not in Ticket.Type.values:
        raise DomainError("類型不正確")
    if not description.strip():
        raise DomainError("請描述遇到的狀況")
    is_customer = getattr(actor, "kind", None) == User.Kind.CUSTOMER
    if is_customer:
        authorize(actor, "portal.ticket.create")
        if customer.user_id != actor.pk:
            raise MissingPermission("portal.ticket.create")
        since = timezone.now() - timedelta(days=1)
        if Ticket.objects.filter(customer=customer, created_at__gte=since).count() >= int(
            setting("aftersales.portal_daily_limit")
        ):
            raise DomainError("今天的申請次數已達上限，請明天再試或直接回覆既有的工單")
        channel = Ticket.Channel.PORTAL
    else:
        authorize(actor, "aftersales.ticket.create")
        channel = Ticket.Channel.API if _channel() == "api" else Ticket.Channel.CONSOLE
    if order is not None and order.customer_id != customer.pk:
        raise DomainError("這張訂單不是這位客戶的")
    if order is not None and is_customer:
        _check_return_window(order, type)
    _validate_lines(order, type, lines)
    ticket = Ticket(
        number=next_number("T"),
        type=type,
        customer=customer,
        order=order,
        subject=(subject.strip() or description.strip()[:30])[:120],
        description=description.strip(),
        channel=channel,
        department=intake_department(),
        created_by=actor if getattr(actor, "pk", None) else None,
        last_customer_message_at=timezone.now() if is_customer else None,
    )
    _apply_sla(ticket)
    ticket.save()
    TicketLine.objects.bulk_create(
        TicketLine(
            ticket=ticket,
            order_line=line.order_line,
            quantity=line.quantity,
            reason=line.reason[:200],
            condition=line.condition[:100],
            exchange_note=line.exchange_note[:100],
        )
        for line in lines
    )
    if ticket.type == Ticket.Type.EXCHANGE:
        for line in ticket.lines.select_related("order_line__sku"):
            if (guess := guess_exchange_sku(line)) is not None:
                line.exchange_sku = guess
                line.save(update_fields=["exchange_sku"])
    AISuggestion.objects.create(ticket=ticket)
    _event(ticket, TicketEvent.Kind.CREATED, actor, to_status=ticket.status)
    audit.record(actor, "工單.建立", ticket)
    events.publish("ticket.created", ticket_id=str(ticket.pk))
    return ticket


# ---------- 分類與 AI 建議 ----------


def _resolve_department(value) -> Department | None:
    if value in (None, ""):
        return None
    if isinstance(value, Department):
        return value
    return Department.objects.filter(pk=value).first() or Department.objects.filter(code=value).first()


def _apply_fields(actor, ticket: Ticket, values: dict) -> dict:
    """套用分類欄位，回傳 {欄位: [前, 後]}。急迫度改了就重算 SLA；新建的工單轉待分派。"""
    before = {
        "type": ticket.type,
        "sub_reason": ticket.sub_reason,
        "priority": ticket.priority,
        "department": str(ticket.department_id) if ticket.department_id else None,
    }
    if values.get("type"):
        if values["type"] not in Ticket.Type.values:
            raise DomainError("類型不正確")
        ticket.type = values["type"]
    if "sub_reason" in values and values["sub_reason"] is not None:
        if values["sub_reason"] and values["sub_reason"] not in Ticket.SubReason.values:
            raise DomainError("子原因不正確")
        ticket.sub_reason = values["sub_reason"]
    if "priority" in values and values["priority"] not in (None, ""):
        priority = int(values["priority"])
        if not 1 <= priority <= 4:
            raise DomainError("急迫度要在 1 到 4 之間")
        ticket.priority = priority
    if values.get("department"):
        dept = _resolve_department(values["department"])
        if dept is None:
            raise DomainError("找不到這個部門")
        ticket.department = dept
    after = {
        "type": ticket.type,
        "sub_reason": ticket.sub_reason,
        "priority": ticket.priority,
        "department": str(ticket.department_id) if ticket.department_id else None,
    }
    changes = audit.diff(before, after)
    if "priority" in changes:
        _apply_sla(ticket)
    ticket.classified = True
    if ticket.status == S.NEW:
        _move(ticket, S.PENDING_ASSIGN, actor, allowed=[S.NEW])
    return changes


@transaction.atomic
def update_classification(actor, ticket: Ticket, *, expected_version: int | None = None, **values) -> Ticket:
    authorize(actor, "aftersales.ticket.edit", ticket)
    unknown = set(values) - set(CLASSIFY_FIELDS)
    if unknown:
        raise DomainError(f"不能修改的欄位：{'、'.join(sorted(unknown))}")
    ticket = _lock(ticket, expected_version)
    if not ticket.is_open:
        raise InvalidTransition("工單已經不在處理中，不能改分類")
    changes = _apply_fields(actor, ticket, values)
    if changes:
        _event(ticket, TicketEvent.Kind.CLASSIFIED, actor, data=changes)
        audit.record(actor, "工單.修改分類", ticket, changes=changes)
    _save(
        ticket,
        "type",
        "sub_reason",
        "priority",
        "department",
        "classified",
        "status",
        "first_response_due",
        "resolve_due",
        "sla_breach_notified_at",
    )
    return ticket


@transaction.atomic
def store_suggestion(
    ticket_id, classification, *, model: str, ai_call_id=None, task_run_id=None
) -> AISuggestion:
    """背景任務呼叫：把模型的結果存成建議。不改工單本身。"""
    suggestion = AISuggestion.objects.select_for_update().get(ticket_id=ticket_id)
    suggestion.type = classification.type
    suggestion.sub_reason = classification.sub_reason
    suggestion.priority = classification.priority
    suggestion.department = Department.objects.filter(code=classification.department_code).first()
    suggestion.rationale = classification.rationale
    suggestion.confidence = classification.confidence
    suggestion.model = model
    suggestion.ai_call_id = ai_call_id
    suggestion.task_run_id = task_run_id
    suggestion.status = AISuggestion.Status.READY
    suggestion.error = ""
    suggestion.generated_at = timezone.now()
    suggestion.save()
    ticket = Ticket.objects.select_for_update().get(pk=ticket_id)
    _event(
        ticket,
        TicketEvent.Kind.AI_SUGGESTED,
        None,
        data={"confidence": classification.confidence, "model": model, **suggestion.values()},
    )
    _save(ticket)
    return suggestion


def mark_suggestion(ticket_id, status: str, error: str = "") -> None:
    AISuggestion.objects.filter(ticket_id=ticket_id).update(
        status=status, error=error[:300], updated_at=timezone.now()
    )
    Ticket.objects.filter(pk=ticket_id).update(version=F("version") + 1)


@transaction.atomic
def review_suggestion(
    actor,
    ticket: Ticket,
    *,
    decision: str,
    final: dict | None = None,
    expected_version: int | None = None,
) -> AISuggestionReview:
    """採納、修改後採用，或忽略 AI 建議；都寫一筆 AISuggestionReview。"""
    authorize(actor, "aftersales.ticket.edit", ticket)
    ticket = _lock(ticket, expected_version)
    suggestion = AISuggestion.objects.select_for_update().filter(ticket=ticket).first()
    if suggestion is None or suggestion.status != AISuggestion.Status.READY:
        raise InvalidTransition("這張工單沒有待審核的 AI 建議")
    if decision not in AISuggestionReview.Decision.values:
        raise DomainError("decision 要是 accept、modify 或 ignore")
    suggested = suggestion.values()
    if decision == AISuggestionReview.Decision.ACCEPT:
        chosen = dict(suggested)
    elif decision == AISuggestionReview.Decision.MODIFY:
        if not final:
            raise DomainError("修改後採用要提供最後的值")
        unknown = set(final) - set(CLASSIFY_FIELDS)
        if unknown:
            raise DomainError(f"不能修改的欄位：{'、'.join(sorted(unknown))}")
        chosen = {**suggested, **{k: v for k, v in final.items() if v not in (None, "")}}
        dept = _resolve_department(chosen.get("department"))
        chosen["department"] = str(dept.pk) if dept else None
    else:
        chosen = {}
    changes = {}
    if chosen:
        if not ticket.is_open:
            raise InvalidTransition("工單已經不在處理中，不能改分類")
        changes = _apply_fields(actor, ticket, chosen)
        if chosen.get("priority") is not None:
            chosen["priority"] = int(chosen["priority"])
    review = AISuggestionReview.objects.create(
        ticket=ticket,
        reviewer=actor,
        decision=decision,
        suggested=suggested,
        final=chosen if chosen else {},
        confidence=suggestion.confidence,
        model=suggestion.model,
    )
    suggestion.status = AISuggestion.Status.REVIEWED
    suggestion.save(update_fields=["status", "updated_at"])
    _event(ticket, TicketEvent.Kind.AI_REVIEWED, actor, note=review.get_decision_display(), data=changes)
    audit.record(actor, f"AI 建議.{review.get_decision_display()}", ticket, changes=changes)
    _save(
        ticket,
        "type",
        "sub_reason",
        "priority",
        "department",
        "classified",
        "status",
        "first_response_due",
        "resolve_due",
        "sla_breach_notified_at",
    )
    return review


@transaction.atomic
def request_rerun(actor, ticket: Ticket):
    """手動重跑 AI 分類（回任務）。"""
    authorize(actor, "ai.classify.run")
    authorize(actor, "aftersales.ticket.view", ticket)
    from backoffice.platform.tasks.services import submit

    from ..tasks import classify_ticket

    AISuggestion.objects.update_or_create(
        ticket=ticket, defaults={"status": AISuggestion.Status.PENDING, "error": ""}
    )
    run = submit(
        actor, classify_ticket, ticket_id=str(ticket.pk), _display_name=f"AI 工單分類 {ticket.number}"
    )
    audit.record(actor, "AI 建議.重跑", ticket)
    return run


# ---------- 分派與狀態 ----------


@transaction.atomic
def assign(
    actor, ticket: Ticket, assignee: User, *, note: str = "", expected_version: int | None = None
) -> Ticket:
    authorize(actor, "aftersales.ticket.assign", ticket)
    ticket = _lock(ticket, expected_version)
    if not ticket.is_open:
        raise InvalidTransition("工單已經不在處理中，不能分派")
    if assignee.kind != User.Kind.STAFF or not assignee.is_active:
        raise DomainError("只能指派給啟用中的後台人員")
    if not scoped(assignee, Ticket.objects.filter(pk=ticket.pk), "aftersales.ticket.view").exists():
        raise DomainError(f"{assignee.name} 看不到這張工單（不在他的部門範圍），不能指派給他")
    before = ticket.assignee
    ticket.assignee = assignee
    if ticket.status in (S.NEW, S.PENDING_ASSIGN):
        _move(ticket, S.IN_PROGRESS, actor, allowed=[S.NEW, S.PENDING_ASSIGN])
    _event(
        ticket,
        TicketEvent.Kind.ASSIGNED,
        actor,
        note=note,
        data={"from": str(before) if before else "", "to": assignee.name},
    )
    audit.record(
        actor, "工單.分派", ticket, changes={"assignee": [str(before) if before else None, assignee.name]}
    )
    _save(ticket, "assignee", "status")
    if assignee.pk != getattr(actor, "pk", None):
        notify(
            [assignee],
            "aftersales.assigned",
            f"工單 {ticket.number} 指派給你",
            ticket.subject,
            _ticket_url(ticket),
        )
    return ticket


def batch_assign(actor, tickets, assignee: User) -> dict:
    ok, failed = 0, []
    for ticket in tickets:
        try:
            assign(actor, ticket, assignee)
            ok += 1
        except (DomainError, MissingPermission) as exc:
            failed.append((ticket.number, str(exc)))
    return {"ok": ok, "failed": failed}


@transaction.atomic
def request_info(actor, ticket: Ticket, *, reason: str = "", expected_version: int | None = None) -> Ticket:
    authorize(actor, "aftersales.ticket.edit", ticket)
    ticket = _lock(ticket, expected_version)
    _move(ticket, S.AWAITING_CUSTOMER, actor, allowed=[S.IN_PROGRESS], note=reason)
    if reason.strip():
        _message(ticket, actor, reason, TicketMessage.Visibility.PUBLIC)
    _save(ticket, "status", "first_responded_at")
    _notify_customer(ticket, f"工單 {ticket.number} 需要你補充資料", reason[:200])
    return ticket


@transaction.atomic
def request_approval(actor, ticket: Ticket, *, note: str = "", expected_version: int | None = None) -> Ticket:
    authorize(actor, "aftersales.ticket.edit", ticket)
    ticket = _lock(ticket, expected_version)
    if not ticket.needs_decision:
        raise InvalidTransition("只有退貨、換貨要送主管核准")
    if ticket.status not in (S.IN_PROGRESS, S.AWAITING_CUSTOMER):
        raise InvalidTransition(f"工單目前是「{ticket.get_status_display()}」，不能送核准")
    if ticket.approval_requested_at:
        raise InvalidTransition("已經送出核准，請等主管處理")
    ticket.approval_requested_at = timezone.now()
    _event(ticket, TicketEvent.Kind.APPROVAL_REQUESTED, actor, note=note)
    if note.strip():
        _message(ticket, actor, note, TicketMessage.Visibility.INTERNAL)
    audit.record(actor, "工單.送主管核准", ticket)
    _save(ticket, "approval_requested_at")
    notify(
        _approvers(ticket),
        "aftersales.approval_requested",
        f"工單 {ticket.number} 等你核准",
        f"{ticket.get_type_display()}：{ticket.subject}",
        _ticket_url(ticket),
    )
    return ticket


def _decide(actor, ticket: Ticket, to: str, reason: str, expected_version) -> Ticket:
    authorize(actor, "aftersales.ticket.approve", ticket)
    ticket = _lock(ticket, expected_version)
    if not ticket.needs_decision:
        raise InvalidTransition("只有退貨、換貨需要核准或駁回")
    _move(ticket, to, actor, allowed=[S.IN_PROGRESS, S.AWAITING_CUSTOMER], note=reason)
    ticket.decided_by, ticket.decided_at, ticket.decision_reason = actor, timezone.now(), reason
    label = "核准" if to == S.APPROVED else "駁回"
    body = f"你的{ticket.get_type_display()}申請已{label}。" + (f"原因：{reason}" if reason else "")
    if to == S.APPROVED:
        body += "我們會再通知你寄回方式。" + (
            "新的商品會先幫你保留。" if ticket.type == Ticket.Type.EXCHANGE else ""
        )
    _message(ticket, None, body, TicketMessage.Visibility.PUBLIC, kind=TicketMessage.AuthorKind.SYSTEM)
    audit.record(actor, f"工單.{label}", ticket, reason=reason)
    _save(ticket, "status", "decided_by", "decided_at", "decision_reason", "first_responded_at")
    events.publish(f"ticket.{ticket.type}_{to}", ticket_id=str(ticket.pk))
    _notify_customer(ticket, f"工單 {ticket.number} 已{label}", body)
    if ticket.assignee_id and ticket.assignee_id != actor.pk:
        notify(
            [ticket.assignee],
            "aftersales.flow",
            f"工單 {ticket.number} 主管已{label}",
            reason,
            _ticket_url(ticket),
        )
    return ticket


@transaction.atomic
def approve(actor, ticket: Ticket, *, expected_version: int | None = None) -> Ticket:
    return _decide(actor, ticket, S.APPROVED, "", expected_version)


@transaction.atomic
def reject(actor, ticket: Ticket, *, reason: str, expected_version: int | None = None) -> Ticket:
    if not reason or not reason.strip():
        raise DomainError("駁回要寫理由")
    return _decide(actor, ticket, S.REJECTED, reason.strip(), expected_version)


@transaction.atomic
def close(actor, ticket: Ticket, *, note: str = "", expected_version: int | None = None) -> Ticket:
    authorize(actor, "aftersales.ticket.close", ticket)
    ticket = _lock(ticket, expected_version)
    allowed = [S.APPROVED, S.REJECTED, S.INSPECTED]
    if not ticket.needs_decision:
        allowed += [S.PENDING_ASSIGN, S.IN_PROGRESS, S.AWAITING_CUSTOMER]
    if ticket.status in (S.AWAITING_RECEIPT, S.AWAITING_REFUND):
        # 顧客一直沒寄回、或退款被退回後不退了：要寫原因才能結案
        if not note.strip():
            raise DomainError("退換貨還在進行中，結案要寫原因")
        allowed += [S.AWAITING_RECEIPT, S.AWAITING_REFUND]
    if ticket.status not in allowed and ticket.needs_decision and ticket.is_open:
        raise InvalidTransition("退貨、換貨要先核准或駁回才能結案")
    before = _move(ticket, S.CLOSED, actor, allowed=allowed, note=note)
    ticket.closed_at = timezone.now()
    audit.record(actor, "工單.結案", ticket, reason=note)
    _save(ticket, "status", "closed_at")
    events.publish("ticket.closed", ticket_id=str(ticket.pk), from_status=before)
    _notify_customer(ticket, f"工單 {ticket.number} 已結案", note[:200])
    return ticket


# ---------- 對話與附件 ----------


def _message(ticket, author, body, visibility, *, kind=None) -> TicketMessage:
    if kind is None:
        kind = (
            TicketMessage.AuthorKind.CUSTOMER
            if getattr(author, "kind", None) == User.Kind.CUSTOMER
            else TicketMessage.AuthorKind.STAFF
        )
    msg = TicketMessage.objects.create(
        ticket=ticket,
        author=author if getattr(author, "pk", None) else None,
        author_kind=kind,
        visibility=visibility,
        body=body.strip()[:4000],
    )
    if (
        visibility == TicketMessage.Visibility.PUBLIC
        and kind != TicketMessage.AuthorKind.CUSTOMER
        and ticket.first_responded_at is None
    ):
        ticket.first_responded_at = msg.created_at
    return msg


@transaction.atomic
def add_message(
    actor, ticket: Ticket, *, body: str, visibility: str = "public", attachments=()
) -> TicketMessage:
    authorize(actor, "aftersales.ticket.reply", ticket)
    if visibility not in TicketMessage.Visibility.values:
        raise DomainError("visibility 要是 public 或 internal")
    if not body.strip():
        raise DomainError("內容不能是空的")
    ticket = _lock(ticket)
    if ticket.status == S.CLOSED:
        raise InvalidTransition("工單已結案，不能再留言")
    msg = _message(ticket, actor, body, visibility)
    _link_attachments(ticket, msg, attachments)
    _save(ticket, "first_responded_at")
    if visibility == TicketMessage.Visibility.PUBLIC:
        _notify_customer(ticket, f"客服回覆了工單 {ticket.number}", body[:200])
    return msg


@transaction.atomic
def customer_reply(actor, ticket: Ticket, *, body: str, attachments=()) -> TicketMessage:
    authorize(actor, "portal.ticket.create")
    if ticket.customer.user_id != actor.pk:
        raise MissingPermission("portal.ticket.create")
    if not body.strip():
        raise DomainError("內容不能是空的")
    ticket = _lock(ticket)
    if ticket.status == S.CLOSED:
        raise InvalidTransition("工單已結案；如果還有問題請重新申請")
    msg = _message(ticket, actor, body, TicketMessage.Visibility.PUBLIC)
    _link_attachments(ticket, msg, attachments)
    ticket.last_customer_message_at = msg.created_at
    fields = ["last_customer_message_at"]
    if ticket.status == S.AWAITING_CUSTOMER:
        _move(ticket, S.IN_PROGRESS, actor, allowed=[S.AWAITING_CUSTOMER], note="顧客已回覆")
        fields.append("status")
    _save(ticket, *fields)
    if ticket.assignee_id:
        notify(
            [ticket.assignee],
            "aftersales.customer_replied",
            f"顧客回覆了工單 {ticket.number}",
            body[:200],
            _ticket_url(ticket),
        )
    return msg


ALLOWED_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf")


@transaction.atomic
def add_attachment(actor, ticket: Ticket, upload):
    from ..models import TicketAttachment

    if getattr(actor, "kind", None) == User.Kind.CUSTOMER:
        authorize(actor, "portal.ticket.create")
        if ticket.customer.user_id != actor.pk:
            raise MissingPermission("portal.ticket.create")
    else:
        authorize(actor, "aftersales.ticket.reply", ticket)
    limit = int(setting("aftersales.attachment_max_mb")) * 1024 * 1024
    if upload.size > limit:
        raise DomainError(f"檔案太大，上限 {limit // 1024 // 1024} MB")
    content_type = (getattr(upload, "content_type", "") or "").split(";")[0]
    if content_type not in ALLOWED_TYPES:
        raise DomainError("只接受圖片（JPG、PNG、WebP、GIF）或 PDF")
    att = TicketAttachment(
        ticket=ticket,
        filename=upload.name[-200:],
        size_bytes=upload.size,
        content_type=content_type,
        uploaded_by=actor,
    )
    att.file.save(upload.name[-80:], upload, save=False)
    att.save()
    return att


def _link_attachments(ticket, message, attachments) -> None:
    from ..models import TicketAttachment

    ids = [a.pk if hasattr(a, "pk") else a for a in attachments]
    if ids:
        TicketAttachment.objects.filter(ticket=ticket, pk__in=ids, message__isnull=True).update(
            message=message
        )


# ---------- SLA ----------


def flag_overdue(now=None) -> int:
    """週期任務：剛逾時的工單通知負責人和主管，每張只通知一次。"""
    from ..selectors import overdue_condition

    now = now or timezone.now()
    count = 0
    qs = Ticket.objects.filter(overdue_condition(now), sla_breach_notified_at__isnull=True).select_related(
        "assignee"
    )
    for ticket in qs:
        with transaction.atomic():
            updated = Ticket.objects.filter(pk=ticket.pk, sla_breach_notified_at__isnull=True).update(
                sla_breach_notified_at=now
            )
            if not updated:
                continue
            _event(ticket, TicketEvent.Kind.SLA_BREACHED, None)
            recipients = {u.pk: u for u in _approvers(ticket)}
            if ticket.assignee_id:
                recipients[ticket.assignee_id] = ticket.assignee
            notify(
                recipients.values(),
                "aftersales.sla_breached",
                f"工單 {ticket.number} 已逾時",
                ticket.subject,
                _ticket_url(ticket),
            )
            count += 1
    return count


# ---------- 核准後的退換貨流程（第 2 期 2b） ----------
# mark_ / record_ 開頭的函式由 integration/flows 在事件後呼叫（不檢查權限，操作者記成觸發的人或系統）；
# 給人用的動作（選換貨 SKU、退款、核准退款）開頭一樣 authorize()。


SIZE_ORDER = ("XXS", "XS", "S", "M", "L", "XL", "XXL", "3XL")
BIGGER = ("大一號", "大一碼", "大一點", "大一個尺寸", "加大")
SMALLER = ("小一號", "小一碼", "小一點", "小一個尺寸")


def _size_rank(value) -> float | None:
    """尺寸排得出大小才回數字：S／M／L，或開頭是數字的（6.1 吋、2m、42）。"""
    text = str(value).strip().upper()
    if text in SIZE_ORDER:
        return float(SIZE_ORDER.index(text))
    number = re.match(r"\d+(?:\.\d+)?", text)
    return float(number.group()) if number else None


def _step_size(original, siblings, direction: int):
    """「換大一號」：在其他規格都一樣的 SKU 裡，找某個尺寸欄位剛好大（或小）一格的。"""
    best = None
    for key, value in original.options.items():
        here = _size_rank(value)
        if here is None:
            continue
        candidates = []
        for sku in siblings:
            others_same = all(sku.options.get(k) == v for k, v in original.options.items() if k != key)
            rank = _size_rank(sku.options.get(key, ""))
            if others_same and rank is not None and (rank - here) * direction > 0:
                candidates.append((abs(rank - here), sku))
        if candidates:
            step, sku = min(candidates, key=lambda c: c[0])
            if best is None or step < best[0]:
                best = (step, sku)
    return best[1] if best else None


def guess_exchange_sku(line: TicketLine):
    """依顧客寫的「想換成」猜同商品的其他規格。

    「L 號」→ 尺寸 L；「換大一號」→ 大一格。猜不到就回 None（換同一個）。
    """
    from backoffice.domain.catalog.models import SKU

    raw = line.exchange_note or ""
    note = raw.replace("號", "").replace("色", "").strip().upper()
    original = line.order_line.sku
    if not note:
        return None
    siblings = list(
        SKU.objects.filter(product_id=original.product_id, status=SKU.Status.ACTIVE).exclude(pk=original.pk)
    )
    for words, direction in ((BIGGER, 1), (SMALLER, -1)):
        if any(w in raw for w in words):
            return _step_size(original, siblings, direction)
    best = None
    for sku in siblings:
        values = [str(v).upper() for v in sku.options.values()]
        changed = [v for k, v in sku.options.items() if original.options.get(k) != v]
        if any(note == str(v).upper() or note in str(v).upper() for v in changed) and len(changed) == 1:
            return sku
        if best is None and any(note in v for v in values):
            best = sku
    return best


@transaction.atomic
def set_exchange_sku(actor, ticket: Ticket, line: TicketLine, sku) -> TicketLine:
    authorize(actor, "aftersales.ticket.edit", ticket)
    ticket = _lock(ticket)
    if ticket.type != Ticket.Type.EXCHANGE or ticket.status not in Ticket.OPEN:
        raise InvalidTransition("只有還沒核准的換貨工單可以改要換成的 SKU")
    if line.ticket_id != ticket.pk:
        raise DomainError("品項不屬於這張工單")
    if sku is not None and sku.product_id != line.order_line.sku.product_id:
        raise DomainError("只能換成同一個商品的其他規格")
    before = line.exchange_sku.code if line.exchange_sku_id else line.order_line.sku_code
    line.exchange_sku = sku if sku is not None and sku.pk != line.order_line.sku_id else None
    line.save(update_fields=["exchange_sku"])
    after = line.exchange_sku.code if line.exchange_sku_id else line.order_line.sku_code
    if before != after:
        _event(ticket, TicketEvent.Kind.CLASSIFIED, actor, note=f"換貨品項 {before} → {after}")
        audit.record(actor, "工單.換貨品項", ticket, changes={"exchange_sku": [before, after]})
        _save(ticket)
    return line


def _staff_notify(ticket: Ticket, title: str, body: str = "", *, include_approvers: bool = False) -> None:
    people = [ticket.assignee] if ticket.assignee_id else []
    if include_approvers or not people:
        people += [p for p in _approvers(ticket) if p not in people]
    notify([p for p in people if p and p.is_active], "aftersales.flow", title, body, _ticket_url(ticket))


@transaction.atomic
def mark_awaiting_receipt(
    ticket_id, *, receipt_number: str, warehouse_label: str, exchange_order=None
) -> Ticket:
    ticket = Ticket.objects.select_for_update().get(pk=ticket_id)
    if ticket.status != S.APPROVED:
        return ticket  # 冪等：已經往下走了
    ticket.status = S.AWAITING_RECEIPT
    ticket.return_receipt_number = receipt_number
    fields = ["status", "return_receipt_number"]
    _event(
        ticket,
        TicketEvent.Kind.RETURN_EXPECTED,
        from_status=S.APPROVED,
        to_status=S.AWAITING_RECEIPT,
        note=f"退貨入庫單 {receipt_number}（{warehouse_label}）",
        data={"receipt": receipt_number},
    )
    if exchange_order is not None:
        ticket.exchange_order = exchange_order
        fields.append("exchange_order")
        _event(
            ticket,
            TicketEvent.Kind.EXCHANGE_CREATED,
            note=f"換貨出貨單 {exchange_order.number}，新品已預留",
            data={"order": exchange_order.number},
        )
    items = "、".join(f"{line.order_line.product_name} × {line.quantity}" for line in ticket.lines.all())
    body = (
        f"請把要{ticket.get_type_display()}的商品（{items}）寄回晴木選物{warehouse_label}，"
        f"外箱寫上工單編號 {ticket.number}。我們收到並驗收後會通知你。"
    )
    if exchange_order is not None:
        body += f" 新的商品已經幫你保留，出貨單號 {exchange_order.number}，會盡快寄出。"
    _message(ticket, None, body, TicketMessage.Visibility.PUBLIC, kind=TicketMessage.AuthorKind.SYSTEM)
    _save(ticket, *fields)
    _notify_customer(ticket, f"工單 {ticket.number}：請寄回商品", body)
    return ticket


@transaction.atomic
def mark_exchange_blocked(ticket_id, *, reason: str) -> Ticket:
    """換貨核准了，但新品庫存不夠：退回客服處理（可以改換其他規格、等進貨或改成退貨），並通知。"""
    ticket = Ticket.objects.select_for_update().get(pk=ticket_id)
    if ticket.status != S.APPROVED:
        return ticket
    ticket.status = S.IN_PROGRESS
    ticket.approval_requested_at = None
    ticket.flow_note = reason[:200]
    _event(
        ticket,
        TicketEvent.Kind.EXCHANGE_BLOCKED,
        from_status=S.APPROVED,
        to_status=S.IN_PROGRESS,
        note=reason,
    )
    _message(
        ticket,
        None,
        f"換貨核准後檢查庫存：{reason}。請改選其他規格、等進貨後再送核准，或和顧客改成退貨。",
        TicketMessage.Visibility.INTERNAL,
        kind=TicketMessage.AuthorKind.SYSTEM,
    )
    _save(ticket, "status", "approval_requested_at", "flow_note")
    _staff_notify(ticket, f"工單 {ticket.number} 換貨庫存不足", reason, include_approvers=True)
    return ticket


@transaction.atomic
def record_inspection(ticket_number: str, results: dict, *, inspector=None, note: str = "") -> Ticket | None:
    """results：{工單品項 id: (良品, 瑕疵)}。退貨 → 待退款；換貨 → 已驗收（客服確認出貨後結案）。"""
    ticket = Ticket.objects.select_for_update().filter(number=ticket_number).first()
    if ticket is None or ticket.status != S.AWAITING_RECEIPT:
        return ticket
    lines = {str(line.pk): line for line in ticket.lines.select_related("order_line")}
    good_total = defect_total = 0
    for key, (good, defect) in results.items():
        line = lines.get(str(key))
        if line is None:
            continue
        line.received_good, line.received_defect = good, defect
        line.save(update_fields=["received_good", "received_defect"])
        good_total, defect_total = good_total + good, defect_total + defect
    missing = sum(line.quantity for line in lines.values()) - good_total - defect_total
    summary = f"良品 {good_total} 件、瑕疵 {defect_total} 件" + (
        f"、少收 {missing} 件" if missing > 0 else ""
    )
    to = S.AWAITING_REFUND if ticket.type == Ticket.Type.RETURN else S.INSPECTED
    _event(
        ticket,
        TicketEvent.Kind.INSPECTED,
        inspector,
        from_status=ticket.status,
        to_status=to,
        note=summary + (f"；{note}" if note else ""),
        data={"good": good_total, "defect": defect_total, "missing": max(missing, 0)},
    )
    ticket.status = to
    if to == S.AWAITING_REFUND:
        body = f"我們收到你寄回的商品了（{summary}），退款處理中。"
    else:
        body = f"我們收到你寄回的商品了（{summary}），新的商品會照出貨單寄出。"
    _message(ticket, None, body, TicketMessage.Visibility.PUBLIC, kind=TicketMessage.AuthorKind.SYSTEM)
    _save(ticket, "status")
    _notify_customer(ticket, f"工單 {ticket.number}：已收到退回商品", body)
    _staff_notify(
        ticket,
        f"工單 {ticket.number} 倉庫已驗收",
        summary + ("，可以退款了" if to == S.AWAITING_REFUND else "，換貨出貨後可以結案"),
    )
    return ticket


def refund_threshold() -> int:
    return int(setting("aftersales.approval_threshold"))


@transaction.atomic
def request_refund(actor, ticket: Ticket, *, expected_version: int | None = None) -> Ticket:
    """退款金額 = 驗收收到的件數 × 原單價。門檻以內直接退；超過送主管核准。"""
    from backoffice.domain.orders import services as orders

    authorize(actor, "orders.refund.create")
    authorize(actor, "aftersales.ticket.view", ticket)
    ticket = _lock(ticket, expected_version)
    if ticket.status != S.AWAITING_REFUND:
        raise InvalidTransition("只有驗收完、待退款的退貨工單可以退款")
    if ticket.refund_id and ticket.refund.status == "pending_approval":
        raise InvalidTransition("退款已經送主管核准，請等主管處理")
    amount = ticket.refund_amount
    needs_approval = amount > refund_threshold()
    refund = orders.create_refund(
        ticket.order,
        amount,
        source_ref=ticket.number,
        reason=f"{ticket.get_type_display()}：{ticket.subject}"[:200],
        needs_approval=needs_approval,
        actor=actor,
    )
    ticket.refund = refund
    fields = ["refund"]
    if needs_approval:
        ticket.approval_requested_at = timezone.now()
        fields.append("approval_requested_at")
        _event(
            ticket,
            TicketEvent.Kind.REFUND_REQUESTED,
            actor,
            note=f"退款 NT${amount:,.0f} 超過 NT${refund_threshold():,} 門檻，送主管核准（{refund.number}）",
            data={"refund": refund.number, "amount": str(amount)},
        )
        notify(
            _approvers(ticket),
            "aftersales.approval_requested",
            f"工單 {ticket.number} 的退款等你核准",
            f"NT${amount:,.0f}（{refund.number}）",
            _ticket_url(ticket),
        )
    else:
        _finish_refund(ticket, refund, actor)
        fields += ["status", "closed_at"]
    audit.record(actor, "工單.退款", ticket, changes={"amount": [None, str(amount)]})
    _save(ticket, *fields)
    return ticket


def _finish_refund(ticket: Ticket, refund, actor) -> None:
    _event(
        ticket,
        TicketEvent.Kind.REFUNDED,
        actor,
        from_status=ticket.status,
        to_status=S.CLOSED,
        note=f"已退款 NT${refund.amount:,.0f}（{refund.number}）",
        data={"refund": refund.number, "amount": str(refund.amount)},
    )
    ticket.status, ticket.closed_at = S.CLOSED, timezone.now()
    body = (
        f"已退款 NT${refund.amount:,.0f} 到你付款的方式（{refund.number}），"
        "大約 3–7 個工作天入帳。工單已結案。"
    )
    _message(ticket, None, body, TicketMessage.Visibility.PUBLIC, kind=TicketMessage.AuthorKind.SYSTEM)
    _notify_customer(ticket, f"工單 {ticket.number}：已退款", body)


@transaction.atomic
def decide_refund(actor, ticket: Ticket, *, approve: bool, reason: str = "", expected_version=None) -> Ticket:
    from backoffice.domain.orders import services as orders

    authorize(actor, "aftersales.ticket.approve", ticket)
    ticket = _lock(ticket, expected_version)
    if ticket.status != S.AWAITING_REFUND or not ticket.refund_id:
        raise InvalidTransition("這張工單沒有等核准的退款")
    refund = orders.decide_refund(ticket.refund, approve=approve, actor=actor, reason=reason)
    ticket.refund = refund
    ticket.approval_requested_at = None
    if approve:
        _finish_refund(ticket, refund, actor)
        audit.record(actor, "工單.核准退款", ticket, changes={"amount": [None, str(refund.amount)]})
        _save(ticket, "status", "closed_at", "approval_requested_at")
    else:
        _event(ticket, TicketEvent.Kind.REFUND_REJECTED, actor, note=reason)
        audit.record(actor, "工單.退回退款", ticket, reason=reason)
        _save(ticket, "approval_requested_at")
    if ticket.assignee_id and ticket.assignee_id != actor.pk:
        notify(
            [ticket.assignee],
            "aftersales.flow",
            f"工單 {ticket.number} 的退款主管已{'核准' if approve else '退回'}",
            reason,
            _ticket_url(ticket),
        )
    return ticket
