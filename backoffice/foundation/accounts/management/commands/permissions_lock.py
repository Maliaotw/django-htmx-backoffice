"""資源目錄快照 permissions.lock：每個權限碼開啟哪些頁面與選單。

PR 改到權限，審閱時就看得到差異；CI 用 --check 確認快照已更新。
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from backoffice.foundation.core.catalog import resources_by_perm


class Command(BaseCommand):
    help = "產生或檢查 permissions.lock"

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="只檢查，不寫檔")
        parser.add_argument("--path", default=str(Path(settings.BASE_DIR) / "permissions.lock"))

    def handle(self, *args, **opts):
        content = json.dumps(resources_by_perm(), ensure_ascii=False, indent=2) + "\n"
        path = Path(opts["path"])
        if opts["check"]:
            current = path.read_text(encoding="utf-8") if path.exists() else ""
            if current != content:
                raise CommandError("permissions.lock 過期了：請執行 manage.py permissions_lock")
            self.stdout.write("permissions.lock 是最新的")
            return
        path.write_text(content, encoding="utf-8")
        self.stdout.write(f"已寫入 {path}")
