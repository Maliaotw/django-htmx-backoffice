"""第 3 期 3a：RFM 分群、客戶 360、互動紀錄、分群名單匯出、分群活動價格規則。"""

import itertools
import json
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from backoffice.domain.customers import segments
from backoffice.domain.customers import services as customers
from backoffice.domain.customers.models import Customer, Interaction, SegmentRun, SegmentSnapshot
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.exceptions import MissingPermission
from backoffice.foundation.core.exceptions import DomainError
from backoffice.foundation.core.models import AuditLog
from backoffice.integration.crm import rfm
from backoffice.platform.notifications.models import Notification
from backoffice.platform.tasks.models import TaskRun
from tests.conftest import login_as
from tests.test_inventory import api

HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


# ── 分數與分群規則（純函式）──────────────────────────


def test_quantile_scores_are_1_to_5_and_ties_share_a_score():
    score = segments.quantile_scorer([1, 1, 1, 1, 2, 3, 4, 5, 6, 7])
    assert score(1) == 2  # 4 個並列最低：同分，取中間名次
    assert [score(v) for v in (2, 4, 7)] == [3, 4, 5]
    assert segments.quantile_scorer([5, 5, 5])(5) == 3  # 大家都一樣：中間分
    assert segments.quantile_scorer([9])(9) == 3  # 只有一位客戶
    assert all(1 <= score(v) <= 5 for v in range(-5, 20))


def test_every_rfm_combination_lands_in_exactly_one_known_segment():
    for r, f, m in itertools.product(range(1, 6), repeat=3):
        assert segments.classify(r, f, m) in segments.BY_KEY
    assert segments.classify(5, 5, 5) == "champions"
    assert segments.classify(1, 4, 2) == "at_risk"  # 以前常買、現在不來
    assert segments.classify(2, 1, 5) == "at_risk"  # 只買一次但買很多
    assert segments.classify(5, 1, 1) == "new"
    assert segments.classify(1, 1, 1) == "hibernating"


def test_explanation_reads_as_a_sentence():
    assert (
        segments.explain(0, 3, Decimal("4200"), 365)
        == "最近一次下單是今天，近 12 個月買了 3 次，共 NT$4,200。"
    )
    assert "12 天前" in segments.explain(12, 8, 42300, 365)
    assert "還沒有分群" in segments.explain(None, 0, 0, 365)


# ── 從訂單重算 ────────────────────────────────────────


def _orders(customer, *, days_ago, totals, kind=Order.Kind.SALE, status=Order.Status.COMPLETED):
    now = timezone.now()
    for i, total in enumerate(totals):
        Order.objects.create(
            number=f"T{customer.number[-6:]}{days_ago:03d}{i}{kind[0]}{status[:2]}",
            customer=customer,
            kind=kind,
            status=status,
            total=Decimal(total),
            placed_at=now - timedelta(days=days_ago + i),
        )


@pytest.fixture
def crowd(demo):
    """10 位客戶：越後面的越近、越常買、買越多；另一位只有已取消和換貨單，不該被分群。"""
    people = []
    for i in range(10):
        c = Customer.objects.create(number=f"C-9{i:05d}", name=f"客戶{i}", email=f"c{i}@example.com")
        _orders(c, days_ago=100 - i * 10, totals=[1000 * (i + 1)] * (i % 5 + 1))
        people.append(c)
    ghost = Customer.objects.create(number="C-999999", name="只有取消單")
    _orders(ghost, days_ago=1, totals=[9999], status=Order.Status.CANCELLED)
    _orders(ghost, days_ago=1, totals=[0], kind=Order.Kind.EXCHANGE)
    return people, ghost


def test_recompute_scores_customers_and_skips_cancelled_and_exchange(crowd):
    people, ghost = crowd
    run = rfm.recompute()
    assert run.customers == 10 and sum(run.counts.values()) == 10
    best, worst = Customer.objects.get(pk=people[-1].pk), Customer.objects.get(pk=people[0].pk)
    assert best.r_score == 5 and best.m_score == 5 and best.segment
    assert worst.r_score == 1
    assert Customer.objects.get(pk=ghost.pk).segment == ""
    snap = SegmentSnapshot.objects.get(run=run, customer=people[-1])
    assert snap.frequency == 5 and snap.recency_days == 10


