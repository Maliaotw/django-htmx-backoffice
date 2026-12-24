"""第 5 期小打磨：通知偏好只列收得到的、示範唯讀不先跳確認框、換貨「大一號」預選、訂單與客戶的手機卡片。"""

from types import SimpleNamespace

import pytest
from django.test import Client, override_settings

from backoffice.domain.aftersales.services import _size_rank, _step_size
from tests.conftest import login_as

pytestmark = pytest.mark.django_db


def _prefs_page(user):
    return login_as(Client(), user).get("/console/me/?tab=notifications").content.decode()


def test_notification_prefs_only_list_types_the_user_can_receive(demo):
    from backoffice.interfaces.web.shared.account_views import notification_types_for

    warehouse = set(notification_types_for(demo["warehouse"]))
    agent = set(notification_types_for(demo["agent"]))
    manager = set(notification_types_for(demo["manager"]))
    assert "inventory.low_stock" in warehouse and "pricing.rule_approval" not in warehouse
    assert "aftersales.assigned" in agent and "inventory.stocktake_review" not in agent
    assert "pricing.rule_approval" not in agent
    assert {"tasks.finished", "system.announcement", "accounts.role_changed"} <= agent  # 沒限制的照樣列
    assert len(manager) > len(agent)


def test_saving_prefs_ignores_types_not_listed(demo):
    from backoffice.platform.notifications.models import NotificationPreference

    c = login_as(Client(), demo["agent"])
    r = c.post(
        "/console/me/",
        {
            "section": "notifications",
            "pref_aftersales.assigned": ["site"],
            "pref_pricing.rule_approval": ["site"],
        },
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 200
    keys = set(NotificationPreference.objects.filter(user=demo["agent"]).values_list("type", flat=True))
    assert "pricing.rule_approval" not in keys


@pytest.mark.parametrize(("readonly", "confirm"), [(False, True), (True, False)])
def test_feature_toggle_confirm_only_when_it_can_happen(demo, readonly, confirm):
    with override_settings(DEMO_READONLY=readonly):
        page = (
            login_as(Client(), demo["superadmin"], "superadmin").get("/superadmin/features/").content.decode()
        )
    assert ("hx-confirm=" in page) is confirm


def _sku(**options):
    return SimpleNamespace(options=options)


def test_size_rank():
    assert [_size_rank(v) for v in ("M", "L", "XL")] == [3.0, 4.0, 5.0]
    assert [_size_rank(v) for v in ("6.1 吋", "6.7 吋", "1m", "2m")] == [6.1, 6.7, 1.0, 2.0]
    assert _size_rank("霧黑") is None


def test_step_size_keeps_other_options():
    m_black, l_black, l_white, xl_black = (
        _sku(尺寸="M", 顏色="黑"),
        _sku(尺寸="L", 顏色="黑"),
        _sku(尺寸="L", 顏色="白"),
        _sku(尺寸="XL", 顏色="黑"),
    )
    siblings = [l_white, xl_black, l_black]
    assert _step_size(m_black, siblings, 1) is l_black  # 大一號，顏色不變
    assert _step_size(xl_black, [m_black, l_black], -1) is l_black
    assert _step_size(xl_black, [m_black, l_black], 1) is None  # 已經最大
    assert _step_size(_sku(顏色="黑"), [_sku(顏色="白")], 1) is None  # 沒有尺寸可比


def test_guess_exchange_sku_handles_bigger(shop):
    from backoffice.domain.aftersales.models import TicketLine
    from backoffice.domain.aftersales.services import guess_exchange_sku
    from backoffice.domain.catalog.models import SKU

    line = shop["recent_line"]
    sku = line.sku
    sku.options = {"尺寸": "M"}
    sku.save()
    bigger = SKU.objects.create(
        product=sku.product, code=f"{sku.code}-L", options={"尺寸": "L"}, list_price=1
    )
    SKU.objects.create(product=sku.product, code=f"{sku.code}-XL", options={"尺寸": "XL"}, list_price=1)
    tl = TicketLine(order_line=line, quantity=1, exchange_note="換大一號")
    assert guess_exchange_sku(tl) == bigger
    tl.exchange_note = "小一號"
    assert guess_exchange_sku(tl) is None  # 沒有更小的
    tl.exchange_note = "XL 號"
    assert guess_exchange_sku(tl).code.endswith("-XL")


@pytest.mark.parametrize("path", ["/console/orders/", "/console/customers/"])
def test_orders_and_customers_have_phone_cards(demo, shop, path):
    page = login_as(Client(), demo["manager"]).get(path).content.decode()
    assert 'class="divide-y divide-base-300 sm:hidden"' in page and "hidden sm:table" in page
    assert page.count("data-card-row") >= 1


def test_ai_key_signup_links_use_provider_names(demo):
    page = login_as(Client(), demo["agent"]).get("/console/me/?tab=ai").content.decode()
    assert ">OpenRouter</a>" in page and ">OpenAI</a>" in page and ">Openrouter<" not in page
