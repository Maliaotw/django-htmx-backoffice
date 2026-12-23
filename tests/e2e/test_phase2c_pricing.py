"""第 2 期 2c 定價與代客下單，在真的瀏覽器裡走一次（規格的 demo 腳本 3）。

業務替企業客戶「鹿角咖啡」建 85 折專屬價，先在右邊試算 → 送出（超過 9 折門檻，自動送營運主管）
→ 營運主管從儀表板核准 → 客服代客下單，價格明細寫出「為什麼是這個價」→ 訂單頁看得到原價、折扣和套用的規則。
"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot

STATE: dict = {}
RULE = "鹿角咖啡 85 折"


def _toast(page, text):
    expect(page.get_by_role("status").filter(has_text=text).first).to_be_visible(timeout=10_000)


def test_51_sales_creates_customer_price(page, errors):
    demo_login(page, "業務")
    page.goto(f"{BASE_URL}/console/customers/?q=鹿角咖啡")
    row = page.locator("#list-region tbody tr").filter(has_text="鹿角咖啡").first
    row.get_by_role("link").first.click()
    page.wait_for_url(re.compile(r"/console/customers/C-\d+/$"))
    STATE["customer"] = page.url.rstrip("/").rsplit("/", 1)[-1]
    page.get_by_role("tab", name="適用價格").click()
    expect(page.get_by_role("tabpanel", name="適用價格")).to_contain_text("企業客戶折扣")  # 只有等級折扣
    expect(
        page.get_by_role("tabpanel", name="適用價格").locator("li").filter(has_text="客戶專屬價")
    ).to_have_count(0)
    page.get_by_role("link", name="建立專屬價").click()
    page.wait_for_url(re.compile(r"/console/pricing/rules/new/"))
    page.get_by_label("名稱").fill(RULE)
    expect(page.get_by_label("客戶編號", exact=True)).to_have_value(STATE["customer"])
    page.get_by_label("打幾折").fill("85")
    page.get_by_label("優先序").fill("10")
    # 試算：用還沒存的規則算一件商品
    sku = page.locator("#sku-options option").first.get_attribute("value")
    STATE["sku"] = sku
    page.get_by_label("第 1 個 SKU").fill(sku)
    page.get_by_role("button", name="試算").click()
    result = page.locator("#sim-result")
    expect(result).to_contain_text("（這條規則）")
    expect(result).to_contain_text("85 折")
    shot(page, "51a-rule-simulate")
    page.get_by_role("button", name="送出").click()
    page.wait_for_url(re.compile(r"/console/pricing/rules/PR-\d{8}-\d{4}/$"))
    STATE["rule"] = page.url.rstrip("/").rsplit("/", 1)[-1]
    expect(page.get_by_text("等營運主管核准")).to_be_visible()
    expect(page.get_by_role("button", name="核准", exact=True)).to_have_count(0)
    shot(page, "51b-rule-pending")


def test_52_ops_lead_approves(page, errors):
    demo_login(page, "營運主管")
    card = page.locator("section[aria-labelledby=rule-appr-h]")
    expect(card).to_contain_text(RULE)
    shot(page, "52a-ops-dashboard")
    card.get_by_role("link", name=RULE).click()
    page.wait_for_url(f"**/console/pricing/rules/{STATE['rule']}/")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="核准", exact=True).click()
    expect(page.locator("main").get_by_text("生效中").first).to_be_visible(timeout=10_000)
    shot(page, "52b-rule-approved")


def test_53_agent_places_order_with_reason(page, errors):
    demo_login(page, "客服專員")
    page.goto(f"{BASE_URL}/console/orders/new/?customer={STATE['customer']}")
    quote = page.locator("#quote")
    options = [o.get_attribute("value") for o in page.locator("#sku-options option").all()[:15]]
    for code in options:
        page.get_by_label("第 1 列 SKU").fill(code)
        page.get_by_label("第 1 列數量").fill("2")
        page.get_by_label("第 1 列數量").dispatch_event("change")
        expect(quote).to_contain_text(code, timeout=10_000)
        if "不夠出貨" not in quote.inner_text():
            break
    expect(quote).to_contain_text(RULE)
    expect(quote).to_contain_text("為什麼是這個價")
    shot(page, "53a-order-quote")
    page.get_by_label("收件電話").fill("02-2345-6789")
    page.get_by_label("收件地址").fill("台北市大安區忠孝東路四段 1 號")
    page.get_by_label("付款方式").select_option("月結（企業客戶）")
    page.get_by_role("button", name="建立訂單").click()
    page.wait_for_url(re.compile(r"/console/orders/O-\d{8}-\d{4}/$"))
    expect(page.get_by_text("已建立訂單")).to_be_visible()
    # 頁首的示範角色選單也有這幾個字，所以只在主內容找
    expect(page.locator("main").get_by_text("代客下單").first).to_be_visible()
    expect(page.locator("main s").first).to_be_visible()  # 原價刪除線
    page.get_by_text("為什麼是這個價").first.click()
    expect(page.locator("main")).to_contain_text(RULE)
    shot(page, "53b-order-created")


def test_54_permission_boundaries(page, errors):
    demo_login(page, "客服專員")
    r = page.goto(f"{BASE_URL}/console/pricing/rules/")
    assert r.status == 403
    demo_login(page, "倉管")
    r = page.goto(f"{BASE_URL}/console/orders/new/")
    assert r.status == 403
