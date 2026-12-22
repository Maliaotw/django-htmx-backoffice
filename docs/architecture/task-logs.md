---
summary: 任務執行日誌怎麼分三層存（資料庫摘要、Redis 即時尾段、gzip 分段檔），寫入規則、失敗情境與怎麼換成物件儲存
kind: explanation
status: stable
updated: 2026-12-22
audience: developer
---

# 任務執行日誌

程式在 `backoffice/platform/tasks/logs/`，畫面在[任務明細與執行日誌](../manual/console/task-detail.md)，
為什麼這樣分層見 [ADR 0010](../adr/0010-task-log-tiers.md)。

## 任務裡怎麼寫

什麼都不用改，照常用 `logging`：

```python
logger = logging.getLogger(__name__)


@shared_task(bind=True, base=TrackedTask, name="dataio.apply_import", display_name="套用匯入")
def apply_import(self, job_id):
    logger.info("讀取 %s 筆", len(rows))  # 會記到這個任務底下
    logger.debug("逐筆細節")  # 不會存：只存 INFO 以上
    with ThreadPoolExecutor() as pool:  # 自己開執行緒要用 submit_in_context
        submit_in_context(pool, check_image, url)
```

`TrackedTask.__call__` 開始執行時建一個 `RunLog`，放進 contextvar；root logger 上的 `TaskRunLogHandler`
只看 contextvar，所以網頁請求、beat、其他程序的 log 完全不受影響。用 `TrackedTask` 而不是 Celery 的 `task_prerun`
訊號：兩者效果一樣，但 `__call__` 在測試的 eager 模式也會跑，而且和 TaskRun 的狀態更新放在同一個地方。

## 三層

```mermaid
flowchart LR
    T["任務程式<br/>logger.info()"] --> H["TaskRunLogHandler<br/>等級、長度、遮罩"]
    H --> R["RunLog（每個任務一個）<br/>計數、尾段、批次緩衝"]
    R -- "每 20 行／每 1 秒／ERROR 立刻" --> L[("Redis list<br/>bo:tasklog:&lt;id&gt;<br/>最後 500 行")]
    R -- "同一批" --> A[("tasklogs storage<br/>gzip 分段 .jsonl.gz")]
    R -- "回報進度時、結束時" --> D[("TaskRun<br/>log_* 摘要欄位")]
    L -- "執行中，每 2 秒" --> V["任務明細頁"]
    D -- "結束後" --> V
    A -- "載入更早的、下載" --> V
```

| 層 | 放什麼 | 大小上限 | 誰讀 |
| --- | --- | --- | --- |
| 摘要（`TaskRun.log_*`） | 行數、錯誤數、警告數、略過行數、大小、最後 200 行、最後 200 行警告以上、分段清單 | 固定（約 2 × 200 行） | 結束後的明細頁、列表、API |
| 即時尾段（Redis） | 執行中最新 500 行，另一個 key 放警告以上 | 500 行 × 2，結束後 10 分鐘過期 | 執行中的輪詢 |
| 完整日誌（storage） | 每行一個 JSON（序號、時間、等級、logger、訊息），每 256 KB 或 15 秒封存成一段 gzip | 每個任務最多 `tasks.log_max_lines` 行 | 「載入更早的」、下載 |

資料庫裡沒有「一行一筆」的表：大任務一次寫幾萬行，每行一筆會很快塞滿 Neon 免費方案的空間，也會讓 TaskRun 的查詢變慢。

## 寫入規則

- **等級：** 只存 INFO 以上。DEBUG 在 logger 那層就被擋掉，不花任何成本。
- **長度：** 每行最多 2,000 字，traceback 最多 4,000 字，超過的截斷並註明原本多長。
- **行數上限：** 每個任務最多存 `tasks.log_max_lines`（預設 5,000）行到完整日誌。超過的行仍會出現在即時畫面、仍會計數，
  也會進「最後 200 行」；收尾時在完整日誌寫一行「略過 N 行」再接上最後 200 行。下載的檔案因此是「開頭 + 略過 N 行 + 結尾」，
  通常開頭（參數、讀檔）和結尾（錯誤、結果）最有用。
- **遮罩：** 寫進去之前遮掉 `password=`、`token=`、`Bearer …`、`bo_pat_…`、`sk-…`、連線字串裡的密碼、Email、台灣手機號碼（`logs/redact.py`）。
- **批次：** 每 20 行或每 1 秒寫一次（背景執行緒負責「每秒」，任務安靜時也會寫出）；ERROR 以上立刻寫出。
- **收尾：** 成功、失敗、取消都會 flush 並封存最後一段，再把摘要和狀態一起寫進 TaskRun。
- **大量資料的任務：** 不要每筆一行。每 1,000 筆記一次進度；有問題的列記 WARNING，另外輸出成錯誤報告 CSV 當結果檔
  （示範任務「模擬大量匯入」就是這樣做）。日誌是給人看「發生了什麼」，不是資料匯出。

