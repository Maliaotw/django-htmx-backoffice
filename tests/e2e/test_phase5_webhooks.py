"""第 5 期：Webhook。超級管理員送測試事件，worker 經 outbox 送到內建收件匣，簽章驗過才收下。"""

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot


def test_66_superadmin_pings_builtin_inbox(page, errors):
    demo_login(page, "超級管理員")
    page.goto(f"{BASE_URL}/superadmin/webhooks/")
    card = page.get_by_role("article").filter(has_text="內建收件匣")
    expect(card).to_be_visible()
    card.get_by_role("button", name="送測試事件").click()
    expect(page.get_by_role("status").filter(has_text="已送一筆測試事件").first).to_be_visible(timeout=10_000)
    row = page.locator("tbody tr").filter(has_text="webhook.ping").first
    expect(row).to_contain_text("已送達", timeout=30_000)  # 有送出中的投遞時頁面每 5 秒自己更新
    expect(row).to_contain_text("HTTP 200")
    inbox = page.get_by_role("listitem").filter(has_text="webhook.ping").first
    expect(inbox).to_contain_text("簽章正確")
    shot(page, "phase5-webhooks-desktop")
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    expect(card.get_by_role("button", name="送測試事件")).to_be_visible()
    shot(page, "phase5-webhooks-mobile")
