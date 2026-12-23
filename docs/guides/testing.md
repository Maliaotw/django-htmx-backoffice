---
summary: pytest 設定、各測試檔涵蓋什麼、Playwright 端到端測試怎麼在本機和 CI 跑
kind: explanation
status: stable
updated: 2026-12-19
audience: developer
---

# 測試

測試分兩組：`tests/test_*.py` 是 pytest-django 的單元與整合測試，直接打 service、view 和 API；
`tests/e2e/` 是 Playwright 的端到端測試，用真的瀏覽器打真的服務。CI 的設定見 [deployment.md](../deployment/index.md) 的最後一節。

## pytest 設定

`pyproject.toml`：

```toml
[tool.pytest.ini_options]
DJANGO_SETTINGS_MODULE = "config.settings.test"
python_files = ["test_*.py"]
testpaths = ["tests"]
addopts = "-q --strict-markers"
```

dev 依賴（`[dependency-groups] dev`）有 `pytest`、`pytest-django`、`factory-boy`、`ruff`、`import-linter`、`pytest-playwright`、`pytest-cov`，以及型別檢查用的 `pyright`、`django-types`（CI 只擋新增的錯誤，見「AI 代理工作流」的 pyright 一節）。
目前的測試沒有用到 factory-boy，測試資料由 `tests/conftest.py` 的輔助函式和 `tests/shop.py` 建立。

### 覆蓋率

`uv run pytest --cov` 量 `backoffice`、`ai_svc`、`ai_contracts`（含分支，不算 migration 與管理指令），設定在 `pyproject.toml` 的
`[tool.coverage.*]`。2026-12-23 量到 90%：

| 範圍 | 覆蓋率 |
| --- | ---: |
| foundation | 94.4% |
| domain | 93.7% |
| integration | 93.3% |
| platform | 92.1% |
| interfaces | 91.1% |
| ai_svc | 95.9% |

`fail_under = 88`：CI 的 pytest 低於這個數字就失敗；GitHub Actions 每次執行的摘要列出各層的數字。
沒算進去的：e2e 測試走真的瀏覽器打 docker compose 的服務，不量覆蓋率；管理指令（`seed_demo`、`permissions_lock` 等）不列入，它們由 CI 的其他步驟實際執行。

### `config/settings/test.py`

| 設定 | 值 | 用意 |
| --- | --- | --- |
| `DATABASES` | 沿用 `base.py`，讀 `DATABASE_URL` | 測試要真的 PostgreSQL |
| `CACHES` | `LocMemCache` | 不需要 Redis |
| `CELERY_TASK_ALWAYS_EAGER`、`CELERY_TASK_EAGER_PROPAGATES` | `True` | 任務在同一個行程裡跑，例外直接丟出 |
| `CELERY_BROKER_URL` | `memory://` | 不需要 Redis |
| `PASSWORD_HASHERS` | `MD5PasswordHasher` | 建帳號快 |
| `MAILERS` | locmem | 寄信不出去，可以檢查內容 |
| `MEDIA_ROOT` | `TEST_MEDIA_ROOT`，預設 `/tmp/backoffice-test-media` | 上傳檔 |
| `DEMO_MODE`、`ENVIRONMENT` | `True`、`"test"` | 一鍵登入可用；不會註冊示範站的每日重置 |
| `INSTALLED_APPS`、`BACKOFFICE_VIEW_MODULES`、`CONSOLE_PAGE_PACKAGES` | 各加上 `tests.blankapp` | 驗收「只靠註冊就掛上平台」 |

跑法：

```bash
export DATABASE_URL=postgres://postgres:postgres@localhost:5432/backoffice
uv run pytest                      # 全部（沒設 E2E_BASE_URL 時 tests/e2e 會整組跳過）
uv run pytest tests/test_api.py    # 單一檔案
uv run pytest -k etag              # 依名稱篩選
```

### `tests/conftest.py`

