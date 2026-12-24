---
summary: 分層、各 app 負責什麼、註冊表、service 慣例、事件、稽核與系統檢查
kind: explanation
status: stable
updated: 2026-12-19
audience: developer
---

# 架構說明

這份文件說明程式怎麼分層、每個 app 負責什麼、平台提供哪些「註冊表」讓業務模組掛上去，以及寫入動作、事件、稽核、入口與系統檢查的慣例。權限細節見 [permissions.md](permissions.md)，平台功能見 [platform.md](platform.md)，畫面寫法見 [frontend.md](frontend.md)。

## 分層

所有程式碼都在 `backoffice/` 底下，分成五層，只能往下 import：

```mermaid
flowchart TB
  interfaces["interfaces<br>web/portal、web/console、web/superadmin、web/shared、api"]
  integration["integration<br>flows、crm、reporting、demo"]
  domain["domain<br>aftersales、orders、inventory、pricing、catalog、customers"]
  platform["platform<br>tasks、notifications、sysconfig、dataio、ai"]
  foundation["foundation<br>accounts、core"]
  interfaces --> integration --> domain --> platform --> foundation
```

規則寫在 `pyproject.toml` 的 `[tool.importlinter]`，CI 用 `uv run lint-imports` 檢查。目前的契約如下（名稱照抄設定檔）：

| 契約名稱 | 類型 | 內容 |
| --- | --- | --- |
| 分層：foundation → platform → domain → integration → interfaces 只能往下依賴 | `layers` | `backoffice.interfaces` > `backoffice.integration` > `backoffice.domain` > `backoffice.platform` > `backoffice.foundation` |
| 三個入口互不 import | `independence` | `web.portal`、`web.console`、`web.superadmin` |
| foundation 內：core 不依賴 accounts | `layers` | `foundation.accounts` > `foundation.core` |
| domain 內：主檔 → 訂單 → 售後，只能往下依賴 | `layers` | `aftersales` > `orders` > `catalog \| customers` |
| domain 內：庫存只認得主檔 | `layers` | `inventory` > `catalog \| customers` |
| domain 內：定價只認得主檔 | `layers` | `pricing` > `catalog \| customers` |
| 定價和訂單、售後、庫存互不 import | `independence` | `pricing`、`orders`、`inventory` |
| 庫存和訂單、售後互不 import | `forbidden` | `inventory` 不能 import `orders`、`aftersales` |
| 訂單和售後不 import 庫存 | `forbidden` | `orders`、`aftersales` 不能 import `inventory` |
| 畫面與 API 互不 import | `independence` | `interfaces.web`、`interfaces.api` |
| 只有 interfaces.api 可以 import DRF | `forbidden` | 其他層不能 import `rest_framework`、`drf_spectacular`、`django_filters` |
| 只有 interfaces 可以 import 網頁層套件（cotton） | `forbidden` | foundation、platform、domain、integration 不能 import `django_cotton` |

`include_external_packages = true` 讓最後兩條能檢查外部套件。

## 每個 app 做什麼

`config/settings/base.py` 的 `INSTALLED_APPS` 依分層順序列出。

### foundation

| app | 內容 |
| --- | --- |
| `foundation/core` | 基底 model（`UUIDModel`、`TimeStampedModel`、`SoftDeleteModel`）、`AuditLog` 與 `audit.record()`、`Sequence` 與 `ids.next_number()`（例如 `T-20261219-0001`）、`ids.uuid7()`、事件匯流排 `events.py`、註冊表 `registry.py`、資源目錄 `catalog.py`、system checks `checks.py`、請求脈絡 `context.py` 與 `RequestContextMiddleware`、個資遮罩 `pii.py`、共用例外 `exceptions.py`（`DomainError`、`InvalidTransition`、`StaleVersion`） |
| `foundation/accounts` | `User`（`kind` 為 customer／staff／superadmin）、`Department`（以 `path` 表示部門樹）、`Role`、`Permission`（權限碼的資料庫鏡像）、`PersonalAccessToken`；有效權限計算 `permissions.py`、資料範圍 `scoping.py`、view 權限宣告 `access.py`、三入口 `realms.py` 與 `RealmSessionMiddleware`；管理指令 `permissions_lock`、`sync_registry` |

### platform

