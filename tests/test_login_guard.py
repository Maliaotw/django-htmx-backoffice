"""登入防暴力破解：帳號一層、IP 一層，鎖定時間逐次加長；計數是原子的；登入事件寫稽核。"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connections
from django.test import Client

from backoffice.foundation.core.models import AuditLog
from backoffice.interfaces.web.shared import auth_views

pytestmark = pytest.mark.django_db
URL = "/console/login/"


def _login(client, email, password="wrong", ip="203.0.113.10"):
    return client.post(URL, {"email": email, "password": password}, REMOTE_ADDR=ip)


def test_account_lock_follows_the_account_not_the_ip(client, demo):
    """同一個帳號從 5 個不同 IP 各猜一次，第 6 次換 IP 也還是被擋（輪換 IP 猜同一個人）。"""
    for i in range(5):
        assert _login(client, "agent@demo.test", ip=f"198.51.100.{i}").status_code == 422
    r = _login(client, "agent@demo.test", "demo-password-2026", ip="198.51.100.99")
    assert r.status_code == 429


def test_one_ip_guessing_many_accounts_is_blocked(client, demo):
    """同一個 IP 拿外洩的密碼一個個帳號試（撞庫）：每個帳號只錯一次，IP 累積 20 次就擋。"""
    for i in range(20):
        assert _login(client, f"nobody{i}@example.com").status_code == 422
    r = _login(client, "agent@demo.test", "demo-password-2026")
    assert r.status_code == 429
    # 別的 IP 不受影響
    assert _login(client, "agent@demo.test", "demo-password-2026", ip="192.0.2.1").status_code == 302


def test_lock_gets_longer_each_time(client, demo):
    waits = []
    for _ in range(2):
        for _ in range(5):
            _login(client, "agent@demo.test")
        r = _login(client, "agent@demo.test")
        assert r.status_code == 429
        waits.append(r.context["wait"])
        auth_views.login_guard.clear_account_lock("agent@demo.test")  # 模擬鎖定時間到了
    assert waits[1] > waits[0]


def test_success_resets_the_account_counter(client, demo):
    for _ in range(4):
        _login(client, "agent@demo.test")
    assert _login(client, "agent@demo.test", "demo-password-2026").status_code == 302
    c = Client()
    for _ in range(4):  # 成功後重新計算，再錯 4 次也不會鎖
        assert _login(c, "agent@demo.test").status_code == 422


@pytest.mark.django_db(transaction=True)  # 別條執行緒用自己的連線寫稽核，要真的提交、測完清掉
def test_concurrent_guesses_cannot_slip_past_the_limit(demo, monkeypatch):
    """10 個錯誤密碼同時送出：先讀再寫的計數會讓 10 個都看到「還沒到 5 次」而全部去比對密碼；
    原子遞增之後，真的拿去比對密碼的只有 5 個。"""
    checked = []
    lock = threading.Lock()
    start = threading.Barrier(10, timeout=10)

    def fake_authenticate(request, username, password):
        with lock:
            checked.append(username)
        time.sleep(0.05)  # 比對密碼本來就要時間（密碼雜湊故意算得慢），其他請求會在這段時間進來
        return None

    monkeypatch.setattr(auth_views, "authenticate", fake_authenticate)

    def guess(i):
        try:
            c = Client()
            start.wait()
            return _login(c, "agent@demo.test").status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=10) as pool:
        statuses = list(pool.map(guess, range(10)))

    assert len(checked) == 5, statuses
    assert sorted(statuses) == [422] * 5 + [429] * 5


def test_login_events_are_audited(client, demo):
    _login(client, "agent@demo.test")
    _login(client, "agent@demo.test", "demo-password-2026", ip="203.0.113.11")
    for _ in range(5):
        _login(client, "nobody@example.com")
    _login(client, "nobody@example.com")
    logs = AuditLog.objects.filter(category="login").order_by("created_at")
    actions = [log.action for log in logs]
    assert actions[:2] == ["登入.失敗", "登入.成功"]
    assert "登入.鎖定" in actions
    assert logs.filter(action="登入.成功").get().actor == demo["agent"]
    # 不存在的帳號也記，但不建立使用者、不寫出密碼
    failed = logs.filter(action="登入.失敗", target_repr="nobody@example.com").first()
    assert failed is not None and "wrong" not in str(failed.changes)


def test_client_ip_trusts_only_the_proxy_added_hop(rf, settings):
    """X-Forwarded-For 最左邊是用戶端可以亂填的；有 1 層可信代理時取最右邊那段。"""
    from backoffice.foundation.core.net import client_ip

    req = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="1.2.3.4, 203.0.113.7")
    settings.TRUSTED_PROXY_COUNT = 0
    assert client_ip(req) == "10.0.0.5"  # 沒有代理：看連線本身
    settings.TRUSTED_PROXY_COUNT = 1
    assert client_ip(req) == "203.0.113.7"  # 偽造的 1.2.3.4 不算
    assert client_ip(rf.get("/", REMOTE_ADDR="10.0.0.5")) == "10.0.0.5"


def test_client_ip_skips_internal_hops_added_by_the_platform(rf, settings):
    """Render 在最右邊多加一段內網位址（10.x）。只看最右邊會讓所有人共用同一個 IP，
    IP 層的鎖一觸發就鎖住所有人；要先跳過最右邊連續的內網位址，再數可信代理。"""
    from backoffice.foundation.core.net import client_ip

    settings.TRUSTED_PROXY_COUNT = 1
    req = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="1.2.3.4, 34.31.25.14, 10.24.196.205")
    assert client_ip(req) == "34.31.25.14"
    # 用戶端自己在左邊填內網位址也沒用
    req = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="10.9.9.9, 34.31.25.14, 172.16.0.3")
    assert client_ip(req) == "34.31.25.14"
    # 全部都是內網（例如內部服務互打）就照原本的規則
    req = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="192.168.1.2, 10.0.0.7")
    assert client_ip(req) == "10.0.0.7"


def test_api_throttle_uses_the_same_client_ip(rf, settings):
    from backoffice.foundation.core.net import client_ip
    from backoffice.interfaces.api.throttling import AnonThrottle

    settings.TRUSTED_PROXY_COUNT = 1
    req = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="34.31.25.14, 10.24.196.205")
    assert AnonThrottle().get_ident(req) == client_ip(req) == "34.31.25.14"


def test_render_chain_with_cloudflare_gives_the_real_client(rf, settings):
    """示範站實測的 X-Forwarded-For：用戶端, Cloudflare 節點, Render 內網。Render 上設 2 層。"""
    from backoffice.foundation.core.net import client_ip

    settings.TRUSTED_PROXY_COUNT = 2
    chain = "34.31.25.14, 172.70.142.128, 10.24.196.205"
    assert client_ip(rf.get("/", HTTP_X_FORWARDED_FOR=chain)) == "34.31.25.14"
    # 用戶端自己在左邊加的段落不算
    assert client_ip(rf.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, " + chain)) == "34.31.25.14"
