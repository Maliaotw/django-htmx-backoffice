"""文件站的建置 hook：讓文件和程式綁在一起，而不是各寫各的。

做五件事，都只讀檔案，不載入 Django：

1. 檢查每頁的 front-matter（summary、kind、status、updated；手冊的頁面參考還要 pages、roles）。
   缺欄位或寫了不存在的畫面就發警告，嚴格模式下建置失敗。
2. 頁面參考的開頭自動插入「你在這裡」：介面、網址、選單位置、需要的權限碼、功能開關、誰會用、更新日期。
   資料來自 docs/_generated/pages.json（manage.py docs_catalog 產生，CI 檢查它和程式一致）。
3. 內文可以寫 [文字](page:console:tickets:list)，建置時換成記載那個畫面的文件頁。
4. 建置完寫出 manual_map.json（url_name → 文件網址），系統頁首的「說明」按鈕讀它。
5. 算文件覆蓋率（選單頁加上 mkdocs.yml 的 docs_coverage_extra），寫進附錄的覆蓋率頁和 coverage.json。
6. 頁面參考有自動截圖（scripts/docs_screenshots.py 產生在 docs/assets/screens/）就插在「你在這裡」下面。
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import posixpath
import re
import subprocess
from pathlib import Path

import yaml

log = logging.getLogger("mkdocs.hooks.backoffice")

KINDS = {
    "tutorial": "入門教學",
    "how-to": "情境教學",
    "reference": "頁面參考",
    "explanation": "概念說明",
    "adr": "決策紀錄",
    "sop": "處理程序",
}
STATUSES = {"draft", "stable"}
REQUIRED = ("summary", "kind", "status", "updated")
PAGE_LINK_RE = re.compile(r"\]\(page:([a-z0-9_:\-]+)\)")
FRONT_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)

_catalog: dict[str, dict] = {}
_meta_by_src: dict[str, dict] = {}
_doc_for_page: dict[str, str] = {}  # url_name -> src_uri（只算正式頁）
_url_for_src: dict[str, str] = {}


def _load_catalog(config) -> dict[str, dict]:
    path = Path(config["docs_dir"]) / "_generated" / "pages.json"
    if not path.exists():
        log.warning("找不到 %s：請先執行 manage.py docs_catalog", path)
        return {}
    return {row["url_name"]: row for row in json.loads(path.read_text(encoding="utf-8"))}


def _version() -> str:
    if os.environ.get("DOCS_VERSION"):
        return os.environ["DOCS_VERSION"][:7]
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _as_list(value) -> list[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else [str(v) for v in value]


def on_config(config):
    global _catalog
    _catalog = _load_catalog(config)
    config["extra"]["docs_version"] = _version()
    return config


def on_files(files, config):
    """先掃過全部原稿的 front-matter，才知道每個畫面記載在哪一頁（page: 連結要用）。"""
    _meta_by_src.clear()
    _doc_for_page.clear()
    _url_for_src.clear()
    for f in files.documentation_pages():
        text = Path(f.abs_src_path).read_text(encoding="utf-8")
        m = FRONT_RE.match(text)
        meta = (yaml.safe_load(m.group(1)) or {}) if m else {}
        title = re.search(r"^# (.+)$", text, re.M)
        meta.setdefault("title", title.group(1).strip() if title else f.src_uri)
        _meta_by_src[f.src_uri] = meta
        _url_for_src[f.src_uri] = f.url
        if meta.get("kind") == "reference" and meta.get("status") == "stable":
            for name in _as_list(meta.get("pages")):
                if name in _doc_for_page:
                    log.warning(
                        "%s：畫面 %s 已經記載在 %s，一個畫面只寫一份", f.src_uri, name, _doc_for_page[name]
                    )
                _doc_for_page.setdefault(name, f.src_uri)
    return files


def _check_meta(src: str, meta: dict) -> None:
    for key in REQUIRED:
        if not meta.get(key):
            log.warning("%s：front-matter 缺少 %s", src, key)
    if meta.get("kind") and meta["kind"] not in KINDS:
        log.warning("%s：kind 只能是 %s", src, "、".join(KINDS))
    if meta.get("status") and meta["status"] not in STATUSES:
        log.warning("%s：status 只能是 draft 或 stable", src)
    if meta.get("updated") and not isinstance(meta["updated"], datetime.date):
        log.warning("%s：updated 要寫成 YYYY-MM-DD", src)
    if meta.get("kind") == "reference" and src.startswith("manual/"):
        for key in ("pages", "roles"):
            if not meta.get(key):
                log.warning("%s：頁面參考要寫 %s", src, key)
    for name in _as_list(meta.get("pages")):
        if _catalog and name not in _catalog:
            log.warning("%s：pages 寫了不存在的畫面 %s（看 docs/_generated/pages.json）", src, name)


def _you_are_here(meta: dict) -> str:
    rows = []
    for name in _as_list(meta.get("pages")):
        page = _catalog.get(name)
        if not page:
            continue
        perm = page["required_perm"] or ""
        if perm == "__public__":
            perm_text = "不用登入"
        elif perm == "__login__":
            perm_text = "登入即可"
        else:
            perm_text = f"`{perm}`（{page['perm_name']}）" if page["perm_name"] else f"`{perm}`"
        realm = page["realm_label"] or "共用"
        menu = page["menu"] or "不在選單"
        feature = f"`{page['feature']}`" if page["feature"] else "無"
        rows.append(f"| {realm} | `{page['route']}` | {menu} | {perm_text} | {feature} |")
    lines = ['!!! info "你在這裡"', ""]
    if rows:
        lines += [
            "    | 介面 | 網址 | 選單位置 | 需要的權限 | 功能開關 |",
            "    | --- | --- | --- | --- | --- |",
            *[f"    {r}" for r in rows],
            "",
        ]
    roles = "、".join(_as_list(meta.get("roles")))
    if roles:
        lines.append(f"    **誰會用：**{roles}　")
    lines.append(f"    **更新：**{meta.get('updated', '')}（版本 {_version()}）")
    return "\n".join(lines) + "\n\n"


def _screens(src: str, meta: dict, config) -> str:
    """scripts/docs_screenshots.py 產生的桌機／手機截圖；沒有圖檔就不插。"""
    docs_dir = Path(config["docs_dir"])
    shots = []
    for kind, label in (("desktop", "桌機"), ("mobile", "手機")):
        rel = f"assets/screens/{src[:-3]}-{kind}.jpg"
        if (docs_dir / rel).exists():
            shots.append((kind, label, posixpath.relpath(rel, posixpath.dirname(src) or ".")))
    if not shots:
        return ""
    title = meta.get("title") or _meta_by_src.get(src, {}).get("title", "")
    by_kind = {kind: path for kind, _, path in shots}
    out = []
    if "desktop" in by_kind:
        # 桌機圖佔滿內文寬度；點圖開原尺寸
        path = by_kind["desktop"]
        out.append(
            f'<figure class="bo-shot bo-shot-desktop" markdown>\n'
            f"[![{title}（桌機）]({path}){{ loading=lazy }}]({path})\n"
            f"<figcaption>桌機畫面（點圖看原尺寸）</figcaption>\n</figure>"
        )
    if "mobile" in by_kind:
        # 手機圖收在可展開的區塊，不讓頁面一開始就很長
        path = by_kind["mobile"]
        out.append(
            f'<details class="bo-shot-mobile" markdown>\n<summary>手機畫面</summary>\n\n'
            f"[![{title}（手機）]({path}){{ loading=lazy }}]({path})\n\n</details>"
        )
    note = "<small>截圖用示範資料自動產生（`scripts/docs_screenshots.py`），畫面上的數字每次會不一樣。</small>"
    return "\n\n".join([*out, note]) + "\n\n"


def on_page_markdown(markdown, page, config, files):
    src = page.file.src_uri
    meta = page.meta or {}
    _check_meta(src, meta)

    def replace(mo):
        name = mo.group(1)
        target = _doc_for_page.get(name)
        if not target:
            log.warning("%s：連到畫面 %s，但沒有正式的頁面參考記載它", src, name)
            return "](#)"
        return "](" + posixpath.relpath(target, posixpath.dirname(src) or ".") + ")"

    markdown = PAGE_LINK_RE.sub(replace, markdown)

    head = ""
    if meta.get("status") == "draft":
        head += '!!! warning "撰寫中"\n    這頁還在寫，內容可能不完整。\n\n'
    if meta.get("pages"):
        head += _you_are_here(meta)
        if meta.get("kind") == "reference" and meta.get("screenshot") is not False:
            head += _screens(src, meta, config)
    if head:
        # 插在第一個標題後面
        parts = markdown.split("\n", 1)
        if parts[0].startswith("# "):
            markdown = parts[0] + "\n\n" + head + (parts[1] if len(parts) > 1 else "")
        else:
            markdown = head + markdown

    if src == "appendix/coverage.md":
        markdown = markdown.replace("<!-- coverage -->", _coverage_markdown(config))
    return markdown


def _coverage_rows(config):
    extra = set(config["extra"].get("docs_coverage_extra") or [])
    wanted = [p for p in _catalog.values() if p["menu"] or p["url_name"] in extra]
    for name in extra - set(_catalog):
        log.warning("mkdocs.yml 的 docs_coverage_extra 寫了不存在的畫面 %s", name)
    return sorted(wanted, key=lambda p: (p["realm"], p["route"]))


def _coverage_markdown(config) -> str:
    rows = _coverage_rows(config)
    done = [p for p in rows if p["url_name"] in _doc_for_page]
    pct = round(100 * len(done) / len(rows)) if rows else 100
    lines = [
        f"共 {len(rows)} 個畫面，{len(done)} 個有正式的頁面參考（{pct}%）。",
        "",
        "| 介面 | 網址 | 選單位置 | 文件 |",
        "| --- | --- | --- | --- |",
    ]
    for p in rows:
        target = _doc_for_page.get(p["url_name"])
        link = (
            f"[{_meta_by_src[target].get('title') or target}]({posixpath.relpath(target, 'appendix')})"
            if target
            else "**缺**"
        )
        lines.append(f"| {p['realm_label']} | `{p['route']}` | {p['menu'] or '不在選單'} | {link} |")
    return "\n".join(lines)


def on_post_build(config):
    site = Path(config["site_dir"])
    base = "/" + config["site_url"].split("://", 1)[-1].split("/", 1)[-1].strip("/") + "/"
    manual_map = {name: base + _url_for_src[src] for name, src in sorted(_doc_for_page.items())}
    (site / "manual_map.json").write_text(
        json.dumps(manual_map, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    rows = _coverage_rows(config)
    missing = [p["url_name"] for p in rows if p["url_name"] not in _doc_for_page]
    coverage = {"total": len(rows), "documented": len(rows) - len(missing), "missing": missing}
    (site / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("文件覆蓋率：%s／%s 個畫面有頁面參考", coverage["documented"], coverage["total"])
    minimum = int(os.environ.get("DOCS_COVERAGE_MIN", "0"))
    if coverage["total"] and 100 * coverage["documented"] / coverage["total"] < minimum:
        log.warning("文件覆蓋率低於 %s%%，缺：%s", minimum, "、".join(missing))
