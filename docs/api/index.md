---
summary: REST API 的認證、權限、錯誤格式、版本與冪等、分頁、前台 API，以及全部端點
kind: explanation
status: stable
updated: 2026-12-19
audience: developer
---

# REST API

API 寫在 `backoffice/interfaces/api/`，用 Django REST framework 與 drf-spectacular。
這一層是唯一可以 import DRF 的地方（`pyproject.toml` 的 import-linter 合約「只有 interfaces.api 可以 import DRF」），
而且和網頁層互不 import。ViewSet 只負責驗證輸入與路由，寫入一律交給 domain 的 service
（`backoffice/interfaces/api/v1/base.py` 的 `BaseViewSet`）。權限碼的設計見 [permissions.md](../architecture/permissions.md)。

## 網址與文件

| 項目 | 位置 |
| --- | --- |
| 前綴 | `/api/v1/`（`config/urls.py`），路由用 `SimpleRouter(trailing_slash=False)`，網址結尾沒有斜線 |
| Swagger UI | `/api/v1/docs`（`docs.py` 的 `DocsView`） |
| OpenAPI JSON | `/api/v1/openapi.json`（`SchemaView`）；版控裡的副本是 `docs/openapi.json` |
| 文件頁的權限 | `ENVIRONMENT=prod` 時要登入（`LOGIN`），其他環境公開（`PUBLIC`） |
| 後台說明頁 | `/console/api/`（`console/pages/api_docs/views.py`），建立與撤銷權杖、示範站的公開權杖 |

`docs/openapi.json` 目前有 75 個操作；`tests/test_api.py` 的 `test_schema_operations_all_have_permissions` 斷言這個數字。

什麼改動可以直接上 v1、怎麼棄用一個端點，見[版本與棄用規則](versioning.md)。

## 認證

`config/settings/base.py` 的 `REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"]` 依序是：

1. `backoffice.interfaces.api.auth.PATAuthentication`：`Authorization: Bearer bo_pat_…`。
2. `rest_framework.authentication.SessionAuthentication`：同站的 session，會檢查 CSRF。

### 個人存取權杖（PAT）

實作在 `backoffice/foundation/accounts/services/tokens.py`，model 是 `PersonalAccessToken`。

- 明碼格式 `bo_pat_` 加 `secrets.token_urlsafe(32)`，只在建立當下顯示一次。資料庫只存 SHA-256 雜湊（`token_hash`）和前 8 碼（`prefix`）。
- 只有後台人員（`User.Kind.STAFF`）能建立；權杖只能在 `/console/api/` 畫面上建立與撤銷，避免「用權杖建權杖」。
- 有效天數：畫面上限是系統設定 `api.token_max_days`（預設 90）；`create_token` 本身另有 `MAX_DAYS = 365` 的檢查。
- scope 就是權限碼，可以用 `fnmatch` 萬用字元，例如 `aftersales.*`、`*.view`。內建兩組 `PRESETS`：`readonly`（`*.view`）與 `tickets`。
- `last_used_at` 與 `last_used_ip` 由 `touch()` 更新，同一個 IP 一分鐘內最多寫一次。
- 權杖失效的條件（`PersonalAccessToken.is_active`）：已撤銷、已過期，或使用者被停用。

### scope 檢查

- 建立時 `_clean_scopes` 檢查每個 scope 至少對到自己目前擁有的一個權限碼，所以 scope 不能超過自己的角色。
- 每次請求 `PATAuthentication` 把 scope 掛在 `user._bo_token_scopes`，`backoffice/foundation/accounts/permissions.py`
  的 `grants()` 重算「角色的碼 ∩ scope」。人被拔掉角色，權杖當下就失去權限。
- `GET /me` 回自己的角色、部門與有效權限；用權杖時另列 scope。

### session 與入口

`backoffice/foundation/accounts/realms.py` 的 `realm_for_path` 決定讀哪一個入口的 session cookie：
`/api/v1/portal/` 讀前台（顧客）的 session，其他 `/api/` 讀後台的 session。

## 權限：`HasPerm` 與 `required_perms`

預設權限類別是 `backoffice.interfaces.api.permissions.HasPerm`。每個端點宣告剛好一個權限碼：

```python
class OrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, BaseViewSet):
    required_perms = {
        "list": "orders.order.view",
        "retrieve": "orders.order.view",
        "create": "orders.order.create",
        "ship": "orders.order.ship",
    }
```

