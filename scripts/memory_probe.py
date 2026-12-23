"""對跑著的 all-in-one 容器施加「最吃記憶體」的情境：一邊瀏覽後台，一邊由超管手動重置示範資料。

    python scripts/memory_probe.py http://localhost:8001 --seconds 90

只用標準函式庫，在容器外面（CI runner）跑，才不會把這個程序自己的記憶體算進容器。
跑完再用 `docker exec all-in-one python scripts/process_memory.py --fail-on-oom` 看容器有沒有被 OOM 砍過程序。
"""

import argparse
import http.client
import http.cookiejar
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

SKIP = ("logout", "/static/", "/docs/", "export", "delete", "/media/")


class Client:
    def __init__(self, base: str, key: str):
        self.base, self.key = base.rstrip("/"), key
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.login()

    def csrf(self) -> str:
        return next((c.value for c in self.jar if c.name == "csrftoken"), "")

    def open(self, path: str, data: dict | None = None, headers: dict | None = None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(self.base + path, data=body, headers=headers or {})
        try:
            with self.opener.open(req, timeout=60) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, ""
        except (urllib.error.URLError, http.client.HTTPException, OSError):
            # 程序被 OOM 砍掉時，連線會沒有回應就斷掉
            return 0, ""

    def login(self) -> None:
        self.open("/accounts/login/")
        referer = {"Referer": self.base + "/accounts/login/", "X-CSRFToken": self.csrf()}
        self.open(f"/accounts/demo-login/{self.key}/", {"csrfmiddlewaretoken": self.csrf()}, referer)

    def crawl(self, start: list[str], limit: int) -> list[str]:
        seen, todo = [], list(start)
        while todo and len(seen) < limit:
            path = todo.pop(0)
            if path in seen:
                continue
            seen.append(path)
            _, html = self.open(path)
            todo += [h for h in re.findall(r'href="(/[^"#?]*)"', html) if not any(s in h for s in SKIP)]
        return seen


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("--seconds", type=int, default=90, help="重置後繼續瀏覽多久")
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()

    browser = Client(args.base, "manager")
    pages = browser.crawl(["/console/"], 40)
    print(f"店長可瀏覽 {len(pages)} 頁", flush=True)

    codes: dict[str, int] = {}
    errors: dict[str, int] = {}  # 5xx 或斷線的網址，CI 失敗時才知道要看哪一頁
    lock = threading.Lock()

    def hit(path: str) -> None:
        status, html = browser.open(path)
        if 'name="password"' in html:  # 重置會讓所有人登出：重新登入後繼續
            with lock:
                browser.login()
        with lock:
            label = str(status) if status else "斷線"
            codes[label] = codes.get(label, 0) + 1
            # 503 是「示範資料正在重置」的說明頁（讀到一半資料被換掉），預期中會出現；其他 5xx 和斷線才算失敗
            if not status or (status >= 500 and status != 503):
                key = f"{label} {path}"
                errors[key] = errors.get(key, 0) + 1

    with ThreadPoolExecutor(args.threads) as pool:
        list(pool.map(hit, pages))
        admin = Client(args.base, "superadmin")
        status, _ = admin.open(
            "/superadmin/demo/",
            {"csrfmiddlewaretoken": admin.csrf()},
            {"X-CSRFToken": admin.csrf(), "HX-Request": "true", "Referer": args.base + "/superadmin/demo/"},
        )
        print(f"超管手動重置示範資料：HTTP {status}", flush=True)
        if status >= 400:
            return 1
        end = time.time() + args.seconds
        while time.time() < end:
            list(pool.map(hit, pages))
    print(f"回應狀態碼：{codes}", flush=True)
    for key, n in sorted(errors.items()):
        print(f"  失敗：{key} ×{n}", flush=True)
    return 1 if any((c.startswith("5") and c != "503") or c == "斷線" for c in codes) else 0


if __name__ == "__main__":
    sys.exit(main())
