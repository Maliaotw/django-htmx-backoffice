"""錄 3 分鐘操作影片（沒有旁白，畫面下方有字幕），給 README 與求職用。

用真的瀏覽器照劇本點過示範站，Playwright 錄成 webm，再用 ffmpeg 轉成 mp4：

    E2E_BASE_URL=http://localhost:8000 uv run python scripts/demo_video.py --out docs/assets/demo

每一段是 (字幕, 動作)。某一段找不到要點的東西時只跳過那段並印出原因，不讓整支影片失敗；
CI（.github/workflows/demo-video.yml）跑完會列出跳過了哪幾段。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = os.environ.get("E2E_BASE_URL", "http://localhost:8000").rstrip("/")
SIZE = {"width": 1280, "height": 720}
PAUSE = 1.0  # 每段的基本停留秒數倍率；想更慢就調大

CAPTION_JS = """(text) => {
  let el = document.getElementById('demo-caption');
  if (!el) {
    el = document.createElement('div');
    el.id = 'demo-caption';
    el.setAttribute('aria-hidden', 'true');
    el.style.cssText = 'position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:99999;' +
      'max-width:88%;padding:10px 18px;border-radius:12px;background:rgba(20,24,28,.86);color:#fff;' +
      'font:500 20px/1.5 system-ui,"Noto Sans TC",sans-serif;text-align:center;pointer-events:none;' +
      'box-shadow:0 6px 24px rgba(0,0,0,.25)';
  }
  // 開著的 <dialog> 在最上層，字幕要放進去才不會被蓋住
  const parent = document.querySelector('dialog[open]') || document.body;
  if (el.parentElement !== parent) parent.appendChild(el);
  el.textContent = text;
}"""


def wait(page: Page, seconds: float) -> None:
    page.wait_for_timeout(int(seconds * 1000 * PAUSE))


def caption(page: Page, text: str, seconds: float = 3.5) -> None:
    page.evaluate(CAPTION_JS, text)
    wait(page, seconds)


def go(page: Page, path: str) -> None:
    page.goto(BASE + path)
    page.wait_for_load_state("networkidle")


def scroll(page: Page, pixels: int = 600, steps: int = 4) -> None:
    for _ in range(steps):
        page.mouse.wheel(0, pixels // steps)
        wait(page, 0.4)


def demo_login(page: Page, role: str) -> None:
    go(page, "/accounts/login/")
    page.get_by_role("button", name=re.compile(rf"^{role}")).first.click()
    page.wait_for_load_state("networkidle")


def switch_role(page: Page, role: str) -> None:
    page.get_by_role("button", name=re.compile("示範角色")).click()
    wait(page, 0.8)
    page.get_by_role("menuitem", name=re.compile(rf"^{role}")).click()
    page.wait_for_load_state("networkidle")


# ── 劇本 ────────────────────────────────────────────────


def s01_intro(page: Page) -> None:
    go(page, "/")
    caption(page, "晴木選物：Django + htmx 的電商售後後台（作品集）", 4)
    scroll(page, 900)
    caption(page, "分層的模組化單體、權限碼加部門範圍、背景任務、獨立的 AI 服務", 4)


def s02_login(page: Page) -> None:
    go(page, "/accounts/login/")
    caption(page, "不用註冊：9 個示範角色一鍵登入，先用「店長」看全貌", 3.5)
    demo_login(page, "店長")
    caption(page, "儀表板的卡片依權限出現：營收、逾時工單、等你核准、庫存、客戶分群", 4)
    scroll(page, 800)
    wait(page, 1)


def s03_ticket(page: Page) -> None:
    go(page, "/console/tickets/")
    caption(page, "工單收件匣：篩選、排序、換頁都是 htmx 換片段，網址同步", 3.5)
    # 手機卡片版的連結在桌機是隱藏的，只點看得到的那個
    page.locator("main a[href^='/console/tickets/T-']:visible").first.click()
    page.wait_for_load_state("networkidle")
    caption(page, "右欄是背景任務產生的 AI 分類建議：客服可以採用或忽略，AI 不會自己改工單", 5)
    scroll(page, 500)


def s04_segments(page: Page) -> None:
    go(page, "/console/segments/")
    caption(page, "客戶分群：每晚依 R／F／M 打分分成 7 群，點一群就篩好客戶列表", 4.5)
    scroll(page, 600)


def s05_ask(page: Page) -> None:
    go(page, "/console/reports/")
    caption(page, "報表中心可以用中文問：AI 只從你看得到的報表挑一份、帶好條件，先給你確認", 4.5)
    page.locator("#ask-question").fill("上個月退貨原因")
    wait(page, 0.6)
    page.get_by_role("button", name="問", exact=True).click()
    page.wait_for_load_state("networkidle")
    wait(page, 1.5)
    caption(page, "條件用標籤列出來，按執行才打開報表；權限範圍跟其他頁一樣", 4)


def s06_tasks(page: Page) -> None:
    go(page, "/console/tasks/")
    caption(page, "耗時工作丟給 Celery：任務中心看得到進度、日誌，可以取消，完成會通知", 3.5)
    page.get_by_role("button", name="執行示範任務").click()
    wait(page, 2)
    page.locator("main a[href^='/console/tasks/']:visible").first.click()
    page.wait_for_load_state("networkidle")
    caption(page, "執行日誌分三層：資料庫摘要、Redis 即時尾段、gzip 分段檔", 5)


def s07_switch_agent(page: Page) -> None:
    caption(page, "頁首的「示範」按鈕不用登出就能換角色，換成客服專員看看", 3)
    switch_role(page, "客服專員")
    caption(page, "客服專員的選單只剩售後與訂單：選單、頁面、API 都從同一份權限碼推出來", 4.5)
    go(page, "/console/stock/")
    caption(page, "直接打沒權限的網址是 403，而且寫出缺哪個權限碼", 4)


def s08_superadmin(page: Page) -> None:
    go(page, "/console/")
    switch_role(page, "超級管理員")
    go(page, "/superadmin/permissions/")
    caption(page, "超管的權限矩陣：列是權限碼、欄是角色，示範站只能看不能改", 4)
    page.get_by_role("button", name=re.compile("查使用者")).click()
    wait(page, 1)
    page.get_by_role("searchbox", name="Email 或姓名").fill("agent@demo.test")
    page.locator("#modal").get_by_role("button", name="查詢", exact=True).click()
    page.wait_for_load_state("networkidle")
    caption(page, "查使用者：每個權限碼來自哪個角色、資料範圍多大，跟實際檢查同一套規則", 5)
    page.keyboard.press("Escape")
    go(page, "/superadmin/audit/")
    caption(page, "剛剛每一步都寫進稽核紀錄", 3.5)


def s09_api(page: Page) -> None:
    go(page, "/api/v1/docs")
    caption(page, "REST API（DRF）：OpenAPI 由程式產生、CI 比對；problem+json、樂觀鎖、Idempotency-Key", 5)
    scroll(page, 700)


def s10_outro(page: Page) -> None:
    go(page, "/")
    caption(page, "測試覆蓋率 90%、真瀏覽器 e2e 含手機、型別檢查只擋新增；程式碼在 GitHub 公開", 5)


SCENES = [
    s01_intro,
    s02_login,
    s03_ticket,
    s04_segments,
    s05_ask,
    s06_tasks,
    s07_switch_agent,
    s08_superadmin,
    s09_api,
    s10_outro,
]


def record(out_dir: Path) -> list[str]:
    skipped: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="demo-video-"))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(
            viewport=SIZE, record_video_dir=str(tmp), record_video_size=SIZE, locale="zh-TW"
        )
        context.set_default_timeout(15_000)
        page = context.new_page()
        for scene in SCENES:
            try:
                scene(page)
                print(f"錄好：{scene.__name__}", flush=True)
            except Exception as exc:  # 一段失敗只跳過那段
                skipped.append(f"{scene.__name__}：{str(exc).splitlines()[0]}")
                print(f"跳過：{skipped[-1]}", flush=True)
        video = page.video
        context.close()  # 關掉 context 影片才會寫完
        webm = Path(video.path()) if video else None  # 要在 Playwright 還活著時取路徑
        browser.close()
    if not webm or not webm.exists():
        sys.exit("沒有錄到影片")
    out_dir.mkdir(parents=True, exist_ok=True)
    mp4 = out_dir / "demo.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(webm),
            "-c:v", "libx264", "-preset", "slow", "-crf", "30", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", "-an", str(mp4),
        ],
        check=True,
    )  # fmt: skip
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-ss", "8", "-i", str(mp4), "-frames:v", "1", "-q:v", "4",
         str(out_dir / "demo-poster.jpg")],
        check=True,
    )  # fmt: skip
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"影片：{mp4}（{mp4.stat().st_size / 1_000_000:.1f} MB）", flush=True)
    return skipped


def main() -> int:
    global PAUSE
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="docs/assets/demo")
    parser.add_argument("--pause", type=float, default=1.0, help="停留時間倍率")
    args = parser.parse_args()
    PAUSE = args.pause
    skipped = record(Path(args.out))
    if skipped:
        report = "跳過的段落：\n  " + "\n  ".join(skipped)
        print(report, flush=True)
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as f:
                f.write("### 示範影片跳過的段落\n\n" + "\n".join(f"- {x}" for x in skipped) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