def test_recompute_keeps_history_and_clears_customers_who_stopped_buying(crowd, demo):
    from backoffice.platform.sysconfig import services as sysconfig

    sysconfig.set_many(demo["superadmin"], {"customers.rfm_keep_runs": 2})
    people, _ = crowd
    for _ in range(3):
        rfm.recompute()
    assert SegmentRun.objects.count() == 2  # 只留最近兩次
    Order.objects.filter(customer=people[0]).update(placed_at=timezone.now() - timedelta(days=800))
    rfm.recompute()
    assert Customer.objects.get(pk=people[0].pk).segment == ""


def test_nightly_task_is_tracked_and_scheduled(crowd):
    from backoffice.integration.crm.tasks import compute_segments
    from backoffice.platform.tasks.schedule import PERIODIC

    assert PERIODIC["customers.compute_segments"].hour_setting == "customers.rfm_hour"
    compute_segments.delay()
    run = TaskRun.objects.get(task_name="customers.compute_segments")
    assert run.status == TaskRun.Status.SUCCEEDED and run.result["customers"] == 10


# ── 互動紀錄 ──────────────────────────────────────────


def test_add_interaction_needs_permission_and_writes_audit_without_content(demo, shop):
    me = shop["me"]
    item = customers.add_interaction(
        demo["sales"], me, kind="call_out", summary="回流關懷", body="手機 0912-345-678"
    )
    assert item.created_by == demo["sales"]
    log = AuditLog.objects.get(action="客戶.新增互動")
    assert "0912" not in json.dumps(log.changes, ensure_ascii=False) and "0912" not in log.target_repr
    with pytest.raises(MissingPermission):
        customers.add_interaction(demo["warehouse"], me, kind="note", summary="x")
    with pytest.raises(DomainError):
        customers.add_interaction(demo["sales"], me, kind="note", summary="  ")
    with pytest.raises(DomainError):
        customers.add_interaction(
            demo["sales"], me, kind="note", summary="未來", occurred_at=timezone.now() + timedelta(days=1)
        )


def test_interaction_modal_creates_and_refreshes_tab(demo, shop):
    c = login_as(Client(), demo["agent"])
    url = f"/console/customers/{shop['me'].number}/interactions/new/"
    assert "新增互動紀錄" in c.get(url, **HX).content.decode()
    r = c.post(url, {"kind": "call_in", "summary": "詢問換貨進度", "body": ""}, **HX)
    assert r.status_code == 200 and "customer:changed" in r.headers["HX-Trigger"]
    assert Interaction.objects.filter(customer=shop["me"], summary="詢問換貨進度").exists()
    r = c.post(url, {"kind": "", "summary": ""}, **HX)
    assert r.status_code == 422
    assert login_as(Client(), demo["manager"]).get(url, **HX).status_code == 403  # 店長只能看


# ── 畫面 ──────────────────────────────────────────────


def test_segments_page_cards_heatmap_and_recompute(demo, crowd, run_on_commit):
    rfm.recompute()
    c = login_as(Client(), demo["sales"])
    html = c.get("/console/segments/").content.decode()
    assert "R × F 熱度圖" in html and "冠軍客戶" in html and "需喚回" in html
    assert "/console/customers/?r=5&amp;f=" in html  # 格子連到篩好的列表
    r = run_on_commit(c.post, "/console/segments/recompute/", **HX)
    assert r.status_code == 200 and "重算分群" in json.loads(r.headers["HX-Trigger"])["toast"]["message"]
    assert (
        TaskRun.objects.get(task_name="customers.compute_segments", owner=demo["sales"]).status == "succeeded"
    )
    assert login_as(Client(), demo["agent"]).get("/console/segments/").status_code == 403
    assert login_as(Client(), demo["ops"]).post("/console/segments/recompute/", **HX).status_code == 403


def test_customer_list_filters_by_segment_and_offers_export(demo, crowd):
    rfm.recompute()
    target = Customer.objects.exclude(segment="").first()
    c = login_as(Client(), demo["sales"])
    html = c.get(f"/console/customers/?segment={target.segment}").content.decode()
    assert target.name in html and "匯出「" in html
    others = Customer.objects.exclude(segment=target.segment).exclude(segment="")
    assert all(o.name not in html for o in others if o.name != target.name)
    html = c.get(f"/console/customers/?r={target.r_score}&f={target.f_score}").content.decode()
    assert target.name in html
    # 沒有分群權限：沒有分群欄、篩選被忽略
    agent_html = (
        login_as(Client(), demo["agent"]).get(f"/console/customers/?segment={target.segment}").content
    )
    assert "匯出「" not in agent_html.decode() and "RFM " not in agent_html.decode()


