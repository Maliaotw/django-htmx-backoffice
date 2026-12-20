"""替說明文件的每個畫面自動截圖：桌機和手機各一張，存到 docs/assets/screens/。

每篇正式的「頁面參考」（docs/manual/ 底下 kind: reference、status: stable）截一個畫面：
front-matter 的 pages 第一個畫面，用 roles 第一個角色的示範帳號登入。網址裡有參數的畫面
（例如客戶 360 的 /console/customers/<編號>/）先開同一組的列表頁，點第一筆連到那種網址的資料。

想換畫面、角色或網址，在 front-matter 寫：

    screenshot:
      page: console:tickets:detail   # 換成 pages 裡的另一個畫面
      role: 客服主管                  # 換角色（要是登入頁的示範帳號）
      path: /console/reports/?x=1     # 直接指定網址（可帶查詢字串）
      from: /me/orders/               # 網址有參數時，從這頁找第一筆（預設是同一組的列表頁）

不要截圖的頁面寫 `screenshot: false`。

用法（服務要先起來，示範資料要灌好，和 e2e 一樣）：

    E2E_BASE_URL=http://localhost:8000 uv run python scripts/docs_screenshots.py
    E2E_BASE_URL=... uv run python scripts/docs_screenshots.py \\
        --only manual/console/segments.md --out /tmp/shots

說明站建置時（docs/_tools/hooks.py）看到對應的圖檔就插進那篇的「你在這裡」下面。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
FRONT_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)

# 登入頁「用示範帳號一鍵登入」的按鈕名稱
DEMO_ROLES = ("顧客", "客服專員", "客服主管", "倉管", "採購", "業務", "營運主管", "店長", "超級管理員")
DEFAULT_ROLE = {"console": "店長", "portal": "顧客", "superadmin": "超級管理員"}

# 桌機：常見筆電寬度；手機：390×844（常見手機尺寸），2 倍像素讓字清楚
VIEWPORTS = {
    "desktop": {"viewport": {"width": 1280, "height": 800}, "device_scale_factor": 1},
    "mobile": {
        "viewport": {"width": 390, "height": 844},
        "device_scale_factor": 2,
        "is_mobile": True,
        "has_touch": True,
    },
}
JPEG_QUALITY = {"desktop": 75, "mobile": 65}


@dataclass
class Target:
    src: str  # 文件原稿，相對 docs/，例如 manual/console/segments.md
    url_name: str
    route: str  # 可能還有 <參數>
    list_route: str | None  # 有參數時，從哪一頁找第一筆
    role: str


def _as_list(value) -> list[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else [str(v) for v in value]


def _front(path: Path) -> dict:
    m = FRONT_RE.match(path.read_text(encoding="utf-8"))
    return (yaml.safe_load(m.group(1)) or {}) if m else {}


def _list_route_for(name: str, catalog: dict[str, dict]) -> str | None:
    """同一組（同一個 namespace）裡沒有參數的列表頁；優先 list、index，再來是在選單上的。"""
    ns = name.rsplit(":", 1)[0]
    siblings = [
        p for p in catalog.values() if p["url_name"].rsplit(":", 1)[0] == ns and "<" not in p["route"]
    ]
    for suffix in (":list", ":index"):
        for p in siblings:
            if p["url_name"].endswith(suffix):
                return p["route"]
    ranked = sorted(siblings, key=lambda p: not p["menu"])
    return ranked[0]["route"] if ranked else None


def targets(only: set[str] | None = None) -> list[Target]:
    catalog = {
        r["url_name"]: r for r in json.loads((DOCS / "_generated" / "pages.json").read_text(encoding="utf-8"))
    }
    found = []
    for md in sorted((DOCS / "manual").rglob("*.md")):
        src = md.relative_to(DOCS).as_posix()
        if only and src not in only:
            continue
        meta = _front(md)
        if (
            meta.get("kind") != "reference"
            or meta.get("status") != "stable"
            or meta.get("screenshot") is False
        ):
            continue
        names = _as_list(meta.get("pages"))
        if not names:
            continue
        custom = meta.get("screenshot") or {}
        name = custom.get("page") or names[0]
        page = catalog.get(name)
        if page is None:
            raise SystemExit(f"{src}：畫面 {name} 不在 docs/_generated/pages.json")
        role = custom.get("role") or next(
            (r for r in _as_list(meta.get("roles")) if r in DEMO_ROLES),
            DEFAULT_ROLE.get(page["realm"], "店長"),
        )
        if role not in DEMO_ROLES:
            raise SystemExit(f"{src}：screenshot.role「{role}」不是示範帳號")
        route = custom.get("path") or page["route"]
        found.append(
            Target(
                src=src,
                url_name=name,
                route=route,
                list_route=(custom.get("from") or _list_route_for(name, catalog)) if "<" in route else None,
                role=role,
            )
        )
    return found


def out_path(out: Path, target: Target, kind: str) -> Path:
    return out / f"{target.src[:-3]}-{kind}.jpg"


class Shooter:
    def __init__(self, browser, base: str, kind: str):
        self.browser, self.base, self.kind = browser, base, kind
        self.contexts: dict[str, object] = {}

    def page_for(self, role: str):
        """每個角色一個瀏覽器內容（各自的登入），同一個角色的畫面共用。"""
        if role not in self.contexts:
            ctx = self.browser.new_context(
                **VIEWPORTS[self.kind], locale="zh-TW", timezone_id="Asia/Taipei", color_scheme="light"
            )
            ctx.add_init_script("localStorage.setItem('bo-theme', 'light')")
            page = ctx.new_page()
            page.goto(f"{self.base}/accounts/login/")
            page.get_by_role("button", name=re.compile(rf"^{role}")).click()
            page.wait_for_load_state("networkidle")
            if "/accounts/login/" in page.url:
                raise RuntimeError(f"示範帳號「{role}」登入失敗")
            self.contexts[role] = page
        return self.contexts[role]

    def resolve(self, page, target: Target) -> str:
        if "<" not in target.route:
            return target.route
        if not target.list_route:
            raise RuntimeError(f"{target.route} 有參數，但找不到同一組的列表頁")
        page.goto(self.base + target.list_route)
        page.wait_for_load_state("networkidle")
        found = self._first_link(page, target.route)
        if found:
            return found
        # 列表頁沒有直接連過去（例如申請售後在訂單明細裡）：先進上一層的明細頁再找
        parent = target.route.rstrip("/").rsplit("/", 1)[0] + "/"
        if "<" in parent:
            for href in self._links(page, parent)[:8]:
                page.goto(self.base + href)
                page.wait_for_load_state("networkidle")
                found = self._first_link(page, target.route)
                if found:
                    return found
        raise RuntimeError(f"{target.list_route} 上找不到連到 {target.route} 的資料")

    @staticmethod
    def _links(page, route: str) -> list[str]:
        pattern = re.compile("^" + re.sub(r"<[^>]+>", "[^/]+", re.escape(route)) + "$")
        hrefs = page.locator("a[href]").evaluate_all("els => els.map(e => new URL(e.href).pathname)")
        return list(dict.fromkeys(h for h in hrefs if pattern.match(h)))

    def _first_link(self, page, route: str) -> str | None:
        links = self._links(page, route)
        return links[0] if links else None

    def shoot(self, target: Target, path: Path) -> str:
        page = self.page_for(target.role)
        url = self.resolve(page, target)
        response = page.goto(self.base + url)
        page.wait_for_load_state("networkidle")
        if response is None or response.status >= 400:
            raise RuntimeError(f"{url} 回 {response.status if response else '沒有回應'}")
        if page.locator("figure svg").count():
            page.wait_for_timeout(1200)  # 等圖表動畫跑完
        page.mouse.move(0, 0)  # 不要留滑鼠懸停的樣式
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), type="jpeg", quality=JPEG_QUALITY[self.kind], animations="disabled")
        return url

    def close(self):
        for page in self.contexts.values():
            page.context.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--base-url", default=os.environ.get("E2E_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--out", default=str(DOCS / "assets" / "screens"))
    parser.add_argument("--only", action="append", help="只截這篇（相對 docs/ 的路徑），可重複")
    parser.add_argument("--list", action="store_true", help="只列出要截的畫面")
    args = parser.parse_args(argv)

    todo = targets(set(args.only) if args.only else None)
    if args.list:
        for t in todo:
            print(f"{t.src}\t{t.url_name}\t{t.role}\t{t.route}")
        return 0

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    base = args.base_url.rstrip("/")
    failures = []
    started = time.monotonic()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for kind in VIEWPORTS:
            shooter = Shooter(browser, base, kind)
            for t in todo:
                try:
                    url = shooter.shoot(t, out_path(out, t, kind))
                    print(f"✓ {kind:7} {t.src} ← {t.role} {url}")
                except Exception as exc:  # 一頁失敗不影響其他頁，最後一起回報
                    failures.append(f"{kind} {t.src}（{t.role} {t.route}）：{exc}")
                    print(f"✗ {kind:7} {t.src}：{exc}", file=sys.stderr)
            shooter.close()
        browser.close()
    took = time.monotonic() - started
    print(f"共 {len(todo)} 篇 × {len(VIEWPORTS)} 種寬度，{took:.0f} 秒，失敗 {len(failures)} 張")
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
