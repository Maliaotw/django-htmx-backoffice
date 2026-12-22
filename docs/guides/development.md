---
summary: 本機開發、環境變數、品質檢查，以及新增模組、頁面、報表、匯入格式、功能開關、API、任務的步驟
kind: explanation
status: stable
updated: 2026-12-22
audience: developer
---

# 開發指南

本機怎麼跑、有哪些環境變數、送 PR 前要過哪些檢查，以及常見擴充的做法。
分層與權限的背景見 [architecture.md](../architecture/overview.md) 與 [permissions.md](../architecture/permissions.md)，
任務中心、通知、系統設定見 [platform.md](../architecture/platform.md)，前端元件見 [frontend.md](../architecture/frontend.md)。

## 本機執行

### 用 Docker（建議）

```bash
docker compose up --build
```

`docker-compose.yml` 起五個服務：`db`（`postgres:17-alpine`）、`redis`（`redis:7-alpine`）、`web`、`worker`、`beat`。
三個應用服務共用同一個映像檔，由 `docker/entrypoint.sh` 的第一個參數決定角色（見 [deployment.md](../deployment/index.md)）。

- `web` 啟動時跑 `migrate`，`DEMO_MODE=1` 時再跑 `seed_demo --if-stale 20 --customers 2000`，然後起 gunicorn。
- `web` 的 healthcheck 打 `http://localhost:8000/accounts/login/`，最多等 30 次。
- 上傳檔放在 `media` volume，資料庫放在 `pgdata` volume。要從乾淨資料重來：`docker compose down -v`。
- compose 預設 `ENVIRONMENT=demo`、`DEMO_MODE=1`、`SECURE_COOKIES=0`。要改的話把 `.env.example` 複製成 `.env`，
  compose 會讀它（`env_file` 設成 `required: false`）。

打開 <http://localhost:8000/console/login/>，用登入頁下方的示範帳號一鍵登入（見 [demo.md](../getting-started/demo.md)）。

### 不用 Docker

