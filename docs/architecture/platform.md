---
summary: 任務中心、通知、系統設定與功能開關、報表與匯入匯出、AI 閘道
kind: explanation
status: stable
updated: 2026-12-19
audience: developer
---

# 平台功能

`backoffice/platform/` 底下的五個 app 提供業務模組共用的功能：任務中心、通知、系統設定與功能開關、報表與匯入匯出、AI 閘道。業務模組只「宣告」或「呼叫」，不用改平台程式。

## 任務中心（`platform/tasks`）

### `TaskRun`

每次背景任務都對應一列 `TaskRun`（`platform/tasks/models.py`），畫面、API 與通知看的都是它：

| 欄位 | 說明 |
| --- | --- |
| `task_name`、`display_name` | Celery 任務名稱與給人看的名稱 |
| `owner`、`department` | 建立者與建立者的部門；範圍規則 `tasks.taskrun` 用 `department` |
| `status` | `queued` 排隊中、`running` 執行中、`succeeded` 完成、`failed` 失敗、`cancelled` 已取消；`TaskRun.ACTIVE` 是前兩種 |
| `progress`、`progress_note` | 0 到 100 與說明 |
| `params`、`result` | 參數與結果（JSON） |
| `result_file` | 結果檔，存在 `task-results/%Y/%m/` |
| `error`、`retries` | 錯誤訊息與手動重試次數 |
| `started_at`、`finished_at`、`duration_ms` | 時間與耗時 |

### `TrackedTask` 與 `submit()`

任務用 `TrackedTask` 當基底（`platform/tasks/base.py`），送出用 `services.submit()`，不要直接 `.delay()`。實際的例子（`platform/tasks/jobs.py`）：

```python
@shared_task(
    bind=True,
    base=TrackedTask,
    name="tasks.demo_report",
    display_name="示範：產生測試報表",
    non_reentrant=True,
    lock_params=("owner",),
)
def demo_report(self, rows: int = 50, seconds: float = 6.0, owner: str = "", fail: bool = False):
    ...
    self.progress(step * 10, f"處理第 {step + 1} 段")
    ...
    run = self.run_record
    if run is not None:
        run.result_file.save(name, ContentFile(("\ufeff" + buffer.getvalue()).encode()), save=True)
    return {"rows": rows}
```

送出（`console/pages/tasks/views.py` 的 `DemoTaskView`）：

```python
services.submit(
    request.user, demo_report, owner=str(request.user.pk), fail=fail, _display_name="示範：產生測試報表"
)
```

`submit(user, task, **params)` 建一列 `TaskRun`（`_display_name` 會被取出當名稱，其他參數存進 `params`），在交易提交後才 `apply_async(kwargs={**params, "run_id": ...})`。

`TrackedTask.__call__()` 做的事：

1. 取出 `run_id` 找到紀錄；沒有 `run_id`（beat 或直接呼叫）就自己建一列。紀錄不是 `queued`（例如已取消）就不執行。
2. `non_reentrant=True` 時用 `cache.add()` 搶鎖，鍵是 `lock_key()`：任務名稱加 `lock_params` 指定的參數值，`lock_timeout` 預設 30 分鐘。搶不到就把這次標成已取消，錯誤寫「同一個任務正在執行，這次已略過」。
3. 標成 `running`，把紀錄放在 `self.run_record` 給任務函式用。
4. 任務丟 `TaskCancelled` 記成已取消，其他例外記成失敗並寫錯誤，成功記結果（不是 dict 的回傳值包成 `{"value": ...}`）。
5. 結束時呼叫 `services.on_finished()`，有建立者時發 `tasks.finished` 或 `tasks.failed` 通知，連結到 `/console/tasks/?highlight=<id>`。成功而且有結果檔（例如匯出）時，`tasks.finished` 的連結改成 `/console/tasks/<id>/download/`，內容加上「，按這則通知下載檔案」，通知中心把這種連結的文字顯示成「下載檔案」。

`self.progress(percent, note)` 更新進度，同時讀一次狀態，使用者已按取消就丟 `TaskCancelled` 中止。`_finish()` 不會把已取消的紀錄覆寫成完成或失敗。

### 取消、重試、結果檔

`platform/tasks/services.py`：

- `cancel(user, run)`：只對進行中的紀錄生效，標成已取消並 `app.control.revoke()`，寫稽核 `任務.取消`。
- `retry(user, run)`：只有失敗或已取消可以重試，清掉進度與結果、`retries + 1`，重新排入，寫稽核 `任務.重試`。
- 本人可以取消、重試自己的任務；別人的任務要 `authorize(user, "tasks.run.manage", run)`。
- `visible_runs(user, department=)`：預設只看自己的；切到部門且有 `tasks.run.manage` 時用 `scoped()` 看部門內的。
- `result_available(run)`：有結果檔，且還沒超過 `finished_at + tasks.result_retention_days` 天。下載頁（`TaskDownloadView`）每次都重新檢查。

