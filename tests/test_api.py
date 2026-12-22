"""REST API：認證、權限、範圍、ETag、冪等、分頁、限流、個資稽核，以及 OpenAPI 與權限的對照。"""

import json

import pytest
from rest_framework.test import APIClient

from backoffice.domain.aftersales import services
from backoffice.domain.aftersales.models import Ticket
from backoffice.foundation.accounts.services import tokens
from backoffice.foundation.core.models import AuditLog

pytestmark = pytest.mark.django_db
API = "/api/v1"


def client_for(user, scopes=("*",)):
    _, plaintext = tokens.create_token(user, name="測試", scopes=list(scopes))
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {plaintext}")
    return c


@pytest.fixture
def ticket(demo, shop):
    return services.create_ticket(
        demo["agent"],
        customer=shop["other"],
        order=shop["others"],
        type="return",
        subject="大衣想退",
        description="想退貨",
        lines=[services.LineIn(shop["other_line"], 1)],
    )


def test_unauthenticated_is_401_problem_json(demo):
    r = APIClient().get(f"{API}/tickets")
    assert r.status_code == 401 and r["Content-Type"].startswith("application/problem+json")
    assert r.json()["code"] == "not_authenticated" and r["WWW-Authenticate"] == "Bearer"
    r = APIClient(HTTP_AUTHORIZATION="Bearer bo_pat_nope").get(f"{API}/me")
    assert r.status_code == 401


def test_me_lists_effective_permissions_and_token(demo):
    c = client_for(demo["agent"], scopes=["*.view"])
    body = c.get(f"{API}/me").json()
    assert "aftersales.ticket.view" in body["permissions"]
    assert "aftersales.ticket.reply" not in body["permissions"]  # 權杖 scope 只到 view
    assert body["token"]["scopes"] == ["*.view"]


def test_token_scope_cannot_exceed_role(demo):
    from backoffice.foundation.core.exceptions import DomainError

    with pytest.raises(DomainError):
        tokens.create_token(demo["agent"], name="x", scopes=["aftersales.ticket.approve"])


def test_revoked_and_customer_tokens_rejected(demo):
    token, plaintext = tokens.create_token(demo["agent"], name="x", scopes=["*.view"])
    tokens.revoke(demo["agent"], token)
    assert APIClient(HTTP_AUTHORIZATION=f"Bearer {plaintext}").get(f"{API}/me").status_code == 401
    from backoffice.foundation.core.exceptions import DomainError

    with pytest.raises(DomainError):
        tokens.create_token(demo["customer"], name="x", scopes=["*"])


def test_403_names_missing_permission(demo, ticket):
    c = client_for(demo["warehouse"])
    r = c.get(f"{API}/tickets")
    assert r.status_code == 403 and r.json()["missing_permission"] == "aftersales.ticket.view"


def test_out_of_scope_ticket_is_404(demo, ticket):
    assert client_for(demo["agent"]).get(f"{API}/tickets/{ticket.pk}").status_code == 200
    r = client_for(demo["agent2"]).get(f"{API}/tickets/{ticket.pk}")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    ids = [t["id"] for t in client_for(demo["agent2"]).get(f"{API}/tickets").json()["items"]]
    assert str(ticket.pk) not in ids


def test_etag_if_match_412_428(demo, ticket):
    c = client_for(demo["agent"])
    r = c.get(f"{API}/tickets/{ticket.pk}")
    etag = r["ETag"]
    assert r.status_code == 200 and etag == f'"{r.json()["version"]}"'
    assert c.patch(f"{API}/tickets/{ticket.pk}", {"priority": 3}, format="json").status_code == 428
    r = c.patch(f"{API}/tickets/{ticket.pk}", {"priority": 3}, format="json", HTTP_IF_MATCH=etag)
    assert r.status_code == 200 and r.json()["priority"] == 3 and r["ETag"] != etag
    r = c.patch(f"{API}/tickets/{ticket.pk}", {"priority": 1}, format="json", HTTP_IF_MATCH=etag)
    assert r.status_code == 412 and r.json()["code"] == "precondition_failed"


def test_validation_and_transition_errors(demo, ticket):
    c = client_for(demo["cs-lead"])
    etag = c.get(f"{API}/tickets/{ticket.pk}")["ETag"]
    r = c.patch(f"{API}/tickets/{ticket.pk}", {"priority": 9}, format="json", HTTP_IF_MATCH=etag)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "priority"
    r = c.post(f"{API}/tickets/{ticket.pk}/close", {}, format="json", HTTP_IF_MATCH=etag)
    assert r.status_code == 409 and r.json()["code"] == "invalid_transition"
    r = c.post(f"{API}/tickets/{ticket.pk}/reject", {}, format="json", HTTP_IF_MATCH=etag)
    assert r.status_code == 422


