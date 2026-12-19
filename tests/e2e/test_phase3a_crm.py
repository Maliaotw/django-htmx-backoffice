"""第 3 期 3a 客戶關係，在真的瀏覽器裡走一次 demo 腳本 4，並在手機寬度看客戶 360。

業務打開客戶分群 → 點「需喚回」→ 打開一位客戶的 360 頁、記一筆回流電話 → 回到名單匯出
→ 任務中心看到完成 → 通知中心那則通知直接連到下載。
"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot


def _menu(page):
    return page.get_by_role("complementary", name="主選單")


def _toast(page, text):
    expect(page.get_by_role("status").filter(has_text=text).first).to_be_visible(timeout=10_000)


def test_71_sales_segments_to_customer_360(page, errors):
    demo_login(page, "業務")
    expect(page.get_by_text("即將流失的高價值客戶")).to_be_visible()  # 儀表板
    _menu(page).get_by_role("link", name="客戶分群").click()
    page.wait_for_url(re.compile(r"/console/segments/$"))
    expect(page.get_by_role("heading", name="R × F 熱度圖")).to_be_visible()
    shot(page, "71a-segments")
    page.get_by_role("link", name=re.compile(r"^需喚回 \d+ 位")).click()
    page.wait_for_url(re.compile(r"/console/customers/\?segment=at_risk"))
    rows = page.locator("#list-region tbody tr")
    expect(rows.first).to_contain_text("需喚回")
    rows.first.get_by_role("link").first.click()
    page.wait_for_url(re.compile(r"/console/customers/C-\d+/$"))
    expect(page.get_by_role("heading", name="分群")).to_be_visible()
    expect(page.locator("main aside")).to_contain_text("需喚回")
    page.get_by_role("tab", name="互動紀錄").click()
    page.wait_for_url(re.compile(r"tab=interactions"))
    page.get_by_role("button", name="新增互動紀錄").click()
    modal = page.locator("#modal-content")
    modal.get_by_label("類型").select_option("call_out")
    modal.get_by_label("摘要").fill("回流關懷電話：已接通，下週再聯絡")
    modal.get_by_role("button", name="新增").click()
    _toast(page, "已新增互動紀錄")
    expect(page.get_by_role("tabpanel", name="互動紀錄")).to_contain_text("回流關懷電話：已接通")
    shot(page, "71b-customer-360")


def test_72_sales_exports_segment_and_downloads_from_notification(page, errors):
    demo_login(page, "業務")
    page.goto(f"{BASE_URL}/console/customers/?segment=at_risk")
    page.get_by_role("button", name="匯出「需喚回」名單").click()
    _toast(page, "完成會通知你")
    page.get_by_role("link", name="到任務中心看進度與下載").click()
    row = page.locator("#list-region tbody tr").filter(has_text="匯出報表：分群客戶名單").first
    expect(row).to_contain_text("完成", timeout=60_000)
    page.goto(f"{BASE_URL}/console/notifications/")
    item = page.locator("li").filter(has_text="任務完成：匯出報表：分群客戶名單").first
    link = item.get_by_role("link", name="下載檔案")
    expect(link).to_be_visible(timeout=10_000)
    with page.expect_download() as download:
        link.click()
    assert download.value.suggested_filename.startswith("customers-segment_list")
    shot(page, "72-notification-download")


def test_73_customer_360_fits_a_phone(browser):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    demo_login(page, "業務")
    page.goto(f"{BASE_URL}/console/customers/C-000000/")
    expect(page.get_by_role("button", name="新增互動紀錄")).to_be_visible()
    for tab in ("訂單", "互動紀錄", "適用價格"):
        page.get_by_role("tab", name=tab).click()
        expect(page.get_by_role("tabpanel", name=tab)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), tab
    page.goto(f"{BASE_URL}/console/segments/")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    shot(page, "73-mobile-segments")
    context.close()
    assert errors == []
