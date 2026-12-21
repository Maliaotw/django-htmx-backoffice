"""用中文問報表：AI 只能從這個人看得到的報表裡選，Django 再驗一次，執行走一般的報表流程。"""

import time
from datetime import datetime

import jwt
import pytest
from django.http import Http404
from django.utils import timezone
from fastapi.testclient import TestClient

from ai_contracts import JWT_AUDIENCE, JWT_ISSUER, Completion, ReportQueryPlan
from ai_svc import main as svc
from ai_svc.providers.fake import FakeLLMClient
from ai_svc.secrets import jwt_secret
from backoffice.foundation.core.exceptions import DomainError
from backoffice.integration.reporting import reports as report_impl
from backoffice.platform.ai.models import AICall
from backoffice.platform.dataio import asks, reports
from backoffice.platform.dataio.models import ReportQuery
from tests.conftest import login_as, make_role, make_staff
from tests.test_inventory import api


@pytest.fixture
def run_on_commit(django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        yield


def _plan(monkeypatch, **plan):
    """讓假模型回指定的提案，測 Django 這一端的防線。"""

    def fake(self, data):
        return Completion(
            data=ReportQueryPlan(**plan).model_dump(),
            input_tokens=1,
            output_tokens=1,
            cost_usd=0,
            model="m",
            provider="fake",
        )

    monkeypatch.setattr(FakeLLMClient, "plan_report_query", fake)


def test_manager_asks_last_month_return_reasons(demo, client):
    manager = demo["manager"]
    query = asks.ask(manager, "上個月退貨原因")
    assert query.status == "planned" and query.report_key == "aftersales.reasons"
    assert query.params == {"days": "last_month", "type": "return"}
    info = asks.describe(manager, query)
    assert ("期間", "上個月") in info["chips"] and ("類型", "只看退貨") in info["chips"]
    assert "全部部門" in info["scope_note"]
    # 理由只列真的詞：「退貨原因」中間的「貨原」不算
    assert "「退貨」" in query.rationale and "「貨原」" not in query.rationale
    call = AICall.objects.get(pk=query.ai_call_id)
    assert call.purpose == "report_query" and call.status == "ok" and call.target_id == query.number

    login_as(client, manager)
    page = client.post("/console/reports/ask/", {"question": "上個月退貨原因"}, HTTP_HX_REQUEST="true")
    html = page.content.decode()
    assert "我會執行「退換貨原因分布」" in html and "期間：上個月" in html
    assert "AI 建議" in html  # 規格：AI 結果一律標示「AI 建議」
    number = ReportQuery.objects.filter(user=manager).first().number
    run = client.post(f"/console/reports/ask/{number}/run/", HTTP_HX_REQUEST="true")
    target = run["HX-Redirect"]
    assert target.startswith("/console/reports/aftersales.reasons/?") and "days=last_month" in target
    detail = client.get(target).content.decode()
    assert "你問的是「上個月退貨原因」" in detail
    assert ReportQuery.objects.get(number=number).executed_at is not None


def test_cs_lead_asking_about_stock_gets_no_report(demo, client):
    lead = demo["cs-lead"]
    query = asks.ask(lead, "北倉庫存還剩多少")
    assert query.status == "unanswerable" and query.report_key == ""
    login_as(client, lead)
    html = client.post(
        "/console/reports/ask/", {"question": "北倉庫存還剩多少"}, HTTP_HX_REQUEST="true"
    ).content.decode()
    assert "你看得到的報表裡，沒有能回答這個問題的" in html


def test_user_with_no_reports_is_told_so(demo, client):
    role = make_role("report-only", ["dataio.report.view", "ai.report_query.run"])
    user = make_staff("nobody@demo.test", dept=demo["agent"].department, roles=[role])
    assert asks.catalog(user) == []
    login_as(client, user)
    html = client.post(
        "/console/reports/ask/", {"question": "營收多少"}, HTTP_HX_REQUEST="true"
    ).content.decode()
    assert "目前沒有你能看的報表" in html


def test_only_permitted_reports_are_sent_to_the_model(demo, monkeypatch):
    seen = {}
    original = FakeLLMClient.plan_report_query

    def spy(self, data):
        seen["keys"] = {r.key for r in data.reports}
        return original(self, data)

    monkeypatch.setattr(FakeLLMClient, "plan_report_query", spy)
    asks.ask(demo["cs-lead"], "退款")
    assert seen["keys"] == {d.key for d in reports.available(demo["cs-lead"])}
    assert not any(k.startswith("inventory.") for k in seen["keys"])  # 客服主管沒有庫存權限


def test_model_picking_a_report_outside_the_list_is_rejected(demo, monkeypatch, client):
    _plan(monkeypatch, report_key="inventory.low_stock", params={}, confidence=0.9)
    query = asks.ask(demo["cs-lead"], "庫存")
    assert query.status == "rejected" and query.report_key == ""
    assert AICall.objects.get(pk=query.ai_call_id).status == "invalid"
    with pytest.raises(DomainError):
        asks.execute(demo["cs-lead"], query)
    _plan(monkeypatch, report_key="no.such_report", params={}, confidence=0.9)
    assert asks.ask(demo["cs-lead"], "隨便").status == "rejected"


def test_invalid_params_fall_back_to_defaults(demo, monkeypatch):
    _plan(monkeypatch, report_key="aftersales.reasons", params={"days": "999", "hack": "1"}, confidence=0.9)
    query = asks.ask(demo["manager"], "退貨原因")
    assert query.status == "planned" and query.params == {"days": "30", "type": "all"}
    assert set(query.dropped) == {"期間", "hack"}


def test_execute_checks_permissions_again(demo, monkeypatch):
    query = asks.ask(demo["manager"], "上個月退貨原因")
    with pytest.raises(Http404):  # 別人的提問看不到
        asks.execute(demo["cs-lead"], query)
    definition, params, _result = asks.execute(demo["manager"], query)
    assert definition.key == "aftersales.reasons" and params["days"] == "last_month"


def test_scope_note_names_the_department(demo):
    lead = demo["cs-lead"]
    note = reports.scope_note(lead, reports.get("aftersales.reasons"))
    assert lead.department.name in note and "只算你看得到的工單" in note


def test_question_is_masked_before_sending(demo, monkeypatch):
    seen = {}
    original = FakeLLMClient.plan_report_query

    def spy(self, data):
        seen["q"] = data.question
        return original(self, data)

    monkeypatch.setattr(FakeLLMClient, "plan_report_query", spy)
    query = asks.ask(demo["manager"], "0912-345-678 的客戶上個月退貨原因")
    assert "0912" not in seen["q"] and query.question.startswith("0912")  # 存的是原問題，送出的是遮罩過的


def test_daily_limit(demo):
    from backoffice.platform.sysconfig.services import set_many

    set_many(demo["superadmin"], {"dataio.ask_daily_limit": 1})
    asks.ask(demo["manager"], "營收")
    with pytest.raises(DomainError, match="提問次數"):
        asks.ask(demo["manager"], "營收")


def test_last_month_window(monkeypatch):
    tz = timezone.get_current_timezone()
    now = datetime(2026, 3, 15, 10, 0, tzinfo=tz)
    monkeypatch.setattr(timezone, "now", lambda: now)
    start, end = report_impl._window("last_month")
    assert timezone.localtime(start) == datetime(2026, 2, 1, tzinfo=tz)
    assert timezone.localtime(end) == datetime(2026, 3, 1, tzinfo=tz)
    start, end = report_impl._window("this_month")
    assert timezone.localtime(start) == datetime(2026, 3, 1, tzinfo=tz) and end == now


def test_api_ask_and_execute(demo):
    client = api(demo["manager"])
    resp = client.post("/api/v1/ai/report-queries", {"question": "上個月退貨原因"}, format="json")
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["status"] == "planned" and body["report_key"] == "aftersales.reasons"
    assert {"label": "期間", "value": "上個月"} in body["chips"]
    run = client.post(f"/api/v1/ai/report-queries/{body['number']}/execute")
    assert run.status_code == 200 and run.json()["params"]["days"] == "last_month"
    other = api(demo["cs-lead"]).post(f"/api/v1/ai/report-queries/{body['number']}/execute")
    assert other.status_code == 404


def test_ai_svc_report_endpoint_needs_its_own_purpose(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.delenv("AI_SVC_JWT_SECRET", raising=False)
    now = int(time.time())

    def token(sub):
        claims = {"iss": JWT_ISSUER, "aud": JWT_AUDIENCE, "sub": sub, "iat": now, "exp": now + 60}
        return jwt.encode(claims, jwt_secret("test-secret"), algorithm="HS256")

    body = {
        "question": "營收",
        "today": "2026-12-20",
        "reports": [{"key": "sales.daily_revenue", "title": "每日營收", "group": "銷售"}],
    }
    http = TestClient(svc.app)
    ok = http.post(
        "/v1/report-query/plan", json=body, headers={"Authorization": f"Bearer {token('report_query')}"}
    )
    assert ok.status_code == 200 and ok.json()["data"]["report_key"] == "sales.daily_revenue"
    wrong = http.post(
        "/v1/report-query/plan",
        json=body,
        headers={"Authorization": f"Bearer {token('ticket_classification')}"},
    )
    assert wrong.status_code == 403


# ── 對抗審查找到的問題（先寫成失敗的測試再修） ──────────────


@pytest.mark.parametrize("who", ["cs-lead", "warehouse", "sales"])
def test_scope_note_says_company_wide_for_reports_not_split_by_department(demo, who):
    user = demo[who]
    note = reports.scope_note(user, reports.get("sales.daily_revenue"))
    assert "全公司" in note and user.department.name not in note
    dept_note = reports.scope_note(demo["cs-lead"], reports.get("aftersales.reasons"))
    assert demo["cs-lead"].department.name in dept_note


@pytest.mark.parametrize(
    "text", ["+886 912 345 678 的客戶退貨", "+886-912-345-678", "0912.345.678 退貨", "(02)2345-6789 的訂單"]
)
def test_more_phone_formats_are_masked(text):
    from backoffice.foundation.core.pii import scrub_text

    assert "345" not in scrub_text(text)


def test_read_only_demo_token_cannot_trigger_ai(demo):
    from backoffice.foundation.accounts.services.tokens import DEMO_TOKEN_SCOPES

    resp = api(demo["cs-lead"], scopes=DEMO_TOKEN_SCOPES).post(
        "/api/v1/ai/report-queries", {"question": "上個月退貨原因"}, format="json"
    )
    assert resp.status_code == 403 and not AICall.objects.exists()


def test_location_header_is_reachable_and_five_digit_numbers_work(demo):
    client = api(demo["manager"])
    resp = client.post("/api/v1/ai/report-queries", {"question": "上個月退貨原因"}, format="json")
    assert client.get(resp["Location"]).status_code == 200
    query = ReportQuery.objects.get(number=resp.json()["number"])
    big = query.number.rsplit("-", 1)[0] + "-10000"
    ReportQuery.objects.filter(pk=query.pk).update(number=big)
    assert client.post(f"/api/v1/ai/report-queries/{big}/execute").status_code == 200
