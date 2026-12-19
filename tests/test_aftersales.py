"""售後工單的 service：建立、AI 建議、審核、分派、核准、結案、範圍與版本。"""

from datetime import timedelta

import pytest
from django.http import Http404
from django.utils import timezone

from backoffice.domain.aftersales import selectors, services
from backoffice.domain.aftersales.models import AISuggestion, Ticket
from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.accounts.models import Department
from backoffice.foundation.core.exceptions import DomainError, InvalidTransition, StaleVersion
from backoffice.foundation.core.models import AuditLog
from backoffice.platform.ai.models import AICall
from backoffice.platform.notifications.models import Notification
from backoffice.platform.tasks.models import TaskRun

pytestmark = pytest.mark.django_db

S = Ticket.Status


def _portal_ticket(
    demo, shop, run_on_commit, *, body="M 號穿起來太緊，可以換大一號嗎？吊牌還在。", kind="exchange"
):
    return run_on_commit(
        services.create_ticket,
        demo["customer"],
        customer=shop["me"],
        order=shop["recent"],
        type=kind,
        subject="尺寸太小想換大一號",
        description=body,
        lines=[services.LineIn(shop["recent_line"], 1, exchange_note="L 號")],
    )


def test_portal_ticket_lands_in_intake_dept_and_gets_ai_suggestion(demo, shop, run_on_commit):
    ticket = _portal_ticket(demo, shop, run_on_commit)
    ticket.refresh_from_db()
    assert ticket.number.startswith("T-") and ticket.status == S.NEW
    assert ticket.department.code == "cs-1" and ticket.channel == "portal"
    ai = AISuggestion.objects.get(ticket=ticket)
    assert ai.status == "ready" and ai.type == "exchange" and ai.sub_reason == "size"
    assert ai.department.code == "cs-1" and 0 < ai.confidence <= 1
    run = TaskRun.objects.get(task_name="aftersales.classify_ticket")
    assert run.status == TaskRun.Status.SUCCEEDED and run.display_name == f"AI 工單分類 {ticket.number}"
    call = AICall.objects.get(target_id=str(ticket.pk))
    assert call.status == "ok" and call.model == "fake-rules-v1" and call.task_run_id == run.pk
    # AI 只給建議，不改工單本身
    assert ticket.sub_reason == "" and ticket.priority is None and not ticket.classified


def test_ai_input_is_masked_before_sending(demo, shop, run_on_commit, monkeypatch):
    from backoffice.platform.ai import clients

    seen = {}
    original = clients.FakeLLMClient.classify_ticket

    def spy(self, data):
        seen["body"] = data.body
        return original(self, data)

    monkeypatch.setattr(clients.FakeLLMClient, "classify_ticket", spy)
    _portal_ticket(demo, shop, run_on_commit, body="請打 0912-345-678 或寄到 a.b@example.com，我想換尺寸")
    assert "0912" not in seen["body"] and "example.com" not in seen["body"]
    assert "[電話]" in seen["body"] and "[Email]" in seen["body"]


def test_return_window_and_line_validation(demo, shop):
    with pytest.raises(DomainError, match="超過送達後 7 天"):
        services.create_ticket(
            demo["customer"],
            customer=shop["me"],
            order=shop["old"],
            type="return",
            subject="x",
            description="想退",
            lines=[],
        )
    with pytest.raises(DomainError, match="還沒送達"):
        services.create_ticket(
            demo["customer"],
            customer=shop["me"],
            order=shop["shipping"],
            type="return",
            subject="x",
            description="想退",
            lines=[],
        )
    with pytest.raises(DomainError, match="至少一個品項"):
        services.create_ticket(
            demo["customer"],
            customer=shop["me"],
            order=shop["recent"],
            type="return",
            subject="x",
            description="想退",
            lines=[],
        )
    with pytest.raises(DomainError, match="數量要在 1 到 2"):
        services.create_ticket(
            demo["customer"],
            customer=shop["me"],
            order=shop["recent"],
            type="return",
            subject="x",
            description="想退",
            lines=[services.LineIn(shop["recent_line"], 3)],
        )
    # 不是自己的訂單
    with pytest.raises(DomainError, match="不是這位客戶"):
        services.create_ticket(
            demo["customer"],
            customer=shop["me"],
            order=shop["others"],
            type="inquiry",
            subject="x",
            description="請問",
        )
    # 詢問不需要送達
    t = services.create_ticket(
        demo["customer"],
        customer=shop["me"],
        order=shop["shipping"],
        type="inquiry",
        subject="什麼時候到",
        description="請問什麼時候會送到？",
    )
    assert t.status == S.NEW


