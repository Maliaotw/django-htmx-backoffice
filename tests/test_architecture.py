"""分層由 import-linter 擋，不靠紀律：這裡證明一次違規 import 會被擋下。"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _lint(cwd: Path) -> subprocess.CompletedProcess:
    exe = shutil.which("lint-imports") or str(Path(sys.executable).parent / "lint-imports")
    return subprocess.run(
        [exe, "--no-cache"],
        cwd=cwd,
        capture_output=True,
        text=True,
        env={"PATH": str(Path(sys.executable).parent), "PYTHONPATH": str(cwd)},
    )


def test_contracts_hold_on_real_code():
    result = _lint(ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_violating_import_is_caught(tmp_path):
    work = tmp_path / "repo"
    for package in ("backoffice", "ai_svc", "ai_contracts"):
        shutil.copytree(ROOT / package, work / package)
    shutil.copy(ROOT / "pyproject.toml", work / "pyproject.toml")
    target = work / "backoffice" / "foundation" / "core" / "models.py"
    target.write_text(target.read_text() + "\nfrom backoffice.interfaces.web.shared import htmx\n")
    result = _lint(work)
    assert result.returncode != 0
    assert "BROKEN" in result.stdout or "broken" in result.stdout.lower()


def test_portal_cannot_import_console(tmp_path):
    work = tmp_path / "repo"
    for package in ("backoffice", "ai_svc", "ai_contracts"):
        shutil.copytree(ROOT / package, work / package)
    shutil.copy(ROOT / "pyproject.toml", work / "pyproject.toml")
    target = work / "backoffice" / "interfaces" / "web" / "portal" / "views.py"
    target.write_text(target.read_text() + "\nfrom backoffice.interfaces.web.console import views\n")
    assert _lint(work).returncode != 0


def test_ai_svc_cannot_import_django(tmp_path):
    work = tmp_path / "repo"
    for package in ("backoffice", "ai_svc", "ai_contracts"):
        shutil.copytree(ROOT / package, work / package)
    shutil.copy(ROOT / "pyproject.toml", work / "pyproject.toml")
    target = work / "ai_svc" / "main.py"
    target.write_text(target.read_text() + "\nfrom backoffice.platform.ai import gateway\n")
    result = _lint(work)
    assert result.returncode != 0 and "ai-svc 獨立" in result.stdout
