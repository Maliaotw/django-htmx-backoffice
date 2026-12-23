"""型別檢查的漸進導入：既有的錯誤記在 pyright-baseline.json，CI 只擋「新增」的錯誤。

    uv run python scripts/pyright_check.py            # 比對基準；任何檔案、任何規則的錯誤數變多就失敗
    uv run python scripts/pyright_check.py --update   # 修掉一批後更新基準（數字只會變小）

用「檔案 × 規則」的錯誤數比對，不比行號：改了同一個檔案的其他地方，行號會跑掉，但錯誤數不會。
"""

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "pyright-baseline.json"


def run_pyright() -> list[dict]:
    result = subprocess.run(["pyright", "--outputjson"], cwd=ROOT, capture_output=True, text=True)
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        sys.exit(f"pyright 沒有輸出 JSON：\n{result.stdout}\n{result.stderr}")
    return [d for d in data["generalDiagnostics"] if d["severity"] == "error"]


def count(errors: list[dict]) -> Counter:
    return Counter((str(Path(e["file"]).relative_to(ROOT)), e.get("rule", "(無規則)")) for e in errors)


def to_json(counts: Counter) -> dict:
    files: dict[str, dict[str, int]] = {}
    for (path, rule), n in sorted(counts.items()):
        files.setdefault(path, {})[rule] = n
    return {"total": sum(counts.values()), "files": files}


def from_json(data: dict) -> Counter:
    return Counter({(p, r): n for p, rules in data["files"].items() for r, n in rules.items()})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--update", action="store_true", help="把目前的錯誤數寫成新的基準")
    args = parser.parse_args()
    errors = run_pyright()
    now = count(errors)
    if args.update:
        BASELINE.write_text(json.dumps(to_json(now), ensure_ascii=False, indent=2) + "\n")
        print(f"基準已更新：{sum(now.values())} 個錯誤")
        return 0
    base = from_json(json.loads(BASELINE.read_text()))
    worse = {key: (base.get(key, 0), n) for key, n in now.items() if n > base.get(key, 0)}
    if worse:
        print("型別錯誤變多了（檔案 × 規則：基準 → 現在）：")
        for (path, rule), (before, after) in sorted(worse.items()):
            print(f"  {path}  {rule}: {before} → {after}")
            for e in errors:
                if str(Path(e["file"]).relative_to(ROOT)) == path and e.get("rule", "(無規則)") == rule:
                    line = e["range"]["start"]["line"] + 1
                    print(f"    {path}:{line}  {e['message'].splitlines()[0]}")
        return 1
    total_base, total_now = sum(base.values()), sum(now.values())
    print(f"型別檢查：{total_now} 個既有錯誤（基準 {total_base}），沒有新增")
    if total_now < total_base:
        print("比基準少了，可以執行 `uv run python scripts/pyright_check.py --update` 把基準調低")
    return 0


if __name__ == "__main__":
    sys.exit(main())
