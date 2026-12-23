"""示範資料重置時，讀到一半資料被換掉的頁面回「正在重置」說明（503），不是 500。"""

import pytest
from django.core.cache import cache
from django.test import RequestFactory

from backoffice.domain.aftersales.models import Ticket
from backoffice.integration.demo import reset
from backoffice.interfaces.web.shared.middleware import HtmxErrorMiddleware

pytestmark = pytest.mark.django_db


def _handle(exc, **headers):
    request = RequestFactory().get("/console/tickets/T-1/", **headers)
    return HtmxErrorMiddleware(lambda r: None).process_exception(request, exc)


def test_missing_row_during_reset_is_a_friendly_503():
    cache.set(reset.RESETTING_KEY, 1, 60)
    page = _handle(Ticket.DoesNotExist())
    assert page is not None
    assert page.status_code == 503 and page["Retry-After"] == "30"
    assert "示範資料正在重置" in page.content.decode()
    htmx = _handle(Ticket.DoesNotExist(), HTTP_HX_REQUEST="true")
    assert htmx is not None
    assert htmx.status_code == 503 and "toast" in htmx["HX-Trigger"]


def test_outside_reset_a_missing_row_is_still_a_real_error():
    cache.delete(reset.RESETTING_KEY)
    assert _handle(Ticket.DoesNotExist()) is None  # 交給 Django：500，會進錯誤紀錄


def test_reset_raises_the_flag_and_leaves_a_grace_period(monkeypatch, settings):
    seen = {}

    def fake_seed(**kwargs):
        seen["during"] = reset.reset_in_progress()
        return {}

    monkeypatch.setattr(reset, "_seed_all", fake_seed)
    monkeypatch.setattr(reset, "_check_env", lambda: None)
    cache.delete(reset.RESETTING_KEY)
    reset.seed_all(customers=1)
    assert seen["during"] is True
    assert reset.reset_in_progress() is True  # 提交後還有 RESET_GRACE 秒的緩衝