def test_full_flow_over_api(demo, shop):
    agent, lead = client_for(demo["agent"]), client_for(demo["cs-lead"])
    body = {
        "order_id": str(shop["others"].pk),
        "type": "return",
        "description": "大衣有破洞想退貨",
        "lines": [{"order_line_id": str(shop["other_line"].pk), "quantity": 1, "reason": "瑕疵"}],
    }
    r = agent.post(f"{API}/tickets", body, format="json", HTTP_IDEMPOTENCY_KEY="k-1")
    assert r.status_code == 201, r.json()
    tid = r.json()["id"]
    again = agent.post(f"{API}/tickets", body, format="json", HTTP_IDEMPOTENCY_KEY="k-1")
    assert again.status_code == 201 and again.json()["id"] == tid and again["Idempotent-Replayed"] == "true"
    assert Ticket.objects.count() == 1
    other = agent.post(
        f"{API}/tickets", {**body, "description": "別的"}, format="json", HTTP_IDEMPOTENCY_KEY="k-1"
    )
    assert other.status_code == 422 and other.json()["code"] == "idempotency_key_reused"

    etag = agent.get(f"{API}/tickets/{tid}")["ETag"]
    r = agent.post(
        f"{API}/tickets/{tid}/assign",
        {"assignee_id": str(demo["agent"].pk)},
        format="json",
        HTTP_IF_MATCH=etag,
    )
    assert r.status_code == 200 and r.json()["status"] == "in_progress"
    r = agent.post(
        f"{API}/tickets/{tid}/messages", {"visibility": "public", "body": "幫您處理"}, format="json"
    )
    assert r.status_code == 201
    agent.post(f"{API}/tickets/{tid}/messages", {"visibility": "internal", "body": "內部備註"}, format="json")
    msgs = agent.get(f"{API}/tickets/{tid}/messages?limit=1").json()
    assert len(msgs["items"]) == 1 and msgs["next_cursor"]
    nxt = agent.get(f"{API}/tickets/{tid}/messages?limit=1&cursor={msgs['next_cursor']}").json()
    assert nxt["items"] and nxt["items"][0]["id"] != msgs["items"][0]["id"]

    etag = lead.get(f"{API}/tickets/{tid}")["ETag"]
    assert agent.post(f"{API}/tickets/{tid}/approve", HTTP_IF_MATCH=etag).status_code == 403
    r = lead.post(f"{API}/tickets/{tid}/approve", HTTP_IF_MATCH=etag)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    events = agent.get(f"{API}/tickets/{tid}/events").json()["items"]
    assert {"created", "assigned", "status_changed"} <= {e["kind"] for e in events}


def test_ai_suggestion_review_and_rerun(demo, shop, run_on_commit, settings):
    c = client_for(demo["cs-lead"])
    t = run_on_commit(
        services.create_ticket,
        demo["agent"],
        customer=shop["other"],
        order=shop["others"],
        type="exchange",
        subject="尺寸",
        description="尺寸太大想換小一號",
        lines=[services.LineIn(shop["other_line"], 1)],
    )
    s = c.get(f"{API}/tickets/{t.pk}/ai-suggestion").json()
    assert s["status"] == "ready" and s["sub_reason"] == "size"
    r = c.post(
        f"{API}/tickets/{t.pk}/ai-suggestion/review",
        {"decision": "modify", "final": {"priority": 4}},
        format="json",
    )
    assert r.status_code == 200 and r.json()["priority"] == 4
    r = c.post(f"{API}/tickets/{t.pk}/ai-suggestion/rerun")
    assert r.status_code == 202 and r["Location"].startswith("/api/v1/tasks/")
    assert c.get(r["Location"]).status_code == 200
    acc = c.get(f"{API}/ai/accuracy").json()
    assert acc["reviewed_count"] == 1
    # 客服專員沒有 ai.classify.run
    assert client_for(demo["agent"]).post(f"{API}/tickets/{t.pk}/ai-suggestion/rerun").status_code == 403


