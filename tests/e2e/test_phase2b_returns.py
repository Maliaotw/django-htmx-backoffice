"""第 2 期 2b 退換貨，在真的瀏覽器裡走一次（接在第 1 期的換貨腳本後面）。

腳本 2：倉管驗收林小晴寄回的 2 件居家用品（一件良品、一件瑕疵）→ 良品回北倉、瑕疵進北倉瑕疵倉
        → 工單轉待退款 → 顧客在前台看到進度 → 客服退款（門檻以內直接退、結案）。
大額退款：客服主管從儀表板「等你核准」打開，核准超過 NT$3,000 的退款。
腳本 1 後半：第 1 期核准的換貨 → 倉管驗收舊品 → 倉管出貨換貨出貨單 → 客服結案。
"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot

STATE: dict = {}


def _toast(page, text):
    expect(page.get_by_role("status").filter(has_text=text).first).to_be_visible(timeout=10_000)


def _inspect(page, row_filter, good_defect):
    page.goto(f"{BASE_URL}/console/stock/returns/")
    row = page.locator("#list-region tbody tr").filter(has_text=row_filter).first
    expect(row).to_be_visible()
    number = row.locator("a").first.inner_text().strip()
    row.locator("a").first.click()
    page.wait_for_url(f"**/console/stock/returns/{number}/")
    for i, (good, defect) in enumerate(good_defect):
        page.locator("input[name^=good_]").nth(i).fill(str(good))
        page.locator("input[name^=defect_]").nth(i).fill(str(defect))
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="驗收入庫").click()
    _toast(page, "已驗收入庫")
    expect(page.get_by_role("heading", name="驗收結果")).to_be_visible()
    return number


def test_41_warehouse_inspects_good_and_defect(page, errors):
    demo_login(page, "倉管")
    expect(page.get_by_text("退貨待驗收")).to_be_visible()
    page.goto(f"{BASE_URL}/console/stock/returns/")
    row = page.locator("#list-region tbody tr").filter(has_text="林小晴").filter(has_text="退貨").first
    STATE["ticket"] = row.locator("td").nth(2).inner_text().strip()
    shot(page, "41a-returns-to-inspect")
    page.goto(f"{BASE_URL}/console/stock/returns/")
    # 先試一次超過應收：留在頁面上並提示
    row.locator("a").first.click()
    page.locator("input[name^=good_]").first.fill("3")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="驗收入庫").click()
    expect(page.get_by_role("alert")).to_contain_text("不能超過")
    STATE["receipt"] = _inspect(page, STATE["ticket"], [(1, 1)])
    result = page.locator("section[aria-labelledby=res-h]")
    expect(result.locator("tbody tr").first).to_contain_text("1")
    shot(page, "41b-inspected")
    page.get_by_role("link", name="看這張單寫入的庫存異動").click()
    region = page.locator("#list-region")
    expect(region.locator("tbody tr")).to_have_count(2)
    expect(region).to_contain_text("北倉瑕疵倉")
    shot(page, "41c-movements")


def test_42_customer_sees_refund_in_progress(page, errors):
    demo_login(page, "顧客")
    page.goto(f"{BASE_URL}/me/tickets/{STATE['ticket']}/")
    expect(page.get_by_text("待退款").first).to_be_visible()
    expect(page.get_by_text("退款處理中").first).to_be_visible()
    shot(page, "42-portal-awaiting-refund")


def test_43_agent_refunds_small_amount(page, errors):
    demo_login(page, "客服專員")
    page.goto(f"{BASE_URL}/console/returns/?tab=awaiting_refund")
    row = page.locator("#list-region tbody tr").filter(has_text=STATE["ticket"])
    expect(row).to_be_visible()
    shot(page, "43a-returns-progress")
    row.get_by_role("link", name=STATE["ticket"]).click()
    page.wait_for_url(f"**/console/tickets/{STATE['ticket']}/")
    flow = page.locator("section[aria-labelledby=flow-h]")
    expect(flow).to_contain_text("良品 1、瑕疵 1")
    page.once("dialog", lambda d: d.accept())
    flow.get_by_role("button", name=re.compile(r"^退款 NT\$")).click()
    _toast(page, "工單已結案")
    expect(page.locator("#workbench header")).to_contain_text("已結案")
    expect(page.locator("section[aria-labelledby=flow-h]")).to_contain_text("已退款")
    shot(page, "43b-refunded")


def test_44_lead_approves_big_refund(page, errors):
    demo_login(page, "客服主管")
    approvals = page.locator("section[aria-labelledby=appr-h]")
    item = approvals.locator("li").filter(has_text="退款").first
    expect(item).to_be_visible()
    shot(page, "44a-dashboard-refund-approval")
    item.get_by_role("link").first.click()
    page.wait_for_url(re.compile(r"/console/tickets/T-\d{8}-\d{4}/$"))
    flow = page.locator("section[aria-labelledby=flow-h]")
    expect(flow).to_contain_text("待主管核准")
    page.once("dialog", lambda d: d.accept())
    flow.get_by_role("button", name="核准退款").click()
    _toast(page, "已核准退款")
    expect(page.locator("#workbench header")).to_contain_text("已結案")
    shot(page, "44b-refund-approved")


def test_45_exchange_inspect_ship_and_close(page, browser, errors):
    # 第 1 期腳本核准的換貨單（林小晴的 T 恤）：倉管驗收舊品
    demo_login(page, "倉管")
    _inspect(page, "換貨", [(1, 0)])
    shot(page, "45a-exchange-inspected")
    # 客服從工單看到換貨出貨單號
    agent = browser.new_page()
    demo_login(agent, "客服專員")
    agent.goto(f"{BASE_URL}/console/returns/?tab=inspected")
    row = agent.locator("#list-region tbody tr").filter(has_text="林小晴").first
    ticket = row.locator("a").first.inner_text().strip()
    exchange = re.search(r"O-\d{8}-\d{4}", row.inner_text()).group(0)
    # 倉管出貨
    page.goto(f"{BASE_URL}/console/orders/{exchange}/")
    expect(page.get_by_text("換貨出貨單").first).to_be_visible()
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="出貨", exact=True).click()
    expect(page.locator("main")).to_contain_text("已出貨", timeout=10_000)
    shot(page, "45b-exchange-shipped")
    # 客服結案
    agent.goto(f"{BASE_URL}/console/tickets/{ticket}/")
    expect(agent.locator("section[aria-labelledby=flow-h]")).to_contain_text("已出貨")
    agent.once("dialog", lambda d: d.accept())
    agent.get_by_role("button", name="結案", exact=True).click()
    expect(agent.locator("#workbench header")).to_contain_text("已結案")
    shot(agent, "45c-exchange-closed")
    agent.close()


def test_46_scope_and_permissions(page, errors):
    # 客服專員沒有退貨驗收的權限；倉管沒有退換貨進度（工單）的權限
    demo_login(page, "客服專員")
    r = page.goto(f"{BASE_URL}/console/stock/returns/")
    assert r.status == 403
    demo_login(page, "倉管")
    r = page.goto(f"{BASE_URL}/console/returns/")
    assert r.status == 403
    expect(page.get_by_text("aftersales.ticket.view", exact=True)).to_be_visible()
