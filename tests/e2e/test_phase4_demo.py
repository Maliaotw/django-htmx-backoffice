"""第 4 期：示範站的展示體驗。頁首的「示範：角色」可以不用登出就換角色（桌面與手機）。"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot


def _switch(page, label: str) -> None:
    page.get_by_role("button", name=re.compile("示範")).click()
    page.get_by_role("menuitem", name=re.compile(rf"^{label}")).click()
    page.wait_for_load_state("networkidle")


def test_p4_01_switch_role_from_console_header(page, errors):
    demo_login(page, "客服專員")
    expect(page.get_by_role("button", name=re.compile("示範"))).to_contain_text("客服專員")
    _switch(page, "店長")
    expect(page).to_have_url(re.compile(rf"{re.escape(BASE_URL)}/console/$"))
    expect(page.get_by_role("button", name=re.compile("示範"))).to_contain_text("店長")
    shot(page, "p4-01-switched-to-manager")
    _switch(page, "超級管理員")
    expect(page).to_have_url(re.compile(r"/superadmin/"))
    expect(page.get_by_role("button", name=re.compile("示範"))).to_contain_text("超級管理員")


def test_p4_02_switch_role_on_a_phone(browser, playwright):
    context = browser.new_context(**playwright.devices["Pixel 7"], locale="zh-TW")
    page = context.new_page()
    demo_login(page, "顧客")
    _switch(page, "倉管")
    expect(page).to_have_url(re.compile(r"/console/$"))
    expect(page.get_by_role("button", name=re.compile("示範"))).to_contain_text("倉管")
    shot(page, "p4-02-phone-switched-to-warehouse")
    context.close()
