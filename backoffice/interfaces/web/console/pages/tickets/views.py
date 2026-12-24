"""售後工單：收件匣與工單處理頁（整個作品集最重要的一頁）。

view 只呼叫 aftersales 的 selectors 和 services；權限、部門範圍、狀態規則都在 service。
處理頁的每個動作都只換 #workbench 這一塊，並用 HX-Trigger 跳 Toast。
"""

from __future__ import annotations

import json

from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, render
from django.views import View
from django.views.generic import TemplateView

from backoffice.domain.aftersales import selectors, services
from backoffice.domain.aftersales.models import AISuggestion, Ticket, TicketAttachment, TicketMessage
from backoffice.domain.catalog.models import SKU
from backoffice.domain.customers.selectors import masked_contact
from backoffice.domain.inventory import selectors as inventory_selectors
from backoffice.domain.inventory import services as inventory
from backoffice.domain.inventory.models import ReturnReceipt
from backoffice.domain.orders.models import Order
from backoffice.domain.orders.selectors import orders as order_qs
from backoffice.foundation.accounts.access import RequiredPermMixin
from backoffice.foundation.accounts.models import Department, User
from backoffice.foundation.accounts.permissions import has_perm, scope_for
from backoffice.foundation.core.exceptions import DomainError, StaleVersion
from backoffice.foundation.core.registry import MenuItem
from backoffice.interfaces.web.shared.htmx import (
    BatchActionView,
    Filter,
    HtmxListView,
    ModalFormView,
    done,
    no_content,
    toast,
    trigger,
)
from backoffice.platform.ai import gateway
from backoffice.platform.ai.schemas import ConversationTurn, ReplyDraftInput
from backoffice.platform.sysconfig.services import get as setting

from .forms import ReasonForm, TicketCreateForm

SCOPE_LABELS = {"own_dept": "本部門", "dept_tree": "本部門與下層", "all": "全部"}
PRIORITIES = [(str(k), v) for k, v in Ticket.PRIORITY_LABELS.items()]


def _scope_label(user) -> str:
    label = SCOPE_LABELS.get(scope_for(user, "aftersales.ticket.view"), "")
    if user.department and label != "全部":
        return f"{user.department.name}（{label}）"
    return label


class TicketInboxView(HtmxListView):
    required_perm = "aftersales.ticket.view"
    menu = MenuItem("售後", "工單收件匣", icon="inbox", order=10)
    template_name = "console/tickets/list.html"
    search_fields = ("number", "subject", "description", "customer__name")
    sort_fields = {
        "created_at": "created_at",
        "priority": "priority",
        "resolve_due": "resolve_due",
        "updated_at": "updated_at",
    }
    default_sort = "-created_at"
    changed_event = "tickets:changed"
    filters = (
        Filter("type", "類型", Ticket.Type.choices),
        Filter("priority", "急迫度", PRIORITIES, coerce=int),
        Filter(
            "status",
            "狀態",
            [
                c
                for c in Ticket.Status.choices
                if c[0] not in ("awaiting_receipt", "inspected", "awaiting_refund")
            ],
        ),
    )

    def current_tab(self) -> str:
        tabs = selectors.inbox_tabs(self.request.user)
        tab = self.request.GET.get("tab")
        if tab in tabs:
            return tab
        return "mine" if not has_perm(self.request.user, "aftersales.ticket.approve") else "all"

    def get_queryset(self):
        user = self.request.user
        cond = selectors.INBOX_TABS[self.current_tab()][1](user)
        return selectors.tickets_for(user).filter(cond)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        counts = selectors.tab_counts(user)
        ctx.update(
            tab=self.current_tab(),
            tabs=[(k, selectors.INBOX_TABS[k][0], counts[k]) for k in selectors.inbox_tabs(user)],
            scope_label=_scope_label(user),
            can_assign=has_perm(user, "aftersales.ticket.assign"),
            can_edit=has_perm(user, "aftersales.ticket.edit"),
            assignees=selectors.assignable_users(user) if has_perm(user, "aftersales.ticket.assign") else [],
            min_confidence=int(setting("ai.min_confidence")) / 100,
            types=Ticket.Type.choices,
            priorities_map=list(Ticket.PRIORITY_LABELS.items()),
        )
        return ctx