def test_portal_daily_limit(demo, shop, settings):
    from backoffice.platform.sysconfig.services import set_many

    set_many(demo["superadmin"], {"aftersales.portal_daily_limit": 1})
    services.create_ticket(
        demo["customer"], customer=shop["me"], type="inquiry", subject="a", description="請問"
    )
    with pytest.raises(DomainError, match="上限"):
        services.create_ticket(
            demo["customer"], customer=shop["me"], type="inquiry", subject="b", description="請問"
        )


def test_review_accept_modify_ignore(demo, shop, run_on_commit):
    agent = demo["agent"]
    t1 = _portal_ticket(demo, shop, run_on_commit)
    review = services.review_suggestion(agent, t1, decision="accept")
    t1.refresh_from_db()
    assert review.decision == "accept" and review.final == review.suggested
    assert t1.status == S.PENDING_ASSIGN and t1.classified and t1.sub_reason == "size" and t1.priority == 2
    assert AISuggestion.objects.get(ticket=t1).status == "reviewed"
    with pytest.raises(InvalidTransition):
        services.review_suggestion(agent, t1, decision="accept")

    t2 = _portal_ticket(demo, shop, run_on_commit)
    review = services.review_suggestion(agent, t2, decision="modify", final={"priority": 4})
    t2.refresh_from_db()
    assert review.final["priority"] == 4 and review.suggested["priority"] == 2 and t2.priority == 4
    # 急迫度改成緊急：SLA 重算
    assert t2.first_response_due - t2.created_at == timedelta(hours=1)

    t3 = _portal_ticket(demo, shop, run_on_commit)
    services.review_suggestion(agent, t3, decision="ignore")
    t3.refresh_from_db()
    assert t3.status == S.NEW and not t3.classified
    acc = selectors.ai_accuracy(agent)
    assert acc["reviewed_count"] == 2  # 忽略的不算
    priority = next(f for f in acc["fields"] if f["field"] == "priority")
    assert priority["accept_rate"] == 0.5 and priority["most_corrected"][0]["to"] == "4"


def test_department_scope_agent_cannot_see_other_group(demo, shop):
    cs2 = Department.objects.get(code="cs-2")
    t = services.create_ticket(
        demo["agent"],
        customer=shop["other"],
        order=shop["others"],
        type="complaint",
        subject="態度很差",
        description="客服態度很差",
    )
    assert selectors.tickets_for(demo["agent"]).filter(pk=t.pk).exists()  # 進件部門是客服一組
    services.update_classification(demo["agent"], t, department=str(cs2.pk))
    assert not selectors.tickets_for(demo["agent"]).filter(pk=t.pk).exists()
    assert selectors.tickets_for(demo["agent2"]).filter(pk=t.pk).exists()
    assert selectors.tickets_for(demo["cs-lead"]).filter(pk=t.pk).exists()  # 客服部與下層
    with pytest.raises(Http404):
        services.update_classification(demo["agent"], t, priority=3)  # 不在範圍內當作不存在


def test_assign_checks_assignee_scope_and_notifies(demo, shop):
    t = services.create_ticket(
        demo["agent"],
        customer=shop["other"],
        order=shop["others"],
        type="return",
        subject="想退",
        description="想退貨",
        lines=[services.LineIn(shop["other_line"], 1)],
    )
    with pytest.raises(DomainError, match="看不到這張工單"):
        services.assign(demo["cs-lead"], t, demo["agent2"])  # 客服二組看不到客服一組的單
    services.assign(demo["cs-lead"], t, demo["agent"])
    t.refresh_from_db()
    assert t.status == S.IN_PROGRESS and t.assignee == demo["agent"]
    assert Notification.objects.filter(recipient=demo["agent"], type="aftersales.assigned").exists()


def test_full_exchange_flow_until_approval(demo, shop, run_on_commit):
    agent, lead = demo["agent"], demo["cs-lead"]
    t = _portal_ticket(demo, shop, run_on_commit)
    services.review_suggestion(agent, t, decision="accept")
    services.assign(agent, t, agent)
    services.add_message(agent, t, body="收到，幫您確認 L 號庫存", visibility="public")
    t.refresh_from_db()
    assert t.first_responded_at is not None
    with pytest.raises(MissingPermission):
        services.approve(agent, t)  # 客服專員沒有核准權
    services.request_approval(agent, t)
    assert Notification.objects.filter(recipient=lead, type="aftersales.approval_requested").exists()
    services.approve(lead, t)
    t.refresh_from_db()
    assert t.status == S.APPROVED and t.decided_by == lead
    assert t.messages.filter(author_kind="system", visibility="public").exists()
    assert Notification.objects.filter(recipient=demo["customer"], type="aftersales.updated").exists()
    services.close(agent, t)
    t.refresh_from_db()
    assert t.status == S.CLOSED
    actions = list(AuditLog.objects.filter(target_id=str(t.pk)).values_list("action", flat=True))
    for expected in [
        "工單.建立",
        "AI 建議.全部採納",
        "工單.分派",
        "工單.送主管核准",
        "工單.核准",
        "工單.結案",
    ]:
        assert expected in actions


