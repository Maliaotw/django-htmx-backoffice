"""第 3 期 3c：在報表中心用中文問報表（桌面與手機）。"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot
from .test_phase3m_mobile import fits, phone  # noqa: F401  （phone 是 fixture）


def _ask(page, question):
    section = page.get_by_role("region", name="用中文問報表")
    section.get_by_label("想問什麼").fill(question)
    section.get_by_role("button", name="問", exact=True).click()
    return section


def test_81_manager_asks_and_runs_the_report(page, errors):
    demo_login(page, "店長")
    page.goto(f"{BASE_URL}/console/reports/")
    section = page.get_by_role("region", name="用中文問報表")
    section.get_by_role("button", name="上個月退貨原因").click()
    plan = page.get_by_test_id("ask-plan")
    expect(plan).to_contain_text("我會執行「退換貨原因分布」")
    expect(plan.get_by_text("期間：上個月")).to_be_visible()
    expect(plan).to_contain_text("資料範圍：全部部門")
    shot(page, "81a-ask-plan")
    plan.get_by_role("button", name="執行").click()
    page.wait_for_url(re.compile(r"/console/reports/aftersales\.reasons/\?.*days=last_month"))
    expect(page.get_by_test_id("asked-from")).to_contain_text("上個月退貨原因")
    expect(page.get_by_label("期間")).to_have_value("last_month")
    shot(page, "81b-ask-report")


def test_82_cs_lead_cannot_get_stock_reports(page, errors):
    demo_login(page, "客服主管")
    page.goto(f"{BASE_URL}/console/reports/")
    _ask(page, "北倉庫存還剩多少")
    expect(page.get_by_test_id("ask-none")).to_contain_text("你看得到的報表裡，沒有能回答這個問題的")
    _ask(page, "這週營收多少")
    expect(page.get_by_test_id("ask-plan")).to_contain_text("每日營收")


def test_83_ask_on_a_phone(phone):  # noqa: F811
    demo_login(phone, "店長")
    phone.goto(f"{BASE_URL}/console/reports/")
    _ask(phone, "需喚回的客戶名單")
    plan = phone.get_by_test_id("ask-plan")
    expect(plan).to_contain_text("分群客戶名單")
    run = plan.get_by_role("button", name="執行")
    run.scroll_into_view_if_needed()
    expect(run).to_be_in_viewport()
    fits(phone, "報表中心問答")
    run.click()
    phone.wait_for_url(re.compile(r"segment=at_risk"))
    fits(phone, "分群客戶名單")
