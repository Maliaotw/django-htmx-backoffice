"""三個入口的 session 分開；共用登入頁用一次性簽章票交給正確的入口。"""

import pytest

from tests.conftest import login_as

pytestmark = pytest.mark.django_db


def _login(client, url, email, password="demo-password-2026", **extra):
    return client.post(url, {"email": email, "password": password}, **extra)


def test_staff_login_on_shared_page_hands_off_to_console(client, demo):
    response = _login(client, "/accounts/login/", "agent@demo.test")
    assert response.status_code == 302
    assert response["Location"].startswith("/console/auth/handoff/?t=")
    assert "bo_portal_sid" not in response.cookies  # 前台沒留下 session
    landing = client.get(response["Location"])
    assert landing.status_code == 302 and landing["Location"] == "/console/"
    assert "bo_console_sid" in landing.cookies
    assert client.get("/console/").status_code == 200
    # 前台仍然是未登入
    assert client.get("/me/orders/").status_code == 302


def test_handoff_token_is_single_use(client, demo):
    url = _login(client, "/accounts/login/", "agent@demo.test")["Location"]
    assert client.get(url).status_code == 302
    other = client.__class__()
    assert other.get(url).status_code == 404


def test_customer_logs_in_to_portal_directly(client, demo):
    response = _login(client, "/accounts/login/", "customer@demo.test")
    assert response["Location"] == "/me/"
    assert "bo_portal_sid" in response.cookies


def test_wrong_password_and_lockout(client, demo):
    for _ in range(5):
        r = _login(client, "/console/login/", "agent@demo.test", "wrong")
        assert r.status_code == 422
        assert "Email 或密碼不正確" in r.content.decode()
    r = _login(client, "/console/login/", "agent@demo.test")
    assert r.status_code == 429


def test_htmx_login_returns_hx_redirect(client, demo):
    r = _login(client, "/console/login/", "agent@demo.test", HTTP_HX_REQUEST="true")
    assert r.status_code == 204 and r["HX-Redirect"] == "/console/"


def test_staff_session_cannot_enter_superadmin(client, demo):
    login_as(client, demo["manager"], "console")
    # 後台 session 帶不到超管入口：當作未登入
    r = client.get("/superadmin/")
    assert r.status_code == 302 and r["Location"].startswith("/superadmin/login/")


def test_staff_account_with_superadmin_cookie_is_refused(client, demo):
    login_as(client, demo["manager"], "superadmin")  # 硬塞一個超管入口的 session
    r = client.get("/superadmin/")
    assert r.status_code == 403


def test_superadmin_cannot_use_console(client, demo):
    login_as(client, demo["superadmin"], "console")
    assert client.get("/console/").status_code == 403


def test_customer_cannot_use_console(client, demo):
    login_as(client, demo["customer"], "console")
    assert client.get("/console/").status_code == 403


def test_htmx_request_without_session_gets_401_with_redirect(client, db):
    r = client.get("/console/tasks/", HTTP_HX_REQUEST="true")
    assert r.status_code == 401
    assert r["HX-Redirect"].startswith("/console/login/?next=")


def test_demo_login(client, demo, settings):
    r = client.post("/accounts/demo-login/manager/")
    assert r.status_code == 302 and "/console/auth/handoff/" in r["Location"]
    settings.DEMO_MODE = False
    assert client.post("/accounts/demo-login/manager/").status_code == 404


def test_logout_only_clears_that_realm(client, demo):
    login_as(client, demo["manager"], "console")
    login_as(client, demo["customer"], "portal")
    client.post("/console/logout/")
    assert client.get("/console/").status_code == 302
    assert client.get("/me/orders/").status_code == 200


def test_register_creates_customer(client, db):
    r = client.post(
        "/accounts/register/", {"name": "新顧客", "email": "new@x.test", "password": "a-long-password"}
    )
    assert r.status_code == 302
    from backoffice.foundation.accounts.models import User

    assert User.objects.get(email="new@x.test").kind == "customer"
