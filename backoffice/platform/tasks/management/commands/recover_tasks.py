from django.core.management.base import BaseCommand

from backoffice.platform.tasks.services import recover_stale


class Command(BaseCommand):
    help = "把排隊太久沒開始、執行太久沒結束的任務標成失敗並通知建立者（開機時跑一次）"

    def handle(self, *args, **options):
        counts = recover_stale()
        self.stdout.write(
            f"遺失的任務：排隊中 {counts['queued']} 筆、執行中 {counts['running']} 筆已標成失敗"
        )