- `recover_stale(now=None)`：把遺失的任務標成失敗並通知建立者。排隊中超過 `tasks.stale_queued_minutes`（預設 15 分鐘，從 `created_at` 算）
  或執行中超過 `tasks.stale_running_minutes`（預設 60 分鐘，從 `started_at` 算）的紀錄，錯誤訊息會請人按重試。
  佇列被清空（Redis 免費版重啟、換 broker）或 worker 做到一半被停掉時，這些紀錄不會自己結束，所以開機時 `docker/entrypoint.sh` 跑一次
  `manage.py recover_tasks`，之後由週期任務 `tasks.recover_stale` 每 `tasks.recover_every_minutes` 分鐘檢查。

畫面在 `/console/tasks/`：執行中的列每 2 秒輪詢 `TaskRowView`，結束時回 286 讓 htmx 停止輪詢，並觸發 `tasks:changed`。API 是 `/api/v1/tasks`（`interfaces/api/v1/platform.py` 的 `TaskViewSet`）。

### 週期任務

`platform/tasks/schedule.py` 的 `@periodic` 宣告「讀哪個系統設定當執行時間」，`hour_setting`（每天整點）和 `every_minutes_setting`（每 N 分鐘）要剛好給一個。beat 啟動時 `SettingsScheduler.setup_schedule()` 呼叫 `build_schedule()` 組出排程，所以改了時間設定要重啟 beat。

```python
@periodic(every_minutes_setting="aftersales.sla_check_minutes")
@shared_task(
    bind=True,
    base=TrackedTask,
    name="aftersales.flag_overdue",
    display_name="檢查逾時工單",
    non_reentrant=True,
)
def flag_overdue(self):
    return {"flagged": services.flag_overdue()}
```

目前的週期任務：

| 任務 | 設定 |
| --- | --- |
| `tasks.purge_results`（清理過期結果檔） | `tasks.purge_hour` |
| `tasks.recover_stale`（把遺失的任務標成失敗） | `tasks.recover_every_minutes` |
| `aftersales.flag_overdue` | `aftersales.sla_check_minutes` |
| `inventory.check_low_stock`（`domain/inventory/tasks.py`） | `inventory.low_stock_hour` |
| `customers.compute_segments`（`integration/crm/tasks.py`，重算客戶分群） | `customers.rfm_hour` |
| `customers.upgrade_tiers`（`integration/crm/tasks.py`，會員等級自動升級） | `customers.tier_upgrade_hour` |
| `webhooks.sweep`（`platform/webhooks/tasks.py`，補送事件與到期的重試） | `webhooks.sweep_every_minutes` |
| `integration/demo/tasks.py` 的 `reset_demo` | `demo.reset_hour` |

### 佇列（broker）

`CELERY_BROKER_URL` 沒設就用 `REDIS_URL`；設成 `amqp://` 或 `amqps://` 就改走 RabbitMQ（`config/settings/base.py`）。
走 RabbitMQ 時每個程序的連線池最多 2 條（`CELERY_BROKER_POOL_LIMIT`；設成 1 會讓取消任務卡住，因為送任務的 producer 一直佔著那條）、heartbeat 60 秒、不送任務事件，worker 另外帶
`--without-gossip --without-mingle --without-heartbeat`，以免用掉免費方案的連線數和訊息數。Redis 不管 broker 是誰都要留著：
快取、`non_reentrant` 的鎖和有效權限快取都用它。本機與 CI 的 compose 用 RabbitMQ；為什麼這樣選見[決策 0008](../adr/0008-rabbitmq-broker.md)。

啟動方式：`docker/entrypoint.sh` 的 `beat` 角色用 `-S backoffice.platform.tasks.schedule:SettingsScheduler`；`Procfile.all-in-one` 讓 worker 用 `-B --scheduler ...SettingsScheduler` 一起跑 beat。


每個任務的執行日誌（任務裡用 `logging` 寫的內容）分三層存，見[任務執行日誌](task-logs.md)。

## 通知中心（`platform/notifications`）