| app | 內容 |
| --- | --- |
| `platform/tasks` | 任務中心：`TaskRun`、Celery 基底 `TrackedTask`、`services.submit()`、週期任務 `schedule.periodic()` 與 `SettingsScheduler` |
| `platform/notifications` | 站內通知 `Notification`、個人偏好 `NotificationPreference`、`services.notify()`、`EmailChannel` |
| `platform/sysconfig` | 系統設定 `Setting`、`services.get()`／`set_many()`、功能開關 `FEATURES` 與 `feature_enabled()` |
| `platform/dataio` | 報表註冊表 `reports.py`、匯入格式註冊表 `imports.py`、`ImportJob`、匯出與匯入的背景任務 |
| `platform/ai` | AI 閘道 `gateway.py`、`LLMClient` 介面與 `FakeLLMClient`、pydantic schema、呼叫紀錄 `AICall` |

### domain

| app | 內容 |
| --- | --- |
| `domain/catalog` | 商品分類、`Product`、`SKU`（都是軟刪除），成本欄位權限 |
| `domain/customers` | `Customer`（軟刪除）、個資遮罩與 `reveal_pii()` |
| `domain/orders` | 訂單、出貨、退款、換貨出貨單 |
| `domain/inventory` | 倉庫、`StockLevel`、`StockMovement` 流水帳、進貨單、盤點、退貨入庫單 |
| `domain/pricing` | 價格規則、核准、報價試算 |
| `domain/aftersales` | 售後工單、訊息、AI 建議與審核紀錄、SLA；`tasks.py` 有 AI 分類與逾時檢查 |

每個 domain app 的結構相同：`models.py`、`registry.py`、`selectors.py`（讀）、`services/`（寫），有背景工作的再加 `tasks.py`。

### integration

| app | 內容 |
| --- | --- |
| `integration/flows` | 跨模組流程。`handlers.py` 訂閱事件後分別呼叫售後、庫存、訂單的 service；`services.py` 有要在同一個交易裡完成的 `ship_order()`、`place_order()`、`quote_with_stock()`；`ProcessedEvent` 記錄已處理的事件 |
| `integration/crm` | 客戶關係：從訂單算 RFM 分數交給客戶模組分群（`rfm.py`）、每晚重算的任務（`tasks.py`）、組客戶 360 頁跨模組資料的 `overview.build()`。自己不存資料 |
| `integration/reporting` | 報表（`reports.py`，用 `@report` 宣告）與匯入格式（`imports.py`，用 `@import_format` 宣告），因為要跨模組查資料、呼叫各模組 service |
| `integration/demo` | 示範組織與帳號（`org.py`）、示範資料、`seed_demo` 指令、示範站每日重置任務 |

### interfaces

| 位置 | 內容 |
| --- | --- |
| `interfaces/web/portal` | 前台（顧客）：我的訂單、申請售後、我的工單 |
| `interfaces/web/console` | 後台（員工）：`pages/<模組>/urls.py` 由 `discovery.page_urlpatterns()` 自動掛上 |
| `interfaces/web/superadmin` | 超級管理員：權限矩陣、稽核、系統設定、功能開關、示範資料 |
| `interfaces/web/shared` | 三個入口共用：登入與 handoff、個人資料、通知、`htmx.py`、`menu.py`、`middleware.py`、模板標籤 |
| `interfaces/api` | DRF REST API（`/api/v1/`），`v1/` 每個模組一個檔，`checks.py` 檢查端點權限宣告 |

## 註冊表

業務 app 不改平台程式，只在自己的 `registry.py` 宣告。`backoffice/foundation/core/apps.py` 的 `RegistryAppConfig.ready()` 會在啟動時 import 同層的 `registry.py`。

`backoffice/foundation/core/registry.py` 提供四種宣告：

| 函式 | 資料結構 | 用途 |
| --- | --- | --- |
| `permission(code, name, *, identity, sensitive, description, module)` | `PermissionDef` | 權限碼。格式要符合 `PERM_CODE_RE`（「分類.功能.動作」），`identity` 只能是 `PORTAL`、`CONSOLE`、`SUPERADMIN`，重複宣告不同內容會丟 `RegistryError` |
| `setting(key, label, *, type, default, group, help, choices, min_value, max_value, module)` | `SettingDef` | 系統設定。`type` 是 `str`、`int`、`bool`、`decimal`、`choice`、`text` 之一，`choice` 一定要給 `choices` |
| `notification_type(key, label, *, default_channels, audiences, module)` | `NotificationTypeDef` | 通知類型。`audiences` 決定哪些身分會收到，個人偏好頁只列自己會收到的 |
| `scope_rule(model_label, *, department_field, owner_field)` | `ScopeRule` | 資料範圍規則：哪個欄位是負責部門，或哪個欄位是擁有者 |