class TicketBatchView(BatchActionView):
    """批次：指派給某人、採用所選工單的 AI 建議。每張各自走 service，失敗的列出原因。"""

    required_perm = "aftersales.ticket.view"
    actions = {"assign": "指派", "adopt_ai": "採用 AI 建議"}
    changed_events = ("tickets:changed",)

    def get_queryset(self, ids):
        return selectors.tickets_for(self.request.user).filter(pk__in=ids)

    def perform(self, action, objects):
        user = self.request.user
        if action == "assign":
            assignee = User.objects.filter(pk=self.request.POST.get("assignee"), kind=User.Kind.STAFF).first()
            if assignee is None:
                return {"ok": 0, "failed": [("全部", "請先選要指派給誰")]}
            return services.batch_assign(user, objects, assignee)
        ok, failed = 0, []
        for ticket in objects:
            try:
                services.review_suggestion(user, ticket, decision="accept")
                ok += 1
            except DomainError as exc:
                failed.append((ticket.number, str(exc)))
        return {"ok": ok, "failed": failed}


def _ticket_or_404(user, number) -> Ticket:
    ticket = selectors.tickets_for(user).filter(number=number).first()
    if ticket is None:
        raise Http404
    return ticket


def workbench_context(request, ticket: Ticket) -> dict:
    user = request.user
    ticket = selectors.tickets_for(user).prefetch_related("lines__order_line").get(pk=ticket.pk)
    suggestion = AISuggestion.objects.filter(ticket=ticket).select_related("department").first()
    depts = list(Department.objects.filter(code__in=["cs-1", "cs-2"]))
    if ticket.department and ticket.department not in depts:
        depts.insert(0, ticket.department)
    customer = ticket.customer
    recent_orders = order_qs().filter(customer=customer)[:5]
    min_conf = int(setting("ai.min_confidence")) / 100
    show_ai = suggestion is not None and (
        suggestion.status != AISuggestion.Status.READY or (suggestion.confidence or 0) >= min_conf
    )
    can = {
        code.split(".")[-1]: has_perm(user, code)
        for code in (
            "aftersales.ticket.edit",
            "aftersales.ticket.assign",
            "aftersales.ticket.approve",
            "aftersales.ticket.close",
            "aftersales.ticket.reply",
            "ai.classify.run",
        )
    }
    can["rerun"] = can.pop("run")
    can["ai_draft"] = can["reply"] and has_perm(user, "ai.reply_draft.run") and bool(setting("ai.enabled"))
    S = Ticket.Status
    return {
        "ticket": ticket,
        "ai": suggestion if show_ai else None,
        "ai_hidden": suggestion is not None and not show_ai,
        "ai_fields": _ai_fields(ticket, suggestion, depts) if suggestion else [],
        "timeline": selectors.timeline(ticket),
        "types": Ticket.Type.choices,
        "statuses": Ticket.Status.choices,
        "sub_reasons": Ticket.SubReason.choices,
        "priorities": PRIORITIES,
        "departments": depts,
        "assignees": selectors.assignable_users(user, ticket) if can["assign"] else [],
        "customer": customer,
        "contact": masked_contact(customer),
        "recent_orders": recent_orders,
        "past_tickets": Ticket.objects.filter(customer=customer).exclude(pk=ticket.pk).count(),
        "can": can,
        "can_request_info": can["edit"] and ticket.status == S.IN_PROGRESS,
        "can_request_approval": can["edit"]
        and ticket.needs_decision
        and ticket.status in (S.IN_PROGRESS, S.AWAITING_CUSTOMER)
        and not ticket.approval_requested_at,
        "can_decide": can["approve"]
        and ticket.needs_decision
        and ticket.status in (S.IN_PROGRESS, S.AWAITING_CUSTOMER),
        "can_close": can["close"]
        and (
            ticket.status in (S.APPROVED, S.REJECTED, S.INSPECTED)
            or (
                not ticket.needs_decision
                and ticket.status in (S.PENDING_ASSIGN, S.IN_PROGRESS, S.AWAITING_CUSTOMER)
            )
        ),
        "refund_amount": ticket.refund_amount,
        "approval_threshold": int(setting("aftersales.approval_threshold")),
        **_flow_context(user, ticket, can),
    }


FLOW_STEPS = {
    Ticket.Type.RETURN: ["核准", "等顧客寄回", "倉庫驗收", "退款", "結案"],
    Ticket.Type.EXCHANGE: ["核准", "等顧客寄回（新品已預留）", "倉庫驗收", "新品出貨", "結案"],
}


