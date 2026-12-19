"""第 2 期 2d 平台補齊，在真的瀏覽器裡走一次。

店長在報表中心看每日營收、匯出 CSV 到任務中心下載 → 用 CSV 批次改售價（先預覽、再套用）
→ 超管關掉報表中心，店長的選單就沒有了、網址回 404 → 顧客用前台 API 拿自己的訂單。
"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot


def _menu(page):
    return page.get_by_role("complementary", name="主選單")


def _toast(page, text):
    expect(page.get_by_role("status").filter(has_text=text).first).to_be_visible(timeout=10_000)


def test_61_manager_runs_and_exports_report(page, errors):
    demo_login(page, "店長")
    _menu(page).get_by_role("link", name="報表中心").click()
    page.wait_for_url(re.compile(r"/console/reports/$"))
    expect(page.get_by_role("heading", name="銷售")).to_be_visible()
    expect(page.get_by_role("link", name=re.compile("AI 分類準確率"))).to_be_visible()
    shot(page, "61a-report-center")
    page.get_by_role("link", name=re.compile("^每日營收")).click()
    page.wait_for_url(re.compile(r"/console/reports/sales.daily_revenue/"))
    page.get_by_label("期間").select_option("7")
    page.wait_for_url(re.compile(r"days=7"))
    table = page.get_by_role("table", name=re.compile("每日營收"))
    expect(table.locator("tbody tr").nth(6)).to_be_visible(timeout=10_000)  # 近 7 天每天一列
    expect(page.locator("#report-chart canvas, #report-chart svg").first).to_be_attached()
    page.get_by_role("button", name="匯出 CSV").click()
    _toast(page, "完成會通知你")
    shot(page, "61b-report-daily")
    page.get_by_role("link", name="到任務中心看進度與下載").click()
    row = page.locator("#list-region tbody tr").filter(has_text="匯出報表：每日營收").first
    expect(row).to_contain_text("完成", timeout=60_000)
    with page.expect_download() as download:
        row.get_by_role("link", name="下載").click()
    assert download.value.suggested_filename.endswith(".csv")


def test_62_manager_bulk_updates_prices(page, errors, tmp_path):
    demo_login(page, "店長")
    _menu(page).get_by_role("link", name="匯入匯出").click()
    page.wait_for_url(re.compile(r"/console/data/$"))
    csv_file = tmp_path / "prices.csv"
    csv_file.write_text("SKU,新售價\nHM-MUG-002-01,888\nNOPE-404,100\n", encoding="utf-8")
    page.get_by_label("匯入格式").select_option("catalog.sku_price")
    page.get_by_label("CSV 檔（UTF-8）").set_input_files(str(csv_file))
    page.get_by_role("button", name="上傳並預覽").click()
    page.wait_for_url(re.compile(r"/console/data/imports/IM-\d{8}-\d{4}/$"))
    rows = page.get_by_role("table", name=re.compile("每一列的檢查結果"))
    expect(rows).to_contain_text("→ NT$888")
    expect(rows).to_contain_text("找不到 SKU")
    shot(page, "62a-import-preview")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="套用 1 列").click()
    expect(page.get_by_text(re.compile("已套用 1 列"))).to_be_visible(timeout=60_000)
    shot(page, "62b-import-applied")
    page.goto(f"{BASE_URL}/console/products/?q=HM-MUG-002-01")
    expect(page.locator("#list-region")).to_contain_text("888")


def test_63_superadmin_turns_reports_off_and_on(page, errors):
    demo_login(page, "超級管理員")
    page.goto(f"{BASE_URL}/superadmin/features/")
    card = page.locator("#feature-reports")
    expect(card).to_contain_text("報表／報表中心")
    page.once("dialog", lambda d: d.accept())
    card.get_by_role("button", name="關閉「報表中心」").click()
    expect(page.locator("#feature-reports")).to_contain_text("關閉")
    _toast(page, "已關閉「報表中心」")
    shot(page, "63a-features-off")
    page.context.clear_cookies()
    demo_login(page, "店長")
    expect(_menu(page).get_by_role("link", name="報表中心")).to_have_count(0)
    assert page.goto(f"{BASE_URL}/console/reports/").status == 404
    page.context.clear_cookies()
    demo_login(page, "超級管理員")
    page.goto(f"{BASE_URL}/superadmin/features/")
    page.locator("#feature-reports").get_by_role("button", name="開啟「報表中心」").click()
    expect(page.locator("#feature-reports")).to_contain_text("開啟")


def test_64_customer_uses_portal_api(page, errors):
    demo_login(page, "顧客")
    r = page.request.get(f"{BASE_URL}/api/v1/portal/orders")
    assert r.status == 200
    items = r.json()["items"]
    assert items and all(o["number"].startswith("O-") for o in items)
    r = page.request.get(f"{BASE_URL}/api/v1/orders")
    assert r.status in (401, 403)  # 顧客不能用後台 API
