"""首頁的一頁式介紹：桌機與手機、亮色與暗色都不破版，錨點與一鍵登入點得到。只讀，不改示範資料。"""

import re

import pytest
from playwright.sync_api import expect

from .conftest import BASE_URL, shot
from .test_phase3m_mobile import OVERFLOW_JS

SECTIONS = ("try", "flow", "modules", "architecture", "engineering", "docs")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("device", ["desktop", "phone"])
def test_intro_page_fits_and_links_work(browser, playwright, device, scheme):
    opts = (
        playwright.devices["Pixel 7"] if device == "phone" else {"viewport": {"width": 1280, "height": 800}}
    )
    context = browser.new_context(**opts, color_scheme=scheme, locale="zh-TW")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
    try:
        page.goto(f"{BASE_URL}/")
        expect(page.get_by_role("heading", level=1)).to_have_text("Django + htmx 的電商售後後台")
        theme = "shop-dark" if scheme == "dark" else "shop-light"
        assert page.evaluate("document.documentElement.dataset.theme") == theme
        # 亮暗切換鈕真的會換主題（按兩次回到原本的）
        toggle = page.get_by_role("button", name="切換亮色／暗色")
        toggle.click()
        other = "shop-light" if scheme == "dark" else "shop-dark"
        expect(page.locator("html")).to_have_attribute("data-theme", other)
        toggle.click()
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        for anchor in SECTIONS:
            assert page.locator(f"#{anchor}").count() == 1, anchor
        assert page.evaluate(OVERFLOW_JS) == [], f"{device} {scheme} 有橫向捲動"
        shot(page, f"landing-{device}-{scheme}")

        # 「立即試用」捲到示範帳號，店長那顆在畫面裡點得到
        page.get_by_role("link", name="立即試用").first.click()
        manager = page.get_by_role("button", name=re.compile(r"^店長"))
        expect(manager).to_be_in_viewport()
        # 頁首導覽（手機是第二列）：點「工程亮點」會捲到那一段
        nav = "本頁段落（手機）" if device == "phone" else "本頁段落"
        page.get_by_role("navigation", name=nav, exact=True).get_by_role("link", name="工程亮點").click()
        expect(page.locator("#eng-title")).to_be_in_viewport()

        manager.click()
        page.wait_for_url(re.compile(r"/console/"))
        assert errors == [], "\n".join(errors)
    finally:
        context.close()