def _flow_step(ticket: Ticket) -> int:
    S = Ticket.Status
    if ticket.status == S.CLOSED:
        return 5 if ticket.return_receipt_number else 0
    return {S.APPROVED: 1, S.AWAITING_RECEIPT: 2, S.INSPECTED: 3, S.AWAITING_REFUND: 3}.get(ticket.status, 0)


def _exchange_options(ticket: Ticket):
    """換貨工單每個品項可以換成的同商品規格，附出貨倉的可用量。"""
    warehouse = inventory_selectors.fulfilment_warehouse(
        ticket.order.customer.city if ticket.order_id else ""
    )
    rows = []
    for line in ticket.lines.all():
        sku = line.order_line.sku
        siblings = SKU.objects.filter(product_id=sku.product_id, status=SKU.Status.ACTIVE).order_by("code")
        options = [
            {
                "sku": s,
                "available": inventory.available(s, warehouse) if warehouse else 0,
                "selected": s.pk == (line.exchange_sku_id or sku.pk),
            }
            for s in siblings
        ]
        rows.append({"line": line, "options": options})
    return rows


def _flow_context(user, ticket: Ticket, can: dict) -> dict:
    S = Ticket.Status
    is_exchange = ticket.type == Ticket.Type.EXCHANGE
    refund = ticket.refund
    refund_pending = bool(refund and refund.status == "pending_approval")
    receipt = (
        ReturnReceipt.objects.filter(number=ticket.return_receipt_number).select_related("warehouse").first()
        if ticket.return_receipt_number
        else None
    )
    show = ticket.type in FLOW_STEPS and (
        ticket.status in (S.APPROVED, S.AWAITING_RECEIPT, S.INSPECTED, S.AWAITING_REFUND)
        or bool(ticket.return_receipt_number or ticket.flow_note)
    )
    return {
        "flow": show,
        "flow_steps": FLOW_STEPS.get(ticket.type, []),
        "flow_step": _flow_step(ticket),
        "receipt": receipt,
        "can_see_receipt": has_perm(user, "inventory.return.inspect"),
        "refund": refund,
        "refund_pending": refund_pending,
        "exchange_rows": _exchange_options(ticket) if is_exchange and ticket.is_open else [],
        "can_pick_exchange": is_exchange and can["edit"] and ticket.is_open,
        "can_refund": has_perm(user, "orders.refund.create")
        and ticket.status == S.AWAITING_REFUND
        and not refund_pending,
        "can_decide_refund": can["approve"] and ticket.status == S.AWAITING_REFUND and refund_pending,
        "can_close_with_note": can["close"]
        and ticket.status in (S.AWAITING_RECEIPT, S.AWAITING_REFUND)
        and not refund_pending,
    }


def _ai_fields(ticket, suggestion, depts):
    labels = {
        "type": dict(Ticket.Type.choices),
        "sub_reason": dict(Ticket.SubReason.choices),
        "priority": Ticket.PRIORITY_LABELS,
        "department": {str(d.pk): d.name for d in depts},
    }
    current = {
        "type": ticket.type,
        "sub_reason": ticket.sub_reason,
        "priority": ticket.priority,
        "department": str(ticket.department_id) if ticket.department_id else None,
    }
    out = []
    for field, label in (
        ("type", "類型"),
        ("sub_reason", "子原因"),
        ("priority", "急迫度"),
        ("department", "負責部門"),
    ):
        value = suggestion.values()[field]
        now = current[field]
        out.append(
            {
                "name": field,
                "label": label,
                "value": value,
                "display": labels[field].get(value, value) if value not in (None, "") else "—",
                "current": now,
                # 欄位還沒填時寫「未設定」，不要讓人以為被改成別的值
                "current_display": labels[field].get(now, now) if now not in (None, "") else "未設定",
                "same": str(value) == str(now),
            }
        )
    return out


def render_workbench(request, ticket, message: str = "", level: str = "success", status: int = 200):
    response = render(
        request, "console/tickets/_workbench.html", workbench_context(request, ticket), status=status
    )
    events = {"tickets:changed": {}}
    if message:
        events["toast"] = toast(message, level)
    return trigger(response, events)


class TicketDetailView(RequiredPermMixin, TemplateView):
    required_perm = "aftersales.ticket.view"
    template_name = "console/tickets/detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(workbench_context(self.request, _ticket_or_404(self.request.user, self.kwargs["number"])))
        return ctx


