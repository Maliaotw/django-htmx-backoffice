"""手機版功能驗證：用手機裝置（Pixel 7 的尺寸、觸控、行動版 UA）實際點規格說要能在手機用的流程。

規格是桌面優先，但盤點、主管核准、前台要能在手機用；另外每個角色的選單頁都掃一遍，確定沒有橫向捲動、
主要按鈕在畫面內點得到。這個檔案排在其他 e2e 後面跑，只用示範資料裡其他測試沒動到的單據。
"""

import re

import pytest
from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot

# 回傳超出畫面右緣、而且不在可以左右捲動的容器裡的元素（最多 5 個），方便從 CI 輸出直接找到破版的地方
OVERFLOW_JS = """() => {
  const w = window.innerWidth;
  if (document.documentElement.scrollWidth <= w + 1) return [];
  const scrollable = (el) => {
    for (let p = el.parentElement; p; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (['auto', 'scroll', 'hidden', 'clip'].includes(s.overflowX)) return true;
    }
    return false;
  };
  const out = [];
  for (const el of document.body.querySelectorAll('*')) {
    const r = el.getBoundingClientRect();
    if (r.width && r.right > w + 1 && !scrollable(el)) {
      const cls = (el.getAttribute('class') || '').split(/\\s+/).slice(0, 4).join('.');
      const name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (cls ? '.' + cls : '');
      const text = (el.innerText || '').slice(0, 30).replace(/\\s+/g, ' ');
      out.push(`${name} right=${Math.round(r.right)} text=${text}`);
      if (out.length >= 5) break;
    }
  }
  return out.length ? out : [`scrollWidth=${document.documentElement.scrollWidth} > ${w}`];
}"""


@pytest.fixture
def phone(browser, playwright):
    context = browser.new_context(**playwright.devices["Pixel 7"], locale="zh-TW")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
    yield page
    context.close()
    assert errors == [], "\n".join(errors)


def fits(page, where: str) -> None:
    bad = page.evaluate(OVERFLOW_JS)
    assert bad == [], f"{where} 在手機寬度有橫向捲動：\n" + "\n".join(bad)


def _toast(page, text):
    expect(page.get_by_role("status").filter(has_text=text).first).to_be_visible(timeout=10_000)


def _open_menu(page):
    page.get_by_role("button", name="開啟選單").click()
    menu = page.get_by_role("complementary", name="主選單")
    expect(menu).to_be_in_viewport()
    return menu


# ── 每個角色的選單頁都掃一遍 ─────────────────────────


@pytest.mark.parametrize(
    "role",
    ["客服專員", "客服主管", "倉管", "業務", "店長", "營運主管", "採購"],
)
def test_m01_console_menu_pages_fit_a_phone(phone, role):
    demo_login(phone, role)
    fits(phone, f"{role} 儀表板")
    menu = _open_menu(phone)
    hrefs = menu.locator("a[href^='/console/']").evaluate_all(
        "els => [...new Set(els.map(e => e.getAttribute('href')))]"
    )
    assert len(hrefs) >= 2, hrefs
    phone.keyboard.press("Escape")  # Esc 關選單
    expect(menu).not_to_be_in_viewport()
    for href in hrefs:
        phone.goto(f"{BASE_URL}{href}")
        expect(phone.get_by_role("heading", level=1).first).to_be_visible()
        fits(phone, f"{role} {href}")
    shot(phone, f"m01-{role}")


def test_m02_superadmin_pages_fit_a_phone(phone):
    demo_login(phone, "超級管理員")
    phone.wait_for_url(re.compile(r"/superadmin/"))
    fits(phone, "超管首頁")
    for path in ("permissions/", "audit/", "features/", "settings/", "demo/"):
        phone.goto(f"{BASE_URL}/superadmin/{path}")
        expect(phone.get_by_role("heading", level=1).first).to_be_visible()
        fits(phone, f"超管 /superadmin/{path}")


def test_m03_report_chart_axis_is_readable_on_a_phone(phone):
    demo_login(phone, "店長")
    phone.goto(f"{BASE_URL}/console/reports/sales.category_ranking/?days=90")
    labels = phone.locator("figure svg text")
    expect(labels.filter(has_text="萬").first).to_be_attached()  # 金額軸用「萬」縮寫，不會擠成一串
    expect(phone.get_by_role("cell", name=re.compile(r"^\d{1,3}(,\d{3})+$")).first).to_be_visible()
    fits(phone, "品類銷售排行")
    shot(phone, "m03-report-chart")


# ── 前台：顧客整段在手機上用 ─────────────────────────


