from django.core.management.base import BaseCommand

from backoffice.foundation.accounts.services.registry_sync import sync_permissions


class Command(BaseCommand):
    help = "把程式宣告的權限碼同步進資料庫（migrate 之後也會自動執行）"

    def handle(self, *args, **opts):
        result = sync_permissions()
        self.stdout.write(f"新增 {result['created']}、更新 {result['updated']}、停用 {result['deprecated']}")