def test_customer_pii_masked_in_list_and_audited_on_reveal(demo, shop):
    agent = client_for(demo["agent"])
    row = next(x for x in agent.get(f"{API}/customers").json()["items"] if x["number"] == "C-000001")
    assert row["pii_masked"] and "1222" not in row["phone"].replace("-", "")[:7]
    detail = agent.get(f"{API}/customers/{shop['other'].pk}").json()
    assert detail["pii_masked"]  # 客服專員沒有個資權
    assert not AuditLog.objects.filter(action="個資.查看").exists()
    lead = client_for(demo["cs-lead"])
    detail = lead.get(f"{API}/customers/{shop['other'].pk}").json()
    assert detail["phone"] == "0922-111-222" and not detail["pii_masked"]
    assert AuditLog.objects.filter(action="個資.查看", actor=demo["cs-lead"]).count() == 1


def test_sku_cost_only_with_view_cost(demo, shop):
    rows = client_for(demo["agent"]).get(f"{API}/skus").json()["items"]
    assert rows and "cost" not in rows[0]
    # 業務主管（manager）有看成本的權限
    rows = client_for(demo["manager"]).get(f"{API}/skus").json()["items"]
    assert rows[0]["cost"]["currency"] == "TWD"


def test_session_auth_uses_console_cookie(demo, client):
    from tests.conftest import login_as

    login_as(client, demo["agent"])
    assert client.get(f"{API}/me").status_code == 200
    portal = login_as(type(client)(), demo["customer"], realm="portal")
    assert portal.get(f"{API}/me").status_code == 401


def test_throttle_returns_429(demo):
    from backoffice.platform.sysconfig.services import set_many

    set_many(demo["superadmin"], {"api.rate_user": 3})
    c = client_for(demo["agent"])
    codes = [c.get(f"{API}/me").status_code for _ in range(4)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


def test_schema_operations_all_have_permissions(demo, client):
    from django.urls import reverse

    schema = json.loads(client.get(reverse("api:schema")).content)
    ops = [
        (path, method, op)
        for path, item in schema["paths"].items()
        for method, op in item.items()
        if method in {"get", "post", "patch", "put", "delete"}
    ]
    # 第 1 期 33 + 2a 庫存 8 + 2b 退貨驗收 3 + 2c 定價與下單 10 + 2d 報表、匯入、前台 16 + 3a 客戶關係 5
    # + SKU 修改 1
    assert len(ops) == 79
    assert all("x-permission" in op for _, _, op in ops)
    assert "bearerAuth" in schema["components"]["securitySchemes"]


def test_every_endpoint_enforces_its_documented_permission(demo, shop, ticket, client):
    """權限矩陣：用 OpenAPI 的 x-permission，對每個端點拿「少一個碼」的權杖打，應該 403。"""
    from django.urls import reverse

    from backoffice.foundation.accounts.permissions import effective_codes

    schema = json.loads(client.get(reverse("api:schema")).content)
    lead = demo["cs-lead"]
    lead_codes = effective_codes(lead)
    checked = 0
    for path, item in schema["paths"].items():
        for method, op in item.items():
            code = op.get("x-permission")
            if (
                method not in {"get", "post", "patch"}
                or code in (None, "LOGIN", "PUBLIC")
                or code not in lead_codes
            ):
                continue
            scopes = sorted(lead_codes - {code})
            c = client_for(lead, scopes=scopes)
            url = API + path.replace("{ticket_id}", str(ticket.pk)).replace(
                "{customer_id}", str(shop["other"].pk)
            )
            url = url.replace("{order_id}", str(shop["others"].pk)).replace("{sku_id}", str(shop["tee"].pk))
            url = url.replace("{task_id}", "00000000-0000-0000-0000-000000000000")
            url = url.replace("{notification_id}", "00000000-0000-0000-0000-000000000000")
            url = url.replace("{report_key}", "sales.daily_revenue")
            url = url.replace("{query_number}", "RQ-20260101-0001")
            r = getattr(c, method)(url, {}, format="json", HTTP_IF_MATCH='"1"')
            assert r.status_code == 403, (method, path, code, r.status_code)
            assert r.json()["missing_permission"] == code
            checked += 1
    assert checked >= 15


def test_deadlock_from_postgres_becomes_409_with_retry_after():
    """死結或可序列化衝突（Postgres 砍掉交易）回 409 讓用戶端重送，不是 500。"""
    from django.db import OperationalError
    from psycopg import errors

    from backoffice.interfaces.api.exceptions import handler

    exc = OperationalError("deadlock detected")
    exc.__cause__ = errors.DeadlockDetected("deadlock detected")
    r = handler(exc, {})
    assert r.status_code == 409 and r.data["code"] == "concurrency_conflict" and r["Retry-After"] == "1"
    other = OperationalError("server closed the connection")
    assert handler(other, {}) is None  # 其他資料庫錯誤照舊（500）
