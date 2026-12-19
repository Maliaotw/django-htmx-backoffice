"""售後工單 API：htmx 畫面和這裡都只是 services 的薄殼，權限、範圍、狀態規則都在 service。"""

from __future__ import annotations

import uuid

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from backoffice.domain.aftersales import selectors, services
from backoffice.domain.aftersales.models import (
    AISuggestion,
    Ticket,
    TicketAttachment,
    TicketEvent,
    TicketMessage,
)
from backoffice.domain.orders.models import Order, OrderLine
from backoffice.foundation.accounts.models import User

from ..common import IDEMPOTENCY_KEY, IF_MATCH, RefSerializer, expected_version, idempotent, with_etag
from ..pagination import Cursor
from .base import BaseViewSet

SORTS = {
    "created_at": "created_at",
    "updated_at": "updated_at",
    "priority": "priority",
    "resolve_due": "resolve_due",
}


def _uuid(value):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


# ---------- 序列化 ----------


class TicketLineOut(serializers.Serializer):
    order_line_id = serializers.UUIDField()
    product_name = serializers.CharField(source="order_line.product_name")
    quantity = serializers.IntegerField()
    reason = serializers.CharField()
    condition = serializers.CharField()


class SlaOut(serializers.Serializer):
    first_response_due = serializers.DateTimeField(allow_null=True)
    resolve_due = serializers.DateTimeField(allow_null=True)
    overdue = serializers.BooleanField()


class TicketOut(serializers.ModelSerializer):
    department = RefSerializer(allow_null=True)
    assignee = RefSerializer(allow_null=True)
    order_id = serializers.UUIDField(allow_null=True)
    customer_id = serializers.UUIDField()
    lines = TicketLineOut(many=True)
    sla = serializers.SerializerMethodField()
    ai_suggestion_status = serializers.SerializerMethodField()
    approval_requested = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = [
            "id",
            "number",
            "type",
            "sub_reason",
            "priority",
            "status",
            "subject",
            "description",
            "channel",
            "department",
            "assignee",
            "order_id",
            "customer_id",
            "lines",
            "sla",
            "ai_suggestion_status",
            "approval_requested",
            "created_at",
            "updated_at",
            "version",
        ]

    def get_sla(self, t) -> dict:
        return SlaOut(
            {"first_response_due": t.first_response_due, "resolve_due": t.resolve_due, "overdue": t.overdue}
        ).data

    def get_ai_suggestion_status(self, t) -> str:
        ai = getattr(t, "ai", None)
        return ai.status if ai else "none"

    def get_approval_requested(self, t) -> bool:
        return t.approval_requested_at is not None


class TicketLineIn(serializers.Serializer):
    order_line_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")
    condition = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")


class TicketCreateIn(serializers.Serializer):
    order_id = serializers.UUIDField()
    type = serializers.ChoiceField(choices=Ticket.Type.choices)
    subject = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    description = serializers.CharField(max_length=2000)
    lines = TicketLineIn(many=True, required=False, default=list)


