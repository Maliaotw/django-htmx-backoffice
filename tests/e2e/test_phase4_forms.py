"""第 4 期：表單送出失敗時，焦點跳到第一個錯誤欄位（螢幕閱讀器會念出錯誤）。"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot


def test_p4_10_failed_form_moves_focus_to_first_error(page, errors):
    demo_login(page, "超級管理員")
    page.goto(f"{BASE_URL}/superadmin/settings/")
    field = page.locator('[name="tasks.result_retention_days"]')
    field.fill("0")
    field.locator("xpath=ancestor::form").get_by_role("button", name=re.compile("儲存")).click()
    again = page.locator('[name="tasks.result_retention_days"]')
    expect(again).to_have_attribute("aria-invalid", "true")
    expect(again).to_be_focused()
    shot(page, "p4-10-focus-first-error")
