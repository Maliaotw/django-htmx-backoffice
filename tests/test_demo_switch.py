"""示範模式的角色切換：每個入口的頁首寫出目前角色，不用登出就能換成另一個示範角色。"""

import pytest
from django.test import Client

from tests.conftest import login_as

pytestmark = pytest.mark.django_db


def _session_user(client, realm):
    from django.contrib.sessions.backends.db import SessionStore

    from backoffice.foundation.accounts.models import User
    from backoffice.foundation.accounts.realms import REALMS

    key = client.cookies[REALMS[realm].cookie_name].value
    return User.objects.get(pk=SessionStore(session_key=key)["_auth_user_id"])


def test_console_header_names_current_role_and_lists_all_nine(demo):
    agent = login_as(Client(), demo["agent"])
    page = agent.get("/console/").content.decode()
    assert "示範：" in page and "客服專員" in page and "（目前）" in page
    assert page.count('action="/accounts/demo-login/') == 9


def test_switch_from_agent_to_store_manager_without_logging_out(demo):
    client = login_as(Client(), demo["agent"])
    r = client.post("/accounts/demo-login/manager/")
    assert r.status_code == 302 and "/console/auth/handoff/" in r["Location"]
    landed = client.get(r["Location"])
    assert landed.status_code == 302 and landed["Location"] == "/console/"
    assert _session_user(client, "console") == demo["manager"]
    assert "店長" in client.get("/console/").content.decode()


def test_switch_works_from_portal_and_superadmin_too(demo):
    customer = login_as(Client(), demo["customer"], realm="portal")
    assert "示範：" in customer.get("/me/").content.decode()
    admin = login_as(Client(), demo["superadmin"], realm="superadmin")
    page = admin.get("/superadmin/").content.decode()
    assert "超級管理員" in page and 'action="/accounts/demo-login/agent/"' in page


def test_no_switcher_outside_demo_mode(demo, settings):
    settings.DEMO_MODE = False
    agent = login_as(Client(), demo["agent"])
    assert "/accounts/demo-login/" not in agent.get("/console/").content.decode()
