"""前台會員首頁：等級、優惠（不露出後台分群名稱）、進行中的售後、最近訂單。"""

from decimal import Decimal

from django.utils import timezone

from backoffice.domain.pricing.models import PriceRule
from tests.conftest import login_as


def _rule(kind, **kw):
    n = PriceRule.objects.count() + 1
    return PriceRule.objects.create(
        number=f"PR-T-{n:04d}",
        name=f"內部名稱 {n}",
        kind=kind,
        status=PriceRule.Status.ACTIVE,
        percent_off=Decimal("10"),
        starts_at=timezone.now() - timezone.timedelta(days=1),
        **kw,
    )


def test_member_home_shows_tier_offers_tickets_and_orders(demo, shop, client):
    me = shop["me"]
    me.tier, me.segment = "gold", "at_risk"
    me.save(update_fields=["tier", "segment"])
    _rule(PriceRule.Kind.TIER, tier="gold")
    _rule(PriceRule.Kind.SEGMENT, segment="at_risk")
    _rule(PriceRule.Kind.SEGMENT, segment="champions")  # 不是他的分群
    _rule(PriceRule.Kind.CUSTOMER, customer=shop["other"])  # 別人的專屬價
    login_as(client, demo["customer"], "portal")
    page = client.get("/me/").content.decode()
    assert "金卡會員" in page and "金卡會員優惠" in page and "會員回饋優惠" in page
    assert page.count("9 折") == 2
    # 顧客看不到後台的分群名稱與規則名稱
    assert "需喚回" not in page and "內部名稱" not in page
    assert "最近的訂單" in page and "進行中的售後" in page


def test_login_lands_on_member_home_and_root_is_the_intro(demo, client):
    login_as(client, demo["customer"], "portal")
    assert client.get("/me/").status_code == 200
    page = client.get("/").content.decode()
    assert "Django + htmx 的電商售後後台" in page
    assert 'href="/me/"' in page  # 已登入的顧客在介紹頁看得到回會員首頁


def test_intro_page_is_public_and_lists_demo_roles(demo, client, settings):
    settings.DEMO_MODE = True
    r = client.get("/")
    assert r.status_code == 200
    page = r.content.decode()
    for anchor in ("try", "flow", "modules", "architecture", "engineering", "docs"):
        assert f'id="{anchor}"' in page
    assert page.count("/accounts/demo-login/") == 9
    assert "立即試用" in page and "/api/v1/docs" in page


def test_intro_page_hides_demo_logins_outside_demo_mode(demo, client, settings):
    settings.DEMO_MODE = False
    page = client.get("/").content.decode()
    assert "/accounts/demo-login/" not in page and "/accounts/login/" in page


def test_staff_cannot_open_member_home(demo, client):
    login_as(client, demo["agent"], "console")
    assert client.get("/me/").status_code == 302


def test_upgrade_progress(demo, shop, client):
    me = shop["me"]
    me.tier = "regular"
    me.save(update_fields=["tier"])
    login_as(client, demo["customer"], "portal")
    page = client.get("/me/").content.decode()
    assert "升級銀卡" in page and "近一年消費" in page
    me.tier = "gold"
    me.save(update_fields=["tier"])
    assert 'data-testid="upgrade"' not in client.get("/me/").content.decode()