def test_export_segment_list_masks_contact_and_notification_links_download(demo, crowd, run_on_commit):
    rfm.recompute()
    seg = Customer.objects.exclude(segment="").first().segment
    c = login_as(Client(), demo["sales"])
    r = run_on_commit(c.post, "/console/reports/customers.segment_list/export/", {"segment": seg}, **HX)
    assert r.status_code == 200
    run = TaskRun.objects.get(task_name="dataio.export_report", owner=demo["sales"])
    assert run.status == TaskRun.Status.SUCCEEDED, run.error
    content = run.result_file.read().decode()
    assert (
        content.startswith("\ufeff客戶編號,姓名") and "c1@example.com" not in content and "c•••@" in content
    )
    note = Notification.objects.filter(recipient=demo["sales"], type="tasks.finished").latest("created_at")
    assert note.url == f"/console/tasks/{run.pk}/download/"


def test_customer_360_tabs_respect_each_permission(demo, shop):
    me = shop["me"]
    customers.add_interaction(demo["sales"], me, kind="email", summary="寄年度優惠")
    rfm.recompute()
    sales = login_as(Client(), demo["sales"])
    html = sales.get(f"/console/customers/{me.number}/").content.decode()
    assert "互動紀錄" in html and "寄年度優惠" in html and "分群時間" in html and "工單</a>" not in html
    # 頁籤用 htmx 只換內容
    r = sales.get(
        f"/console/customers/{me.number}/?tab=interactions",
        HTTP_HX_REQUEST="true",
        HTTP_HX_TARGET="tab-panel",
    )
    assert r.content.decode().lstrip().startswith('<div id="tab-panel"')
    # 店長沒有價格權限以外的…客服沒有分群與價格權限
    agent = login_as(Client(), demo["agent"]).get(f"/console/customers/{me.number}/").content.decode()
    assert "分群時間" not in agent and "適用價格" not in agent and "寄年度優惠" in agent
    # 沒權限的頁籤直接打網址會回到概覽
    assert (
        "適用價格"
        not in login_as(Client(), demo["agent"])
        .get(f"/console/customers/{me.number}/?tab=prices")
        .content.decode()
    )


def test_dashboard_shows_segments_and_at_risk_customers_for_sales(demo, crowd):
    rfm.recompute()
    Customer.objects.filter(pk=crowd[0][0].pk).update(segment="at_risk", r_score=1, f_score=4, m_score=5)
    html = login_as(Client(), demo["sales"]).get("/console/").content.decode()
    assert "即將流失的高價值客戶" in html and crowd[0][0].name in html
    assert "即將流失" not in login_as(Client(), demo["agent"]).get("/console/").content.decode()


# ── 分群活動價格規則 ─────────────────────────────────


def test_segment_price_rule_applies_only_while_customer_is_in_segment(demo, shop):
    from backoffice.domain.pricing import selectors as pricing_selectors
    from backoffice.domain.pricing import services as pricing

    me = Customer.objects.get(pk=shop["me"].pk)
    rule = pricing.create_rule(
        demo["sales"], name="回流 9 折", kind="segment", segment="at_risk", percent_off=Decimal("10")
    )
    assert rule.status == "active" and "「需喚回」分群" in rule.target_label
    sku = shop["tee"]
    assert pricing.quote(me, [(sku, 1)]).lines[0].unit_price == sku.list_price
    Customer.objects.filter(pk=me.pk).update(segment="at_risk")
    me.refresh_from_db()
    assert pricing.quote(me, [(sku, 1)]).lines[0].unit_price < sku.list_price
    assert rule in pricing_selectors.applicable_to(me)
    with pytest.raises(DomainError):
        pricing.create_rule(demo["sales"], name="x", kind="segment", segment="", percent_off=Decimal("5"))


# ── API ──────────────────────────────────────────────