`required_perms` 可以是字串（整支 view 同一個碼，例如 `catalog.CategoryView` 的 `"catalog.category.view"`），
或 action 對應碼的 dict。也可以寫 `backoffice.foundation.core.registry` 的 `LOGIN`（只要登入）或 `PUBLIC`。

`HasPerm._check` 的順序：

1. 找不到碼：ViewSet 沒有這個方法回 405；有方法但沒宣告丟 `MissingPermission("（未宣告）")`。
2. `feature_enabled(view.feature)` 是 false：回 404。
3. 碼是 `PUBLIC`：放行。
4. 沒登入：401。
5. 身分不對：`audience = "portal"` 的 view 只收顧客帳號，其他只收後台帳號，不對就 403。
6. 碼不是 `LOGIN` 而且 `has_perm` 為否：丟 `MissingPermission(code)`，回 403 並在 `missing_permission` 寫出缺的碼。

資料範圍不在 `HasPerm` 判斷。ViewSet 一律透過 selectors（例如 `aftersales.selectors.tickets_for`）取物件，
範圍外的資料和不存在一樣回 404。

### OpenAPI 的 `x-permission`

`backoffice/interfaces/api/schema.py` 的 `BackofficeAutoSchema.get_operation` 在每個操作加上 `x-permission`：
權限碼原樣寫出，`LOGIN` 寫成 `authenticated`，`PUBLIC` 寫成 `public`。tag 取 view 的 `api_tag`。
`PATScheme` 把 `PATAuthentication` 宣告成 `bearerAuth`。

`tests/test_api.py` 的 `test_every_endpoint_enforces_its_documented_permission` 讀 `x-permission`，
對每個端點用「少一個碼」的權杖去打，斷言回 403 而且 `missing_permission` 等於那個碼。

### system check

`backoffice/interfaces/api/checks.py` 的 `check_api_permissions` 在 `manage.py check` 時擋下：

| id | 情況 |
| --- | --- |
| `backoffice.E010` | API 端點沒宣告權限碼 |
| `backoffice.E011` | 宣告了不存在的權限碼 |
| `backoffice.E012` | 前台 API 用了非前台身分的碼，或後台 API 用了非後台身分的碼 |

## 錯誤格式

`EXCEPTION_HANDLER` 是 `backoffice.interfaces.api.exceptions.handler`，一律回 `application/problem+json`（RFC 9457）。
本文欄位：`type`、`title`、`status`、`code`、`request_id`，必要時加 `detail`。

| 例外 | 狀態碼 | `code` | 額外欄位 |
| --- | --- | --- | --- |
| DRF `ValidationError` | 422 | `validation_error` | `errors`：`[{field, code, message}]` |
| `MissingPermission` | 403 | `permission_denied` | `missing_permission` |
| `WrongIdentity` | 403 | `permission_denied` | 無 |
| `NotAuthenticated`、`AuthenticationFailed` | 401 | `not_authenticated` | 回應標頭 `WWW-Authenticate: Bearer` |
| `Http404`、`ObjectDoesNotExist`、`NotFound` | 404 | `not_found` | 無 |
| `StaleVersion` | 412 | `precondition_failed` | 無 |
| `InvalidTransition` | 409 | `invalid_transition` | 無 |
| `DomainError` | 422 | 例外本身的 `code` | 無 |
| `Throttled` | 429 | `throttled` | 回應標頭 `Retry-After` |
| `ParseError` | 400 | `parse_error` | 無 |
| `PreconditionRequired`（`exceptions.py`） | 428 | `precondition_required` | 無 |
| `IdempotencyConflict`（`exceptions.py`） | 422 | `idempotency_key_reused` | 無 |
| `IdempotencyInProgress`（`exceptions.py`） | 409 | `idempotency_in_progress` | 回應標頭 `Retry-After: 1` |

## 並行修改：ETag 與 If-Match

工具在 `backoffice/interfaces/api/common.py`：

- `with_etag(response, version)` 把 `ETag: "<version>"` 加到回應。工單、價格規則、進貨單的單筆回應都帶 ETag，
  版本來自 model 的 `version` 欄位。
- `expected_version(request, required=True)` 讀 `If-Match`，去掉 `W/` 與引號後轉成整數。
  沒帶而且 `required` 回 428；格式不對當成 `-1`，service 比對失敗丟 `StaleVersion`，回 412。

