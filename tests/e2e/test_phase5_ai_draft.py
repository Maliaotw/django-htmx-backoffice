"""第 5 期：工單頁的 AI 回覆草稿，文字一段一段出現在輸入框（SSE 串流），不會自己送出。"""

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, demo_login, shot


def _open_ticket_with_reply_box(page):
    page.goto(f"{BASE_URL}/console/tickets/?tab=all")
    links = page.locator("#list-region table tbody tr a[href*='/console/tickets/T-']")
    hrefs = [links.nth(i).get_attribute("href") for i in range(min(links.count(), 10))]
    for href in hrefs:
        page.goto(f"{BASE_URL}{href}")
        if page.get_by_role("button", name="AI 草稿").count():
            return
    raise AssertionError("找不到還能回覆的工單")


def test_63_agent_streams_ai_reply_draft(page, errors):
    demo_login(page, "客服專員")
    _open_ticket_with_reply_box(page)
    messages_before = page.locator("ol[aria-label='對話與歷程'] > li").count()
    # 每 50 毫秒記一次輸入框的長度：串流的話會看到好幾個不同的長度
    page.evaluate(
        "() => { window.__lens = []; const box = document.getElementById('reply-body');"
        " window.__t = setInterval(() => window.__lens.push(box.value.length), 50); }"
    )
    page.get_by_role("button", name="AI 草稿").click()
    expect(page.get_by_text("這是 AI 草稿，請檢查內容")).to_be_visible(timeout=20_000)
    lens = page.evaluate("() => { clearInterval(window.__t); return window.__lens; }")
    assert len({n for n in lens if n > 0}) >= 3, lens  # 不是一次整份出現
    expect(page.locator("#reply-body")).to_have_value(re.compile(r"^您好"))
    # 只是草稿：對話沒有多出訊息
    expect(page.locator("ol[aria-label='對話與歷程'] > li")).to_have_count(messages_before)
    shot(page, "phase5-ai-draft-desktop")
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    expect(page.get_by_role("button", name="AI 草稿")).to_be_visible()
    shot(page, "phase5-ai-draft-mobile")


def test_64_manager_has_no_ai_draft(page, errors):
    demo_login(page, "店長")
    page.goto(f"{BASE_URL}/console/tickets/?tab=all")
    page.locator("#list-region table tbody tr a[href*='/console/tickets/T-']").first.click()
    page.wait_for_url(re.compile(r"/console/tickets/T-"))
    expect(page.get_by_role("button", name="AI 草稿")).to_have_count(0)


def test_65_ai_own_key_tab_validates_without_storing(page, errors):
    """個人資料的「AI 模型」分頁：格式不對當場擋下，不會存、不會連外。"""
    demo_login(page, "客服專員")
    page.goto(f"{BASE_URL}/console/me/?tab=ai")
    expect(page.get_by_role("heading", name="用自己的金鑰試真的 AI 模型")).to_be_visible()
    page.get_by_label("供應商").select_option("gemini")
    page.get_by_label("模型", exact=True).fill("bad model!")
    page.get_by_label("金鑰").fill("AIza-not-a-real-key")
    page.get_by_role("button", name="儲存並測試連線").click()
    expect(page.get_by_role("alert")).to_contain_text("模型名稱只能有英數字")
    expect(page.get_by_text("使用中：")).to_have_count(0)
    shot(page, "phase5-ai-own-key")
