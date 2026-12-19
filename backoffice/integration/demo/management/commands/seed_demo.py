"""示範資料。

manage.py seed_demo                  # 組織、帳號、商品、客戶、訂單、工單（清空重灌）
manage.py seed_demo --org-only       # 只建組織、角色、帳號（已存在就更新）
manage.py seed_demo --if-stale 20    # 資料不存在或超過 20 小時才重灌，否則只同步組織與權限
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from backoffice.integration.demo import org, reset


class Command(BaseCommand):
    help = "建立或重灌示範資料（固定亂數種子，每次結果相同）"

    def add_arguments(self, parser):
        parser.add_argument("--org-only", action="store_true", help="只建組織、角色與帳號")
        parser.add_argument("--if-stale", type=float, default=None, metavar="HOURS")
        parser.add_argument("--customers", type=int, default=2000)
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument(
            "--password", default="demo-password-2026", help="示範帳號的密碼（示範站用一鍵登入）"
        )

    def handle(self, *args, **opts):
        if getattr(settings, "ENVIRONMENT", "dev") == "prod":
            raise CommandError("正式環境不能建立示範資料")
        if opts["org_only"] or (opts["if_stale"] is not None and not reset.is_stale(opts["if_stale"])):
            org.seed_org(opts["password"])
            self.stdout.write(
                self.style.SUCCESS(f"示範組織已同步：{len(org.DEPARTMENTS)} 個部門、{len(org.ROLES)} 個角色")
            )
            return
        stats = reset.seed_all(
            customers=opts["customers"],
            seed=opts["seed"],
            password=opts["password"],
            log=lambda m: self.stdout.write(m) if opts["verbosity"] else None,
        )
        self.stdout.write(self.style.SUCCESS(f"示範資料完成：{stats}"))
