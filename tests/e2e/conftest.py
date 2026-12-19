"""端到端測試：用真的瀏覽器打真的服務（CI 裡是 docker compose 起來的整套，含 worker 與 beat）。

沒有設定 E2E_BASE_URL 時整組跳過，所以一般的 pytest 不需要瀏覽器。
"""

import os
import re
from pathlib import Path

import pytest

BASE_URL = os.environ.get("E2E_BASE_URL", "").rstrip("/")
SHOTS = Path(os.environ.get("E2E_SCREENSHOT_DIR", "e2e-artifacts"))


def pytest_collection_modifyitems(config, items):
    if BASE_URL:
        return
    skip = pytest.mark.skip(reason="沒有設定 E2E_BASE_URL")
    for item in items:
        if "tests/e2e" in str(item.fspath):
            item.add_marker(skip)


@pytest.fixture
def errors(page):
    """收集瀏覽器裡的 JS 錯誤與失敗的請求；每個測試結束時必須是空的。"""
    found: list[str] = []
    page.on("pageerror", lambda exc: found.append(f"pageerror: {exc}"))
    page.on(
        "console",
        lambda msg: found.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None,
    )
    yield found


@pytest.fixture(autouse=True)
def _no_js_errors(request):
    yield
    if "errors" in request.fixturenames:
        found = request.getfixturevalue("errors")
        # 403/404/422 是測試刻意觸發的，瀏覽器會把它記成 console error，略過這類
        real = [e for e in found if not re.search(r"status of (401|403|404|412|422|429)", e)]
        assert real == [], "\n".join(real)


def shot(page, name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def demo_login(page, role_label: str) -> None:
    page.goto(f"{BASE_URL}/accounts/login/")
    page.get_by_role("button", name=re.compile(rf"^{role_label}")).click()
    page.wait_for_load_state("networkidle")