- 通知類型要先在 `registry.py` 用 `notification_type()` 宣告；`notify()` 碰到沒宣告的類型丟 `KeyError`。
- `requires=("inventory.stock.view",)` 寫「有其中任一個碼才可能收到」：個人資料的通知偏好（`account_views.notification_types_for()`）只列身分對、又有對應碼的類型，倉管不會看到「價格規則待核准」。沒寫 `requires` 的（任務完成、系統公告、權限變更）每個人都列。
- `services.notify(recipients, type_key, title, body="", url="")`：每位收件人建一列 `Notification`。收件人的偏好（`NotificationPreference`）沒設定時用類型的 `default_channels`。偏好裡有 `email` 且系統設定 `notifications.email_enabled` 開著，就在交易提交後用 `EmailChannel().send()` 寄信，寄信失敗只寫 log。
- `set_preferences()` 一定會保留 `site`，站內通知不能關。
- 讀取都走 `for_user(user)`，也就是 `scoped()` 加上範圍規則 `notifications.notification`（`owner_field="recipient"`），只看得到自己的。`unread_count()`、`mark_read()` 也一樣。
- `handlers.py` 訂閱 `accounts.permissions_changed`，轉成 `accounts.role_changed` 通知。

例子（`domain/aftersales/services`）：

```python
notify([ticket.assignee], "aftersales.flow", f"工單 {ticket.number} 主管已{label}", reason, ...)
```

畫面：頂列的鈴鐺（`cotton/topbar.html`）在載入、每 30 秒、收到 `notifications:changed` 時打 `notifications-bell`；`NotificationBellView` 回未讀數，帶 `panel` 參數時回最近 8 則。三個入口都有 `notifications/` 列表與標為已讀的網址。

## 系統設定與功能開關（`platform/sysconfig`）

### 設定

各 app 在 `registry.py` 用 `setting()` 宣告鍵、型別、預設值、群組與上下限。`Setting` model 只存被改過的值，沒存的鍵用註冊表的預設值。

`platform/sysconfig/services.py`：

- `get(key)`：讀值。全部已存的值快取在 `bo:sysconfig`（300 秒）。讀沒宣告的鍵丟 `KeyError`。
- `coerce(definition, raw)`：轉成宣告的型別。`int` 檢查 `min_value`、`max_value`，`choice` 檢查是否在選項內，`str` 不能空白，`decimal` 存成字串；不合就丟 `InvalidSetting`。
- `set_many(actor, values)`：先 `authorize(actor, "sysconfig.setting.edit")`，全部驗證過才寫入；有錯時 `InvalidSetting.errors` 是 `{key: 訊息}`。只寫有變的值，寫一筆 `系統設定.修改` 稽核（`changes` 是每個鍵的前後值），清快取。
- `grouped()`：依群組列出設定，給設定頁用。

修改只在超管的 `/superadmin/settings/`（`SettingsEditView`，要 `sysconfig.setting.edit`）；後台的 `/console/settings/`（`SettingsView`，要 `sysconfig.setting.view`）唯讀。

### 功能開關

`platform/sysconfig/registry.py` 的 `FEATURES` 宣告四個開關，每個都產生一個 `features.<名稱>` 的布林設定，預設開：

| 名稱 | 標題 | 控制範圍 |
| --- | --- | --- |
| `pricing` | 價格規則與代客下單 | 價格選單、建立價格規則、代客下單頁與相關 API |
| `reports` | 報表中心 | 報表中心、各報表頁、報表 CSV 匯出與報表 API |
| `dataio` | 批次匯入 | 匯入匯出頁與匯入 API |
| `portal_api` | 前台 API | `/api/v1/portal/` 底下的端點 |

view 和 ViewSet 都是加一個類別屬性宣告自己屬於哪個功能，例如 `console/pages/reports/views.py`：

```python
class ReportCenterView(RequiredPermMixin, TemplateView):
    required_perm = "dataio.report.view"
    feature = "reports"
    menu = MenuItem("報表", "報表中心", icon="chart", order=0)
```

API 也一樣（`interfaces/api/v1/dataio.py` 的 `ReportViewSet` 有 `feature = "reports"`）。

`feature_enabled(name)` 判斷開關，沒宣告 `feature` 就當開著。關掉時：

- 畫面：`interfaces/web/shared/middleware.py` 的 `FeatureGateMiddleware.process_view()` 讀 view 的 `feature`，關著就丟 `Http404`。`/api/` 開頭的請求不經過這裡。
- API：`HasPerm._check()` 丟 `NotFound("這個功能目前關閉")`，回 404 problem+json。
- 選單：`shared/menu.py` 的 `build()` 跳過 `feature_enabled()` 不成立的頁面。
- 模板：`shared/context.py` 把每個開關的狀態放在 `features`。
- 資料不會刪除。

超管頁 `/superadmin/features/`（`FeaturesView`、`FeatureToggleView`，要 `sysconfig.setting.edit`）用資源目錄算出每個開關控制幾個頁面、幾支 API，切換時呼叫 `set_many()`，只重繪該張卡片（`superadmin/features.html#card`）。

## 報表與匯入匯出（`platform/dataio`）

### 報表註冊表

`platform/dataio/reports.py` 只管宣告、參數、權限與輸出格式；報表本身寫在 `integration/reporting/reports.py`，因為要跨模組查資料。