同一個檔案也定義了 `MenuItem`（宣告在 view 上，見 [frontend.md](frontend.md)）、`MENU_GROUP_ORDER`、身分常數 `IDENTITIES`，以及 view 的特殊權限值 `PUBLIC`、`LOGIN`。

`module=__name__` 只用來填 `app_label`；有些平台的 `registry.py`（例如 `accounts`、`sysconfig`、`tasks`）沒有帶。

各 `registry.py` 宣告的內容：

| 檔案 | 權限碼 | 設定 | 通知類型 | 範圍規則 |
| --- | --- | --- | --- | --- |
| `foundation/accounts/registry.py` | 4 | | `accounts.role_changed` | `accounts.user`（部門） |
| `platform/tasks/registry.py` | 1 | `tasks.result_retention_days`、`tasks.purge_hour` | `tasks.finished`、`tasks.failed` | `tasks.taskrun`（部門） |
| `platform/notifications/registry.py` | | `notifications.email_enabled` | `system.announcement` | `notifications.notification`（擁有者 `recipient`） |
| `platform/sysconfig/registry.py` | 2 | `general.*`、`appearance.default_theme`、`features.*` | | |
| `platform/dataio/registry.py` | 3 | `dataio.import_max_rows` | | `dataio.importjob`（擁有者 `uploaded_by`） |
| `platform/ai/registry.py` | 2 | `ai.enabled`、`ai.provider`、`ai.daily_cost_cap_usd`、`ai.min_confidence` | `ai.budget_exceeded` | |
| `domain/catalog/registry.py` | 5 | | | |
| `domain/customers/registry.py` | 7 | `customers.rfm_hour`、`customers.rfm_window_days`、`customers.rfm_keep_runs`、`customers.tier_upgrade_hour` | `customers.tier_upgraded` | |
| `domain/orders/registry.py` | 5 | | | |
| `domain/inventory/registry.py` | 10 | `inventory.low_stock_hour`、`inventory.reorder_cover_days`、`inventory.adjust_limit` | 4 種 | `inventory.stocklevel` 等 5 個走 `warehouse__department`，`inventory.warehouse` 走 `department` |
| `domain/pricing/registry.py` | 4 | `pricing.approval_percent`、`pricing.shipping_fee`、`pricing.free_shipping_over` | `pricing.rule_approval`、`pricing.rule_decided` | |
| `domain/aftersales/registry.py` | 8 | SLA 每個急迫度兩個、`aftersales.approval_threshold` 等 | 6 種 | `aftersales.ticket`（部門） |
| `integration/demo/registry.py` | | `demo.reset_hour` | | |
| `interfaces/api/registry.py` | | `api.rate_anon`、`api.rate_user`、`api.rate_write`、`api.rate_heavy`、`api.token_max_days` | | |

平台另外有兩份不在 `core/registry.py` 的註冊表：報表（`platform/dataio/reports.py` 的 `@report`）與匯入格式（`platform/dataio/imports.py` 的 `@import_format`），週期任務也有自己的 `platform/tasks/schedule.py` 的 `@periodic`。這三份見 [platform.md](platform.md)。

`tests/blankapp` 是驗收用的空白業務 app，只有 `registry.py` 和 `pages/`，用來證明只靠註冊就能掛上選單、權限與設定。

## 讀寫分離與 service 慣例

- **讀**：一律經過 selectors，selectors 回傳前呼叫 `scoped(user, queryset, code)`。例如 `domain/aftersales/selectors.py` 的 `tickets_for()` 與 `get_for()`，不在範圍內就是不存在。
- **寫**：一律在 service 層。畫面、API、前台都只呼叫 service，所以同一個人從哪裡做結果都一樣。

service 函式的寫法（以 `domain/aftersales/services/__init__.py` 和 `foundation/accounts/services/users.py` 為例）：

1. 用 `@transaction.atomic` 包住。
2. 開頭呼叫 `authorize(actor, code, obj)`：沒碼丟 `MissingPermission`（403），物件不在範圍內丟 `Http404`。
3. 要鎖的資料用 `select_for_update()`；有版本號的 model（例如 `Ticket.version`）每次寫入加一，`expected_version` 不符丟 `StaleVersion`（API 回 412）。
4. 狀態不允許轉換丟 `InvalidTransition`（409），其他業務規則丟 `DomainError`（422）。
5. 用 `audit.record()` 寫稽核。
6. 需要通知其他模組時 `events.publish()`。

`authorize()`、`scoped()` 的細節與 403／404 的判斷見 [permissions.md](permissions.md)。

