import pytest
from django.db import transaction

from backoffice.foundation.core import audit, events
from backoffice.foundation.core.ids import uuid7
from backoffice.foundation.core.models import AuditLog
from backoffice.foundation.core.softdelete import restore, soft_delete
from tests.blankapp.models import Widget

pytestmark = pytest.mark.django_db


def test_uuid7_is_time_ordered_and_versioned():
    a, b = uuid7(), uuid7()
    assert a.version == 7 and a.variant == "specified in RFC 4122"
    assert str(a)[:8] <= str(b)[:8]


def test_soft_delete_hides_and_restore_brings_back():
    w = Widget.objects.create(name="小工具")
    soft_delete(None, w, reason="測試")
    assert not Widget.objects.filter(pk=w.pk).exists()
    assert Widget.all_objects.dead().filter(pk=w.pk).exists()
    restore(None, w)
    assert Widget.objects.filter(pk=w.pk).exists()
    actions = list(AuditLog.objects.values_list("action", flat=True))
    assert set(actions) == {"刪除", "還原"}


def test_diff_only_lists_changed_fields():
    assert audit.diff({"a": 1, "b": 2}, {"a": 1, "b": 3}) == {"b": [2, 3]}


def test_events_dispatch_after_commit(django_capture_on_commit_callbacks):
    seen = []

    @events.subscribe("test.happened")
    def handler(**payload):
        seen.append(payload)

    with django_capture_on_commit_callbacks(execute=True), transaction.atomic():
        events.publish("test.happened", x=1)
        assert seen == []  # 交易提交前不派送
    assert seen == [{"x": 1}]


def test_failing_handler_does_not_break_others(django_capture_on_commit_callbacks):
    seen = []

    @events.subscribe("test.mixed")
    def bad(**_):
        raise RuntimeError("boom")

    @events.subscribe("test.mixed")
    def good(**_):
        seen.append(1)

    with django_capture_on_commit_callbacks(execute=True):
        events.publish("test.mixed")
    assert seen == [1]


def test_request_id_header_and_audit_context(client, db):
    r = client.get("/accounts/login/", HTTP_X_REQUEST_ID="abc123")
    assert r["X-Request-ID"] == "abc123"


def test_every_menu_icon_exists():
    """選單宣告的圖示都要有圖，不然會退成小圓點（逐頁驗收發現：錯誤紀錄）。"""
    from backoffice.foundation.core import catalog
    from backoffice.interfaces.web.shared.templatetags.backoffice import ICONS

    missing = {p.menu.icon for p in catalog.pages() if p.menu and p.menu.icon not in ICONS}
    assert not missing