| 名稱 | 種類 | 用途 |
| --- | --- | --- |
| `_clean_cache` | autouse fixture | 每個測試前後 `cache.clear()`（權限快取、冪等紀錄、限流計數都在 cache） |
| `demo` | fixture | 跑 `seed_demo --org-only`，回 `{帳號前綴: User}`，例如 `demo["agent"]`、`demo["cs-lead"]` |
| `perms` | fixture | `sync_permissions()` 後回 `Permission.objects` |
| `depts` | fixture | 建 `hq`、`cs`、`cs-1`、`cs-2` 四個部門 |
| `make_role(key, codes, scope=, identity=)` | 函式 | 建角色並指定權限碼 |
| `make_staff(email, dept=, roles=)` | 函式 | 建後台帳號 |
| `login_as(client, user, realm="console")` | 函式 | 直接在指定入口建 session（cookie 名稱依入口而不同，見 `foundation/accounts/realms.py`） |
| `shop` | fixture | `tests/shop.py` 的 `build(demo)` |
| `run_on_commit` | fixture | 用 `django_capture_on_commit_callbacks(execute=True)` 執行函式，讓交易提交後的事件（例如建單後跑 AI 分類）立刻發生 |

### `tests/shop.py`

`build(users)` 建一份小型商店資料，回傳 dict：

- 分類 `apparel`（服飾）與子分類 `apparel-tops`（上衣）。
- SKU：`tee`（`AP-TEE-001-01`，M 號，售價 690、成本 280）、`coat`（`AP-COAT-001`，售價 5980、成本 2400）。
- 客戶：`me`（`C-000000` 林小晴，綁 `users["customer"]`）、`other`（`C-000001` 王大明）。
- 訂單：`recent`（`O-TEST-0001`，T 恤 2 件，2 天前送達，另回 `recent_line`）、`old`（`O-TEST-0002`，30 天前送達，已超過退換貨期限）、
  `shipping`（`O-TEST-0003`，大衣配送中）、`others`（`O-TEST-0004`，王大明的大衣，1 天前送達，另回 `other_line`）。

## 各測試檔涵蓋什麼