需要 Python 3.13（`pyproject.toml` 的 `requires-python = ">=3.13,<3.14"`）、[uv](https://docs.astral.sh/uv/)、PostgreSQL 與 Redis。

```bash
uv sync
scripts/build-css.sh                     # 下載 Tailwind standalone CLI 與 DaisyUI，編譯 CSS（不需要 Node）
export DATABASE_URL=postgres://postgres@localhost:5432/backoffice
uv run python manage.py migrate
uv run python manage.py seed_demo
uv run python manage.py runserver
uv run celery -A config worker -l info   # 另一個終端機：任務中心需要
```

補充：

- AI 預設在網站程序裡直接跑假模型。要和示範站一樣走 ai-svc，另開一個終端機
  `uv run uvicorn ai_svc.main:app --port 8100`，再用 `AI_SVC_URL=http://127.0.0.1:8100` 啟動 runserver 與 worker（兩邊的 `SECRET_KEY` 要一樣）。
  `docker compose up` 已經包含 ai-svc。
- `manage.py` 與 `config/celery.py` 預設 `DJANGO_SETTINGS_MODULE=config.settings.dev`，所以 `DEBUG` 與 `DEMO_MODE` 預設開著。
- 週期任務（SLA 逾時檢查、低庫存檢查、結果檔清除、示範站重置）要另外起 beat，排程從系統設定組出來：
  `uv run celery -A config beat -l info -S backoffice.platform.tasks.schedule:SettingsScheduler`。
- 改模板或 CSS 時用 `scripts/build-css.sh --watch` 監看。Tailwind 與 DaisyUI 版本由 `TAILWIND_VERSION`（預設 `v4.3.5`）
  與 `DAISYUI_VERSION`（預設 `v5.8.3`）決定，CLI 下載到 `.bin/`。
- `migrate` 之後 `backoffice/foundation/accounts/apps.py` 會用 `post_migrate` 把程式宣告的權限碼同步進資料庫；
  手動同步用 `uv run python manage.py sync_registry`。

## 環境變數

全部在 `config/settings/base.py` 讀，各環境檔只覆寫差異。

| 變數 | 預設 | 說明 |
| --- | --- | --- |
| `SECRET_KEY` | `dev-insecure-key-change-me` | Django 金鑰；示範權杖的明碼也由它推出來 |
| `DEBUG` | `False`（`dev.py` 改成 `True`；`prod.py`、`test.py` 固定 `False`） | 除錯模式 |
| `ENVIRONMENT` | `dev` | `dev`、`demo`、`prod`。`prod` 會擋下示範資料與示範登入；`demo` 才註冊每日重置排程 |
| `DEMO_MODE` | `False`（`dev.py` 改成 `True`，`test.py` 固定 `True`） | 登入頁顯示一鍵登入；`ENVIRONMENT=prod` 時開著會被 system check `backoffice.E004` 擋下 |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | 逗號分隔 |
| `CSRF_TRUSTED_ORIGINS` | 空 | 逗號分隔 |
| `DATABASE_URL` | `postgres://postgres:postgres@localhost:5432/backoffice` | 由 `dj_database_url` 解析 |
| `DB_CONN_MAX_AGE` | `60` | 資料庫連線保留秒數 |
| `DB_DISABLE_SERVER_SIDE_CURSORS` | `False` | 走 PgBouncer transaction pooling（例如 Neon）時設 `1` |
| `REDIS_URL` | `redis://localhost:6379/0` | Django cache（`KEY_PREFIX = "bo"`），也是 Celery broker 的預設 |
| `CELERY_BROKER_URL` | 同 `REDIS_URL` | Celery broker |
| `CELERY_TASK_ALWAYS_EAGER` | `False` | 設成真值時任務在同一個行程裡直接執行 |
| `MEDIA_ROOT` | 專案根目錄下的 `media` | 上傳檔與任務結果檔 |
| `DOCS_SITE_DIR` | 專案根目錄下的 `site` | `mkdocs build` 的輸出，由 `/docs/` 提供；映像裡是 `/app/site` |
| `DEFAULT_FROM_EMAIL` | `noreply@example.com` | 寄件人 |
| `EMAIL_BACKEND` | `django.core.mail.backends.console.EmailBackend` | 寫進 `MAILERS["default"]` |
| `LOG_LEVEL` | `INFO` | root logger 等級 |
| `SECURE_COOKIES` | `True`（只在 `prod.py` 讀） | session 與 CSRF cookie 只走 https；本機 http 設 `0` |
| `TEST_MEDIA_ROOT` | `/tmp/backoffice-test-media`（只在 `test.py` 讀） | 測試用的上傳目錄 |

`docker/entrypoint.sh` 與 `Procfile.all-in-one` 另外讀：

| 變數 | 預設 | 說明 |
| --- | --- | --- |
| `PORT` | `8000` | gunicorn 綁定的埠 |
| `WEB_CONCURRENCY` | `3` | `web` 角色的 gunicorn workers（all-in-one 固定 1 個，不讀這個） |
| `WEB_THREADS` | `4` | all-in-one 的 gunicorn 執行緒數 |
| `WEB_MAX_REQUESTS` | `1000` | all-in-one 的 gunicorn worker 處理幾個請求後換新 |
| `WORKER_CONCURRENCY` | `2`（entrypoint）、`1`（Procfile） | Celery worker 併發數 |
| `WORKER_MAX_MEMORY_KB` | `153600` | all-in-one 的 Celery 子程序做完任務時超過這個大小（KB）就換新 |
| `DEMO_STALE_HOURS` | `20` | `seed_demo --if-stale` 的小時數 |
| `DEMO_CUSTOMERS` | `2000` | 示範客戶數；`backoffice/integration/demo/tasks.py` 的每日重置也讀 |

端到端測試讀 `E2E_BASE_URL` 與 `E2E_SCREENSHOT_DIR`（見 [testing.md](testing.md)）。

設定檔：`dev.py`（開 `DEBUG`、`DEMO_MODE`，static 不壓縮）、`prod.py`（https 相關設定，`ENVIRONMENT=prod` 時加 HSTS）、
`test.py`（locmem cache、`CELERY_TASK_ALWAYS_EAGER`、`memory://` broker、加上 `tests.blankapp`）。
`config/wsgi.py`、`config/asgi.py` 與 `Dockerfile` 預設用 `config.settings.prod`。

## 品質檢查

CI（`.github/workflows/ci.yml` 的 `test` job）依序跑下面這些，本機送 PR 前照跑一次：

```bash
uv run ruff check . && uv run ruff format --check .
uv run lint-imports
uv run python manage.py check --fail-level WARNING
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py permissions_lock --check
uv run python manage.py spectacular --format openapi-json --validate --fail-on-warn --file /tmp/openapi.json
diff -u docs/openapi.json /tmp/openapi.json
uv run python manage.py docs_catalog --check
uv run --group docs mkdocs build
uv run pytest
```

| 檢查 | 擋下什麼 | 修法 |
| --- | --- | --- |
| ruff | 風格與常見錯誤；設定在 `pyproject.toml` 的 `[tool.ruff]`（行寬 110、略過 migrations） | `uv run ruff format .`、`uv run ruff check --fix .` |
| lint-imports | `[tool.importlinter]` 的分層與獨立性合約 | 把跨模組的動作搬到 `integration/flows` |
| `check --fail-level WARNING` | view 沒宣告權限碼（E001）、碼不存在（E002）、身分不合（E003）、正式環境開示範登入（E004）、API 對應的 E010 到 E012 | 補 `required_perm` 或 `required_perms`，或先在 `registry.py` 宣告碼 |
| `makemigrations --check` | 改了 model 沒產 migration | `uv run python manage.py makemigrations` |
| `permissions_lock --check` | `permissions.lock`（每個權限碼開啟哪些頁面與 API）過期 | `uv run python manage.py permissions_lock` 後一起 commit |
| spectacular 加 diff | `docs/openapi.json` 和程式不一致，或 drf-spectacular 有警告 | 見 [api.md](../api/index.md) 的「規格檔怎麼更新與檢查」 |
| `docs_catalog --check` | 文件站用的畫面目錄 `docs/_generated/pages.json` 過期（新增頁面、改網址或權限碼之後） | `uv run python manage.py docs_catalog` 後一起 commit |
| `mkdocs build` | 文件壞連結、front-matter 缺欄位、`pages` 寫了不存在的畫面 | 見 [寫文件](writing-docs.md) |
| pytest | 單元與整合測試；需要 PostgreSQL | 見 [testing.md](testing.md) |

## 做法

### 新增一個業務模組

`tests/blankapp` 是最小範例，`tests/test_registry_acceptance.py` 證明它只靠註冊就掛出選單、權限和設定。

1. 建 `backoffice/domain/<模組>/`，`apps.py` 繼承 `backoffice.foundation.core.apps.RegistryAppConfig`
   （它在 `ready()` 時載入同層的 `registry.py`）：

   ```python
   class BlankAppConfig(RegistryAppConfig):
       default = True
       name = "tests.blankapp"
       label = "blankapp"
   ```

2. 寫 `registry.py`，向註冊表宣告權限碼、系統設定、通知類型，需要部門範圍的話加 `scope_rule`：

   ```python
   from backoffice.foundation.core import registry as r

   r.permission("blankapp.widget.view", "檢視小工具", module=__name__)
   r.setting("blankapp.greeting", "小工具問候語", type="str", default="你好", group="小工具", module=__name__)
   r.notification_type("blankapp.widget_ready", "小工具完成", module=__name__)
   ```

   權限碼格式是「分類.功能.動作」（`PERM_CODE_RE`），身分預設 `CONSOLE`。範圍規則的寫法參考
   `backoffice/domain/inventory/registry.py` 的 `r.scope_rule("inventory.stocklevel", department_field="warehouse__department")`。
3. model 繼承 `backoffice/foundation/core/models.py` 的基底（`blankapp.models.Widget` 用 `SoftDeleteModel`），
   寫 `selectors.py` 與 `services/__init__.py`，寫入函式開頭 `authorize()`。
4. 加進 `config/settings/base.py` 的 `INSTALLED_APPS`，跑 `makemigrations`。
5. 在 `pyproject.toml` 的 `[tool.importlinter]` 補這個模組和其他模組的依賴方向。
6. 頁面放在 `backoffice/interfaces/web/console/pages/<模組>/`（見下一節）。
7. 跑 `permissions_lock` 更新快照。

模組不在 `backoffice.` 底下時，還要把它加進 `BACKOFFICE_VIEW_MODULES`（system check 與資源目錄只看這些模組）與
`CONSOLE_PAGE_PACKAGES`（後台自動掛 URL 的套件），`config/settings/test.py` 就是這樣掛上 `tests.blankapp`。

### 新增一個有選單和權限的頁面

`backoffice/interfaces/web/console/discovery.py` 會掛上 `CONSOLE_PAGE_PACKAGES` 底下每個子套件的 `urls.py`，
不用改後台的 URL 設定。以 `backoffice/interfaces/web/console/pages/returns/` 為例：

```python
# urls.py
PREFIX = "returns/"
app_name = "returns"
urlpatterns = [path("", views.ReturnFlowListView.as_view(), name="list")]
```

```python
# views.py
class ReturnFlowListView(HtmxListView):
    required_perm = "aftersales.ticket.view"
    menu = MenuItem("售後", "退換貨進度", icon="truck", order=20)
    template_name = "console/returns/list.html"
```

- `required_perm` 必填；公開頁寫 `PUBLIC`、只需登入寫 `LOGIN`（`backoffice.foundation.accounts.access`）。function view 用 `@requires(code)`。
- `menu = MenuItem(group, label, icon=, order=)` 讓選單從 view 推出來；沒權限或功能關閉時不出現。分組的排序依
  `backoffice/foundation/core/registry.py` 的 `MENU_GROUP_ORDER`。子頁（編輯、匯出）不寫 `menu`。
- 列表頁繼承 `backoffice/interfaces/web/shared/htmx.py` 的 `HtmxListView`；Modal 表單用 `ModalFormView`；批次動作用 `BatchActionView`。
- 模板放在 `backoffice/interfaces/web/templates/console/<模組>/`。

### 新增一張報表

在 `backoffice/integration/reporting/reports.py` 寫一個函式回傳 `Result`，加上 `@report`。報表中心、CSV 匯出、
API（`/reports`、`/reports/{report_key}`、`/reports/{report_key}/runs`）都會自動看到：

```python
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
    return Result(columns=[("day", "日期"), ...], rows=rows, chart=chart, summary=[...])
```

- `group` 一定要是 `backoffice/platform/dataio/reports.py` 的 `GROUP_ORDER`（銷售、售後、庫存、客戶）之一，否則 import 時丟 `ValueError`。
- `Param(name, label, choices=, default=, choices_for=)` 宣告參數；`choices_for(user)` 給動態選項，例如 `_warehouse_options`。
- 資料一律從模組的 selectors 取，資料範圍才會跟畫面一樣。`chart` 是 ECharts 的設定 dict。

### 新增一種匯入格式

在 `backoffice/integration/reporting/imports.py` 用 `@import_format` 宣告一個 class，`check()` 只讀、`apply()` 呼叫模組的 service：

```python
@import_format(
    "inventory.safety_stock",
    "安全庫存批次設定",
    perm="inventory.stock.adjust",
    columns=[
        Column("sku", "SKU", required=True),
        Column("warehouse", "倉庫代碼", required=True, help="例如 WH-N"),
        Column("safety_stock", "安全庫存", required=True, help="0 代表不提醒"),
    ],
    description="...",
    sample=({"sku": "AP-TEE-001-01", "warehouse": "WH-N", "safety_stock": "25"},),
)
class SafetyStock:
    def check(self, user, row): ...  # 回 Change(target, summary, values)；不能匯入就 raise RowError
    def apply(self, user, values): ...  # inventory.set_safety_stock(...)
```

使用時要 `dataio.import.run` 加格式自己的 `perm`。上傳後每列 `check()` 產生預覽；按「套用」後背景任務
`dataio.apply_import` 逐列重新 `check()` 再 `apply()`。一次最多 `dataio.import_max_rows`（預設 500）列。

### 新增一個功能開關

1. 在 `backoffice/platform/sysconfig/registry.py` 的 `FEATURES` 加一列 `(名稱, 標題, 說明)`，迴圈會宣告 `features.<名稱>` 布林設定，預設開。
2. 屬於這個功能的 view 與 ViewSet 都寫 `feature = "<名稱>"`，例如 `console/pages/pricing/views.py` 的 `RuleListView` 與
   `api/v1/pricing.py` 的 `PriceRuleViewSet`。
3. 關掉時網頁由 `FeatureGateMiddleware` 回 404、選單由 `shared/menu.py` 隱藏，API 由 `HasPerm` 回 404 problem+json。
   超管在 `/superadmin/features/` 切換。

### 新增一個 API 端點

1. 在 `backoffice/interfaces/api/v1/<模組>.py` 寫 ViewSet，繼承 `BaseViewSet`，宣告 `required_perms` 與 `api_tag`，
   取資料一律經過 selectors：

   ```python
   class WarehouseViewSet(mixins.ListModelMixin, BaseViewSet):
       serializer_class = WarehouseOut
       pagination_class = None
       required_perms = {"list": "inventory.stock.view"}
       api_tag = "inventory"

       def get_queryset(self):
           return selectors.warehouses(self.request.user)

       @extend_schema(summary="倉庫（只列你範圍內的）", operation_id="listWarehouses")
       def list(self, request, *args, **kwargs):
           return super().list(request, *args, **kwargs)
   ```

2. 在 `backoffice/interfaces/api/urls.py` 的 `router.register(...)` 註冊。
3. 寫入動作需要並行控制就用 `common.expected_version` 與 `with_etag`，可重送的建立動作包 `common.idempotent`。
4. 重新產生 `docs/openapi.json`、跑 `permissions_lock`，`tests/test_api.py` 的 70 個操作斷言也要改。

### 新增一個 Celery 任務

`config/celery.py` 用 `app.autodiscover_tasks()`，所以任務寫在 app 的 `tasks.py`。用 `backoffice/platform/tasks/base.py` 的
`TrackedTask` 當基底，任務中心才會有執行紀錄：

```python
@shared_task(
    bind=True,
    base=TrackedTask,
    name="aftersales.classify_ticket",
    display_name="AI 工單分類",
    non_reentrant=True,
    lock_params=("ticket_id",),
)
def classify_ticket(self, ticket_id: str):
    run = self.run_record
    return run_classification(ticket_id, task_run_id=run.pk if run else None)
```

- 送出用 `backoffice.platform.tasks.services.submit(user, task, **params)`，不要直接 `.delay()`；它建一筆 `TaskRun`，
  在交易提交後才丟給 Celery。`self.progress(百分比, 說明)` 回報進度。
- `non_reentrant=True` 加上 `lock_params` 決定同時只跑一份的範圍。
- 週期任務加 `@periodic(hour_setting=...)` 或 `@periodic(every_minutes_setting=...)`（`backoffice/platform/tasks/schedule.py`），
  兩者剛好給一個，並在 `registry.py` 宣告那個設定，例如 `inventory.tasks.check_low_stock` 讀 `inventory.low_stock_hour`。
  排程在 beat 啟動時組出來，改設定後要重啟 beat。
- 例外：`backoffice/integration/demo/tasks.py` 的 `demo.reset` 刻意不用 `TrackedTask`，因為重置會清空 `TaskRun`。