def test_api_overview_interactions_and_segments(demo, shop, crowd):
    rfm.recompute()
    me = shop["me"]
    c = api(demo["sales"])
    r = c.get(f"/api/v1/customers/{me.pk}/overview")
    assert r.status_code == 200
    body = r.json()
    assert body["customer"]["pii_masked"] is True and body["price_rules"] is not None
    assert body["segment"]["label"]
    r = c.post(f"/api/v1/customers/{me.pk}/interactions", {"kind": "visit", "summary": "拜訪"}, format="json")
    assert r.status_code == 201 and r.json()["created_by"] == demo["sales"].name
    assert c.get(f"/api/v1/customers/{me.pk}/interactions").json()["items"][0]["summary"] == "拜訪"
    segs = c.get("/api/v1/segments").json()
    assert {s["key"] for s in segs} == set(segments.BY_KEY)
    key = next(s["key"] for s in segs if s["count"])
    members = c.get(f"/api/v1/segments/{key}/customers").json()["items"]
    assert members and "•" in members[0]["email"]
    assert c.get("/api/v1/segments/nope/customers").status_code == 404
    agent = api(demo["agent"])
    assert agent.get("/api/v1/segments").status_code == 403
    overview = agent.get(f"/api/v1/customers/{me.pk}/overview").json()
    assert overview["segment"] is None and overview["price_rules"] is None


# ── 對手審查找到的問題（先寫成失敗的測試，再修）────────


def test_soft_deleted_customers_are_not_scored_listed_or_exported(demo, crowd, run_on_commit):
    people, _ = crowd
    gone = people[-1]
    Customer.all_objects.filter(pk=gone.pk).update(deleted_at=timezone.now())
    run = rfm.recompute()
    assert run.customers == 9 and not SegmentSnapshot.objects.filter(run=run, customer_id=gone.pk).exists()
    seg = Customer.objects.exclude(segment="").first().segment
    numbers = [
        m["number"] for m in api(demo["sales"]).get(f"/api/v1/segments/{seg}/customers").json()["items"]
    ]
    assert gone.number not in numbers
    run_on_commit(
        login_as(Client(), demo["sales"]).post,
        "/console/reports/customers.segment_list/export/",
        {"segment": "all"},
        **HX,
    )
    content = TaskRun.objects.get(task_name="dataio.export_report").result_file.read().decode()
    assert gone.number not in content


def test_spend_filter_and_sort_are_not_multiplied_by_tickets(demo, shop):
    from backoffice.domain.aftersales.models import Ticket

    me = shop["me"]
    real = sum(o.total for o in Order.objects.filter(customer=me, status__in=rfm.PAID, kind="sale"))
    for i in range(3):
        Ticket.objects.create(number=f"T-X-{i}", customer=me, type="inquiry", subject="問題", description="x")
    c = login_as(Client(), demo["sales"])
    html = c.get(f"/console/customers/?q={me.number}").content.decode()
    assert f"{real:,.0f}" in html
    low, high = (0, 1000) if real < 1000 else (1000, 20000) if real < 20000 else (20000, None)
    bracket = f"{low}-{high or ''}"
    assert me.name in c.get(f"/console/customers/?spent={bracket}").content.decode()


def test_single_or_tied_buyers_who_bought_today_are_not_hibernating(demo):
    solo = Customer.objects.create(number="C-800000", name="今天才買")
    _orders(solo, days_ago=0, totals=[50000, 50000, 50000])
    rfm.recompute()
    solo.refresh_from_db()
    assert solo.segment != "hibernating" and solo.r_score >= 3


def test_overview_return_rate_only_counts_tickets_the_viewer_can_see(demo, shop):
    from backoffice.domain.aftersales.models import Ticket
    from backoffice.foundation.accounts.models import Department
    from backoffice.integration.crm import overview

    Ticket.objects.create(
        number="T-SCOPE-1",
        customer=shop["me"],
        type="return",
        subject="退貨",
        description="x",
        department=Department.objects.get(code="cs-1"),
    )
    assert overview.build(demo["agent2"], shop["me"]).stats["return_rate"] in (None, 0)  # 二組看不到一組的單
    assert overview.build(demo["sales"], shop["me"]).stats["return_rate"] is None  # 沒有工單權限
    assert overview.build(demo["agent"], shop["me"]).stats["return_rate"] > 0


def test_interaction_rejects_dates_too_far_in_the_past(demo, shop):
    with pytest.raises(DomainError):
        customers.add_interaction(
            demo["sales"],
            shop["me"],
            kind="note",
            summary="很久以前",
            occurred_at=timezone.now() - timedelta(days=3700),
        )