class WorkbenchPartView(RequiredPermMixin, View):
    """GET：重抓工作台（AI 建議產生中時每 2 秒輪詢）。"""

    required_perm = "aftersales.ticket.view"

    def get(self, request, number):
        ticket = _ticket_or_404(request.user, number)
        response = render_workbench(request, ticket)
        suggestion = AISuggestion.objects.filter(ticket=ticket).first()
        if request.GET.get("poll") and not (suggestion and suggestion.status == AISuggestion.Status.PENDING):
            response.status_code = 286 if request.headers.get("HX-Target") == "ai-poll" else 200
        return response


class _ActionView(RequiredPermMixin, View):
    """處理頁上的一個動作：成功回新的工作台加 Toast；版本過期就重新載入工作台並提示。"""

    success = "已更新"

    def act(self, request, ticket, version):
        raise NotImplementedError

    def post(self, request, number):
        ticket = _ticket_or_404(request.user, number)
        raw = request.POST.get("version", "")
        version = int(raw) if raw.isdigit() else None
        try:
            message = self.act(request, ticket, version) or self.success
        except StaleVersion as exc:
            return render_workbench(request, ticket, f"{exc}（已重新載入最新內容）", "warning")
        return render_workbench(request, ticket, message)


class ClassifyView(_ActionView):
    required_perm = "aftersales.ticket.edit"

    def act(self, request, ticket, version):
        values = {
            k: request.POST[k] for k in ("type", "sub_reason", "priority", "department") if k in request.POST
        }
        services.update_classification(request.user, ticket, expected_version=version, **values)
        return "已儲存分類"


class AssignView(_ActionView):
    required_perm = "aftersales.ticket.assign"

    def act(self, request, ticket, version):
        assignee = get_object_or_404(User, pk=request.POST.get("assignee"), kind=User.Kind.STAFF)
        services.assign(request.user, ticket, assignee, expected_version=version)
        return f"已指派給 {assignee.name}"


class AIReviewView(_ActionView):
    required_perm = "aftersales.ticket.edit"

    def act(self, request, ticket, version):
        decision = request.POST.get("decision", "")
        if decision == "pick":
            suggestion = AISuggestion.objects.get(ticket=ticket)
            # 沒勾的欄位維持工單目前的值（畫面左邊），不是 AI 的值
            current = {
                "type": ticket.type,
                "sub_reason": ticket.sub_reason,
                "priority": ticket.priority,
                "department": str(ticket.department_id) if ticket.department_id else None,
            }
            final = {}
            for field, value in suggestion.values().items():
                final[field] = value if request.POST.get(f"take_{field}") else current.get(field)
            decision = (
                "accept" if all(request.POST.get(f"take_{f}") for f in suggestion.values()) else "modify"
            )
            services.review_suggestion(
                request.user, ticket, decision=decision, final=final, expected_version=version
            )
        else:
            services.review_suggestion(request.user, ticket, decision=decision, expected_version=version)
        return {"accept": "已採用 AI 建議", "modify": "已依你的修改採用", "ignore": "已忽略 AI 建議"}[
            decision
        ]


class AIRerunView(_ActionView):
    required_perm = "ai.classify.run"

    def act(self, request, ticket, version):
        services.request_rerun(request.user, ticket)
        return "已排入 AI 重新分類，完成後會自動更新"


class RequestApprovalView(_ActionView):
    required_perm = "aftersales.ticket.edit"

    def act(self, request, ticket, version):
        services.request_approval(
            request.user, ticket, note=request.POST.get("note", ""), expected_version=version
        )
        return "已送主管核准"


class ApproveView(_ActionView):
    required_perm = "aftersales.ticket.approve"

    def act(self, request, ticket, version):
        services.approve(request.user, ticket, expected_version=version)
        return "已核准，已通知顧客"


class CloseView(_ActionView):
    required_perm = "aftersales.ticket.close"

    def act(self, request, ticket, version):
        services.close(request.user, ticket, expected_version=version)
        return "已結案"


