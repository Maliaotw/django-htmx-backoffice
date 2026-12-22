"""雙重驗證（TOTP）：啟用要先驗一次碼、同一個碼不能用兩次、備援碼只能用一次、示範一鍵登入不受影響。"""

import re
import time

import pyotp
import pytest
from django.test import Client

from backoffice.foundation.accounts.models import TwoFactor
from backoffice.foundation.core.models import AuditLog
from tests.conftest import login_as

pytestmark = pytest.mark.django_db
PW = "demo-password-2026"
ME = "/console/me/"
LOGIN = "/console/login/"


def _next_code(secret):
    """下一個 30 秒時間窗的碼（容許前後一窗的誤差）。啟用時用掉了現在這一窗，同一窗不能再用。"""
    return pyotp.TOTP(secret).at(int(time.time()) + 30)


def _enable(user):
    c = login_as(Client(), user)
    r = c.post(ME, {"section": "2fa_begin"})
    assert r.status_code == 200
    secret = r.context["tf_secret"]
    r = c.post(ME, {"section": "2fa_confirm", "code": pyotp.TOTP(secret).now()})
    assert r.status_code == 200, r.content[:300]
    return secret, r.context["tf_backup_codes"]


def _password_step(client, email="agent@demo.test"):
    r = client.post(LOGIN, {"email": email, "password": PW})
    assert r.status_code == 200, r.status_code
    return r.context["challenge"]


def test_enabling_needs_a_correct_code_and_stores_the_secret_encrypted(demo):
    c = login_as(Client(), demo["agent"])
    r = c.post(ME, {"section": "2fa_begin"})
    secret = r.context["tf_secret"]
    assert "<svg" in r.content.decode()  # QR code
    assert c.post(ME, {"section": "2fa_confirm", "code": "000000"}).status_code == 422
    assert not TwoFactor.objects.get(user=demo["agent"]).confirmed_at
    r = c.post(ME, {"section": "2fa_confirm", "code": pyotp.TOTP(secret).now()})
    codes = r.context["tf_backup_codes"]
    assert len(codes) == 10 and all(re.fullmatch(r"[a-z2-7]{4}-[a-z2-7]{4}", x) for x in codes)
    row = TwoFactor.objects.get(user=demo["agent"])
    assert row.confirmed_at
    assert secret not in row.secret_encrypted
    assert all(x.replace("-", "") not in str(row.backup_code_hashes) for x in codes)


def test_login_asks_for_the_code_after_the_password(demo):
    secret, _ = _enable(demo["agent"])
    c = Client()
    challenge = _password_step(c)
    assert c.get("/console/").status_code == 302  # 還沒登入
    r = c.post(LOGIN, {"challenge": challenge, "code": _next_code(secret)})
    assert r.status_code == 302
    assert c.get("/console/").status_code == 200


def test_the_same_code_cannot_be_used_twice(demo):
    secret, _ = _enable(demo["agent"])
    code = _next_code(secret)
    a = Client()
    a.post(LOGIN, {"challenge": _password_step(a), "code": code})
    b = Client()
    r = b.post(LOGIN, {"challenge": _password_step(b), "code": code})
    assert r.status_code == 422
    assert b.get("/console/").status_code == 302


def test_backup_code_works_once(demo):
    _, codes = _enable(demo["agent"])
    a = Client()
    assert a.post(LOGIN, {"challenge": _password_step(a), "code": codes[0].upper()}).status_code == 302
    b = Client()
    assert b.post(LOGIN, {"challenge": _password_step(b), "code": codes[0]}).status_code == 422
    assert AuditLog.objects.filter(action="雙重驗證.使用備援碼").count() == 1


def test_five_wrong_codes_end_the_challenge(demo):
    secret, _ = _enable(demo["agent"])
    c = Client()
    challenge = _password_step(c)
    for _ in range(5):
        assert c.post(LOGIN, {"challenge": challenge, "code": "123456"}).status_code == 422
    r = c.post(LOGIN, {"challenge": challenge, "code": _next_code(secret)})
    assert r.status_code == 400  # 要重新輸入密碼
    assert c.get("/console/").status_code == 302


def test_demo_one_click_login_skips_two_factor(demo):
    _enable(demo["agent"])
    c = Client()
    r = c.post("/accounts/demo-login/agent/")
    assert r.status_code == 302
    c.get(r["Location"])
    assert c.get("/console/").status_code == 200


def test_disabling_needs_the_password_and_is_audited(demo):
    _enable(demo["agent"])
    c = login_as(Client(), demo["agent"])
    assert c.post(ME, {"section": "2fa_disable", "password": "wrong"}).status_code == 422
    assert TwoFactor.objects.filter(user=demo["agent"], confirmed_at__isnull=False).exists()
    assert c.post(ME, {"section": "2fa_disable", "password": PW}).status_code == 200
    assert not TwoFactor.objects.filter(user=demo["agent"]).exists()
    actions = set(AuditLog.objects.filter(category="login").values_list("action", flat=True))
    assert {"雙重驗證.啟用", "雙重驗證.停用"} <= actions
    # 停用後登入不再要碼
    r = Client().post(LOGIN, {"email": "agent@demo.test", "password": PW})
    assert r.status_code == 302


def test_required_identity_must_set_up_before_using_the_console(demo, settings):
    settings.DEMO_MODE = False
    settings.TWO_FACTOR_REQUIRED = {"console"}
    c = login_as(Client(), demo["agent"])
    r = c.get("/console/")
    assert r.status_code == 302 and r["Location"].startswith(ME)
    assert c.get(ME).status_code == 200  # 設定頁本身可以進
    secret = c.post(ME, {"section": "2fa_begin"}).context["tf_secret"]
    c.post(ME, {"section": "2fa_confirm", "code": pyotp.TOTP(secret).now()})
    assert c.get("/console/").status_code == 200


def test_demo_site_never_forces_two_factor(demo, settings):
    settings.TWO_FACTOR_REQUIRED = {"console"}  # DEMO_MODE 開著（測試預設）
    c = login_as(Client(), demo["agent"])
    assert c.get("/console/").status_code == 200
