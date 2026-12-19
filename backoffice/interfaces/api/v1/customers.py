from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers
from rest_framework.response import Response

from backoffice.domain.customers import selectors, services
from backoffice.domain.customers.models import Customer

from .base import BaseViewSet


class CustomerOut(serializers.ModelSerializer):
    phone = serializers.CharField(help_text="預設遮罩，例如 0912-•••-678")
    email = serializers.CharField(help_text="預設遮罩")
    address = serializers.CharField()
    pii_masked = serializers.BooleanField()

    class Meta:
        model = Customer
        fields = [
            "id",
            "number",
            "name",
            "tier",
            "city",
            "phone",
            "email",
            "address",
            "pii_masked",
            "tags",
            "created_at",
        ]


def _row(customer, contact) -> dict:
    return {
        "id": customer.pk,
        "number": customer.number,
        "name": customer.name,
        "tier": customer.tier,
        "city": customer.city,
        "phone": contact.phone,
        "email": contact.email,
        "address": contact.address,
        "pii_masked": contact.masked,
        "tags": customer.tags,
        "created_at": customer.created_at,
    }


class CustomerViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    """列表一律遮罩；單一客戶在有 customers.pii.view 時給全文，並寫一筆稽核。"""

    serializer_class = CustomerOut
    lookup_url_kwarg = "customer_id"
    required_perms = {"list": "customers.customer.view", "retrieve": "customers.customer.view"}
    api_tag = "customers"

    def get_queryset(self):
        qs = selectors.customers()
        params = self.request.query_params
        if q := params.get("q", "").strip()[:100]:
            qs = qs.filter(Q(name__icontains=q) | Q(number__iexact=q))
        if tiers := [t for t in params.getlist("tier") if t in Customer.Tier.values]:
            qs = qs.filter(tier__in=tiers)
        return qs.order_by("number")

    @extend_schema(
        summary="客戶列表（個資遮罩）",
        operation_id="listCustomers",
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("tier", str, many=True, enum=Customer.Tier.values),
        ],
    )
    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.get_queryset())
        rows = [_row(c, selectors.masked_contact(c)) for c in page]
        return self.get_paginated_response(CustomerOut(rows, many=True).data)

    @extend_schema(summary="單一客戶", operation_id="getCustomer")
    def retrieve(self, request, *args, **kwargs):
        customer = self.get_object()
        if selectors.can_reveal(request.user):
            contact = services.reveal_pii(request.user, customer)
        else:
            contact = selectors.masked_contact(customer)
        return Response(CustomerOut(_row(customer, contact)).data)