- `@report(key, title, *, group, perm, description="", params=())`：`group` 必須是 `GROUP_ORDER` 之一（銷售、售後、庫存、客戶），同一個 key 宣告兩個不同函式會丟錯。
- 報表函式簽名是 `fn(user, **params)`，回傳 `Result(columns, rows, chart=None, summary=[], note="")`。`columns` 是 `[(key, 標題)]`，`chart` 是 ECharts 的 option dict。
- `Param(name, label, choices=(), default="", choices_for=None)`：`choices_for(user)` 可以給動態選項。`clean()` 不在選項內丟 `InvalidParams`。
- `ReportDef.allowed(user)`：要有 `dataio.report.view` 加上報表自己的 `perm`。
- `run(user, key, raw_params)`：`authorize()` 兩個碼、清理參數、執行。
- `to_csv(result)`：UTF-8 加 BOM。

新增一張報表就是在 `integration/reporting/reports.py` 加一個函式（實際的例子）：

```python
DAYS = Param("days", "期間", choices=(("7", "近 7 天"), ("30", "近 30 天"), ("90", "近 90 天")), default="30")


@report(
    "sales.daily_revenue",
    "每日營收",
    group="銷售",
    perm="orders.order.view",
    params=[DAYS],
    description="已付款的一般訂單（不含換貨出貨單、已取消），依付款日加總。",
)
def daily_revenue(user, days):
    ...
    return Result(
        columns=[("day", "日期"), ("orders", "訂單數"), ("revenue", "營收（元）"), ("aov", "客單價（元）")],
        rows=rows,
        chart=chart,
        summary=[("營收合計", f"NT${_money(total)}"), ...],
    )
```

報表中心（`/console/reports/`，`ReportCenterView`）、報表頁（`/console/reports/<key>/`，`ReportView`）、CSV 匯出與 API（`/api/v1/reports`）都讀同一份註冊表，不用另外改。資料範圍沿用各模組的 selectors；例如倉庫參數 `WAREHOUSE` 的選項來自 `inventory.warehouses(user)`。目前宣告了 10 張：`sales.daily_revenue`、`sales.category_ranking`、`sales.assisted_orders`、`aftersales.reasons`、`aftersales.sla`、`aftersales.refunds`、`inventory.low_stock`、`inventory.movements`、`customers.tiers`、`customers.segment_list`。AI 分類準確率是另外的 `AIAccuracyView`（要 `ai.report.view`），不在註冊表裡。


### 用中文問報表（`platform/dataio/asks.py`）

`ask(user, question)`：

1. 權限 `dataio.report.view` 加 `ai.report_query.run`（會呼叫 AI，所以和「看」分開，`*.view` 的唯讀權杖不能問）；問題 1 到 300 字；每人每天最多 `dataio.ask_daily_limit` 次（預設 30）。
2. `catalog(user)`：只放 `reports.available(user)` 的報表，參數選項用 `Param.options(user)`（例如倉庫只給這個人能選的）。
3. `gateway.plan_report_query()`：問題先經過 `scrub_text()` 遮罩電話與 Email，送到 ai-svc 的 `/v1/report-query/plan`（或程序內的假模型），記一筆 `AICall`（`purpose=report_query`）。
4. 驗證：`report_key` 不在清單上（不存在或沒權限）就記成 `rejected`，`AICall` 改成 `invalid`；參數逐一用 `Param.clean()` 驗，不合法或不認得的丟掉、改用預設值，記在 `dropped`。
5. 存成 `ReportQuery`（`RQ-YYYYMMDD-NNNN`），狀態是 `planned`、`unanswerable`、`rejected`、`unavailable`（AI 關閉、額度用完或 ai-svc 暫停）或 `failed`（回覆不合格式）。

畫面先顯示條件籤與 `reports.scope_note()`：報表宣告 `by_department=True`（資料真的照部門範圍篩）才寫部門範圍與說明裡「只…」的句子，其他寫「全公司（這份報表不分部門）」，按「執行」只記 `executed_at` 再轉到報表頁，
由報表頁照一般流程 `reports.run()` 執行；API 的 `execute` 直接呼叫 `reports.run()`。兩條路都會再檢查一次權限。

期間參數 `days` 多了 `this_month`、`last_month`：`integration/reporting/reports.py` 的 `_window()` 依台北時間的月初切成 `[開始, 結束)`。

### 匯出流程