class ExchangeSkuView(_ActionView):
    required_perm = "aftersales.ticket.edit"

    def act(self, request, ticket, version):
        line = get_object_or_404(ticket.lines.select_related("order_line__sku"), pk=request.POST.get("line"))
        raw = request.POST.get("sku", "")
        sku = get_object_or_404(SKU, pk=raw) if raw else None
        services.set_exchange_sku(request.user, ticket, line, sku)
        chosen = sku or line.order_line.sku
        return f"換貨品項改成 {chosen.code}"


class RefundView(_ActionView):
    required_perm = "orders.refund.create"

    def act(self, request, ticket, version):
        ticket = services.request_refund(request.user, ticket, expected_version=version)
        if ticket.status == Ticket.Status.CLOSED:
            return f"已退款 {ticket.refund.amount:,.0f} 元，工單已結案"
        return f"退款 {ticket.refund.amount:,.0f} 元超過門檻，已送主管核准"


class RefundApproveView(_ActionView):
    required_perm = "aftersales.ticket.approve"

    def act(self, request, ticket, version):
        ticket = services.decide_refund(request.user, ticket, approve=True, expected_version=version)
        return f"已核准退款 {ticket.refund.amount:,.0f} 元，工單已結案"


class ReplyView(_ActionView):
    required_perm = "aftersales.ticket.reply"

    def act(self, request, ticket, version):
        visibility = request.POST.get("visibility", "public")
        with transaction.atomic():
            attachments = [
                services.add_attachment(request.user, ticket, f) for f in request.FILES.getlist("files")[:5]
            ]
            services.add_message(
                request.user,
                ticket,
                body=request.POST.get("body", ""),
                visibility=visibility,
                attachments=attachments,
            )
        return "已送出回覆" if visibility == "public" else "已加內部備註"


class _ReasonModalView(RequiredPermMixin, View):
    """要寫原因的動作（駁回、請顧客補資料）：先開 Modal，送出後關 Modal 並換掉工作台。"""

    title = ""
    submit_label = "送出"
    required = True
    label = "原因"
    help_text = ""

    def form(self, data=None):
        return ReasonForm(data, required=self.required, label=self.label, help_text=self.help_text)

    def get(self, request, number):
        ticket = _ticket_or_404(request.user, number)
        return render(
            request,
            "console/tickets/_reason_modal.html",
            {
                "form": self.form(),
                "title": self.title,
                "submit_label": self.submit_label,
                "ticket": ticket,
                "action": request.path,
            },
        )

    def post(self, request, number):
        ticket = _ticket_or_404(request.user, number)
        form = self.form(request.POST)
        if not form.is_valid():
            return render(
                request,
                "console/tickets/_reason_modal.html",
                {
                    "form": form,
                    "title": self.title,
                    "submit_label": self.submit_label,
                    "ticket": ticket,
                    "action": request.path,
                },
                status=422,
            )
        message = self.act(request, ticket, form.cleaned_data["reason"])
        response = render_workbench(request, ticket, message)
        response["HX-Retarget"] = "#workbench"
        response["HX-Reswap"] = "outerHTML"
        return trigger(response, {"modal:close": {}})


class RejectView(_ReasonModalView):
    required_perm = "aftersales.ticket.approve"
    title = "駁回退換貨"
    submit_label = "駁回"
    label = "駁回理由（會讓顧客看到）"

    def act(self, request, ticket, reason):
        services.reject(request.user, ticket, reason=reason)
        return "已駁回，已通知顧客"


class RequestInfoView(_ReasonModalView):
    required_perm = "aftersales.ticket.edit"
    title = "請顧客補充資料"
    submit_label = "送出並轉待顧客回覆"
    label = "要請顧客提供什麼（會寄給顧客）"

    def act(self, request, ticket, reason):
        services.request_info(request.user, ticket, reason=reason)
        return "已請顧客補充資料"


class RefundRejectView(_ReasonModalView):
    required_perm = "aftersales.ticket.approve"
    title = "退回這筆退款"
    submit_label = "退回"
    label = "退回原因（只有同事看得到）"
    help_text = "退回後工單維持待退款，客服可以和顧客確認後重新申請，或寫原因結案。"

    def act(self, request, ticket, reason):
        services.decide_refund(request.user, ticket, approve=False, reason=reason)
        return "已退回退款，已通知負責的客服"


class CloseWithNoteView(_ReasonModalView):
    required_perm = "aftersales.ticket.close"
    title = "提前結案"
    submit_label = "結案"
    label = "結案原因"
    help_text = "退換貨還在進行中（例如顧客一直沒寄回）。結案後還沒收貨的退貨入庫單會一起取消。"

    def act(self, request, ticket, reason):
        services.close(request.user, ticket, note=reason)
        return "已結案"


