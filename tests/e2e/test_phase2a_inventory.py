"""第 2 期 2a 庫存，在真的瀏覽器裡走一次。

採購從儀表板的「最缺的 5 個」補貨 → 建進貨單、下單 → 倉管收貨入庫 → 庫存總覽與異動紀錄看得到
→ 倉管手動調整一筆 → 倉管盤點一個分類並送審 → 店長核准，差異寫進異動紀錄。
另外驗權限：北倉倉管看不到南倉、客服專員進不了庫存頁。
"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot

STATE: dict = {}


def _toast(page, text):
    expect(page.get_by_role("status").filter(has_text=text).first).to_be_visible(timeout=10_000)


def test_31_purchaser_restocks_from_dashboard(page, errors):
    demo_login(page, "採購")
    low = page.locator("section[aria-labelledby=low-h]")
    expect(low).to_be_visible()
    shot(page, "31a-purchaser-dashboard")
    sku = low.locator("li .font-mono").first.inner_text().strip()
    STATE["sku"] = sku
    low.get_by_role("link", name="補貨").first.click()
    page.wait_for_url(re.compile(r"/console/purchases/new/\?sku="))
    expect(page.locator("input[name=line_sku]").first).to_have_value(sku)
    page.get_by_label("供應商").select_option(index=1)
    page.get_by_label("入庫倉").select_option("WH-N")
    page.locator("input[name=line_qty]").first.fill("30")
    page.get_by_role("button", name="加一列").click()
    expect(page.locator("input[name=line_sku]")).to_have_count(2)
    page.get_by_role("button", name="刪除第 2 列").click()
    page.get_by_role("button", name="存成草稿").click()
    page.wait_for_url(re.compile(r"/console/purchases/PO-\d{8}-\d{4}/$"))
    STATE["po"] = page.get_by_role("heading", level=1).inner_text().strip()
    expect(page.get_by_text("草稿").first).to_be_visible()
    page.get_by_role("button", name="下單").click()
    _toast(page, "已下單")
    expect(page.locator("#po-detail").get_by_text("已下單").first).to_be_visible()
    shot(page, "31b-po-ordered")


def test_32_warehouse_receives_partially_then_fully(page, errors):
    demo_login(page, "倉管")
    page.goto(f"{BASE_URL}/console/purchases/?tab=ordered,partial")
    page.locator("#list-region").get_by_role("link", name=STATE["po"]).click()
    page.wait_for_url(f"**/console/purchases/{STATE['po']}/")
    page.get_by_role("button", name="收貨入庫").click()
    qty = page.get_by_label(f"{STATE['sku']} 實收數量")
    expect(qty).to_have_value("30")
    qty.fill("31")
    page.get_by_role("button", name="確認入庫").click()
    expect(page.locator("#modal-content [role=alert]")).to_contain_text("只剩 30 件未收")
    qty.fill("20")
    page.locator("#modal-content input[name=note]").fill("先到 20 件")
    page.get_by_role("button", name="確認入庫").click()
    _toast(page, "已收貨 20 件")
    expect(page.locator("#po-detail").get_by_text("部分入庫").first).to_be_visible()
    page.get_by_role("button", name="收貨入庫").click()
    expect(page.get_by_label(f"{STATE['sku']} 實收數量")).to_have_value("10")
    page.get_by_role("button", name="確認入庫").click()
    _toast(page, "已收貨 10 件")
    expect(page.locator("#po-detail").get_by_text("已入庫").first).to_be_visible()
    expect(page.locator("section[aria-labelledby=rc-h] li")).to_have_count(2)
    shot(page, "32a-po-received")
    page.goto(f"{BASE_URL}/console/stock/movements/?q={STATE['po']}")
    expect(page.locator("#list-region tbody tr")).to_have_count(2)
    expect(page.locator("#list-region")).to_contain_text("進貨入庫")
    shot(page, "32b-movements")


def test_33_warehouse_adjusts_and_sees_only_north(page, errors):
    demo_login(page, "倉管")
    page.goto(f"{BASE_URL}/console/stock/?q={STATE['sku']}")
    region = page.locator("#list-region")
    expect(region).to_contain_text("顯示範圍：北倉")
    expect(region).not_to_contain_text("南倉")
    row = region.locator("tbody tr").filter(has_text="北倉").first
    before = int(row.locator("td").nth(2).inner_text())
    row.get_by_role("button", name=re.compile("^調整")).click()
    page.get_by_label("增減").select_option("out")
    page.get_by_label("數量").fill("1")
    page.get_by_label("原因").select_option("damaged")
    page.get_by_label("備註").fill("外箱壓壞")
    page.get_by_role("button", name="調整並寫入異動紀錄").click()
    _toast(page, f"在庫剩 {before - 1}")
    expect(region.locator("tbody tr").filter(has_text="北倉").first.locator("td").nth(2)).to_have_text(
        str(before - 1)
    )
    shot(page, "33a-adjusted")


def test_34_stocktake_count_submit_and_manager_approves(page, errors):
    demo_login(page, "倉管")
    page.goto(f"{BASE_URL}/console/stocktakes/")
    page.get_by_role("button", name="建立盤點單").click()
    modal = page.locator("#modal-content")
    modal.get_by_label("倉庫").select_option("WH-N")
    modal.get_by_label("分類").select_option(index=2)  # 第一個大類底下的第一個子分類
    page.get_by_role("button", name="建立並開始盤點").click()
    page.wait_for_url(re.compile(r"/console/stocktakes/SC-\d{8}-\d{4}/$"))
    STATE["count"] = page.get_by_role("heading", level=1).inner_text().strip()
    inputs = page.locator("input[name=counted]")
    n = inputs.count()
    assert n > 0
    systems = page.locator("tbody tr td:nth-child(3)")
    short_done = False
    for i in range(n):
        value = int(systems.nth(i).inner_text())
        if value > 0 and not short_done:  # 第一個有庫存的品項少盤 1 件
            value, short_done = value - 1, True
        inputs.nth(i).fill(str(value))
        inputs.nth(i).press("Enter")
    assert short_done
    expect(page.locator("#count-progress")).to_have_text(f"已盤 {n} / {n}")
    shot(page, "34a-count-sheet")
    page.get_by_role("button", name="送審").click()
    _toast(page, "已送審")
    expect(page.locator("#sc-detail").get_by_text("待審核").first).to_be_visible()
    expect(page.get_by_role("button", name="核准並調整庫存")).to_have_count(0)

    demo_login(page, "店長")
    page.goto(f"{BASE_URL}/console/stocktakes/{STATE['count']}/")
    expect(page.locator("#diff-h")).to_be_visible()
    expect(page.locator("section[aria-labelledby=diff-h]")).to_contain_text("1 個品項有差異")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="核准並調整庫存").click()
    _toast(page, "淨差 -1 件")
    expect(page.locator("#sc-detail").get_by_text("已調整").first).to_be_visible()
    shot(page, "34b-count-approved")
    page.goto(f"{BASE_URL}/console/stock/movements/?q={STATE['count']}")
    expect(page.locator("#list-region tbody tr")).to_have_count(1)
    expect(page.locator("#list-region")).to_contain_text("盤點差異")


def test_35_permission_boundaries(page, errors):
    demo_login(page, "客服專員")
    response = page.goto(f"{BASE_URL}/console/stock/")
    assert response.status == 403
    expect(page.get_by_text("inventory.stock.view", exact=True)).to_be_visible()
    demo_login(page, "採購")
    page.goto(f"{BASE_URL}/console/stock/")
    expect(page.locator("#list-region")).to_contain_text("南倉")
    expect(page.get_by_role("button", name=re.compile("^調整"))).to_have_count(0)