1. 報表頁按「匯出 CSV」，`ExportView`（要 `dataio.export.run`）呼叫 `services.export_report(user, key, params)`。
2. `export_report()` 檢查 `dataio.export.run`、`dataio.report.view` 與報表的 `perm`，清理參數，用 `submit()` 送出 `dataio.export_report` 任務，寫稽核 `報表.匯出`。
3. 任務（`platform/dataio/tasks.py`）用 `run.owner` 的身分重跑報表，所以資料範圍和畫面一樣；沒有建立者就丟錯。結果用 `to_csv()` 存成 `result_file`。
4. 完成後任務中心通知，使用者到任務中心下載，保留天數照 `tasks.result_retention_days`。

### 匯入格式

`platform/dataio/imports.py` 宣告格式，實作寫在 `integration/reporting/imports.py`：

```python
@import_format(
    "catalog.sku_price",
    "SKU 售價批次調整",
    perm="catalog.sku.edit",
    columns=[
        Column("sku", "SKU", required=True, help="例如 AP-TEE-001-01"),
        Column("price", "新售價", required=True, help="整數元，例如 590"),
    ],
    ...
)
class SkuPrice:
    def check(self, user, row):   # 只讀，錯誤丟 RowError，回傳 Change
        ...
    def apply(self, user, values):
        catalog.update_sku(user, _sku(values["sku"]), list_price=Decimal(values["price"]))
```

- `check(user, row)` 回傳 `Change(target, summary, values, unchanged=False)`，`unchanged=True` 表示這列不用改。
- `apply(user, values)` 一定要呼叫模組的 service，權限與稽核都在那裡。
- `ImportFormat.allowed(user)`：要有 `dataio.import.run` 加上格式自己的 `perm`。

目前有兩種：`catalog.sku_price`（要 `catalog.sku.edit`）與 `inventory.safety_stock`（要 `inventory.stock.adjust`，用 `scoped()` 限定自己負責的倉庫）。

### 匯入流程與 `ImportJob` 狀態

`platform/dataio/services.py`：

1. `create_import(user, format_key, filename, data)`：檢查碼，`_read_rows()` 讀檔（上限 `MAX_BYTES` 2 MB，UTF-8 或含 BOM，欄名用代碼或中文標籤都認得，筆數上限是設定 `dataio.import_max_rows`），每列跑 `check()`，存成 `ImportJob`（狀態 `preview`）。這一步不寫任何業務資料。
2. 使用者看預覽：每列的 `target`、`summary`、`error`；`Http404` 會顯示成「找不到，或不在你的資料範圍」。
3. `apply_import(user, job)`：只有上傳者本人，狀態要是 `preview` 且有可套用的列，送出 `dataio.apply_import` 任務，狀態轉 `queued`。
4. `discard_import(user, job)`：本人放棄，狀態轉 `discarded`。
5. 背景任務呼叫 `run_import()`：每列重新 `check()`（資料可能在預覽後變了），每列各自一個交易 `apply()`，單列失敗不影響其他列；結束時狀態轉 `applied`，`summary` 記 `applied`、`skipped`、`failed`。任務本身出錯時狀態轉 `failed`。

| `ImportJob.Status` | 顯示 |
| --- | --- |
| `preview` | 待確認 |
| `queued` | 套用中 |
| `applied` | 已套用 |
| `failed` | 失敗 |
| `discarded` | 已放棄 |

`template_csv(fmt)` 依格式的欄位與 `sample` 產生範本。範圍規則 `dataio.importjob` 是 `owner_field="uploaded_by"`，`jobs_for(user)` 只列自己的。

## AI 閘道（`platform/ai`）

業務 app 只呼叫 `platform/ai/gateway.py`，閘道負責供應商切換、個資遮罩、schema 驗證、每日成本上限與呼叫紀錄。AI 只回傳建議，不碰業務資料。

`classify_ticket(data, *, target_type, target_id, task_run_id)` 的步驟：

1. `_check_budget()`：`ai.enabled` 關著丟 `AIUnavailable`；`spent_today()`（今天 `AICall.cost_usd` 加總）達到 `ai.daily_cost_cap_usd` 時，寫一列 `status=blocked` 的 `AICall`，用 `ai.budget_exceeded` 通知所有啟用中的超管，再丟 `AIUnavailable`。
2. 遮罩：`subject` 和 `body` 經過 `foundation/core/pii.py` 的 `scrub_text()`，電話換成 `[電話]`、Email 換成 `[Email]`。電話認得 0 或 +886 開頭、以 -、空白或 . 分隔，市話的區碼可以加括號。
3. `get_client(setting("ai.provider"))` 取得 client。是 ai-svc 而且斷路器開著（連續失敗暫停中）時，寫一列 `blocked` 的 `AICall`（錯誤「AI 服務連續失敗，暫停呼叫中」）再丟 `AIUnavailable`；否則呼叫 `client.classify_ticket(data)`。
4. 驗證：`TicketClassification.model_validate(completion.data)`，不合 schema 記成 `invalid`；client 丟例外記成 `error`。
5. 記錄 token、成本、耗時、`request_id`，存 `AICall`，回傳 `Result(classification, call)`。

