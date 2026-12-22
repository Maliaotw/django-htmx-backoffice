"""登入裝置管理與閒置逾時：每次登入記一台裝置，可以登出單一裝置或其他所有裝置；後台閒置太久自動登出。"""

import time

import pytest
from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.test import Client

from backoffice.foundation.accounts.models import LoginSession
from backoffice.foundation.accounts.services import devices
from backoffice.foundation.core.models import AuditLog
from tests.conftest import login_as

pytestmark = pytest.mark.django_db
PW = "demo-password-2026"
ME = "/console/me/"


def _login(email="agent@demo.test", ua="Mozilla/5.0 (Macintosh) Chrome/131.0", ip="203.0.113.20"):
    c = Client(HTTP_USER_AGENT=ua)
    r = c.post("/console/login/", {"email": email, "password": PW}, REMOTE_ADDR=ip)
    assert r.status_code == 302, r.content[:300]
    return c


def _device_id(client, realm_cookie="bo_console_sid"):
    return SessionStore(client.cookies[realm_cookie].value)[devices.DEVICE_KEY]


def test_login_records_the_device_and_profile_lists_it(demo):
    c = _login(ua="Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/605.1", ip="198.51.100.7")
    row = LoginSession.objects.get(user=demo["agent"])
    assert row.realm == "console" and row.ip == "198.51.100.7" and row.ended_at is None
    assert str(row.pk) == _device_id(c)
    page = c.get(ME)
    assert page.status_code == 200
    html = page.content.decode()
    assert "登入中的裝置" in html and "這台裝置" in html and "iPhone" in html


def test_sign_out_one_other_device(demo):
    a, b = _login(), _login(ua="Mozilla/5.0 (Windows NT 10.0) Firefox/133.0")
    r = a.post(ME, {"section": "device_revoke", "device": _device_id(b)})
    assert r.status_code in (200, 204)
    assert b.get("/console/").status_code == 302  # 被登出
    assert a.get("/console/").status_code == 200
    assert LoginSession.objects.get(pk=_device_id(a)).ended_at is None
    assert AuditLog.objects.filter(action="登入裝置.登出", category="login").exists()


def test_sign_out_all_other_devices(demo):
    a, b, c = _login(), _login(), _login()
    a.post(ME, {"section": "device_revoke_others"})
    assert b.get("/console/").status_code == 302
    assert c.get("/console/").status_code == 302
    assert a.get("/console/").status_code == 200
    assert LoginSession.objects.filter(user=demo["agent"], ended_at__isnull=True).count() == 1


def test_cannot_sign_out_someone_elses_device(demo):
    mine, theirs = _login(), _login("warehouse@demo.test")
    r = mine.post(ME, {"section": "device_revoke", "device": _device_id(theirs)})
    assert r.status_code == 404
    assert theirs.get("/console/").status_code == 200


def test_revocation_survives_a_cache_flush(demo):
    """撤銷狀態以資料庫為準，Redis 清掉也不會讓被踢掉的裝置復活。"""
    a, b = _login(), _login()
    a.post(ME, {"section": "device_revoke", "device": _device_id(b)})
    cache.clear()
    assert b.get("/console/").status_code == 302


def test_logout_ends_the_device(demo):
    c = _login()
    device = _device_id(c)
    c.post("/console/logout/")
    row = LoginSession.objects.get(pk=device)
    assert row.ended_at is not None and row.end_reason == "logout"


def _age_session(client, seconds, cookie="bo_console_sid"):
    s = SessionStore(client.cookies[cookie].value)
    s[devices.LAST_SEEN_KEY] = time.time() - seconds
    s.save()


def test_console_logs_out_after_8_idle_hours(demo):
    c = _login()
    _age_session(c, 8 * 3600 + 60)
    assert c.get("/console/").status_code == 302
    assert LoginSession.objects.get(user=demo["agent"]).end_reason == "idle"


def test_activity_keeps_the_session_alive(demo):
    c = _login()
    _age_session(c, 7 * 3600)
    assert c.get("/console/").status_code == 200
    _age_session(c, 0)  # 只是確認上面那次請求有更新最後活動時間
    assert c.get("/console/").status_code == 200


def test_portal_has_no_idle_limit(demo):
    c = login_as(Client(), demo["customer"], realm="portal")
    assert c.get("/me/").status_code == 200
    _age_session(c, 30 * 24 * 3600, cookie="bo_portal_sid")
    assert c.get("/me/").status_code == 200


def test_sessions_from_before_this_feature_get_a_device_row(demo):
    c = login_as(Client(), demo["agent"])
    assert c.get("/console/").status_code == 200
    assert LoginSession.objects.filter(user=demo["agent"], ended_at__isnull=True).count() == 1


def test_changing_password_ends_the_other_devices(demo):
    a, b = _login(), _login()
    r = a.post(
        ME,
        {
            "section": "password",
            "old_password": PW,
            "new_password1": "a-fresh-password-77",
            "new_password2": "a-fresh-password-77",
        },
    )
    assert r.status_code == 200 and "HX-Trigger" in r
    assert a.get("/console/").status_code == 200
    assert b.get("/console/").status_code == 302
    assert LoginSession.objects.filter(user=demo["agent"], ended_at__isnull=True).count() == 1


def test_password_reset_ends_every_device(demo, settings):
    import re

    from django.core import mail

    settings.DEMO_MODE = False
    a = _login()
    Client().post("/accounts/password-reset/", {"email": "agent@demo.test"})
    link = re.search(r"(/accounts/password-reset/\S+/)", mail.outbox[0].body).group(1)
    pw = "after-reset-password-9"
    Client().post(link, {"new_password1": pw, "new_password2": pw})
    assert a.get("/console/").status_code == 302
    assert not LoginSession.objects.filter(user=demo["agent"], ended_at__isnull=True).exists()