## 畫面怎麼拿

- 執行中：`GET /console/tasks/<id>/log/?after=<上次看到的序號>`，每 2 秒一次，回應全部是 OOB：
  新行 `beforeend:#log-lines`、換掉輪詢器（帶新的序號）、更新摘要。讀的是 Redis，不打資料庫的日誌資料。
  兩次輪詢之間寫了超過 500 行時，畫面寫「中間 N 行沒顯示」，完整內容在檔案裡。
- 瀏覽器端最多留 2,000 行（`app.js` 在每次接上新行後移掉最舊的），大任務跑再久頁面也不會變慢。
- 執行中但最新一行超過 60 秒前：摘要列提醒「已經 N 秒沒有新的日誌」。worker 被重新部署砍掉時，任務會一直是執行中，
  直到 `recover_stale` 依 `tasks.stale_running_minutes` 把它標成失敗；這行提醒讓人不用等到那時才知道。
- 結束：輪詢回 286，htmx 停止輪詢；之後讀資料庫的最後 200 行。
- 篩等級：讀「警告以上」那份（Redis 的 `:alerts` key 或 `log_alerts`），所以「只看錯誤」不受最後 200 行的限制。
- 載入更早的：`/log/earlier/?before=<序號>`。依分段清單的序號範圍挑段，只解壓需要的那一段。
- 下載：`/log/download/` 用 `StreamingHttpResponse` 一段一段解壓、一行一行送，記憶體裡同時只有一段。
- 權限：全部用 `services.visible_runs(user, department=True)` 查，不在範圍內就 404（和結果檔下載一樣）。

## 記憶體與空間

示範站是 Render 免費方案 512 MB，日誌的每一層都有上限：

| 地方 | 上限 |
| --- | --- |
| worker 記憶體 | 批次緩衝最多 20 行、一段最多 256 KB、尾段兩份各 200 行，一個任務約 1 MB 以內 |
| Redis | 每個任務 2 個 list 各 500 行，結束 10 分鐘後過期；沒人收尾（worker 被砍）的 1 小時後過期 |
| Postgres | 每個任務一列，摘要約 2 × 200 行的 JSON |
| 檔案 | 每個任務最多 `tasks.log_max_lines` 行壓縮後的大小；`tasks.log_retention_days`（預設 7 天）後每天清理 |

## 失敗情境

| 發生什麼 | 結果 |
| --- | --- |
| worker 被 SIGKILL（記憶體超量、重新部署） | 示範站上真的遇過：任務跑到 63% 時剛好部署新版本，容器被換掉。最後一批（最多 1 秒）和還沒封存的那一段會掉。上一次回報進度時存下的摘要、分段清單和最後 200 行留著；`recover_stale` 之後把任務標成失敗。 |
| Redis 被清空（免費 Key Value 沒有持久化） | 執行中的任務改讀資料庫裡上一次回報進度時存的最後 200 行；示範站實際遇過 worker 被砍之後 Redis 也空了，畫面仍看得到停在哪一行。 |
| Redis 連不上 | 推即時尾段失敗一次就停用，任務照常跑、完整日誌照寫。畫面寫「暫時看不到即時日誌」，結束後讀資料庫的最後 200 行。 |
| 寫不進檔案（磁碟滿、物件儲存斷線） | 停用完整日誌，任務照常跑；摘要和最後 200 行還在。 |
| 日誌非常多 | 超過行數上限只留頭尾；Redis 與記憶體用量不隨行數變大。 |
| 示範站容器重啟 | 本機檔案會被清掉（示範站可以接受）。明細頁仍有摘要和最後 200 行，下載會註明哪幾段檔案已不存在。 |
| 重試 | 清掉上一次的日誌重新開始，畫面看到的永遠是這一次執行的。 |

## 換成物件儲存

完整日誌用的是 Django 的 storage 介面（別名 `tasklogs`），程式裡沒有寫死檔案系統。正式環境把設定換掉就好：

```python
STORAGES["tasklogs"] = {
    "BACKEND": "storages.backends.s3.S3Storage",  # django-storages；R2、MinIO 也用這個
    "OPTIONS": {"bucket_name": "backoffice-task-logs", "location": "prod"},
}
```

搭配 bucket 的生命週期規則（例如 30 天後刪除）可以取代每天的清理任務。示範站不需要，也不用另外開帳號。

更即時的需求可以把輪詢換成 SSE（Server-Sent Events），但那要把 Django 換成 ASGI；目前每 2 秒輪詢 Redis 已經夠用。