## 事件

`backoffice/foundation/core/events.py` 是同步的事件匯流排：

- `subscribe(event)` 是裝飾器，把 handler 登記到事件名稱。
- `publish(event, **payload)` 用 `transaction.on_commit` 在交易提交後才派送；單一 handler 失敗只寫 log，不影響其他 handler。
- handler 要冪等，耗時的工作自己丟 Celery。

目前程式裡發出的事件：

| 事件 | 發出處 | 訂閱者 |
| --- | --- | --- |
| `accounts.user_created` | `accounts/services/users.py` | 無 |
| `accounts.permissions_changed` | `accounts/services/users.py`、`accounts/services/roles.py` | `notifications/handlers.py` 轉成 `accounts.role_changed` 通知 |
| `order.<狀態>`、`order.paid` | `domain/orders/services` | 無 |
| `ticket.created` | `domain/aftersales/services` | `domain/aftersales/tasks.py` 送出 AI 分類任務 |
| `ticket.<類型>_<狀態>`（例如 `ticket.return_approved`、`ticket.exchange_approved`） | `domain/aftersales/services` | `integration/flows/handlers.py` |
| `ticket.closed` | `domain/aftersales/services` | `integration/flows/handlers.py` |
| `return_receipt.inspected` | `domain/inventory/services` | `integration/flows/handlers.py` |

`integration/flows/handlers.py` 的 `once(event_name, id_field)` 裝飾器會在登記 handler 的同時加上冪等保護：以「事件名稱:對象 id」當主鍵寫一列 `ProcessedEvent`，處理與記錄在同一個交易裡；已經有這一列就跳過，同時處理撞到 `IntegrityError` 也跳過。

## 稽核與軟刪除

`AuditLog`（`foundation/core/models.py`）記錄操作者、分類 `category`、動作 `action`、對象類型與編號、`changes`、`reason`，以及從 `context.current()` 取得的來源 `channel`（web、api、system）、`ip`、`request_id`。`RequestContextMiddleware` 會依路徑是否以 `/api/` 開頭決定 channel，並在回應加上 `X-Request-ID`。

`foundation/core/audit.py` 的工具：

- `snapshot(obj, fields)`：取欄位值（外鍵存 id、時間存 ISO 字串）。
- `diff(before, after)`：只列有變的欄位，格式是 `{欄位: [前值, 後值]}`。
- `record(actor, action, target, *, changes, category, reason, target_repr)`：寫一筆。`actor` 沒有 pk 時記為「系統」。

慣用寫法（`foundation/accounts/services/users.py`）：

```python
before = audit.snapshot(user, AUDITED)
...
changes = audit.diff(before, audit.snapshot(user, AUDITED))
```

軟刪除：`SoftDeleteModel` 有 `deleted_at`、`deleted_by`。預設 manager `objects` 是 `AliveManager`，濾掉已刪除；`all_objects` 看得到全部，`SoftDeleteQuerySet` 另有 `alive()`、`dead()`。`foundation/core/softdelete.py` 的 `soft_delete(actor, obj, reason=)` 與 `restore(actor, obj)` 都會寫稽核。目前繼承 `SoftDeleteModel` 的是 `catalog.Product`、`catalog.SKU`、`customers.Customer`；檢查唯一值時要用 `all_objects`（例如 `catalog/services` 建商品時用 `Product.all_objects.filter(code=code)`）。

## 三個入口與 session

`backoffice/foundation/accounts/realms.py` 定義三個 `Realm`：

| key | 網址前綴 | 首頁 | 登入頁 | session cookie | 帳號 `kind` |
| --- | --- | --- | --- | --- | --- |
| `portal` | `/` | `/me/` | `/accounts/login/` | `bo_portal_sid` | `customer` |
| `console` | `/console/` | `/console/` | `/console/login/` | `bo_console_sid` | `staff` |
| `superadmin` | `/superadmin/` | `/superadmin/` | `/superadmin/login/` | `bo_superadmin_sid` | `superadmin` |

`realm_for_path()` 依路徑決定入口：`/superadmin/` 是超管，`/api/v1/portal/` 是前台（前台 API 用顧客的 session），其他 `/console/` 與 `/api/` 是後台，剩下都是前台。

`RealmSessionMiddleware`（`accounts/middleware.py`）繼承 Django 的 `SessionMiddleware`，在 `process_request` 設 `request.realm`，並只讀寫該入口自己的 cookie，所以前台登入的顧客 session 帶不到後台。