def test_m10_customer_portal_on_a_phone(phone):
    page = phone
    demo_login(page, "顧客")
    expect(page).to_have_url(re.compile(r"/me/"))
    fits(page, "前台首頁")
    nav = page.get_by_role("navigation", name="會員選單")
    for label in ("我的訂單", "客服工單", "通知", "個人資料"):
        expect(nav.get_by_role("link", name=label)).to_be_in_viewport()
    nav.get_by_role("link", name="我的訂單").click()
    fits(page, "我的訂單")
    order = page.locator("article").first
    order.get_by_role("link").first.click()
    page.wait_for_url(re.compile(r"/me/orders/O-\d{8}-\d{4}/$"))
    fits(page, "訂單明細")
    page.goto(f"{BASE_URL}/me/orders/")
    page.locator("article").filter(has=page.get_by_role("link", name="申請售後")).first.get_by_role(
        "link", name="申請售後"
    ).click()
    expect(page.get_by_role("heading", name="申請售後")).to_be_visible()
    fits(page, "申請售後")
    page.get_by_label("類型").select_option("complaint")  # 客訴不用選品項，品項表會收起來
    page.get_by_role("button", name="下一步").first.click()
    page.get_by_label("主旨").fill("手機上申請：包裝破損")
    page.get_by_label("說明").fill("外盒壓扁了，裡面的杯子還好，想反映一下。")
    page.get_by_role("button", name="下一步").first.click()
    fits(page, "申請售後確認")
    page.get_by_role("button", name="送出申請").click()
    page.wait_for_url(re.compile(r"/me/tickets/T-\d{8}-\d{4}/$"))
    fits(page, "前台工單")
    page.get_by_label("回覆客服").fill("補充：箱子是在門口被壓到的。")
    page.get_by_role("button", name="送出", exact=True).click()
    expect(page.get_by_text("補充：箱子是在門口被壓到的。")).to_be_visible()
    nav.get_by_role("link", name="個人資料").click()
    fits(page, "個人資料")
    shot(page, "m10-portal")


# ── 倉管盤點、店長核准 ───────────────────────────────


def test_m20_stocktake_on_a_phone(phone):
    page = phone
    demo_login(page, "倉管")
    page.goto(f"{BASE_URL}/console/stocktakes/")
    page.get_by_role("button", name="建立盤點單").click()
    modal = page.locator("#modal-content")
    expect(modal).to_be_in_viewport()
    modal.get_by_label("倉庫").select_option("WH-N")
    modal.get_by_label("分類").select_option(index=4)
    page.get_by_role("button", name="建立並開始盤點").click()
    page.wait_for_url(re.compile(r"/console/stocktakes/SC-\d{8}-\d{4}/$"))
    number = page.get_by_role("heading", level=1).inner_text().strip()
    fits(page, "盤點單")
    inputs = page.locator("input[name=counted]")
    n = inputs.count()
    assert n > 0
    systems = page.locator("tbody tr td:nth-child(3)")
    for i in range(n):
        inputs.nth(i).fill(systems.nth(i).inner_text().strip())  # 照系統數盤，沒有差異
        inputs.nth(i).press("Enter")
    expect(page.locator("#count-progress")).to_have_text(f"已盤 {n} / {n}")
    page.get_by_role("button", name="送審").click()
    _toast(page, "已送審")
    shot(page, "m20a-stocktake")
    demo_login(page, "店長")
    page.goto(f"{BASE_URL}/console/stocktakes/{number}/")
    fits(page, "盤點審核")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="核准並調整庫存").click()
    expect(page.locator("#sc-detail").get_by_text("已調整").first).to_be_visible(timeout=10_000)
    shot(page, "m20b-stocktake-approved")


# ── 主管核准 ──────────────────────────────────────────


def test_m30_lead_approves_return_on_a_phone(phone):
    page = phone
    demo_login(page, "客服主管")
    page.goto(f"{BASE_URL}/console/tickets/?tab=approval")
    fits(page, "待核准收件匣")
    row = page.locator("#list-region [data-ticket-row]:visible").filter(has_text="退").first
    expect(row).to_be_visible()
    row.get_by_role("link").first.click()
    page.wait_for_url(re.compile(r"/console/tickets/T-\d{8}-\d{4}/$"))
    fits(page, "工單處理頁")
    approve = page.get_by_role("button", name="核准", exact=True)
    approve.scroll_into_view_if_needed()
    expect(approve).to_be_in_viewport()
    page.once("dialog", lambda d: d.accept())
    approve.click()
    _toast(page, "已核准")
    shot(page, "m30-lead-approved")


def test_m31_ops_lead_approves_discount_on_a_phone(phone):
    page = phone
    demo_login(page, "營運主管")
    card = page.locator("section[aria-labelledby=rule-appr-h]")
    expect(card).to_contain_text("春季專案")
    card.get_by_role("link", name=re.compile("春季專案")).click()
    page.wait_for_url(re.compile(r"/console/pricing/rules/PR-\d{8}-\d{4}/$"))
    fits(page, "價格規則")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="核准", exact=True).click()
    expect(page.locator("main").get_by_text("生效中").first).to_be_visible(timeout=10_000)
    shot(page, "m31-rule-approved")


def test_m32_agent_works_a_ticket_on_a_phone(phone):
    page = phone
    demo_login(page, "客服專員")
    page.goto(f"{BASE_URL}/console/tickets/?tab=all")
    page.locator("#list-region [data-ticket-row]:visible").first.get_by_role("link").first.click()
    page.wait_for_url(re.compile(r"/console/tickets/T-\d{8}-\d{4}/$"))
    fits(page, "客服工單處理頁")
    shot(page, "m32-agent-ticket")
