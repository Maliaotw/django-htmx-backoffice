"""第 5 期補功能，在真的瀏覽器裡走一次。"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot


def _toast(page, text):
    expect(page.get_by_role("status").filter(has_text=text).first).to_be_visible(timeout=10_000)


def test_61_manager_runs_tier_upgrade(page, errors):
    """店長在會員等級頁按「立即檢查升級」，任務中心跑完後頁面列出最近升級的客戶。"""
    demo_login(page, "店長")
    page.goto(f"{BASE_URL}/console/pricing/tiers/")
    expect(page.get_by_role("heading", name="升級條件")).to_be_visible()
    expect(page.get_by_text(re.compile(r"每天 \d+:00 自動依近一年已付款的消費檢查一次"))).to_be_visible()
    page.get_by_role("button", name="立即檢查升級").click()
    _toast(page, "已開始檢查會員等級")
    page.goto(f"{BASE_URL}/console/tasks/")
    row = page.locator("tr, li").filter(has_text="會員等級自動升級").first
    expect(row).to_contain_text(re.compile("成功|完成"), timeout=30_000)
    page.goto(f"{BASE_URL}/console/pricing/tiers/")
    expect(page.get_by_role("heading", name="最近升級")).to_be_visible()
    shot(page, "phase5-tiers-desktop")
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    expect(page.get_by_role("button", name="立即檢查升級")).to_be_visible()
    shot(page, "phase5-tiers-mobile")


def test_62_ops_lead_cannot_run_upgrade(page, errors):
    demo_login(page, "營運主管")
    page.goto(f"{BASE_URL}/console/pricing/tiers/")
    expect(page.get_by_role("heading", name="升級條件")).to_be_visible()
    expect(page.get_by_role("button", name="立即檢查升級")).to_have_count(0)
