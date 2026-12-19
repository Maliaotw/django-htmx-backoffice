"""文件站：/docs/ 提供 mkdocs 的建置結果，畫面頁首的「說明」依 manual_map.json 連過去。"""

import json

import pytest
from django.test import Client

from backoffice.interfaces.web.shared import docs_views
from tests.conftest import login_as


@pytest.fixture
def site(tmp_path, settings):
    (tmp_path / "manual").mkdir()
    (tmp_path / "index.html").write_text("<h1>首頁</h1>", encoding="utf-8")
    (tmp_path / "404.html").write_text("<h1>找不到這頁</h1>", encoding="utf-8")
    (tmp_path / "manual" / "index.html").write_text("<h1>工單收件匣</h1>", encoding="utf-8")
    (tmp_path / "manual_map.json").write_text(
        json.dumps({"console:tickets:list": "/docs/manual/console/tickets/"}), encoding="utf-8"
    )
    settings.DOCS_SITE_DIR = tmp_path
    return tmp_path


def test_docs_site_serves_built_files(db, site):
    client = Client()
    assert "首頁" in b"".join(client.get("/docs/").streaming_content).decode()
    assert "工單收件匣" in b"".join(client.get("/docs/manual/").streaming_content).decode()
    missing = client.get("/docs/nope/")
    assert missing.status_code == 404 and "找不到這頁" in missing.content.decode()
    # 不能用 .. 跑出文件站目錄
    assert client.get("/docs/..%2Fsecret").status_code == 404


def test_docs_site_says_when_not_built(db, tmp_path, settings):
    settings.DOCS_SITE_DIR = tmp_path / "empty"
    response = Client().get("/docs/")
    assert response.status_code == 503 and "mkdocs build" in response.content.decode()


def test_help_button_links_to_the_screen_page(demo, site):
    client = login_as(Client(), demo["agent"])
    page = client.get("/console/tickets/").content.decode()
    assert 'href="/docs/manual/console/tickets/"' in page and "說明" in page
    # 沒有對應文件的畫面不出現「說明」
    assert 'title="這個畫面的說明"' not in client.get("/console/me/").content.decode()
    docs_views._load_map.cache_clear()