class TicketCreateView(ModalFormView):
    """客服代建工單（電話客訴等）。從訂單頁開啟。"""

    required_perm = "aftersales.ticket.create"
    form_class = TicketCreateForm
    title = "建立工單"
    submit_label = "建立"

    def get_object(self):
        number = self.request.GET.get("order") or self.request.POST.get("order")
        return get_object_or_404(
            Order.objects.select_related("customer").prefetch_related("lines"), number=number
        )

    def get_form_kwargs(self):
        return {"order": self.object}

    def render_form(self, form, status=200):
        response = super().render_form(form, status)
        return response

    def form_valid(self, form):
        d = form.cleaned_data
        lines = [services.LineIn(line, 1) for line in self.object.lines.filter(pk__in=d["lines"])]
        self.created = services.create_ticket(
            self.request.user,
            customer=self.object.customer,
            order=self.object,
            type=d["type"],
            subject=d["subject"],
            description=d["description"],
            lines=lines,
        )

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = self.get_form(request.POST)
        if form.is_valid():
            try:
                self.form_valid(form)
            except DomainError as exc:
                form.add_error(None, str(exc))
            else:
                response = no_content()
                response["HX-Redirect"] = f"/console/tickets/{self.created.number}/"
                return response
        return self.render_form(form, status=422)


class AttachmentView(RequiredPermMixin, View):
    """附件下載：要能看這張工單（部門範圍）才拿得到，不走公開的 media 網址。"""

    required_perm = "aftersales.ticket.view"

    def get(self, request, pk):
        att = get_object_or_404(TicketAttachment, pk=pk)
        if not selectors.tickets_for(request.user).filter(pk=att.ticket_id).exists():
            raise Http404
        return FileResponse(
            att.file.open("rb"), as_attachment=False, filename=att.filename, content_type=att.content_type
        )


__all__ = ["done", "toast"]


# ── AI 回覆草稿（SSE 串流）────────────────────────────


def reply_draft_input(ticket: Ticket, user) -> ReplyDraftInput:
    """送給模型的內容：顧客的描述與最近的公開對話（內部備註不送，草稿才不會把內部討論寫給顧客）。

    不送顧客姓名；電話、Email 由 gateway 再遮罩一次。
    """
    public = ticket.messages.filter(visibility=TicketMessage.Visibility.PUBLIC).order_by("-created_at")[:8]
    turns = [
        ConversationTurn(role="customer" if m.author_kind == "customer" else "staff", text=m.body[:2000])
        for m in reversed(list(public))
        if m.author_kind in ("customer", "staff")
    ]
    return ReplyDraftInput.model_validate(
        {
            "subject": ticket.subject,
            "body": ticket.description,
            "ticket_type": ticket.type or None,
            "sub_reason": ticket.sub_reason or None,
            "order_summary": f"訂單 {ticket.order.number}" if ticket.order_id else "",
            "conversation": turns,
            "staff_name": (user.name or "")[:40],
        }
    )


def _sse(events):
    for event in events:
        yield f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


class ReplyDraftView(RequiredPermMixin, View):
    """按「AI 草稿」：用 SSE 一段一段把草稿送到輸入框。只產生文字，不送出、不改工單。"""

    required_perm = "ai.reply_draft.run"

    def post(self, request, number):
        ticket = _ticket_or_404(request.user, number)
        if not has_perm(request.user, "aftersales.ticket.reply"):
            return JsonResponse({"message": "你沒有回覆這張工單的權限"}, status=403)
        if ticket.status == Ticket.Status.CLOSED:
            return JsonResponse({"message": "工單已結案，不能再回覆"}, status=409)
        try:
            events = gateway.open_reply_draft(
                reply_draft_input(ticket, request.user),
                user=request.user,
                target_type="aftersales.ticket",
                target_id=str(ticket.pk),
            )
        except gateway.AIBusy as exc:
            return JsonResponse({"message": str(exc)}, status=429)
        except gateway.AIUnavailable as exc:
            return JsonResponse({"message": f"{exc}，請自己回覆"}, status=503)
        response = StreamingHttpResponse(_sse(events), content_type="text/event-stream; charset=utf-8")
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"  # 叫前面的反向代理不要先收齊再送
        return response
