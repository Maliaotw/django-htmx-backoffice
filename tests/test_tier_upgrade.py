"""第 5 期：會員等級每晚依近一年消費自動升級（只升不降）。"""

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from django.test import Client
from django.utils import timezone

from backoffice.domain.customers import tiers
from backoffice.domain.customers.models import Customer, TierChange
from backoffice.domain.orders.models import Order
from backoffice.foundation.accounts.models import User
from backoffice.foundation.core.models import AuditLog
from backoffice.integration.crm import tiers as crm_tiers
from backoffice.platform.notifications.models import Notification
from backoffice.platform.tasks.models import TaskRun
from tests.conftest import login_as

HX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
T = Customer.Tier

# ── 判斷規則（純函式）─────────────────────────────────


@pytest.mark.parametrize(
    ("tier", "spend", "expected"),
    [
        (T.REGULAR, "9999", None),
        (T.REGULAR, "10000", T.SILVER),
        (T.REGULAR, "30000", T.GOLD),  # 一次跳兩級
        (T.SILVER, "29999.99", None),
        (T.SILVER, "30000", T.GOLD),
        (T.GOLD, "999999", None),  # 已經最高
        (T.BUSINESS, "999999", None),  # 企業客戶不參與
    ],
)
def test_upgrade_target(tier, spend, expected):
    assert tiers.upgrade_target(tier, Decimal(spend)) == expected


# ── 從訂單算 ──────────────────────────────────────────

_seq = iter(range(100000))


def _paid(customer, total, *, days_ago=10, kind=Order.Kind.SALE, status=Order.Status.COMPLETED):
    at = timezone.now() - timedelta(days=days_ago)
    return Order.objects.create(
        number=f"TU{next(_seq):06d}",
        customer=customer,
        kind=kind,
        status=status,
        total=Decimal(total),
        placed_at=at,
        paid_at=at,
    )


@pytest.fixture
def people(demo):
    def make(n, tier=T.REGULAR, *, with_account=False):
        user = None
        if with_account:
            user = User.objects.create_user(
                email=f"member{n}@example.com",
                password="pw-123456789",
                name=f"會員{n}",
                kind=User.Kind.CUSTOMER,
            )
        return Customer.objects.create(number=f"C-8{n:05d}", name=f"會員{n}", tier=tier, user=user)

    rich = make(1, with_account=True)
    _paid(rich, "6000")
    _paid(rich, "6000", days_ago=200)
    jumper = make(2)
    _paid(jumper, "31000")
    almost = make(3)
    _paid(almost, "9000")
    _paid(almost, "5000", days_ago=400)  # 超過一年不算
    _paid(almost, "5000", status=Order.Status.CANCELLED)  # 取消不算
    _paid(almost, "5000", kind=Order.Kind.EXCHANGE)  # 換貨單不算
    silver = make(4, T.SILVER)
    _paid(silver, "29000")
    business = make(5, T.BUSINESS)
    _paid(business, "90000")
    gone = make(6)
    _paid(gone, "50000")
    Customer.all_objects.filter(pk=gone.pk).update(deleted_at=timezone.now())  # 軟刪除的客戶不升級
    return {
        "rich": rich,
        "jumper": jumper,
        "almost": almost,
        "silver": silver,
        "business": business,
        "gone": gone,
    }


def _tier(c):
    return Customer.all_objects.get(pk=c.pk).tier


def test_upgrade_only_customers_past_the_threshold(people):
    changes = crm_tiers.upgrade()
    assert {c.customer_id for c in changes} == {people["rich"].pk, people["jumper"].pk}
    assert _tier(people["rich"]) == T.SILVER
    assert _tier(people["jumper"]) == T.GOLD
    for key in ("almost", "silver", "business", "gone"):
        assert _tier(people[key]) == people[key].tier
    change = TierChange.objects.get(customer=people["jumper"])
    assert (change.from_tier, change.to_tier, change.spend) == (T.REGULAR, T.GOLD, Decimal("31000"))


def test_upgrade_writes_audit_and_notifies_the_member(people):
    crm_tiers.upgrade()
    log = AuditLog.objects.get(action="客戶.等級自動升級", target_id=str(people["rich"].pk))
    assert log.actor is None and log.changes == {"tier": ["regular", "silver"]} and "12,000" in log.reason
    note = Notification.objects.get(recipient=people["rich"].user, type="customers.tier_upgraded")
    assert "銀卡" in note.title and note.url == "/me/"


def test_rerun_is_idempotent(people):
    first = crm_tiers.upgrade()
    second = crm_tiers.upgrade()
    assert len(first) == 2 and second == []
    assert TierChange.objects.count() == 2
    assert AuditLog.objects.filter(action="客戶.等級自動升級").count() == 2


def test_never_downgrades(people):
    gold = Customer.objects.create(number="C-899999", name="金卡沒消費", tier=T.GOLD)
    crm_tiers.upgrade()
    assert _tier(gold) == T.GOLD


def test_nightly_task_is_tracked_and_scheduled(people):
    from backoffice.integration.crm.tasks import upgrade_tiers
    from backoffice.platform.tasks.schedule import PERIODIC

    assert PERIODIC["customers.upgrade_tiers"].hour_setting == "customers.tier_upgrade_hour"
    cast(Any, upgrade_tiers).delay()
    run = TaskRun.objects.get(task_name="customers.upgrade_tiers")
    assert run.status == TaskRun.Status.SUCCEEDED
    assert run.result == {"upgraded": 2, "by_tier": {"銀卡": 1, "金卡": 1}}


# ── 畫面 ──────────────────────────────────────────────


def test_tiers_page_shows_recent_upgrades_and_manual_run(demo, people, run_on_commit):
    c = login_as(Client(), demo["manager"])
    html = c.get("/console/pricing/tiers/").content.decode()
    assert "立即檢查升級" in html and "還沒有客戶自動升級" in html
    r = run_on_commit(c.post, "/console/pricing/tiers/upgrade/", **HX)
    assert r.status_code == 204 or r.status_code == 200
    assert "會員等級" in json.loads(r.headers["HX-Trigger"])["toast"]["message"]
    run = TaskRun.objects.get(task_name="customers.upgrade_tiers", owner=demo["manager"])
    assert run.status == "succeeded"
    assert AuditLog.objects.filter(action="會員等級.手動升級", actor=demo["manager"]).exists()
    html = c.get("/console/pricing/tiers/").content.decode()
    assert "最近升級" in html and "會員2" in html and "金卡" in html


def test_manual_run_needs_permission(demo):
    # 營運主管看得到會員等級頁，但不能手動升級
    c = login_as(Client(), demo["ops"])
    assert c.get("/console/pricing/tiers/").status_code == 200
    assert "立即檢查升級" not in c.get("/console/pricing/tiers/").content.decode()
    assert c.post("/console/pricing/tiers/upgrade/", **HX).status_code == 403
