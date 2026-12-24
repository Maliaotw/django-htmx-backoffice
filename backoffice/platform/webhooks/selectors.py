from django.db.models import Count, Q

from .models import InboxMessage, WebhookDelivery, WebhookEndpoint

Status = WebhookDelivery.Status


def endpoints():
    return WebhookEndpoint.objects.annotate(
        n_delivered=Count("deliveries", filter=Q(deliveries__status=Status.DELIVERED)),
        n_dead=Count("deliveries", filter=Q(deliveries__status=Status.DEAD)),
        n_waiting=Count("deliveries", filter=Q(deliveries__status__in=(Status.PENDING, Status.RETRYING))),
    ).order_by("-is_builtin", "name")


def deliveries(status: str = "", limit: int = 50):
    qs = WebhookDelivery.objects.select_related("endpoint", "outbox_event")
    if status:
        qs = qs.filter(status=status)
    return qs.order_by("-created_at")[:limit]


def inbox(limit: int = 20):
    return InboxMessage.objects.select_related("endpoint").order_by("-received_at")[:limit]