schema 在 repo 根目錄的 `ai_contracts/`（Django 與 ai-svc 共用，`platform/ai/schemas.py` 只是轉出來）：輸入 `TicketClassificationInput`（`subject`、`body`、`customer_type`、`customer_tier`、`order_summary`、`departments`），輸出 `TicketClassification`（`type`、`sub_reason`、`priority` 1 到 4、`department_code`、`rationale` 最多 300 字、`confidence` 0 到 1）。

`platform/ai/clients.py`：

- `LLMClient` 是 `Protocol`，要有 `provider`、`model` 與 `classify_ticket(data) -> Completion`。
- 有設 `AI_SVC_URL` 時，`get_client()` 回 `RemoteLLMClient`（`platform/ai/remote.py`），`AICall.provider` 記成 `ai-svc`，`model` 記 ai-svc 回的模型名稱。
- 沒設時在同一個程序裡用 ai-svc 的 `FakeLLMClient`（`provider = "fake"`、`model = "fake-rules-v1"`）：測試與不想多開服務的本機開發走這條。
  灌示範資料也一律走這條，因為要一次產生幾百筆歷史建議，而且開機灌資料時 ai-svc 還沒起來。

### ai-svc（`ai_svc/`）

AI 呼叫的獨立服務，FastAPI。它不連資料庫、不 import Django（import-linter 擋著），只收結構化的請求、回結構化的結果：

| 端點 | 說明 |
| --- | --- |
| `POST /v1/report-query/plan` | 用中文問報表。請求是 `ReportQueryInput`（問題、今天日期、這個人看得到的報表與參數選項），回應的 `data` 是 `ReportQueryPlan`（`report_key` 或 null、`params`、`rationale`、`confidence`、`alternatives`） |
| `POST /v1/tickets/classify` | 工單分類。請求是 `TicketClassificationInput`（多一個 `provider` 欄位），回應是 `Completion`（`data`、token、成本、`model`、`provider`） |
| `POST /v1/tickets/reply-draft/stream` | 客服回覆草稿，SSE。請求是 `ReplyDraftInput`（主旨、描述、類型、子原因、訂單、最近 12 則以內的公開對話、署名），回應是一連串 `event: delta`（`ReplyDelta` 一段文字），最後 `event: done`（`ReplyDone`：整份草稿、token、成本、模型）；串流開始後出錯回 `event: error`。沒有 Idempotency-Key |
| `GET /healthz` | 程序活著 |
| `GET /readyz` | 供應商載入完成，回可用的供應商與已執行秒數 |
| `GET /metrics` | Prometheus 文字格式：每個端點與狀態碼的請求數、處理時間、Idempotency 重放次數、RSS。只回應 loopback 與私有網段，其他來源回 404 |

假模型的關鍵字規則在 `ai_svc/providers/fake.py`，用關鍵字計分決定子原因、類型、急迫度與部門，`cost_usd` 固定 0。
回覆草稿在 `ai_svc/providers/fake_reply.py`：依子原因套範本（道歉、下一步、署名），切成 1 到 3 個字一段，每段之間停 `AI_FAKE_STREAM_DELAY_MS`（預設 25 毫秒），模擬真模型的串流。

### AI 回覆草稿（串流）

工單頁的「AI 草稿」按鈕 POST 到 `/console/tickets/<number>/reply-draft/`（要 `ai.reply_draft.run` 與 `aftersales.ticket.reply`，工單要在你的範圍內、還沒結案）。

1. view 用 `reply_draft_input()` 組 `ReplyDraftInput`：只放公開對話，內部備註不送（草稿才不會把內部討論寫給顧客），不送顧客姓名。
2. `gateway.open_reply_draft()` 在回應開始前檢查 AI 開關、今日額度、斷路器，再用 Redis 的 `cache.add` 取一人一把的鎖（`AIBusy` → 429）：
   串流會佔住 gunicorn 的一條執行緒（示範站只有 4 條），所以一個人同時只能有一條。主旨、描述、訂單與每則對話都再經過 `scrub_text()`。
3. view 回 `StreamingHttpResponse`（`text/event-stream`、`X-Accel-Buffering: no`），每段是 `event: delta` 加 JSON。
   瀏覽器用 `fetch` 讀串流（EventSource 只能 GET），一段一段接到輸入框；按「停止」就中斷連線。
4. 產生器收尾（正常結束、供應商錯誤、超過 `ai.reply_draft_timeout_seconds`、使用者離開頁面）都會寫一筆 `AICall`（`purpose=reply_draft`）並放鎖。
   使用者中途離開記成 `error`「使用者中途離開」。

