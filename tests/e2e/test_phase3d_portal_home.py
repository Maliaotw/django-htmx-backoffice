"""第 3 期 3d：前台會員首頁（桌面與手機）。"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot
from .test_phase3m_mobile import fits, phone  # noqa: F401  （phone 是 fixture）


def test_91_member_home(page, errors):
    demo_login(page, "顧客")
    expect(page).to_have_url(f"{BASE_URL}/me/")
    expect(page.get_by_role("heading", level=1)).to_contain_text("林小晴")
    expect(page.get_by_test_id("tier")).to_contain_text("會員")
    expect(page.get_by_role("region", name="你現在有的優惠")).to_be_visible()
    expect(page.get_by_role("region", name="進行中的售後")).to_be_visible()
    recent = page.get_by_role("region", name="最近的訂單")
    recent.get_by_role("link", name=re.compile(r"^O-")).first.click()
    page.wait_for_url(re.compile(r"/me/orders/O-\d{8}-\d{4}/$"))
    shot(page, "91-member-home")


def test_92_member_home_on_a_phone(phone):  # noqa: F811
    demo_login(phone, "顧客")
    expect(phone).to_have_url(f"{BASE_URL}/me/")
    fits(phone, "會員首頁")
    expect(
        phone.get_by_role("navigation", name="會員選單").get_by_role("link", name="會員首頁")
    ).to_be_in_viewport()
