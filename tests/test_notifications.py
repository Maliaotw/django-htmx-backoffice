import json

import pytest
from django.core import mail

from backoffice.platform.notifications import services
from backoffice.platform.notifications.models import Notification
from backoffice.platform.sysconfig.services import set_many
from tests.conftest import login_as

pytestmark = pytest.mark.django_db


def test_bell_count_and_mark_read(client, demo):
    services.notify([demo["agent"]], "system.announcement", "週末維護")
    services.notify([demo["agent2"]], "system.announcement", "別人的")
    login_as(client, demo["agent"])
    assert client.get("/console/notifications/bell/").context["unread"] == 1
    n = Notification.objects.get(recipient=demo["agent"])
    r = client.post(f"/console/notifications/{n.pk}/read/", HTTP_HX_REQUEST="true")
    assert "notifications:changed" in json.loads(r["HX-Trigger"])
    assert services.unread_count(demo["agent"]) == 0


def test_cannot_read_others_notification(client, demo):
    other = services.notify([demo["agent2"]], "system.announcement", "別人的")[0]
    login_as(client, demo["agent"])
    assert client.post(f"/console/notifications/{other.pk}/read/").status_code == 404


def test_email_channel_follows_preference_and_setting(demo, django_capture_on_commit_callbacks):
    services.set_preferences(demo["agent"], {"system.announcement": ["email"]})
    with django_capture_on_commit_callbacks(execute=True):
        services.notify([demo["agent"]], "system.announcement", "一")
    assert len(mail.outbox) == 0  # 系統設定預設關閉
    set_many(demo["superadmin"], {"notifications.email_enabled": True})
    with django_capture_on_commit_callbacks(execute=True):
        services.notify([demo["agent"]], "system.announcement", "二")
    assert [m.subject for m in mail.outbox] == ["二"]


def test_unknown_type_is_rejected(demo):
    with pytest.raises(KeyError):
        services.notify([demo["agent"]], "nope", "x")


def test_list_unread_tab(client, demo):
    services.notify([demo["agent"]], "system.announcement", "未讀的")
    read = services.notify([demo["agent"]], "system.announcement", "已讀的")[0]
    services.mark_read(demo["agent"], [read.pk])
    login_as(client, demo["agent"])
    rows = client.get("/console/notifications/?tab=unread").context["rows"]
    assert [n.title for n in rows] == ["未讀的"]


def test_portal_shares_notifications(client, demo):
    services.notify([demo["customer"]], "system.announcement", "給顧客")
    login_as(client, demo["customer"], "portal")
    assert "給顧客" in client.get("/me/notifications/").content.decode()