| 檔案 | 測試數 | 內容 |
| --- | --- | --- |
| `test_aftersales.py` | 14 | 售後工單的 service：建立、AI 建議、審核、分派、核准、結案、範圍與版本 |
| `test_api.py` | 17 | REST API：認證、權限、範圍、ETag、冪等、分頁、限流、個資稽核、死結回 409，以及 OpenAPI 與權限的對照 |
| `test_api_deprecation.py` | 5 | API 棄用：Deprecation／Sunset／Link 標頭、只標一個動作、下線後 410、OpenAPI 標 deprecated、預告不到 180 天 system check 擋下 |
| `test_field_encryption.py` | 13 | 個資欄位加密：資料庫存密文、讀出是明文、同值密文不同、加密欄位不能直接查改查雜湊、改手機和批次建立會更新雜湊、訂單收件資料加密、舊明文讀得出來、金鑰輪替、加密欄位清單、API 照樣遮罩、後台與 API 用完整手機搜尋、正式環境沒設金鑰被擋、金鑰對不上時錯誤講清楚且示範重置仍清得掉 |
| `test_concurrency.py` | 3 | 並發控制（真的 Postgres、多條連線）：20 個請求搶最後一件庫存只成立 1 張、庫存層 20 個預留只成功 1 個、反向品項順序預留不死結；見[並發控制](../architecture/concurrency.md) |
| `test_architecture.py` | 3 | import-linter 合約在真的程式上成立，而且一次違規 import 會被擋下 |
| `test_crm.py` | 15 | RFM 打分與分群規則、重算（略過取消與換貨、保留快照、清空不再消費的客戶）、互動紀錄權限與稽核、分群頁、客戶列表篩選與匯出、客戶 360 頁籤權限、儀表板、分群活動價格規則、API |
| `test_core.py` | 6 | uuid7 有序、軟刪除與還原、稽核 diff、事件在提交後派送且單一 handler 失敗不影響其他、request id |
| `test_devices.py` | 12 | 登入裝置：登入記一台、個人資料頁列出、登出單一裝置與其他所有裝置、不能登出別人的裝置、Redis 清掉撤銷仍有效、登出結束裝置、後台閒置 8 小時登出、有活動就延長、前台不限、上線前的 session 補建、改密碼結束其他裝置、重設密碼結束所有裝置 |
| `test_docs.py` | 3 | `/docs/` 提供文件站、路徑不能跑出目錄、沒建置時的提示、頁首「說明」依 `manual_map.json` 連到對應文件 |
| `test_htmx_patterns.py` | 13 | 列表與片段同一支 view、OOB 分頁、Modal 表單 422／200（HX-Reswap: none）、HX-Trigger、批次動作 |
| `test_idempotency.py` | 2 | Idempotency-Key 同時重送 10 次只建 1 張單（真的 Postgres、多條連線）、失敗不佔住 key |
| `test_inventory.py` | 17 | 流水帳與結存一致、進貨分批入庫、調整與調撥、倉庫範圍、盤點、低庫存通知、畫面 |
| `test_login_guard.py` | 10 | 登入防暴力破解：帳號鎖不分 IP、IP 撞庫鎖、鎖定逐次加長、成功歸零、同時猜 10 次只比對 5 次、登入稽核、`X-Forwarded-For` 只信代理那段、跳過平台的內網位址、Render 加 Cloudflare 的實際鏈、API 限流用同一個 IP |
| `test_matrix_and_settings.py` | 11 | 權限矩陣兩段式儲存與 412、身分不合、影響頁面、建角色；系統設定的型別驗證、快取、稽核；每個碼只屬於一種身分 |
| `test_notifications.py` | 6 | 鈴鐺未讀數與標為已讀、不能讀別人的通知、Email 依偏好、未知類型、未讀分頁、前台共用通知 |
| `test_optimistic_lock.py` | 5 | 商品編輯的純樂觀鎖：後存的舊版本被擋、SQL 沒有 FOR UPDATE、批次上下架會加版本、編輯頁 422、API 的 ETag／If-Match／412／428 |
| `test_password_reset.py` | 12 | 忘記密碼：Email 不存在時回應一樣、連結只能用一次、30 分鐘過期、弱密碼擋下、其他裝置登出與撤銷 API 權杖、示範帳號連結顯示在畫面上不寄信、正式環境不顯示、Email 與 IP 限流、清登入鎖定與稽核 |
| `test_platform_2d.py` | 8 | 報表註冊表與報表中心、背景匯出、CSV 匯入（預覽再套用）、功能開關、前台 API |
| `test_pricing.py` | 12 | 規則送出與核准門檻、試算（為什麼是這個價）、代客下單預留庫存、畫面與 API |
| `test_rbac.py` | 9 | 權限碼乘部門範圍：`authorize()` 和 `scoped()` 是唯一的判斷點 |
| `test_realms.py` | 13 | 三個入口的 session 分開；共用登入頁用一次性簽章票交給正確的入口 |
| `test_registry_acceptance.py` | 9 | 空白業務 app 只靠註冊就掛出選單、權限、設定；system check 擋下漏宣告與正式環境的示範登入 |
| `test_returns.py` | 15 | 核准、待收貨、驗收（良品與瑕疵分倉）、退款（大額主管核准）；換貨預留新品並出貨 |
| `test_seed.py` | 3 | 示範資料灌得起來、數量合理、`--if-stale` 不重灌新資料、正式環境拒絕、每日重置只在示範站跑 |
| `test_smoke.py` | 4 | 後台、超管、前台與公開頁面都能打開 |
| `test_tasks.py` | 9 | 任務中心：執行紀錄、進度、失敗、取消、重試、non_reentrant 鎖、完成通知、結果下載 |
| `test_two_factor.py` | 9 | 雙重驗證：啟用要先驗一次碼、密鑰加密存、密碼後要驗證碼、同一個碼不能用兩次、備援碼只能用一次、錯 5 次要重打密碼、示範一鍵登入不受影響、停用要密碼與稽核、指定入口強制啟用、示範站不強制 |
| `test_web_phase1.py` | 12 | 前台申請退換貨、後台收件匣與處理頁的 htmx 動作（含 AI 建議依勾選採用）、個資顯示、儀表板 |

`test_seed.py` 用 `seed_demo --customers 60` 縮小資料量，並逐列確認庫存流水帳的累計等於結存。

## 端到端測試（Playwright）

### 結構

`tests/e2e/conftest.py`：