草稿只進輸入框，不送出、不改工單；送不送、改成什麼由客服決定。不改成 ASGI：512 MB 的示範站放不下另一個程序，同步執行緒加上一人一條、最多 30 秒就夠用。
真模型在 `ai_svc/providers/openai_compat.py`（`provider = "byo"`）：OpenAI 相容的 Chat Completions，供應商只能是 `PRESETS`（Gemini、Groq、OpenRouter、OpenAI）。
分類與報表問答用 `response_format: json_object`，回覆草稿用 `stream: true`；401/403/404/429 轉成不重試的 `ProviderError`（ai-svc 回 424），5xx 回 502。
金鑰從 `X-BYO-Preset`、`X-BYO-Model`、`X-BYO-Key` 三個標頭進來，不存、不寫 log，也不做 Idempotency 快取。為什麼這樣做見[決策 0012](../adr/0012-byo-ai-key.md)。

### 自備金鑰（BYO key）

- 後台人員在「個人資料與權限 → AI 模型」貼供應商、模型和金鑰，按「儲存並測試連線」：`platform/ai/byo.py` 檢查格式，加密後放 Redis（`bo:ai:byo:<user>:<session>`，2 小時），
  再用 `gateway.test_own_key()` 打一次固定的測試分類；失敗就刪掉並顯示原因。登出時 `user_logged_out` 訊號立刻刪掉。
- `AIKeyMiddleware`（`interfaces/web/shared/middleware.py`）把這次登入的設定放進 contextvar；`get_client()` 讀到就回 `RemoteLLMClient(…, byo=cfg)`（或沒有 ai-svc 時直接用 `OpenAICompatClient`）。
  背景任務沒有請求，照舊用假模型。
- `gateway._invoke()`：自備金鑰的呼叫失敗（錯誤或輸出不合格式）時，先存那一筆 `AICall`，再用 `get_client(..., use_byo=False)` 跑一次假模型。
  回覆草稿在第一個字之前失敗，送一個 `notice` 事件後改用假模型串流。自備金鑰的失敗不呼叫 `record_failure()`，不會觸發 ai-svc 的斷路器。
- `AICall.provider` 是 `byo:gemini` 這類值（經過 ai-svc 時是 `ai-svc`，`model` 記 `gemini/gemini-2.5-flash`），`error` 存檔前用 `byo.redact()` 遮掉金鑰。

**驗證：** Django 每次呼叫簽一張 HS256 的 JWT，`iss=backoffice`、`aud=ai-svc`、`sub` 是用途（例如 `ticket_classification`），60 秒後過期；
重送時重新簽。密鑰是 `AI_SVC_JWT_SECRET`，沒設就兩邊各自用 `HMAC-SHA256(SECRET_KEY, "ai-svc-jwt-v1")` 推出來（`ai_svc/secrets.py`），
所以 all-in-one 與 compose 不用多設變數，`SECRET_KEY` 本身也不會出現在權杖裡。過期、audience 或 issuer 不對回 401，用途不對回 403。

**重送與 Idempotency-Key：** `RemoteLLMClient` 每次呼叫產生一個 `Idempotency-Key`，逾時、連不上、5xx 最多重送 2 次（間隔 0.2、0.6 秒），重送時沿用同一個鍵；
ai-svc 記得每個鍵的結果 24 小時（記憶體，最多 2,000 筆），同一個鍵再來就直接回上次的結果、不再呼叫模型，回應帶 `Idempotent-Replay: true`。
同一個鍵送了不同內容回 422。4xx 不重送。

**斷路器：** 連線層的失敗（連不上、逾時、5xx）連續 `ai.remote_failures_to_pause` 次（預設 3），就暫停呼叫 `ai.remote_pause_seconds` 秒（預設 60）。
狀態放在 Redis（`bo:ai:breaker`），web 與 worker 共用；成功一次就清掉。4xx 和模型回了不合格式的內容不算，因為服務本身是好的。
暫停期間工單照常由人處理，不讓每張工單都等逾時。

**部署：** all-in-one 由 honcho 多跑一個 `uvicorn ai_svc.main:app --host 127.0.0.1 --port 8100`，`entrypoint.sh` 把 `AI_SVC_URL` 預設成它；
compose 是獨立的 `ai-svc` 服務，不開對外的埠。為什麼放在同一個容器見[決策 0009](../adr/0009-ai-svc-fastapi.md)。

呼叫端是 `domain/aftersales/tasks.py`：`ticket.created` 事件送出 `aftersales.classify_ticket` 任務（`non_reentrant`，`lock_params=("ticket_id",)`）；`run_classification()` 最多試 `MAX_ATTEMPTS = 2` 次，`AIUnavailable` 時把建議標成無法使用，兩次都失敗就標成失敗並丟錯，工單照常由人處理。

