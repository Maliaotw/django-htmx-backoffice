"""平台自己的任務：示範任務（給任務中心展示進度、取消、下載）與每日清理。"""

from __future__ import annotations

import csv
import io
import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor

from celery import shared_task
from django.core.files.base import ContentFile
from django.utils import timezone

from .base import TrackedTask
from .logs import submit_in_context
from .models import TaskRun
from .schedule import periodic


@shared_task(
    bind=True,
    base=TrackedTask,
    name="tasks.demo_report",
    display_name="示範：產生測試報表",
    non_reentrant=True,
    lock_params=("owner",),
)
def demo_report(self, rows: int = 50, seconds: float = 6.0, owner: str = "", fail: bool = False):
    """分 10 段跑，每段回報進度；最後產生一個 CSV 結果檔。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["序號", "項目", "數值"])
    for step in range(10):
        time.sleep(seconds / 10)
        self.progress(step * 10, f"處理第 {step + 1} 段")
        if fail and step == 5:
            raise RuntimeError("示範用的失敗")
    for i in range(rows):
        writer.writerow([i + 1, f"項目 {i + 1}", (i * 37) % 101])
    run = self.run_record
    if run is not None:
        name = f"demo-report-{timezone.localtime():%Y%m%d-%H%M%S}.csv"
        run.result_file.save(name, ContentFile(("\ufeff" + buffer.getvalue()).encode()), save=True)
    return {"rows": rows}


logger = logging.getLogger("backoffice.demo.bulk_import")

PROBLEMS = (
    ("售價不是數字", "price=12O0"),
    ("SKU 不存在", "SKU-{n:05d}"),
    ("庫存是負數", "qty=-3"),
    ("分類代碼不認得", "category=XX-99"),
)


def _check_image(n: int) -> str:
    """模擬在執行緒裡檢查圖片網址；log 要對得到任務，靠的是 submit_in_context 帶過去的 contextvar。"""
    time.sleep(0.05)
    logger.info("檢查圖片 batch-%02d：%d 張都打得開", n, 20)
    return f"batch-{n:02d}"


@shared_task(
    bind=True,
    base=TrackedTask,
    name="tasks.demo_bulk_import",
    display_name="示範：模擬大量匯入",
    non_reentrant=True,
    lock_params=("owner",),
)
def demo_bulk_import(self, rows: int = 30000, seconds: float = 40.0, owner: str = "", detail_every: int = 4):
    """不寫任何業務資料：產生 rows 筆假資料逐筆「檢查」，用來展示大量日誌怎麼處理。

    - 逐筆明細（每 detail_every 筆一行 INFO）會超過每個任務的行數上限
      → 完整日誌保留開頭和結尾、中間寫「略過 N 行」。
    - 每 1,000 筆一行進度、更新進度條。
    - 有問題的列寫 WARNING，最後輸出成「錯誤報告」CSV（結果檔），不把它們全塞進日誌。
    - 每行都經過遮罩：示範的 token、Email、手機會被遮掉。
    - DEBUG 不會被存（只存 INFO 以上）。
    """
    rng = random.Random(20261222)
    pause = seconds / max(rows, 1)
    errors: list[tuple[int, str, str, str]] = []
    logger.info("讀取檔案：示範匯入.csv，共 %s 筆；呼叫供應商 API 用 token=demo-abc123secret", f"{rows:,}")
    logger.info("聯絡人 buyer.lin@example.com、0912-345-678（寫進日誌前會遮掉）")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [submit_in_context(pool, _check_image, n) for n in range(1, 5)]
        checked = [f.result() for f in futures]
    logger.info("圖片檢查完成：%s", "、".join(checked))
    for i in range(1, rows + 1):
        sku = f"SKU-{i:05d}"
        logger.debug("檢查 %s", sku)  # 不會被存
        if rng.random() < 0.003:
            reason, raw = rng.choice(PROBLEMS)
            raw = raw.format(n=i)
            errors.append((i, sku, reason, raw))
            logger.warning("第 %s 列 %s：%s（%s），這列先跳過", f"{i:,}", sku, reason, raw)
        elif i % detail_every == 0:
            logger.info("第 %s 列 %s：售價 %d → %d", f"{i:,}", sku, 100 + i % 900, 100 + (i * 7) % 900)
        if i == rows * 3 // 5:
            logger.error("第 %s 列 %s：資料庫唯一鍵衝突（同一個 SKU 出現兩次），這列先跳過", f"{i:,}", sku)
            errors.append((i, sku, "SKU 重複", sku))
        if i % 1000 == 0 or i == rows:
            logger.info("進度：%s／%s 筆，目前 %d 列有問題", f"{i:,}", f"{rows:,}", len(errors))
            self.progress(i * 100 // rows, f"處理到第 {i:,} 筆")
        if pause:
            time.sleep(pause)
    run = self.run_record
    if run is not None and errors:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["列號", "SKU", "原因", "原始值"])
        writer.writerows(errors)
        name = f"import-errors-{timezone.localtime():%Y%m%d-%H%M%S}.csv"
        # save=False：只更新結果檔欄位，不要用開始時讀到的舊狀態整筆覆寫（例如使用者剛按了取消）
        run.result_file.save(name, ContentFile(("\ufeff" + buffer.getvalue()).encode()), save=False)
        TaskRun.objects.filter(pk=run.pk).update(result_file=run.result_file.name)
        logger.info("錯誤報告：%d 列有問題，已存成結果檔 %s", len(errors), name)
    return {"rows": rows, "errors": len(errors), "ok": rows - len(errors)}


@periodic(hour_setting="tasks.purge_hour")
@shared_task(
    bind=True,
    base=TrackedTask,
    name="tasks.purge_results",
    display_name="清理過期的任務結果檔與日誌",
    non_reentrant=True,
)
def purge_results(self):
    from .services import purge_logs, result_expires_at

    purged = 0
    qs = TaskRun.objects.exclude(result_file="").exclude(finished_at=None)
    for run in qs.iterator():
        expires = result_expires_at(run)
        if expires and expires <= timezone.now():
            run.result_file.delete(save=True)
            purged += 1
    return {"purged": purged, "logs_purged": purge_logs()}


@periodic(every_minutes_setting="tasks.recover_every_minutes")
@shared_task(
    bind=True,
    base=TrackedTask,
    name="tasks.recover_stale",
    display_name="檢查遺失的任務",
    non_reentrant=True,
)
def recover_stale(self):
    from .services import recover_stale as recover

    return recover()
