"""前台 API：給顧客自己的 App 或網頁用。登入是顧客的 session（前台登入後同網域呼叫），資料範圍是本人。

和後台 API 分開：只收顧客帳號（staff 帳號呼叫會 403），權限碼是 portal.order.view、portal.ticket.create。
"""

from typing import cast

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from backoffice.domain.aftersales import selectors as tickets
from backoffice.domain.aftersales import services as aftersales
from backoffice.domain.aftersales.models import Ticket
from backoffice.domain.customers.selectors import for_user_account
from backoffice.domain.orders import selectors as orders
from backoffice.domain.orders.models import Order

from ..pagination import Cursor
from .base import BaseViewSet, cleaned


def _customer(request):
    customer = for_user_account(request.user)
    if customer is None:
        raise NotFound("這個帳號還沒有客戶資料")
    return customer


class PortalLineOut(serializers.Serializer):
    sku_code = serializers.CharField()
    product_name = serializers.CharField()
    options = serializers.DictField()
    quantity = serializers.IntegerField()
    unit_price = serializers.DecimalField(max_digits=10, decimal_places=0)
    line_total = serializers.DecimalField(max_digits=12, decimal_places=0)


class PortalShipmentOut(serializers.Serializer):
    carrier = serializers.CharField()
    tracking_no = serializers.CharField()
    status = serializers.CharField(source="get_status_display")
    delivered_at = serializers.DateTimeField(allow_null=True)


class PortalOrderOut(serializers.ModelSerializer):
    status = serializers.ChoiceField(choices=Order.Status.choices)
    status_label = serializers.CharField(source="get_status_display")
    total = serializers.DecimalField(max_digits=12, decimal_places=0)
    lines = PortalLineOut(many=True)
    shipment = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = ["number", "status", "status_label", "placed_at", "shipped_at", "total", "lines", "shipment"]

    def get_shipment(self, obj) -> dict | None:
        shipment = getattr(obj, "shipment", None)
        return cast(dict, PortalShipmentOut(shipment).data) if shipment else None


class PortalOrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    feature = "portal_api"
    audience = "portal"
    serializer_class = PortalOrderOut
    lookup_field = "number"
    lookup_url_kwarg = "order_number"
    lookup_value_regex = "O-[A-Z0-9-]+"
    required_perms = {"list": "portal.order.view", "retrieve": "portal.order.view"}
    pagination_class = Cursor
    api_tag = "portal"

    def get_queryset(self):
        return orders.for_customer(_customer(self.request)).order_by("-placed_at")

    @extend_schema(summary="我的訂單", operation_id="listMyOrders")
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="我的一張訂單（品項與物流）", operation_id="getMyOrder")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)


class PortalMessageOut(serializers.Serializer):
    author = serializers.SerializerMethodField()
    body = serializers.CharField()
    created_at = serializers.DateTimeField()

    def get_author(self, obj) -> str:
        return "我" if obj.author_kind == "customer" else "客服"


class PortalTicketOut(serializers.ModelSerializer):
    type = serializers.ChoiceField(choices=Ticket.Type.choices)
    status = serializers.ChoiceField(choices=Ticket.Status.choices)
    status_label = serializers.CharField(source="get_status_display")
    order = serializers.CharField(source="order.number", allow_null=True, default=None)
    messages = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = ["number", "type", "status", "status_label", "subject", "order", "created_at", "messages"]

    def get_messages(self, obj) -> list[dict]:
        return cast(
            list[dict], PortalMessageOut(tickets.public_timeline(obj).order_by("created_at"), many=True).data
        )


class PortalLineIn(serializers.Serializer):
    sku_code = serializers.CharField()
    quantity = serializers.IntegerField(min_value=1)
    condition = serializers.CharField(required=False, allow_blank=True, default="")
    exchange_note = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="換貨想換成什麼"
    )


class PortalTicketIn(serializers.Serializer):
    type = serializers.ChoiceField(
        choices=[("return", "退貨"), ("exchange", "換貨"), ("complaint", "客訴"), ("inquiry", "詢問")]
    )
    subject = serializers.CharField(max_length=120)
    description = serializers.CharField()
    order = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="訂單編號；退換貨必填"
    )
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    lines = PortalLineIn(many=True, required=False, default=list)


class PortalReplyIn(serializers.Serializer):
    body = serializers.CharField()


class PortalTicketViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    feature = "portal_api"
    audience = "portal"
    serializer_class = PortalTicketOut
    lookup_field = "number"
    lookup_url_kwarg = "ticket_number"
    lookup_value_regex = "T-[A-Z0-9-]+"
    required_perms = {
        "list": "portal.ticket.create",
        "retrieve": "portal.ticket.create",
        "create": "portal.ticket.create",
        "messages": "portal.ticket.create",
    }
    pagination_class = Cursor
    api_tag = "portal"

    def get_queryset(self):
        return tickets.for_customer(_customer(self.request)).order_by("-created_at")

    @extend_schema(summary="我的售後工單", operation_id="listMyTickets")
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="我的一張工單（含公開對話）", operation_id="getMyTicket")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(
        summary="申請售後或聯絡客服；退換貨要帶訂單編號和品項（用 SKU 對到訂單裡的品項）",
        request=PortalTicketIn,
        responses={201: PortalTicketOut},
        operation_id="createMyTicket",
    )
    def create(self, request):
        body = PortalTicketIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = cleaned(body)
        customer = _customer(request)
        order = None
        lines = []
        if d["order"]:
            order = orders.for_customer(customer).filter(number=d["order"].strip().upper()).first()
            if order is None:
                raise serializers.ValidationError({"order": ["找不到這張訂單"]})
        if d["type"] in ("return", "exchange"):
            if order is None:
                raise serializers.ValidationError({"order": ["退換貨要帶訂單編號"]})
            by_code = {line.sku_code: line for line in order.lines.all()}
            for item in d["lines"]:
                line = by_code.get(item["sku_code"].strip().upper())
                if line is None:
                    raise serializers.ValidationError({"lines": [f"訂單裡沒有 SKU {item['sku_code']}"]})
                lines.append(
                    aftersales.LineIn(
                        line,
                        item["quantity"],
                        reason=d["reason"][:200],
                        condition=item["condition"][:100],
                        exchange_note=item["exchange_note"][:100],
                    )
                )
        with transaction.atomic():
            ticket = aftersales.create_ticket(
                request.user,
                customer=customer,
                order=order,
                type=d["type"],
                subject=d["subject"],
                description=d["description"],
                lines=lines,
            )
        response = Response(PortalTicketOut(ticket).data, status=201)
        response["Location"] = f"/api/v1/portal/tickets/{ticket.number}"
        return response

    @extend_schema(
        summary="在我的工單補充說明",
        request=PortalReplyIn,
        responses={201: PortalTicketOut},
        operation_id="replyMyTicket",
    )
    @action(detail=True, methods=["post"])
    def messages(self, request, ticket_number=None):
        ticket = get_object_or_404(self.get_queryset(), number=ticket_number)
        body = PortalReplyIn(data=request.data)
        body.is_valid(raise_exception=True)
        aftersales.customer_reply(request.user, ticket, body=cleaned(body)["body"])
        ticket.refresh_from_db()
        return Response(PortalTicketOut(ticket).data, status=201)
