"""示範站的 Webhook：一個內建收件匣，訂閱全部事件。

灌資料時各 service 發的事件也會進 outbox；全部標成已派送，免得開機後一口氣送出幾千筆。
"""

from django.utils import timezone

from backoffice.foundation.core.models import OutboxEvent
from backoffice.platform.webhooks import services
from backoffice.platform.webhooks.models import WebhookEndpoint


def seed_webhooks() -> dict:
    skipped = OutboxEvent.objects.filter(published_at__isnull=True).update(published_at=timezone.now())
    WebhookEndpoint.objects.create(
        name="內建收件匣",
        is_builtin=True,
        events=[key for key, _ in services.subscribable_events()],
    )
    return {"endpoints": 1, "seed_events_skipped": skipped}
