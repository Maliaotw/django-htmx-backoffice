from __future__ import annotations

from collections.abc import Iterable

from django.db import transaction
from django.utils import timezone

from backoffice.foundation.accounts.models import User
from backoffice.foundation.accounts.scoping import scoped
from backoffice.foundation.core import registry

from .channels import EmailChannel
from .models import Notification, NotificationPreference


def channels_for(user, type_key: str) -> list[str]:
    pref = NotificationPreference.objects.filter(user=user, type=type_key).first()
    if pref is not None:
        return list(pref.channels)
    definition = registry.notification_types().get(type_key)
    return list(definition.default_channels) if definition else ["site"]


def notify(recipients: Iterable, type_key: str, title: str, body: str = "", url: str = ""):
    """發站內通知；收件人偏好有 Email 且系統設定開著，就再寄 Email。"""
    from backoffice.platform.sysconfig.services import get as setting

    if type_key not in registry.notification_types():
        raise KeyError(f"沒有宣告的通知類型：{type_key}")
    created = []
    email_on = setting("notifications.email_enabled")
    for user in recipients:
        chans = channels_for(user, type_key)
        if "site" not in chans and not chans:
            continue
        n = Notification.objects.create(
            recipient=user, type=type_key, title=title[:200], body=body[:500], url=url
        )
        created.append(n)
        if email_on and "email" in chans:
            transaction.on_commit(lambda n=n: EmailChannel().send(n))
    return created


def for_user(user):
    return scoped(user, Notification.objects.all())


def unread_count(user) -> int:
    return for_user(user).filter(read_at__isnull=True).count()


def mark_read(user, ids=None) -> int:
    qs = for_user(user).filter(read_at__isnull=True)
    if ids is not None:
        qs = qs.filter(pk__in=list(ids))
    return qs.update(read_at=timezone.now())


def set_preferences(user, prefs: dict[str, list[str]]) -> None:
    for type_key, chans in prefs.items():
        NotificationPreference.objects.update_or_create(
            user=user, type=type_key, defaults={"channels": sorted(set(chans) | {"site"})}
        )


def users_by_ids(ids) -> list[User]:
    return list(User.objects.filter(pk__in=list(ids), is_active=True))
