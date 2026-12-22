"""忘記密碼：一次性、30 分鐘有效的重設連結；不透露帳號存不存在；重設後其他裝置登出、可一併撤銷 API 權杖。

示範站不真的寄信：示範帳號的重設連結直接顯示在畫面上，其他帳號照常交給設定的 Email backend。
"""

import re
from datetime import timedelta

import pytest
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core import mail
from django.test import Client

from backoffice.foundation.accounts.models import PersonalAccessToken, User
from backoffice.foundation.accounts.services import login_guard, tokens
from backoffice.foundation.core.models import AuditLog
from tests.conftest import login_as

pytestmark = pytest.mark.django_db
URL = "/accounts/password-reset/"
NEW = "brand-new-password-42"
GENERIC = "如果這個 Email 有註冊"


@pytest.fixture
def member(db):
    return User.objects.create_user(
        email="mei@example.com", password="old-password-123", name="美", kind=User.Kind.CUSTOMER
    )


def _ask(client, email, ip="203.0.113.7"):
    return client.post(URL, {"email": email}, REMOTE_ADDR=ip)


def _link_from_mail() -> str:
    assert len(mail.outbox) == 1
    return re.search(r"https?://[^/\s]+(/accounts/password-reset/\S+/)", mail.outbox[0].body).group(1)


def _set(client, link, password=NEW, **extra):
    return client.post(link, {"new_password1": password, "new_password2": password, **extra})


def test_unknown_email_gets_the_same_answer_and_no_mail(client, member):
    known = _ask(client, "mei@example.com")
    mail.outbox.clear()
    unknown = _ask(client, "nobody@example.com")
    assert unknown.status_code == known.status_code == 200
    assert GENERIC in unknown.content.decode()
    assert GENERIC in known.content.decode()
    assert mail.outbox == []


def test_link_sets_a_new_password_and_works_only_once(client, member):
    _ask(client, "MEI@example.com")  # Email 大小寫不拘
    link = _link_from_mail()
    assert "30 分鐘" in mail.outbox[0].body
    assert client.get(link).status_code == 200
    r = _set(client, link)
    assert r.status_code == 302 and r["Location"].startswith("/accounts/login/")
    member.refresh_from_db()
    assert member.check_password(NEW)
    # 同一條連結第二次用就失效（token 綁著密碼雜湊）
    again = Client().get(link)
    assert again.status_code == 400 and "失效" in again.content.decode()


def test_link_expires_after_30_minutes(client, member, monkeypatch):
    _ask(client, "mei@example.com")
    link = _link_from_mail()
    real_now = PasswordResetTokenGenerator._now
    monkeypatch.setattr(
        PasswordResetTokenGenerator, "_now", lambda self: real_now(self) + timedelta(minutes=31)
    )
    assert client.get(link).status_code == 400
    assert _set(client, link).status_code == 400
    member.refresh_from_db()
    assert not member.check_password(NEW)


def test_weak_or_mismatched_password_is_rejected(client, member):
    _ask(client, "mei@example.com")
    link = _link_from_mail()
    assert _set(client, link, "short").status_code == 422
    r = client.post(link, {"new_password1": NEW, "new_password2": NEW + "x"})
    assert r.status_code == 422
    member.refresh_from_db()
    assert member.check_password("old-password-123")


def test_reset_logs_out_other_devices_and_can_revoke_api_tokens(client, demo, settings):
    settings.DEMO_MODE = False  # 走真的寄信路線
    agent = demo["agent"]
    other_device = login_as(Client(), agent)
    assert other_device.get("/console/").status_code == 200
    token, _ = tokens.create_token(agent, name="報表腳本", scopes=["*"], days=30)

    _ask(client, agent.email)
    r = _set(client, _link_from_mail(), revoke_tokens="on")
    assert r.status_code == 302

    assert other_device.get("/console/").status_code == 302  # 被登出
    token.refresh_from_db()
    assert token.revoked_at is not None


def test_tokens_stay_when_not_asked_to_revoke(client, demo, settings):
    settings.DEMO_MODE = False
    agent = demo["agent"]
    token, _ = tokens.create_token(agent, name="報表腳本", scopes=["*"], days=30)
    _ask(client, agent.email)
    _set(client, _link_from_mail())  # 沒勾「同時撤銷」
    token.refresh_from_db()
    assert token.revoked_at is None
    assert PersonalAccessToken.objects.filter(user=agent).count() == 1


def test_demo_accounts_show_the_link_on_screen_instead_of_sending(client, demo):
    r = _ask(client, "agent@demo.test")
    assert mail.outbox == []
    link = r.context["demo_link"]
    assert link and link.startswith("http") and "/accounts/password-reset/" in link
    assert link in r.content.decode()


def test_non_demo_accounts_never_show_the_link_even_on_the_demo_site(client, member):
    r = _ask(client, "mei@example.com")
    assert r.context["demo_link"] is None
    assert len(mail.outbox) == 1


def test_production_never_shows_the_link(client, demo, settings):
    settings.DEMO_MODE = False
    r = _ask(client, "agent@demo.test")
    assert r.context["demo_link"] is None
    assert len(mail.outbox) == 1


def test_requests_are_rate_limited_per_email_and_per_ip(client, member):
    for _ in range(5):
        assert _ask(client, "mei@example.com").status_code == 200
    assert len(mail.outbox) == 3  # 同一個 Email 一小時最多寄 3 封，之後照樣回同一句話
    for i in range(5):
        _ask(client, f"x{i}@example.com")
    assert _ask(client, "y@example.com").status_code == 429  # 同一個 IP 一小時 10 次
    assert _ask(client, "y@example.com", ip="192.0.2.5").status_code == 200


def test_reset_clears_the_login_lock_and_is_audited(client, member):
    for _ in range(6):
        login_guard.begin("mei@example.com", "198.51.100.1")
    assert login_guard.begin("mei@example.com", "198.51.100.2") > 0
    _ask(client, "mei@example.com")
    _set(client, _link_from_mail())
    assert login_guard.begin("mei@example.com", "198.51.100.2") == 0
    actions = set(AuditLog.objects.filter(category="login").values_list("action", flat=True))
    assert {"密碼.申請重設", "密碼.重設"} <= actions


def test_login_page_links_to_password_reset(client):
    for url in ("/accounts/login/", "/console/login/", "/superadmin/login/"):
        assert URL in client.get(url).content.decode()