| 端點 | If-Match |
| --- | --- |
| `PATCH /tickets/{ticket_id}`、`POST /tickets/{ticket_id}/assign`、`request-info`、`approve`、`reject`、`close` | 必填 |
| `PATCH /price-rules/{price_rule_id}` | 必填 |
| `PATCH /skus/{sku_id}` | 必填（純樂觀鎖，見下方） |
| `POST /tickets/{ticket_id}/ai-suggestion/review` | 選填 |
| `POST /purchase-orders/{purchase_order_id}/receive` | 選填 |

工單、價格規則、進貨單是「先 `select_for_update()` 鎖住那一列，再比對版本」：比對和寫入之間還要做狀態轉換等判斷。
SKU 是純樂觀鎖：`catalog.services.update_sku()` 不鎖列，直接
`UPDATE ... SET ..., version = version + 1 WHERE id = ? AND version = <If-Match>`，影響 0 筆就丟 `StaleVersion`（412）。
衝突少、使用者會在畫面上編輯很久的資料適合這種做法；後台商品編輯頁也用隱藏欄位帶版本，存檔時比對。
批次上下架不比版本，但會把版本加 1，讓開著舊編輯畫面的人存檔時知道資料變了。

## 冪等：Idempotency-Key

`common.idempotent(request, compute)`：同一個使用者用同一把 key（最多取前 64 字元）在 `IDEMPOTENCY_TTL`（24 小時）內重送，
直接回第一次的狀態碼、本文與 `ETag`、`Location` 標頭，並加上 `Idempotent-Replayed: true`。
本文雜湊不同回 422 `idempotency_key_reused`。只有狀態碼小於 400 的回應會被記住。紀錄放在 Django cache
（正式環境是 Redis），鍵是 `bo:idem:<user_id>:<key>`。

同時重送也只會執行一次：執行前先用 `cache.add()`（Redis 的 `SET NX`）原子地寫一筆「處理中」佔位
（`IDEMPOTENCY_PENDING_TTL`，60 秒）。搶到佔位的請求才會執行；同一把 key 在處理中又進來的請求回
409 `idempotency_in_progress` 加 `Retry-After: 1`，用戶端稍後重送就會拿到第一次的結果。
執行失敗（回 4xx、5xx 或丟例外）會刪掉佔位，修正後可以用同一把 key 重送。
`tests/test_idempotency.py` 用 10 條執行緒同時送同一把 key，資料庫只會多 1 張單。

只先查再寫（`get` → 執行 → `set`）的話，10 個同時進來的請求都會看到「沒有紀錄」而各自執行一次，建出 10 張單。

支援的端點：`POST /tickets`、`POST /orders`、`POST /stock-adjustments`、`POST /purchase-orders`、`POST /price-rules`。

## 分頁

`backoffice/interfaces/api/pagination.py`：

| 類別 | 用在 | 參數 | 回應 |
| --- | --- | --- | --- |
| `Page`（預設，`LimitOffsetPagination`） | 一般列表 | `limit`（預設 20，上限 100）、`offset` | `{count, limit, offset, items}` |
| `Cursor`（`CursorPagination`） | 工單 `messages`、`events`、價格規則列表、前台的訂單與工單列表 | `cursor`、`limit`（預設 50，上限 100） | `{next_cursor, items}` |
| `NewestFirst`（`v1/inventory.py`，繼承 `Cursor`） | `GET /stock-movements` | 同上，依 `-created_at` | 同上 |

`Cursor` 依 `("created_at", "id")` 排序，新資料插入時不會跳號。`GET /warehouses` 不分頁（`pagination_class = None`）。

## 限流

`backoffice/interfaces/api/throttling.py` 有四個類別，每次請求從系統設定重讀上限（`backoffice/interfaces/api/registry.py`）：

| 類別 | 設定鍵 | 預設 | 計數單位 |
| --- | --- | --- | --- |
| `AnonThrottle` | `api.rate_anon` | 每分鐘 30 | 未登入，每個 IP |
| `UserThrottle` | `api.rate_user` | 每分鐘 120 | 每把權杖，或每個 session 使用者 |
| `WriteThrottle` | `api.rate_write` | 每分鐘 30 | 非 GET、HEAD、OPTIONS，每位使用者 |
| `HeavyThrottle` | `api.rate_heavy` | 每小時 20 | view 的 `heavy_actions` 列出的 action（`TicketViewSet` 的 `ai_rerun`） |

超過回 429，帶 `Retry-After`。

## 前台 API

`backoffice/interfaces/api/v1/portal.py`：`PortalOrderViewSet` 與 `PortalTicketViewSet`，網址在 `/api/v1/portal/`。