- `BASE_URL` 讀 `E2E_BASE_URL`。沒有設定時 `pytest_collection_modifyitems` 把 `tests/e2e` 底下的測試全部標成 skip，
  所以一般的 `pytest` 不需要瀏覽器。
- `errors` fixture 收集瀏覽器的 `pageerror` 與 `console.error`，測試結束時必須是空的；
  401、403、404、412、422、429 這些刻意觸發的狀態碼不算。
- `shot(page, name)` 把整頁截圖存到 `E2E_SCREENSHOT_DIR`（預設 `e2e-artifacts`）。
- `demo_login(page, role_label)` 打開 `/accounts/login/`，按名稱開頭是角色名的一鍵登入按鈕。

| 檔案 | 測試數 | 流程 |
| --- | --- | --- |
| `test_phase0_flows.py` | 13 | 登入頁、各角色選單、人員列表的 htmx 模式、部門範圍、任務中心、權限矩陣、系統設定、三入口分開、前台與暗色主題、登出 |
| `test_phase1_flows.py` | 9 | 示範腳本 1（前台申請換尺寸到主管核准）與腳本 5（權限邊界、稽核、API 文件頁與示範權杖） |
| `test_phase2a_inventory.py` | 5 | 採購補貨、倉管收貨與調整、盤點送審與店長核准；北倉看不到南倉、客服進不了庫存頁 |
| `test_phase2b_returns.py` | 6 | 腳本 2（倉管驗收一件良品一件瑕疵、客服退款）、大額退款核准、腳本 1 後半（換貨驗收、出貨、結案） |
| `test_phase2c_pricing.py` | 4 | 腳本 3（業務建 85 折專屬價、營運主管核准、客服代客下單） |
| `test_phase2d_platform.py` | 4 | 報表與匯出、CSV 批次改售價、超管關掉報表中心、顧客用前台 API |
| `test_phase3a_crm.py` | 3 | 腳本 4（業務從客戶分群點「需喚回」、在客戶 360 頁新增互動紀錄、匯出名單、從通知下載），以及手機寬度的客戶 360 頁與分群頁 |

測試會改資料，而且同一個檔案裡的順序有意義（函式名稱有編號，例如 `test_01_...`），也有檔案接在前一個檔案的結果後面
（`test_phase2b_returns.py` 接第 1 期核准的換貨單）。所以每次都要從乾淨的資料開始。

### 在 CI 怎麼跑

`.github/workflows/ci.yml` 的 `e2e` job：

1. `uv sync --frozen`，`uv run playwright install --with-deps chromium`。
2. `docker compose up -d --build --wait --wait-timeout 300` 起整套服務（web、worker、beat、Postgres、Redis），等 healthcheck 通過。
3. `E2E_BASE_URL=http://localhost:8000`、`E2E_SCREENSHOT_DIR=e2e-artifacts`，
   跑 `uv run pytest tests/e2e -v --tracing retain-on-failure --output e2e-artifacts/traces`（失敗時保留 trace）。
4. 另外用同一個映像檔起 `all-in-one` 容器（Render 用的單一容器模式），確認登入頁回應、容器 30 秒後還活著，
   而且 log 裡有 Celery worker 或 beat 啟動的訊息。
5. 收 compose log 到 `e2e-artifacts/compose.log`；PR 時把 `e2e-artifacts` 強制推到 `e2e-evidence` 分支；
   最後用 `actions/upload-artifact` 上傳 `e2e-artifacts`。

### 在本機跑

```bash
uv sync
uv run playwright install chromium
docker compose down -v                                   # 清掉上一次的資料
docker compose up -d --build --wait --wait-timeout 300
E2E_BASE_URL=http://localhost:8000 uv run pytest tests/e2e -v
```

- 一定要連 worker 一起起來：AI 建議、匯出、匯入都是背景任務。
- 再跑一次之前要 `docker compose down -v`。只重啟的話，`web` 的 `seed_demo --if-stale 20` 看到資料還很新，不會重灌。
- 截圖在 `e2e-artifacts/`；要看 trace 就加上 CI 用的 `--tracing retain-on-failure --output e2e-artifacts/traces`。
