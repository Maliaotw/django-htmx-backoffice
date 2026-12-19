"""文件站用的頁面目錄 docs/_generated/pages.json：每個畫面的網址、介面、選單位置、權限碼。

文件站的建置不載入 Django，所以把資源目錄存成檔案給 mkdocs hook 讀：
產生「你在這裡」區塊、把 [文字](page:url_name) 換成實際路徑、算文件覆蓋率。
CI 用 --check 確認檔案和程式一致，跟 permissions.lock 同一套做法。
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from backoffice.foundation.core import registry
from backoffice.foundation.core.catalog import pages


def build() -> list[dict]:
    perms = registry.permissions()
    rows = []
    for page in pages():
        if not page.url_name:
            continue
        perm = perms.get(page.required_perm or "")
        rows.append(
            {
                "url_name": page.url_name,
                "realm": page.realm,
                "realm_label": registry.IDENTITIES.get(page.realm, ""),
                "route": page.route,
                "required_perm": page.required_perm,
                "perm_name": perm.name if perm else "",
                "menu": f"{page.menu.group}／{page.menu.label}" if page.menu else "",
                "feature": page.feature or "",
            }
        )
    return sorted(rows, key=lambda r: r["url_name"])


class Command(BaseCommand):
    help = "產生或檢查文件站用的頁面目錄 docs/_generated/pages.json"

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="只檢查，不寫檔")
        parser.add_argument(
            "--path", default=str(Path(settings.BASE_DIR) / "docs" / "_generated" / "pages.json")
        )

    def handle(self, *args, **opts):
        content = json.dumps(build(), ensure_ascii=False, indent=2) + "\n"
        path = Path(opts["path"])
        if opts["check"]:
            current = path.read_text(encoding="utf-8") if path.exists() else ""
            if current != content:
                raise CommandError("docs/_generated/pages.json 過期了：請執行 manage.py docs_catalog")
            self.stdout.write("docs/_generated/pages.json 是最新的")
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        self.stdout.write(f"已寫入 {path}")