- `audience = "portal"`：只收顧客帳號，後台帳號呼叫回 403。
- 權限碼是前台身分的 `portal.order.view`、`portal.ticket.create`；system check `backoffice.E012` 擋下前台 API 用後台的碼。
- 資料範圍是本人：`_customer(request)` 找使用者對應的 `Customer`，沒有就 404。
- 認證是顧客的 session（前台登入後同網域呼叫）。權杖只有後台人員能建立，所以前台 API 實際上只走 session。
- 查詢用編號：`lookup_value_regex` 是 `O-[A-Z0-9-]+` 與 `T-[A-Z0-9-]+`。列表用 `Cursor` 分頁。

## 功能開關

ViewSet 宣告 `feature = "<名稱>"`，`HasPerm` 用 `backoffice.platform.sysconfig.services.feature_enabled` 判斷，關掉時回 404 problem+json。
開關本身是系統設定 `features.<名稱>`，宣告在 `backoffice/platform/sysconfig/registry.py` 的 `FEATURES`，超管在 `/superadmin/features/` 切換。

| feature | ViewSet |
| --- | --- |
| `pricing` | `PriceRuleViewSet`、`QuoteViewSet`（`v1/pricing.py`） |
| `reports` | `ReportViewSet`（`v1/dataio.py`） |
| `dataio` | `ImportFormatViewSet`、`ImportViewSet`（`v1/dataio.py`） |
| `portal_api` | `PortalOrderViewSet`、`PortalTicketViewSet` |

`ExportViewSet`（`GET /exports`）與 `OrderViewSet`（含 `POST /orders` 代客下單）沒有宣告 `feature`，開關關掉時仍然可以呼叫。

網頁層的同一套開關由 `backoffice/interfaces/web/shared/middleware.py` 的 `FeatureGateMiddleware` 處理，它略過 `/api/`。

## 規格檔怎麼更新與檢查

`docs/openapi.json` 是版控裡的規格。改了 API 之後重新產生：

```bash
uv run python manage.py spectacular --format openapi-json --validate --fail-on-warn --file docs/openapi.json
```

CI（`.github/workflows/ci.yml` 的 `test` job，步驟「docs/openapi.json 是最新的」）產生到 `/tmp/openapi.json` 再比對：

```bash
uv run python manage.py spectacular --format openapi-json --validate --fail-on-warn --file /tmp/openapi.json
diff -u docs/openapi.json /tmp/openapi.json
```

有任何 drf-spectacular 警告，或檔案和程式不一致，CI 就失敗。enum 名稱固定在 `SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]`，
避免 drf-spectacular 自動命名造成 diff 抖動。

## 客戶 360 與分群

`backoffice/interfaces/api/v1/customers.py`：

- `GET /customers/{customer_id}/overview` 和後台客戶 360 頁共用 `integration/crm/overview.build()`。`segment` 沒有 `customers.segment.view` 時是 `null`，
  `price_rules` 沒有 `pricing.rule.view` 時是 `null`；`timeline` 只放你有權限的工單與互動紀錄。個資一律遮罩。
- `GET /customers/{customer_id}/interactions` 用 `Page` 分頁；`POST` 收 `kind`、`summary`（120 字）、`body`（4000 字）、`occurred_at`、`follow_up_on`，回 201。
  `occurred_at` 晚於現在回 422「發生時間不能晚於現在」。
- `GET /segments` 回最近一次計算的 7 個分群：`key`、`label`、`rule`、`meaning`、`action`、`count`、`share`、`avg_monetary`。
- `GET /segments/{key}/customers` 用 `Page` 分頁，`email`、`phone` 遮罩。`key` 不是分群代碼（例如 `at_risk`）時，先檢查權限，再回 404「沒有這個分群」。
- 價格規則的 `kind` 多了 `segment`（分群活動），`POST`／`PATCH /price-rules` 要同時給 `segment`（分群代碼），沒給回 422「分群活動要選分群」。

## 端點一覽

下表由 `docs/openapi.json` 產生；路徑相對於 `/api/v1`。

