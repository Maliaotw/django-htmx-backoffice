"""售後的背景任務：AI 分類（建單後自動跑）、逾時檢查（週期）。"""

from __future__ import annotations

from celery import shared_task

from backoffice.foundation.core import events
from backoffice.platform.ai import gateway
from backoffice.platform.ai.schemas import TicketClassificationInput
from backoffice.platform.tasks.base import TrackedTask
from backoffice.platform.tasks.schedule import periodic

from . import selectors, services
from .models import AISuggestion, Ticket

MAX_ATTEMPTS = 2


def build_input(ticket: Ticket) -> TicketClassificationInput:
    summary = ""
    if ticket.order_id:
        lines = ", ".join(f"{line.product_name}×{line.quantity}" for line in ticket.order.lines.all()[:5])
        summary = f"訂單 {ticket.order.number}（{ticket.order.get_status_display()}）：{lines}"
    # model_validate：工單類型是一般字串，交給 pydantic 檢查是不是合法的 TicketType
    return TicketClassificationInput.model_validate(
        {
            "subject": ticket.subject,
            "body": ticket.description,
            "customer_type": ticket.type or None,
            "customer_tier": ticket.customer.get_tier_display(),
            "order_summary": summary,
            "departments": selectors.suggestion_departments(),
        }
    )


def run_classification(ticket_id: str, task_run_id=None) -> dict:
    ticket = Ticket.objects.select_related("order", "customer").get(pk=ticket_id)
    data = build_input(ticket)
    last_error = ""
    for _attempt in range(MAX_ATTEMPTS):
        try:
            result = gateway.classify_ticket(
                data, target_type="aftersales.ticket", target_id=str(ticket.pk), task_run_id=task_run_id
            )
        except gateway.AIUnavailable as exc:
            services.mark_suggestion(ticket.pk, AISuggestion.Status.UNAVAILABLE, str(exc))
            return {"status": "unavailable", "reason": str(exc)}
        if result.classification is not None:
            services.store_suggestion(
                ticket.pk,
                result.classification,
                model=result.call.model,
                ai_call_id=result.call.pk,
                task_run_id=task_run_id,
            )
            return {"status": "ready", "confidence": result.classification.confidence}
        last_error = result.call.error
    # 重試仍失敗就放棄建議，工單照常由人處理
    services.mark_suggestion(ticket.pk, AISuggestion.Status.FAILED, last_error)
    raise RuntimeError(f"AI 分類失敗：{last_error[:200]}")


@shared_task(
    bind=True,
    base=TrackedTask,
    name="aftersales.classify_ticket",
    display_name="AI 工單分類",
    non_reentrant=True,
    lock_params=("ticket_id",),
)
def classify_ticket(self, ticket_id: str):
    run = self.run_record
    return run_classification(ticket_id, task_run_id=run.pk if run else None)


@events.subscribe("ticket.created")
def _classify_new_ticket(ticket_id: str, **_):
    from backoffice.platform.tasks.services import submit

    number = Ticket.objects.filter(pk=ticket_id).values_list("number", flat=True).first()
    submit(None, classify_ticket, ticket_id=ticket_id, _display_name=f"AI 工單分類 {number}")


@periodic(every_minutes_setting="aftersales.sla_check_minutes")
@shared_task(
    bind=True,
    base=TrackedTask,
    name="aftersales.flag_overdue",
    display_name="檢查逾時工單",
    non_reentrant=True,
)
def flag_overdue(self):
    return {"flagged": services.flag_overdue()}