超管系統總覽用 `usage_summary(days)` 顯示呼叫數、成功與失敗、token、成本、今日花費與上限，以及 ai-svc 的狀態（`service_status()` 打 `/readyz`：正常、連不上或暫停中）。

## 對外事件與 Webhook（`platform/webhooks`）

為什麼這樣設計見[決策 0013](../adr/0013-transactional-outbox-webhooks.md)。

**宣告對外事件**：在模組的 `registry.py` 寫 `r.outbox_event("order.paid", "訂單已付款", module=__name__)`。
`events.publish()` 遇到宣告過的事件，會在同一個交易寫一筆 `foundation/core` 的 `OutboxEvent`（`event`、`payload`、`occurred_at`、`published_at`）。
目前宣告了 `order.paid`、`order.shipped`、`order.completed`、`order.cancelled`、`ticket.created`、`ticket.closed`、`customer.tier_upgraded`，另有超管頁用的 `webhook.ping`。

**模型**：

| 模型 | 重點欄位 |
| --- | --- |
| `WebhookEndpoint` | `name`、`url`、`secret`（加密存，`whsec_` 開頭）、`events`（訂閱的事件鍵）、`is_active`、`is_builtin`（內建收件匣）、`fail_next`（內建收件匣接下來回 503 的次數） |
| `WebhookDelivery` | `endpoint`、`outbox_event`、`status`（`pending`、`retrying`、`delivered`、`dead`）、`attempts`、`next_attempt_at`、`last_status_code`、`last_error`、`last_duration_ms`、`replay_of` |
| `InboxMessage` | 內建收件匣收到的事件：`event_id`（同端點唯一，去重用）、`duplicates`、`signature_ok`、`body` |

**派送**（`services.py`）：`relay()` 用 `SKIP LOCKED` 取還沒派送的事件，對每個「啟用、有訂閱、建立時間早於事件」的端點各開一筆投遞（訂閱不回補），標記 `published_at`，交易提交後排 `webhooks.deliver`。
`attempt()` 先用條件式 `UPDATE` 搶 60 秒租約，再打 HTTP（逾時 5 秒、不跟隨轉址），2xx 算送達，其他照 `BACKOFF_SECONDS` 排下一次，到 `webhooks.max_attempts` 進失敗區。
`replay()` 對送達或失敗區的投遞開一筆新的（`replay_of` 指回舊的），寫稽核「Webhook.重播」。

**請求格式**：

```http
POST /你的網址 HTTP/1.1
Content-Type: application/json
X-Qingmu-Event: order.paid
X-Qingmu-Event-Id: 0194…            ← 同一事件重送不變，接收端用它去重
X-Qingmu-Delivery: 0194…            ← 每筆投遞不同
X-Qingmu-Timestamp: 1767225600
X-Qingmu-Signature: sha256=…        ← HMAC-SHA256(密鑰, "時間戳.內容")

{"id":"0194…","type":"order.paid","occurred_at":"2026-12-24T10:00:00+08:00","data":{"order_id":"0194…"}}
```

接收端驗證（Python）：

```python
expected = signing.sign(secret, int(timestamp), body)  # platform/webhooks/signing.py
ok = abs(time.time() - int(timestamp)) <= 300 and hmac.compare_digest(expected, signature)
```

**內建收件匣**：`/hooks/inbox/<端點編號>/`（`interfaces/web/shared/hooks_views.py` → `receiver.receive()`），公開、不檢查 CSRF、靠簽章認人：簽章錯回 401，`fail_next` 大於 0 回 503（示範重試），同一事件編號只存一次。
worker 用 `WEBHOOK_SELF_URL` 把事件送回自己：單一容器由 `docker/entrypoint.sh` 在啟動 honcho 前設成 `http://127.0.0.1:$PORT`（honcho 會替每個程序改 `PORT`，worker 拿到的不是網站的埠），compose 設成 `http://web:8000`；這個主機會自動加進 `ALLOWED_HOSTS`。

**網址安全**（`urlsafety.py`）：只收 https（本機測試可設 `WEBHOOK_ALLOW_INSECURE=1` 放行 http），不能帶帳號密碼，主機解析出來的每個位址都要是公網位址；每次送出前重新檢查。

**權限與設定**：`webhooks.endpoint.manage`（超管，敏感，示範站唯讀）管端點；`webhooks.delivery.replay`（超管）看投遞、重播、送測試事件、模擬失敗。
設定 `webhooks.max_attempts`（預設 5）、`webhooks.sweep_every_minutes`（預設 1）。

**畫面**：超管「設定／Webhook」（`/superadmin/webhooks/`）：端點卡片（已送達、送出中、失敗區數量、密鑰）、投遞紀錄（依狀態篩選，有送出中的時候每 5 秒更新）、內建收件匣收到的事件。
