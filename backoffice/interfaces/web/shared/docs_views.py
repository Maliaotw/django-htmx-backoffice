"""文件站：Docker build 時用 mkdocs 建好放在 DOCS_SITE_DIR，這裡在 /docs/ 提供。

畫面頁首的「說明」按鈕讀建置產生的 manual_map.json（url_name → 文件網址），
所以每個畫面都能直接連到記載它的那一頁。文件內容都是示範資料，不需要登入。
"""

from __future__ import annotations

import json
import mimetypes
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse
from django.views import View

from backoffice.foundation.accounts.access import PUBLIC, RequiredPermMixin


def _site_dir() -> Path:
    return Path(settings.DOCS_SITE_DIR)


@lru_cache(maxsize=4)
def _load_map(path: str, mtime: float) -> dict[str, str]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def manual_map() -> dict[str, str]:
    path = _site_dir() / "manual_map.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    return _load_map(str(path), mtime)


def help_url(request) -> str:
    match = getattr(request, "resolver_match", None)
    return manual_map().get(match.view_name, "") if match else ""


class DocsSiteView(RequiredPermMixin, View):
    required_perm = PUBLIC

    def get(self, request, path: str = ""):
        root = _site_dir().resolve()
        if not (root / "index.html").exists():
            return HttpResponse(
                "文件站還沒建置：在 repo 根目錄執行 uv run --group docs mkdocs build。",
                status=503,
                content_type="text/plain; charset=utf-8",
            )
        target = (root / path).resolve()
        if not target.is_relative_to(root):
            raise Http404
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            page_404 = root / "404.html"
            if page_404.is_file():
                return HttpResponse(
                    page_404.read_bytes(), status=404, content_type="text/html; charset=utf-8"
                )
            raise Http404
        content_type, encoding = mimetypes.guess_type(target.name)
        response = FileResponse(target.open("rb"), content_type=content_type or "application/octet-stream")
        if encoding:
            response.headers["Content-Encoding"] = encoding
        response.headers["Cache-Control"] = "public, max-age=300"
        return response