class TicketPatchIn(serializers.Serializer):
    type = serializers.ChoiceField(choices=Ticket.Type.choices, required=False)
    sub_reason = serializers.ChoiceField(choices=Ticket.SubReason.choices, required=False)
    priority = serializers.IntegerField(min_value=1, max_value=4, required=False)
    department_id = serializers.UUIDField(required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("至少要改一個欄位")
        return attrs


class AssignIn(serializers.Serializer):
    assignee_id = serializers.UUIDField()
    note = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")


class ReasonIn(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")


class RequiredReasonIn(serializers.Serializer):
    reason = serializers.CharField(max_length=1000)


class AttachmentOut(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = TicketAttachment
        fields = ["id", "filename", "size_bytes", "content_type", "url"]

    def get_url(self, att) -> str:
        return f"/console/tickets/attachments/{att.pk}/"


class MessageOut(serializers.ModelSerializer):
    author = serializers.SerializerMethodField()
    attachments = AttachmentOut(many=True)

    class Meta:
        model = TicketMessage
        fields = ["id", "visibility", "author_kind", "author", "body", "attachments", "created_at"]

    def get_author(self, m) -> dict | None:
        return {"id": str(m.author_id), "name": m.author.name} if m.author_id else None


class MessageIn(serializers.Serializer):
    visibility = serializers.ChoiceField(choices=TicketMessage.Visibility.values)
    body = serializers.CharField(max_length=4000)
    attachment_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)


class EventOut(serializers.ModelSerializer):
    actor = serializers.SerializerMethodField()

    class Meta:
        model = TicketEvent
        fields = ["id", "kind", "from_status", "to_status", "actor", "channel", "note", "data", "created_at"]

    def get_actor(self, e) -> dict | None:
        return {"id": str(e.actor_id), "name": e.actor.name} if e.actor_id else None


class SuggestionOut(serializers.ModelSerializer):
    department_id = serializers.UUIDField(allow_null=True)
    rationale = serializers.CharField()

    class Meta:
        model = AISuggestion
        fields = [
            "status",
            "type",
            "sub_reason",
            "priority",
            "department_id",
            "rationale",
            "confidence",
            "model",
            "task_run_id",
            "generated_at",
            "error",
        ]


class ReviewFinalIn(serializers.Serializer):
    type = serializers.ChoiceField(choices=Ticket.Type.choices, required=False)
    sub_reason = serializers.ChoiceField(choices=Ticket.SubReason.choices, required=False)
    priority = serializers.IntegerField(min_value=1, max_value=4, required=False)
    department_id = serializers.UUIDField(required=False)


class ReviewIn(serializers.Serializer):
    decision = serializers.ChoiceField(choices=["accept", "modify", "ignore"])
    final = ReviewFinalIn(required=False)


# ---------- ViewSet ----------


class TicketViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    serializer_class = TicketOut
    lookup_url_kwarg = "ticket_id"
    api_tag = "aftersales"
    heavy_actions = ("ai_rerun",)
    required_perms = {
        "list": "aftersales.ticket.view",
        "create": "aftersales.ticket.create",
        "retrieve": "aftersales.ticket.view",
        "partial_update": "aftersales.ticket.edit",
        "assign": "aftersales.ticket.assign",
        "request_info": "aftersales.ticket.edit",
        "approve": "aftersales.ticket.approve",
        "reject": "aftersales.ticket.approve",
        "close": "aftersales.ticket.close",
        "messages": "aftersales.ticket.view",
        "create_message": "aftersales.ticket.reply",
        "attachments": "aftersales.ticket.reply",
        "events": "aftersales.ticket.view",
        "ai_suggestion": "aftersales.ticket.view",
        "ai_review": "aftersales.ticket.edit",
        "ai_rerun": "ai.classify.run",
    }

    def get_queryset(self):
        return selectors.tickets_for(self.request.user).prefetch_related("lines__order_line")

    def filter_list(self, qs):
        p = self.request.query_params
        if statuses := [s for s in p.getlist("status") if s in Ticket.Status.values]:
            qs = qs.filter(status__in=statuses)
        if types := [t for t in p.getlist("type") if t in Ticket.Type.values]:
            qs = qs.filter(type__in=types)
        if priorities := [int(x) for x in p.getlist("priority") if x in {"1", "2", "3", "4"}]:
            qs = qs.filter(priority__in=priorities)
        if assignee := _uuid(p.get("assignee_id")):
            qs = qs.filter(assignee_id=assignee)
        if p.get("overdue") in ("true", "1"):
            qs = qs.filter(selectors.overdue_condition())
        if q := p.get("q", "").strip()[:100]:
            qs = qs.filter(
                Q(number__icontains=q)
                | Q(subject__icontains=q)
                | Q(description__icontains=q)
                | Q(customer__name__icontains=q)
            )
        order = []
        for part in p.get("sort", "-created_at").split(","):
            key = part.strip().lstrip("-")
            if key in SORTS:
                order.append(("-" if part.strip().startswith("-") else "") + SORTS[key])
        return qs.order_by(*(order or ["-created_at"]))

    def _respond(self, ticket, status=200):
        ticket = self.get_queryset().get(pk=ticket.pk)
        return with_etag(Response(TicketOut(ticket).data, status=status), ticket.version)

    @extend_schema(
        summary="工單列表（套部門範圍）",
        operation_id="listTickets",
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("sort", str, description="例如 -priority,created_at"),
            OpenApiParameter("status", str, many=True, enum=Ticket.Status.values),
            OpenApiParameter("type", str, many=True, enum=Ticket.Type.values),
            OpenApiParameter("priority", int, many=True, enum=[1, 2, 3, 4]),
            OpenApiParameter("assignee_id", str),
            OpenApiParameter("overdue", bool),
        ],
    )
    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.filter_list(self.get_queryset()))
        return self.get_paginated_response(TicketOut(page, many=True).data)

    @extend_schema(
        summary="客服代建工單；建立後非同步跑 AI 分類",
        request=TicketCreateIn,
        responses={201: TicketOut},
        parameters=[IDEMPOTENCY_KEY],
        operation_id="createTicket",
    )
    def create(self, request):
        def compute():
            data = TicketCreateIn(data=request.data)
            data.is_valid(raise_exception=True)
            d = data.validated_data
            order = get_object_or_404(Order.objects.select_related("customer", "shipment"), pk=d["order_id"])
            lines = []
            for line in d["lines"]:
                ol = get_object_or_404(OrderLine, pk=line["order_line_id"])
                lines.append(services.LineIn(ol, line["quantity"], line["reason"], line["condition"]))
            ticket = services.create_ticket(
                request.user,
                customer=order.customer,
                order=order,
                type=d["type"],
                subject=d["subject"],
                description=d["description"],
                lines=lines,
            )
            response = self._respond(ticket, status=201)
            response["Location"] = f"/api/v1/tickets/{ticket.pk}"
            return response

        return idempotent(request, compute)

    @extend_schema(summary="單一工單（回 ETag）", operation_id="getTicket")
    def retrieve(self, request, *args, **kwargs):
        ticket = self.get_object()
        return with_etag(Response(TicketOut(ticket).data), ticket.version)

    @extend_schema(
        summary="修改分類欄位（類型、子原因、急迫度、負責部門）",
        request=TicketPatchIn,
        responses=TicketOut,
        parameters=[IF_MATCH],
        operation_id="updateTicket",
    )
    def partial_update(self, request, ticket_id=None):
        ticket = self.get_object()
        body = TicketPatchIn(data=request.data)
        body.is_valid(raise_exception=True)
        values = dict(body.validated_data)
        if "department_id" in values:
            values["department"] = str(values.pop("department_id"))
        services.update_classification(
            request.user, ticket, expected_version=expected_version(request), **values
        )
        return self._respond(ticket)

    @extend_schema(
        summary="分派",
        request=AssignIn,
        responses=TicketOut,
        parameters=[IF_MATCH],
        operation_id="assignTicket",
    )
    @action(detail=True, methods=["post"])
    def assign(self, request, ticket_id=None):
        ticket = self.get_object()
        body = AssignIn(data=request.data)
        body.is_valid(raise_exception=True)
        assignee = User.objects.filter(pk=body.validated_data["assignee_id"], kind=User.Kind.STAFF).first()
        if assignee is None:
            raise serializers.ValidationError({"assignee_id": ["找不到這位後台人員"]})
        services.assign(
            request.user,
            ticket,
            assignee,
            note=body.validated_data["note"],
            expected_version=expected_version(request),
        )
        return self._respond(ticket)

    @extend_schema(
        summary="轉「待顧客回覆」",
        request=ReasonIn,
        responses=TicketOut,
        parameters=[IF_MATCH],
        operation_id="requestTicketInfo",
    )
    @action(detail=True, methods=["post"], url_path="request-info")
    def request_info(self, request, ticket_id=None):
        ticket = self.get_object()
        body = ReasonIn(data=request.data)
        body.is_valid(raise_exception=True)
        services.request_info(
            request.user,
            ticket,
            reason=body.validated_data["reason"],
            expected_version=expected_version(request),
        )
        return self._respond(ticket)

    @extend_schema(
        summary="核准退換貨",
        request=None,
        responses=TicketOut,
        parameters=[IF_MATCH],
        operation_id="approveTicket",
    )
    @action(detail=True, methods=["post"])
    def approve(self, request, ticket_id=None):
        ticket = self.get_object()
        services.approve(request.user, ticket, expected_version=expected_version(request))
        return self._respond(ticket)

    @extend_schema(
        summary="駁回退換貨（要寫理由）",
        request=RequiredReasonIn,
        responses=TicketOut,
        parameters=[IF_MATCH],
        operation_id="rejectTicket",
    )
    @action(detail=True, methods=["post"])
    def reject(self, request, ticket_id=None):
        ticket = self.get_object()
        body = RequiredReasonIn(data=request.data)
        body.is_valid(raise_exception=True)
        services.reject(
            request.user,
            ticket,
            reason=body.validated_data["reason"],
            expected_version=expected_version(request),
        )
        return self._respond(ticket)

    @extend_schema(
        summary="結案",
        request=ReasonIn,
        responses=TicketOut,
        parameters=[IF_MATCH],
        operation_id="closeTicket",
    )
    @action(detail=True, methods=["post"])
    def close(self, request, ticket_id=None):
        ticket = self.get_object()
        body = ReasonIn(data=request.data)
        body.is_valid(raise_exception=True)
        services.close(
            request.user,
            ticket,
            note=body.validated_data["reason"],
            expected_version=expected_version(request),
        )
        return self._respond(ticket)

    @extend_schema(
        summary="訊息（顧客對話與內部備註以 visibility 區分；游標分頁）",
        responses=MessageOut(many=True),
        operation_id="listTicketMessages",
        parameters=[OpenApiParameter("cursor", str), OpenApiParameter("limit", int)],
    )
    @action(detail=True, methods=["get"], url_path="messages", pagination_class=Cursor)
    def messages(self, request, ticket_id=None):
        ticket = self.get_object()
        qs = ticket.messages.select_related("author").prefetch_related("attachments")
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(MessageOut(page, many=True).data)

    @extend_schema(
        summary="留言（public 回覆顧客、internal 內部備註）",
        request=MessageIn,
        responses={201: MessageOut},
        operation_id="createTicketMessage",
    )
    @messages.mapping.post
    def create_message(self, request, ticket_id=None):
        ticket = self.get_object()
        body = MessageIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        msg = services.add_message(
            request.user, ticket, body=d["body"], visibility=d["visibility"], attachments=d["attachment_ids"]
        )
        return Response(MessageOut(msg).data, status=201)

    @extend_schema(
        summary="上傳附件（multipart，單檔上限由系統設定）",
        request={"multipart/form-data": inline_serializer("AttachmentIn", {"file": serializers.FileField()})},
        responses={201: AttachmentOut},
        operation_id="uploadTicketAttachment",
    )
    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser])
    def attachments(self, request, ticket_id=None):
        ticket = self.get_object()
        upload = request.FILES.get("file")
        if upload is None:
            raise serializers.ValidationError({"file": ["請附上檔案"]})
        att = services.add_attachment(request.user, ticket, upload)
        return Response(AttachmentOut(att).data, status=201)

    @extend_schema(
        summary="狀態歷程（游標分頁）",
        responses=EventOut(many=True),
        operation_id="listTicketEvents",
        parameters=[OpenApiParameter("cursor", str), OpenApiParameter("limit", int)],
    )
    @action(detail=True, methods=["get"], pagination_class=Cursor)
    def events(self, request, ticket_id=None):
        ticket = self.get_object()
        page = self.paginate_queryset(ticket.events.select_related("actor"))
        return self.get_paginated_response(EventOut(page, many=True).data)

    @extend_schema(
        summary="AI 建議（還沒跑完時 status 是 pending）",
        responses=SuggestionOut,
        operation_id="getAiSuggestion",
    )
    @action(detail=True, methods=["get"], url_path="ai-suggestion")
    def ai_suggestion(self, request, ticket_id=None):
        ticket = self.get_object()
        suggestion = AISuggestion.objects.filter(ticket=ticket).first()
        if suggestion is None:
            return Response({"status": "none"})
        return Response(SuggestionOut(suggestion).data)

    @extend_schema(
        summary="採納、修改或忽略 AI 建議（寫進 AISuggestionReview）",
        request=ReviewIn,
        responses=TicketOut,
        operation_id="reviewAiSuggestion",
        parameters=[OpenApiParameter("If-Match", str, OpenApiParameter.HEADER, required=False)],
    )
    @action(detail=True, methods=["post"], url_path="ai-suggestion/review")
    def ai_review(self, request, ticket_id=None):
        ticket = self.get_object()
        body = ReviewIn(data=request.data)
        body.is_valid(raise_exception=True)
        final = dict(body.validated_data.get("final") or {})
        if "department_id" in final:
            final["department"] = str(final.pop("department_id"))
        services.review_suggestion(
            request.user,
            ticket,
            decision=body.validated_data["decision"],
            final=final,
            expected_version=expected_version(request, required=False),
        )
        return self._respond(ticket)

    @extend_schema(
        summary="重跑 AI 分類（回 202 與任務）",
        request=None,
        operation_id="rerunAiSuggestion",
        responses={
            202: inline_serializer(
                "Accepted",
                {
                    "task_id": serializers.UUIDField(),
                    "status": serializers.CharField(),
                    "kind": serializers.CharField(),
                    "links": serializers.DictField(),
                },
            )
        },
    )
    @action(detail=True, methods=["post"], url_path="ai-suggestion/rerun")
    def ai_rerun(self, request, ticket_id=None):
        ticket = self.get_object()
        run = services.request_rerun(request.user, ticket)
        response = Response(
            {
                "task_id": run.pk,
                "status": run.status,
                "kind": run.task_name,
                "links": {"self": f"/api/v1/tasks/{run.pk}"},
            },
            status=202,
        )
        response["Location"] = f"/api/v1/tasks/{run.pk}"
        return response


class AccuracyView(mixins.ListModelMixin, BaseViewSet):
    required_perms = {"list": "ai.report.view"}
    api_tag = "ai"
    pagination_class = None

    @extend_schema(
        summary="AI 分類準確率",
        operation_id="getAiAccuracy",
        parameters=[OpenApiParameter("days", int, description="只算最近 N 天的審核")],
        responses=inline_serializer(
            "AIAccuracy",
            {
                "reviewed_count": serializers.IntegerField(),
                "fully_accepted_rate": serializers.FloatField(allow_null=True),
                "fields": serializers.ListField(child=serializers.DictField()),
                "confidence_buckets": serializers.ListField(child=serializers.DictField()),
            },
        ),
    )
    def list(self, request):
        try:
            days = int(request.query_params.get("days", "0")) or None
        except ValueError:
            days = None
        return Response(selectors.ai_accuracy(request.user, days=days))


__all__ = ["AccuracyView", "TicketViewSet", "timezone"]