| 方法 | 路徑 | 說明 | x-permission |
| --- | --- | --- | --- |
| GET | `/ai/accuracy` | AI 分類準確率 | `ai.report.view` |
| GET | `/categories` | 樹狀分類 | `catalog.category.view` |
| GET | `/customers` | 客戶列表（個資遮罩） | `customers.customer.view` |
| GET | `/customers/{customer_id}` | 單一客戶 | `customers.customer.view` |
| GET | `/customers/{customer_id}/interactions` | 客戶的互動紀錄（新的在前） | `customers.interaction.view` |
| POST | `/customers/{customer_id}/interactions` | 新增互動紀錄 | `customers.interaction.create` |
| GET | `/customers/{customer_id}/overview` | 客戶 360：訂單、工單、互動、分群、適用價格規則 | `customers.customer.view` |
| GET | `/exports` | 我發起的報表匯出（最新的在前） | `dataio.export.run` |
| GET | `/import-formats` | 我能用的匯入格式與欄位 | `dataio.import.run` |
| GET | `/imports` | 我上傳的匯入 | `dataio.import.run` |
| POST | `/imports` | 上傳 CSV：只檢查、產生預覽，不寫入；確認後再呼叫 apply | `dataio.import.run` |
| GET | `/imports/{import_number}` | 單一匯入（含逐列檢查結果） | `dataio.import.run` |
| POST | `/imports/{import_number}/apply` | 套用匯入（背景任務） | `dataio.import.run` |
| POST | `/imports/{import_number}/discard` | 放棄匯入（沒有寫入任何資料） | `dataio.import.run` |
| GET | `/me` | 自己的角色、部門與有效權限；用權杖時另列 scope | `authenticated` |
| GET | `/notifications` | 通知列表（本人） | `authenticated` |
| POST | `/notifications/{notification_id}/read` | 標為已讀 | `authenticated` |
| POST | `/notifications/read-all` | 全部標為已讀 | `authenticated` |
| GET | `/notifications/unread-count` | 未讀數 | `authenticated` |
| GET | `/orders` | 訂單列表 | `orders.order.view` |
| POST | `/orders` | 代客下單：依目前的價格規則算價、建單並預留庫存（庫存不夠回 422） | `orders.order.create` |
| GET | `/orders/{order_id}` | 單一訂單 | `orders.order.view` |
| POST | `/orders/{order_id}/ship` | 出貨：保留量轉出貨；狀態不能出貨回 409 | `orders.order.ship` |
| GET | `/portal/orders` | 我的訂單 | `portal.order.view` |
| GET | `/portal/orders/{order_number}` | 我的一張訂單（品項與物流） | `portal.order.view` |
| GET | `/portal/tickets` | 我的售後工單 | `portal.ticket.create` |
| POST | `/portal/tickets` | 申請售後或聯絡客服；退換貨要帶訂單編號和品項（用 SKU 對到訂單裡的品項） | `portal.ticket.create` |
| GET | `/portal/tickets/{ticket_number}` | 我的一張工單（含公開對話） | `portal.ticket.create` |
| POST | `/portal/tickets/{ticket_number}/messages` | 在我的工單補充說明 | `portal.ticket.create` |
| GET | `/price-rules` | 價格規則列表 | `pricing.rule.view` |
| POST | `/price-rules` | 建立價格規則；送出時折扣超過門檻會轉待核准 | `pricing.rule.edit` |
| GET | `/price-rules/{price_rule_id}` | 單一價格規則（回 ETag） | `pricing.rule.view` |
| PATCH | `/price-rules/{price_rule_id}` | 修改價格規則（要 If-Match）；改了已核准的規則會重新送出 | `pricing.rule.edit` |
| POST | `/price-rules/{price_rule_id}/approve` | 核准（不能核准自己建立的規則） | `pricing.rule.approve` |
| POST | `/price-rules/{price_rule_id}/reject` | 退回（要寫原因） | `pricing.rule.approve` |
| POST | `/price-rules/{price_rule_id}/submit` | 送出草稿或被退回的規則 | `pricing.rule.edit` |
| POST | `/pricing/quote` | 報價試算：依目前生效的價格規則算出每個品項的價格，並列出每一步套用了哪條規則 | `pricing.quote.run` |
| GET | `/purchase-orders` | 進貨單列表 | `inventory.po.view` |
| POST | `/purchase-orders` | 建立進貨單（草稿，可選直接下單）；進價帶 SKU 成本 | `inventory.po.edit` |
| GET | `/purchase-orders/{purchase_order_id}` | 單一進貨單（回 ETag） | `inventory.po.view` |
| POST | `/purchase-orders/{purchase_order_id}/receive` | 收貨入庫（可分批；收超過未收量回 422） | `inventory.po.receive` |
| GET | `/reports` | 我看得到的報表（依權限）與每張的參數 | `dataio.report.view` |
| GET | `/reports/{report_key}` | 跑一張報表（同步，回表格與 ECharts 設定）；參數用 query string，例如 ?days=7 | `dataio.report.view` |
| POST | `/reports/{report_key}/runs` | 匯出報表 CSV（背景任務）；回任務，完成後到 /tasks/{id} 拿下載網址 | `dataio.export.run` |
| POST | `/ai/report-queries` | 用中文問報表：回 AI 選的報表與條件（還沒執行）；只會從你看得到的報表裡選 | `ai.report_query.run` |
| GET | `/ai/report-queries/{query_number}` | 我的一筆提問（AI 選的報表與條件） | `dataio.report.view` |
| POST | `/ai/report-queries/{query_number}/execute` | 執行提問選好的報表（跟 GET /reports/{key} 同一條路，權限再檢查一次） | `dataio.report.view` |
| GET | `/return-receipts` | 退貨入庫單列表（售後核准退換貨後自動建立；只列你負責的倉） | `inventory.return.inspect` |
| GET | `/return-receipts/{return_receipt_id}` | 單一退貨入庫單 | `inventory.return.inspect` |
| POST | `/return-receipts/{return_receipt_id}/inspect` | 驗收：每個品項的良品與瑕疵數（良品回收貨倉、瑕疵進瑕疵倉，並通知售後） | `inventory.return.inspect` |
| GET | `/segments` | 各分群人數（最近一次計算） | `customers.segment.view` |
| GET | `/segments/{key}/customers` | 某一分群的客戶（依消費分數高到低） | `customers.segment.view` |
| GET | `/skus` | SKU 列表 | `catalog.sku.view` |
| GET | `/skus/{sku_id}` | 單一 SKU | `catalog.sku.view` |
| POST | `/stock-adjustments` | 手動調整庫存（原因必填，產生一筆異動） | `inventory.stock.adjust` |
| GET | `/stock-levels` | 庫存水位（每 SKU 每倉一筆） | `inventory.stock.view` |
| GET | `/stock-movements` | 庫存異動流水帳（只讀，新的在前，游標分頁） | `inventory.stock.view` |
| GET | `/tasks` | 任務列表 | `authenticated` |
| GET | `/tasks/{task_id}` | 單一任務 | `authenticated` |
| POST | `/tasks/{task_id}/cancel` | 取消任務 | `authenticated` |
| POST | `/tasks/{task_id}/retry` | 重試任務 | `authenticated` |
| GET | `/tickets` | 工單列表（套部門範圍） | `aftersales.ticket.view` |
| POST | `/tickets` | 客服代建工單；建立後非同步跑 AI 分類 | `aftersales.ticket.create` |
| GET | `/tickets/{ticket_id}` | 單一工單（回 ETag） | `aftersales.ticket.view` |
| PATCH | `/tickets/{ticket_id}` | 修改分類欄位（類型、子原因、急迫度、負責部門） | `aftersales.ticket.edit` |
| GET | `/tickets/{ticket_id}/ai-suggestion` | AI 建議（還沒跑完時 status 是 pending） | `aftersales.ticket.view` |
| POST | `/tickets/{ticket_id}/ai-suggestion/rerun` | 重跑 AI 分類（回 202 與任務） | `ai.classify.run` |
| POST | `/tickets/{ticket_id}/ai-suggestion/review` | 採納、修改或忽略 AI 建議（寫進 AISuggestionReview） | `aftersales.ticket.edit` |
| POST | `/tickets/{ticket_id}/approve` | 核准退換貨 | `aftersales.ticket.approve` |
| POST | `/tickets/{ticket_id}/assign` | 分派 | `aftersales.ticket.assign` |
| POST | `/tickets/{ticket_id}/attachments` | 上傳附件（multipart，單檔上限由系統設定） | `aftersales.ticket.reply` |
| POST | `/tickets/{ticket_id}/close` | 結案 | `aftersales.ticket.close` |
| GET | `/tickets/{ticket_id}/events` | 狀態歷程（游標分頁） | `aftersales.ticket.view` |
| GET | `/tickets/{ticket_id}/messages` | 訊息（顧客對話與內部備註以 visibility 區分；游標分頁） | `aftersales.ticket.view` |
| POST | `/tickets/{ticket_id}/messages` | 留言（public 回覆顧客、internal 內部備註） | `aftersales.ticket.reply` |
| POST | `/tickets/{ticket_id}/reject` | 駁回退換貨（要寫理由） | `aftersales.ticket.approve` |
| POST | `/tickets/{ticket_id}/request-info` | 轉「待顧客回覆」 | `aftersales.ticket.edit` |
| GET | `/warehouses` | 倉庫（只列你範圍內的） | `inventory.stock.view` |
