"""第 0 期驗收流程：每個示範角色在真的瀏覽器裡走一次。

順序有意義（會改資料），CI 每次都用乾淨的 docker compose 跑。
"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot


def _menu(page):
    return page.get_by_role("navigation").first


def _toast(page, text):
    expect(page.get_by_role("status").filter(has_text=text).first).to_be_visible(timeout=10_000)


def test_01_login_page_lists_demo_roles(page, errors):
    page.goto(f"{BASE_URL}/accounts/login/")
    expect(page.get_by_role("heading", name="登入", exact=True)).to_be_visible()
    for label in ["顧客", "客服專員", "客服主管", "倉管", "業務", "店長", "超級管理員"]:
        expect(page.get_by_role("button", name=re.compile(rf"^{label}"))).to_be_visible()
    shot(page, "01-login")


def test_02_wrong_password_then_login(page, errors):
    page.goto(f"{BASE_URL}/console/login/")
    page.get_by_label("Email").fill("manager@demo.test")
    page.locator("input[name=password]").fill("wrong-password")
    page.get_by_role("button", name="登入", exact=True).click()
    expect(page.get_by_text("Email 或密碼不正確")).to_be_visible()
    page.locator("input[name=password]").fill("demo-password-2026")
    page.get_by_role("button", name="登入", exact=True).click()
    page.wait_for_url(f"{BASE_URL}/console/")
    expect(page.get_by_role("heading", name=re.compile("(早安|午安|晚安)"))).to_be_visible()


def test_03_manager_dashboard_and_menu(page, errors):
    demo_login(page, "店長")
    expect(page).to_have_url(f"{BASE_URL}/console/")
    menu = _menu(page)
    for label in ["儀表板", "任務中心", "通知中心", "系統設定", "部門、人員與角色"]:
        expect(menu.get_by_role("link", name=label)).to_be_visible()
    shot(page, "03-manager-dashboard")


def test_04_people_list_htmx_patterns(page, errors):
    demo_login(page, "店長")
    _menu(page).get_by_role("link", name="部門、人員與角色").click()
    page.wait_for_url("**/console/settings/people/")
    expect(page.get_by_label("目前位置")).to_have_text(re.compile(r"後台\s*›\s*設定\s*›\s*部門、人員與角色"))
    page.evaluate("window.__noReload = 1")

    # 搜尋只換片段，網址同步
    page.get_by_placeholder("搜尋姓名或 Email").fill("客服")
    page.wait_for_url(re.compile(r"q=%E5%AE%A2%E6%9C%8D|q=客服"))
    region = page.locator("#list-region")
    expect(region.get_by_role("cell", name="陳客服", exact=True)).to_be_visible()
    expect(region.get_by_role("cell", name="周店長", exact=True)).to_have_count(0)
    assert page.evaluate("window.__noReload") == 1, "搜尋時整頁重新載入了"
    page.get_by_placeholder("搜尋姓名或 Email").fill("")
    expect(region.get_by_role("cell", name="周店長", exact=True)).to_be_visible()

    # 排序
    region.get_by_role("link", name="姓名").click()
    page.wait_for_url(re.compile(r"sort=name"))
    region.get_by_role("link", name=re.compile("姓名")).click()
    page.wait_for_url(re.compile(r"sort=-name"))

    # Modal：驗證失敗留在欄位旁，成功關閉並跳 Toast
    page.get_by_role("button", name="邀請人員").click()
    modal = page.locator("#modal")
    expect(modal.get_by_role("heading", name="邀請人員")).to_be_visible()
    modal.get_by_role("button", name="建立").click()
    expect(modal.locator(".text-error").first).to_be_visible()
    modal.get_by_label("姓名").fill("測試新人")
    modal.get_by_label("Email").fill("e2e-new@demo.test")
    modal.get_by_label("客服專員").check()
    modal.get_by_role("button", name="建立").click()
    _toast(page, "已建立 測試新人")
    expect(modal).not_to_be_visible()
    row = region.get_by_role("row").filter(has_text="e2e-new@demo.test")
    expect(row).to_be_visible()

    # 編輯
    row.get_by_role("button", name="編輯").click()
    expect(modal.get_by_label("姓名")).to_have_value("測試新人")
    modal.get_by_label("姓名").fill("測試新人二號")
    modal.get_by_role("button", name="儲存").click()
    _toast(page, "已更新 測試新人二號")
    row = region.get_by_role("row").filter(has_text="e2e-new@demo.test")
    expect(row).to_contain_text("測試新人二號")

    # 批次停用（確認框寫出筆數）
    row.get_by_role("checkbox").check()
    expect(page.get_by_text("已選 1 筆")).to_be_visible()
    dialogs = []
    page.once("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    page.get_by_role("button", name="停用", exact=True).click()
    _toast(page, "停用：成功 1 筆")
    assert dialogs and "1 位" in dialogs[0]
    expect(region.get_by_role("row").filter(has_text="e2e-new@demo.test")).to_contain_text("已停用")
    assert page.evaluate("window.__noReload") == 1
    shot(page, "04-people")


def test_05_department_scope(page, errors):
    demo_login(page, "客服主管")
    page.goto(f"{BASE_URL}/console/settings/people/")
    expect(page.get_by_text("顯示範圍：客服部（本部門與下層）")).to_be_visible()
    names = page.locator("#list-region tbody tr td.font-medium").all_inner_texts()
    assert sorted(names) == sorted(["陳客服", "張客服", "黃客服", "王主管"]), names
    shot(page, "05-cs-lead-scope")


def test_06_agent_has_no_people_page(page, errors):
    demo_login(page, "客服專員")
    expect(_menu(page).get_by_role("link", name="部門、人員與角色")).to_have_count(0)
    response = page.goto(f"{BASE_URL}/console/settings/people/")
    assert response.status == 403
    expect(page.get_by_text("accounts.user.view", exact=True)).to_be_visible()
    shot(page, "06-agent-403")


def test_07_task_center_progress_cancel_retry_and_notifications(page, errors):
    demo_login(page, "客服專員")
    _menu(page).get_by_role("link", name="任務中心").click()
    page.get_by_role("button", name="執行示範任務").click()
    _toast(page, "已排入任務中心")
    row = page.locator("#list-region tbody tr").first
    expect(row).to_contain_text("示範：產生測試報表")
    expect(row.get_by_role("progressbar")).to_be_visible(timeout=15_000)
    shot(page, "07a-task-running")
    expect(row).to_contain_text("完成", timeout=60_000)
    with page.expect_download() as download:
        row.get_by_role("link", name="下載").click()
    assert download.value.suggested_filename.endswith(".csv")

    page.get_by_role("button", name="示範失敗的任務").click()
    failed = page.locator("#list-region tbody tr").first
    expect(failed).to_contain_text("（會失敗）")
    expect(failed).to_contain_text("失敗", timeout=60_000)
    expect(failed).to_contain_text("示範用的失敗")
    failed.get_by_role("button", name="重試").click()
    _toast(page, "已重新排入")
    expect(page.locator("#list-region tbody tr").first).to_contain_text("重試 1 次", timeout=15_000)
    shot(page, "07b-task-center")

    # 鈴鐺：任務完成與失敗都有通知
    bell = page.get_by_role("button", name=re.compile("則未讀"))
    expect(bell).to_be_visible(timeout=35_000)
    bell.click()
    panel = page.locator("#bell-panel")
    expect(panel).to_contain_text("任務完成", timeout=10_000)
    shot(page, "07c-bell")
    panel.get_by_role("button", name="全部標為已讀").click()
    _toast(page, "標為已讀")
    expect(page.get_by_role("button", name=re.compile("則未讀"))).to_have_count(0, timeout=10_000)


def test_08_cancel_a_running_task(page, errors):
    demo_login(page, "倉管")
    page.goto(f"{BASE_URL}/console/tasks/")
    page.get_by_role("button", name="執行示範任務").click()
    row = page.locator("#list-region tbody tr").first
    expect(row.get_by_role("button", name="取消")).to_be_visible(timeout=15_000)
    row.get_by_role("button", name="取消").click()
    _toast(page, "已取消")
    expect(page.locator("#list-region tbody tr").first).to_contain_text("已取消", timeout=15_000)


def test_09_superadmin_matrix_changes_agent_menu(page, browser, errors):
    demo_login(page, "超級管理員")
    expect(page).to_have_url(f"{BASE_URL}/superadmin/")
    expect(page.get_by_text("全部通過")).to_be_visible()
    page.get_by_role("link", name="權限矩陣").click()
    box = page.get_by_label("客服專員：accounts.user.view")
    expect(box).not_to_be_checked()
    box.check()
    expect(page.get_by_text("已改 1 格")).to_be_visible()
    page.get_by_role("button", name="檢視差異並儲存").click()
    modal = page.locator("#modal")
    expect(modal.get_by_text("確認權限變更")).to_be_visible()
    shot(page, "09a-matrix-confirm")
    modal.get_by_role("textbox").fill("E2E：客服要看同事名單")
    modal.get_by_role("button", name="確認儲存").click()
    _toast(page, "已儲存")
    expect(page.get_by_label("客服專員：accounts.user.view")).to_be_checked()
    shot(page, "09b-matrix")

    page.get_by_role("link", name="稽核紀錄").click()
    expect(page.get_by_text("E2E：客服要看同事名單")).to_be_visible()

    agent = browser.new_context().new_page()
    demo_login(agent, "客服專員")
    expect(_menu(agent).get_by_role("link", name="部門、人員與角色")).to_be_visible()
    agent.goto(f"{BASE_URL}/console/settings/people/")
    names = agent.locator("#list-region tbody tr td.font-medium").all_inner_texts()
    assert sorted(names) == sorted(["陳客服", "黃客服"]), names  # 角色範圍是本部門（客服一組）
    agent.close()


def test_10_superadmin_settings_and_console_readonly(page, browser, errors):
    demo_login(page, "超級管理員")
    page.get_by_role("link", name="系統設定").click()
    page.get_by_label("商店名稱").fill("晴木選物 E2E")
    page.get_by_role("button", name="儲存「一般」").click()
    _toast(page, "已儲存「一般」")

    manager = browser.new_context().new_page()
    demo_login(manager, "店長")
    expect(manager.get_by_text("晴木選物 E2E").first).to_be_visible()
    manager.goto(f"{BASE_URL}/console/settings/")
    expect(manager.get_by_text("唯讀")).to_be_visible()
    manager.close()


def test_11_realms_are_separate(page, errors):
    demo_login(page, "店長")
    page.goto(f"{BASE_URL}/superadmin/")
    expect(page).to_have_url(re.compile(r"/superadmin/login/"))
    page.goto(f"{BASE_URL}/me/orders/")
    expect(page).to_have_url(re.compile(r"/accounts/login/"))


def test_12_customer_portal_and_dark_mode(page, errors):
    demo_login(page, "顧客")
    expect(page).to_have_url(f"{BASE_URL}/me/")
    page.get_by_role("navigation", name="會員選單").get_by_role("link", name="我的訂單").click()
    expect(page.get_by_role("heading", name="我的訂單")).to_be_visible()
    expect(page.get_by_role("link", name="申請售後").first).to_be_visible()
    shot(page, "12a-portal")
    page.get_by_role("link", name="個人資料").click()
    page.get_by_label("主題").select_option("dark")
    page.get_by_role("button", name="儲存", exact=True).click()
    _toast(page, "已更新個人資料")
    expect(page.locator("html")).to_have_attribute("data-theme", "shop-dark")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "shop-dark")
    shot(page, "12b-portal-dark")


def test_13_logout(page, errors):
    demo_login(page, "店長")
    page.get_by_role("button", name="周店長").click()
    page.get_by_role("button", name="登出").click()
    page.wait_for_url(re.compile(r"/console/login/"))
    page.goto(f"{BASE_URL}/console/")
    expect(page).to_have_url(re.compile(r"/console/login/"))
