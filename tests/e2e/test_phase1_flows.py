"""第 1 期驗收流程（規格的示範腳本 1 與 5），在真的瀏覽器裡走一次。

腳本 1：顧客在前台申請換尺寸 → 背景任務產生 AI 建議 → 客服採用、指派、回覆、送主管核准
        → 客服主管核准 → 顧客在前台看到結果。
腳本 5：權限邊界：客服一組看不到客服二組的工單、客服專員不能核准、後台帳號進不了 superadmin、
        稽核紀錄看得到每一步。另外驗 API 文件頁與示範權杖。
"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot

STATE: dict = {}
SIZE_PROBLEM = "M 號穿起來太緊，想換大一號，吊牌都還在。"


def _toast(page, text):
    expect(page.get_by_role("status").filter(has_text=text).first).to_be_visible(timeout=10_000)


def _password_login(page, email):
    page.goto(f"{BASE_URL}/console/login/")
    page.get_by_label("Email").fill(email)
    page.locator("input[name=password]").fill("demo-password-2026")
    page.get_by_role("button", name="登入", exact=True).click()
    page.wait_for_url(f"{BASE_URL}/console/")


def test_21_customer_applies_for_exchange(page, errors):
    demo_login(page, "顧客")
    expect(page).to_have_url(f"{BASE_URL}/me/")
    page.get_by_role("navigation", name="會員選單").get_by_role("link", name="我的訂單").click()
    order = page.locator("article").filter(has=page.get_by_role("link", name="申請售後")).first
    order.get_by_role("link", name="申請售後").click()
    expect(page.get_by_role("heading", name="申請售後")).to_be_visible()
    page.get_by_label("類型").select_option("exchange")
    page.locator("select[name^=qty_]").first.select_option("1")
    page.locator("input[name^=exchange_]").first.fill("L 號")
    shot(page, "21a-apply-step1")
    page.get_by_role("button", name="下一步").first.click()
    page.get_by_label("主旨").fill("尺寸太小想換大一號")
    page.get_by_label("說明").fill(SIZE_PROBLEM)
    page.get_by_role("button", name="下一步").first.click()  # 上一步的按鈕已經隱藏
    page.get_by_role("button", name="送出申請").click()
    page.wait_for_url(re.compile(r"/me/tickets/T-\d{8}-\d{4}/$"))
    number = page.get_by_role("heading", level=1).inner_text().strip()
    assert re.fullmatch(r"T-\d{8}-\d{4}", number), number
    STATE["ticket"] = number
    expect(page.get_by_text(SIZE_PROBLEM)).to_be_visible()
    expect(page.get_by_text("新建").first).to_be_visible()
    shot(page, "21b-portal-ticket")


def test_22_agent_adopts_ai_and_requests_approval(page, errors):
    number = STATE["ticket"]
    demo_login(page, "客服專員")
    page.goto(f"{BASE_URL}/console/tickets/?tab=unassigned")
    row = page.locator("#list-region tbody tr").filter(has_text=number)
    expect(row).to_be_visible()
    row.get_by_role("link", name=number).click()
    page.wait_for_url(f"**/console/tickets/{number}/")
    # AI 建議由背景任務產生，頁面每 2 秒輪詢，完成後自動出現
    ai = page.locator("section[aria-labelledby=ai-h]")
    expect(ai.get_by_role("button", name="全部採用")).to_be_visible(timeout=60_000)
    expect(ai).to_contain_text("換貨")
    expect(ai).to_contain_text("尺寸")
    shot(page, "22a-ai-suggestion")
    ai.get_by_role("button", name="全部採用").click()
    _toast(page, "已採用 AI 建議")
    expect(page.locator("#workbench header")).to_contain_text("待分派")
    page.get_by_label("指派人").select_option(label="陳客服")
    _toast(page, "已指派給 陳客服")
    expect(page.locator("#workbench header")).to_contain_text("處理中")
    page.locator("#reply-body").fill("您好，L 號有庫存，主管核准後會幫您安排換貨。")
    page.get_by_role("button", name="送出回覆").click()
    _toast(page, "已送出回覆")
    # 客服專員沒有核准權：看不到核准按鈕
    expect(page.get_by_role("button", name="核准", exact=True)).to_have_count(0)
    page.get_by_role("button", name="送主管核准").click()
    _toast(page, "已送主管核准")
    expect(page.locator("#workbench header")).to_contain_text("已送主管核准")
    shot(page, "22b-workbench")


def test_23_lead_approves(page, errors):
    number = STATE["ticket"]
    demo_login(page, "客服主管")
    page.goto(f"{BASE_URL}/console/tickets/?tab=approval")
    row = page.locator("#list-region tbody tr").filter(has_text=number)
    expect(row).to_be_visible()
    row.get_by_role("link", name=number).click()
    page.wait_for_url(f"**/console/tickets/{number}/")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="核准", exact=True).click()
    _toast(page, "已核准，已通知顧客")
    # 第 2 期起：核准後系統預留新 SKU、建換貨出貨單和退貨入庫單，工單轉「待收貨」
    expect(page.locator("#workbench header")).to_contain_text("待收貨")
    flow = page.locator("section[aria-labelledby=flow-h]")
    expect(flow).to_contain_text("換貨出貨單")
    expect(flow).to_contain_text("退貨入庫單")
    shot(page, "23-approved")


def test_24_customer_sees_result(page, errors):
    number = STATE["ticket"]
    demo_login(page, "顧客")
    page.goto(f"{BASE_URL}/me/tickets/{number}/")
    expect(page.get_by_text("已核准").first).to_be_visible()
    expect(page.get_by_text("L 號有庫存")).to_be_visible()
    expect(page.get_by_text("系統通知").first).to_be_visible()
    shot(page, "24-portal-approved")


def test_25_ai_accuracy_report(page, errors):
    demo_login(page, "客服主管")
    page.goto(f"{BASE_URL}/console/reports/ai-accuracy/")
    expect(page.get_by_role("heading", name=re.compile("AI"))).to_be_visible()
    expect(page.get_by_text("子原因").first).to_be_visible()
    shot(page, "25-ai-accuracy")


def test_31_department_scope_for_tickets(page, browser, errors):
    # 客服二組的張客服看得到林小晴的配送詢問
    _password_login(page, "agent2@demo.test")
    page.goto(f"{BASE_URL}/console/tickets/?tab=all&q=耳機什麼時候會到")
    row = page.locator("#list-region tbody tr").filter(has_text="耳機什麼時候會到")
    expect(row).to_be_visible()
    number = row.get_by_role("link", name=re.compile(r"^T-")).inner_text().strip()

    agent = browser.new_context().new_page()
    demo_login(agent, "客服專員")  # 客服一組
    agent.goto(f"{BASE_URL}/console/tickets/?tab=all&q=耳機什麼時候會到")
    expect(agent.locator("#list-region tbody tr").filter(has_text="耳機什麼時候會到")).to_have_count(0)
    response = agent.goto(f"{BASE_URL}/console/tickets/{number}/")
    assert response.status == 404  # 範圍外當作不存在，不洩漏編號
    shot(agent, "31-agent-out-of-scope")
    agent.close()


def test_32_console_account_cannot_enter_superadmin_and_audit_shows_steps(page, errors):
    demo_login(page, "客服主管")
    page.goto(f"{BASE_URL}/superadmin/")
    expect(page).to_have_url(re.compile(r"/superadmin/login/"))
    demo_login(page, "超級管理員")
    page.goto(f"{BASE_URL}/superadmin/audit/?q={STATE['ticket']}")
    region = page.locator("#list-region")
    for action in ["工單.建立", "AI 建議.全部採納", "工單.分派", "工單.送主管核准", "工單.核准"]:
        expect(region.get_by_role("cell", name=action, exact=True).first).to_be_visible()
    shot(page, "32-audit")


def test_33_api_docs_and_demo_token(page, errors):
    demo_login(page, "客服專員")
    page.goto(f"{BASE_URL}/console/api/")
    expect(page.get_by_role("heading", name="示範站的公開權杖")).to_be_visible()
    token = page.locator("input[aria-label$='的權杖']").first.input_value()
    assert token.startswith("bo_pat_")
    shot(page, "33a-api-guide")
    api = page.context.request
    me = api.get(f"{BASE_URL}/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status == 200 and "aftersales.ticket.view" in me.json()["permissions"]
    listed = api.get(f"{BASE_URL}/api/v1/tickets?limit=5", headers={"Authorization": f"Bearer {token}"})
    assert listed.status == 200 and listed.json()["count"] > 0
    denied = api.post(
        f"{BASE_URL}/api/v1/tickets/{listed.json()['items'][0]['id']}/approve",
        headers={"Authorization": f"Bearer {token}", "If-Match": '"1"'},
    )
    assert denied.status == 403 and denied.headers["content-type"].startswith("application/problem+json")
    page.goto(f"{BASE_URL}/api/v1/docs")
    expect(page.get_by_text("工單列表（套部門範圍）").first).to_be_visible(timeout=20_000)
    shot(page, "33b-swagger")


def test_34_menu_gaps_filled(page, browser, errors):
    # 前台：手機與收件地址
    demo_login(page, "顧客")
    page.get_by_role("link", name="個人資料").click()
    card = page.locator("#shipping-card")
    expect(card.get_by_role("heading", name="手機與收件地址")).to_be_visible()
    card.get_by_label("收件地址").fill("台北市大安區復興南路一段 200 號")
    card.get_by_role("button", name="儲存收件資料").click()
    _toast(page, "已更新手機與收件地址")
    # 倉管：儀表板直接看到自己的工作（另開一個瀏覽器，前台登入著時登入頁會直接轉走）
    wh = browser.new_context().new_page()
    demo_login(wh, "倉管")
    expect(wh.get_by_text("低於安全庫存").first).to_be_visible()
    shot(wh, "34a-warehouse-dashboard")
    wh.close()
    # 超管：示範資料頁
    admin = browser.new_context().new_page()
    demo_login(admin, "超級管理員")
    admin.get_by_role("link", name="示範資料").click()
    expect(admin.get_by_role("heading", name="上次重灌")).to_be_visible()
    expect(admin.get_by_role("button", name="立即重置示範資料")).to_be_visible()
    shot(admin, "34b-superadmin-demo")
    admin.close()