def test_request_info_and_customer_reply(demo, shop, run_on_commit):
    agent = demo["agent"]
    t = _portal_ticket(demo, shop, run_on_commit)
    services.assign(agent, t, agent)
    services.request_info(agent, t, reason="請提供吊牌照片")
    t.refresh_from_db()
    assert t.status == S.AWAITING_CUSTOMER and t.first_responded_at
    services.customer_reply(demo["customer"], t, body="照片在這裡")
    t.refresh_from_db()
    assert t.status == S.IN_PROGRESS
    assert Notification.objects.filter(recipient=agent, type="aftersales.customer_replied").exists()
    # 別的顧客不能回覆
    from backoffice.foundation.accounts.models import User

    stranger = User.objects.create_user(
        email="x@example.com", password="pw-123456789", name="x", kind="customer"
    )
    stranger.roles.set(demo["customer"].roles.all())
    with pytest.raises(MissingPermission):
        services.customer_reply(stranger, t, body="hi")


def test_reject_needs_reason_and_close_rules(demo, shop):
    lead = demo["cs-lead"]
    t = services.create_ticket(
        demo["agent"],
        customer=shop["other"],
        order=shop["others"],
        type="return",
        subject="想退",
        description="想退貨",
        lines=[services.LineIn(shop["other_line"], 1)],
    )
    services.assign(lead, t, demo["agent"])
    with pytest.raises(DomainError, match="理由"):
        services.reject(lead, t, reason=" ")
    with pytest.raises(InvalidTransition, match="先核准或駁回"):
        services.close(lead, t)
    services.reject(lead, t, reason="已超過鑑賞期")
    t.refresh_from_db()
    assert t.status == S.REJECTED and t.decision_reason == "已超過鑑賞期"
    with pytest.raises(InvalidTransition):
        services.approve(lead, t)
    # 詢問可以直接結案
    q = services.create_ticket(
        demo["agent"], customer=shop["other"], type="inquiry", subject="q", description="請問"
    )
    services.assign(lead, q, demo["agent"])
    services.close(lead, q)


def test_stale_version_is_rejected(demo, shop):
    t = services.create_ticket(
        demo["agent"], customer=shop["other"], type="inquiry", subject="q", description="請問"
    )
    v = Ticket.objects.get(pk=t.pk).version
    services.update_classification(demo["agent"], t, priority=1, expected_version=v)
    with pytest.raises(StaleVersion):
        services.update_classification(demo["agent"], t, priority=3, expected_version=v)


def test_flag_overdue_notifies_once(demo, shop):
    t = services.create_ticket(
        demo["agent"], customer=shop["other"], type="inquiry", subject="q", description="請問"
    )
    services.assign(demo["cs-lead"], t, demo["agent"])
    Ticket.objects.filter(pk=t.pk).update(first_response_due=timezone.now() - timedelta(minutes=5))
    assert services.flag_overdue() == 1
    assert services.flag_overdue() == 0
    assert Notification.objects.filter(type="aftersales.sla_breached", recipient=demo["agent"]).exists()
    assert Notification.objects.filter(type="aftersales.sla_breached", recipient=demo["cs-lead"]).exists()
    t.refresh_from_db()
    assert t.overdue


def test_ai_disabled_and_budget_cap(demo, shop, run_on_commit):
    from backoffice.platform.sysconfig.services import set_many

    set_many(demo["superadmin"], {"ai.daily_cost_cap_usd": "0"})
    t = _portal_ticket(demo, shop, run_on_commit)
    ai = AISuggestion.objects.get(ticket=t)
    assert ai.status == "unavailable" and "上限" in ai.error
    assert AICall.objects.filter(status="blocked").exists()
    assert Notification.objects.filter(recipient=demo["superadmin"], type="ai.budget_exceeded").exists()


def test_invalid_model_output_marks_failed(demo, shop, run_on_commit, monkeypatch):
    from backoffice.platform.ai import clients

    def broken(self, data):
        return clients.Completion(
            data={"type": "refund-me"},
            input_tokens=10,
            output_tokens=5,
            cost_usd=0.0,
            model=self.model,
            provider=self.provider,
        )

    monkeypatch.setattr(clients.FakeLLMClient, "classify_ticket", broken)
    t = _portal_ticket(demo, shop, run_on_commit)
    assert AISuggestion.objects.get(ticket=t).status == "failed"
    assert AICall.objects.filter(status="invalid").count() == 2  # 重試一次
    assert TaskRun.objects.get(task_name="aftersales.classify_ticket").status == "failed"
