"""通知管道。站內一定送；Email 第 0 期只做介面（Django 的 EMAIL_BACKEND，開發環境印在主控台）。"""

import logging

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


class EmailChannel:
    key = "email"
    label = "Email"

    def send(self, notification) -> None:
        try:
            send_mail(
                subject=notification.title,
                message=f"{notification.body}\n\n{notification.url}".strip(),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[notification.recipient.email],
            )
        except Exception:  # 寄信失敗不影響站內通知
            logger.exception("email notification failed: %s", notification.pk)


CHANNELS = {"site": "站內", "email": "Email"}