`access.check_access()` 另外檢查 `user.identity != request.realm.key` 時丟 `WrongIdentity`。

共用登入頁（`interfaces/web/shared/auth_views.py`）：帳號屬於目前入口就直接 `login()`；屬於別的入口時，`_complete_login()` 不建立目前入口的 session，而是把一次性 nonce 放進 cache（`HANDOFF_TTL = 60` 秒），簽一張 `signing.dumps(..., salt=HANDOFF_SALT)` 的票，轉到目標入口的 `auth/handoff/`（前台是 `/accounts/handoff/`）。`HandoffView` 驗簽、比對並刪除 nonce（只能用一次），再由目標入口自己建立 session。

## 資源目錄

`backoffice/foundation/core/catalog.py` 在啟動後走訪整份 URL 設定，收集兩種資源：

- `pages()` 回傳 `PageResource`：入口（由 URL namespace `portal`、`console`、`superadmin` 判斷）、路徑、`url_name`、view 路徑、`required_perm`、`menu`、`feature`。只收 `settings.BACKOFFICE_VIEW_MODULES` 裡的 view，API 的 view 不算。
- `api_endpoints()` 回傳 `ApiEndpoint`：方法、路徑、action、`required_perm`、`audience`（`staff` 或 `portal`）、`feature`。ViewSet 的 `required_perms` 寫「action → 權限碼」。

讀這份目錄的地方：

- `pages_for_perm(code)`：權限矩陣的「這個碼開啟哪些頁面」。
- `resources_by_perm()`：`permissions.lock` 的內容（見 [permissions.md](permissions.md)）。
- `shared/menu.py`：選單。
- `group_by_menu(items)` 與 `menu_of_perm(code)`：把權限碼依左側選單分組，給「我的權限」、後台角色頁和權限矩陣共用。對應順序是：碼直接開啟的選單頁 → 碼開啟的頁面所在的同一組網址（`console:reports:*` 屬於報表中心）→ 同一功能（碼的前兩段）其他碼的選單 → 網址就叫這個大類的選單（`tasks` → 任務中心）→ 同大類的選單群組 → 「其他」；前台的碼另成「顧客前台」組。選單項目有重疊的併成一列。
- `superadmin/views.py` 的功能開關頁：每個開關控制幾個頁面與幾支 API。
- system checks。

兩個函式都用 `functools.cache`，測試裡改 URL 後要呼叫 `clear_cache()`。

## 系統檢查

Django system check 都註冊在 `checks.Tags.security` 和 `"backoffice"` 標籤下，`manage.py check` 會跑，超管系統總覽頁也會用 `checks.run_checks(tags=["backoffice"])` 顯示。

`backoffice/foundation/core/checks.py`：

| id | 檢查 |
| --- | --- |
| `backoffice.E001` | 頁面沒宣告 `required_perm`（公開頁要明寫 `PUBLIC`，只需登入寫 `LOGIN`） |
| `backoffice.E002` | 宣告了沒有註冊的權限碼 |
| `backoffice.E003` | 頁面的入口和權限碼的身分不同（例如前台頁用了後台的碼） |
| `backoffice.E004` | `ENVIRONMENT == "prod"` 卻開著 `DEMO_MODE` |

`backoffice/interfaces/api/checks.py`（由 `interfaces/api/apps.py` 的 `ready()` 載入）：

| id | 檢查 |
| --- | --- |
| `backoffice.E010` | API 端點沒宣告權限碼 |
| `backoffice.E011` | API 宣告了沒有註冊的權限碼 |
| `backoffice.E012` | 前台 API（`audience = "portal"`）沒用前台的碼，或後台 API 沒用後台的碼 |

權限矩陣頁也會把 `backoffice.E001` 列成「沒宣告權限碼的頁面」。

## 新增一個業務模組

1. 在 `backoffice/domain/<模組>/` 建 app，`apps.py` 繼承 `RegistryAppConfig`，加進 `INSTALLED_APPS`。
2. 在 `registry.py` 宣告權限碼、設定、通知類型、範圍規則。
3. 讀的函式放 `selectors.py` 並套 `scoped()`；寫的函式放 `services/`，開頭 `authorize()`。
4. 在 `pyproject.toml` 補上 import-linter 契約。
5. 畫面寫在 `backoffice/interfaces/web/console/pages/<模組>/urls.py`（`PREFIX`、`app_name`、`urlpatterns`），view 宣告 `required_perm` 與 `menu`。
6. 執行 `uv run python manage.py permissions_lock` 更新快照。
