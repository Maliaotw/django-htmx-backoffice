---
summary: 權限碼、身分、角色與部門範圍、403 和 404 怎麼判斷、全部權限碼對照
kind: explanation
status: stable
updated: 2026-12-22
audience: developer
---

# 權限設計

權限只有一套：程式宣告權限碼，角色勾選權限碼，畫面、選單、API、資料範圍都讀同一份。這份文件說明命名、身分、角色與部門範圍、檢查函式的行為、欄位層級權限、`permissions.lock`、超管權限矩陣、API 權杖，最後列出所有權限碼與示範角色。

## 權限碼命名

格式是「分類.功能.動作」，由 `backoffice/foundation/core/registry.py` 的 `PERM_CODE_RE` 檢查：

```python
PERM_CODE_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
```

例如 `aftersales.ticket.approve`、`inventory.stock.adjust`。`PermissionDef` 提供 `category`、`feature`、`action` 三個屬性拆出這三段，權限矩陣用「分類 › 功能」分組。

宣告方式（`backoffice/domain/aftersales/registry.py`）：

```python
r.permission("aftersales.ticket.approve", "核准或駁回退換貨", sensitive=True, module=M)
r.permission("portal.ticket.create", "申請售後與回覆客服", identity=r.PORTAL, module=M)
```

權限碼只能由程式宣告。`Permission` model 是資料庫鏡像：`migrate` 之後 `post_migrate` 會呼叫 `services/registry_sync.py` 的 `sync_permissions()`，新增或更新碼；程式拿掉的碼標成 `deprecated=True`，不會留下孤兒權限。也可以手動跑 `manage.py sync_registry`。

## 身分

一個帳號只屬於一種身分，一個權限碼也只屬於一種身分（`registry.IDENTITIES`）：

| 身分常數 | 值 | 帳號 `User.kind` | 入口 |
| --- | --- | --- | --- |
| `PORTAL` | `portal` | `customer` | 前台 |
| `CONSOLE` | `console` | `staff` | 後台 |
| `SUPERADMIN` | `superadmin` | `superadmin` | 超級管理員 |

`User.identity` 依 `kind` 換算。`Role.identity` 只能是 `portal` 或 `console`，所以超管碼放不進任何角色；`services/roles.py` 的 `_validate()` 也擋下「碼的身分和角色的身分不同」。

超級管理員不吃一般 RBAC：`permissions._compute()` 對超管直接回傳所有 `identity=superadmin` 且未停用的碼，範圍都是 `all`。也因此超管沒有任何後台碼，進不了後台頁面。

view 的兩個特殊值：`PUBLIC`（不需登入）與 `LOGIN`（只需登入這個入口），都要明寫，system check 才放行。

## 登入防暴力破解

`foundation/accounts/services/login_guard.py`，計數放 cache（正式環境是 Redis），登入頁的 `LoginView` 呼叫：

| 層 | 計什麼 | 門檻 | 鎖多久 | 擋什麼 |
| --- | --- | --- | --- | --- |
| 帳號 | 同一個 Email 的嘗試次數，不分 IP；成功就歸零 | 15 分鐘內 5 次 | 1 分鐘，24 小時內第二次 5 分鐘、第三次起 15 分鐘 | 輪換 IP 猜同一個人的密碼 |
| IP | 同一個 IP 的失敗次數，不分帳號 | 15 分鐘內 20 次 | 15 分鐘 | 拿外洩的密碼一個個帳號試（撞庫） |

- 帳號層在比對密碼**之前**就用 `cache.incr()` 原子地加一次。先讀次數、比對完再寫回的話，同時送 10 個猜測時大家讀到的都是 0，
  10 個都會拿去比對（`test_concurrent_guesses_cannot_slip_past_the_limit` 重現過）；先遞增就只有 5 個。
- 帳號層用短鎖、逐次加長，不用一鎖半天：攻擊者故意輸錯就能讓真正的使用者整天進不來。
- IP 層只算失敗，公司共用同一個出口 IP 的正常登入不會被算進去。IP 取法見 `foundation/core/net.py` 的 `client_ip()`：
  只相信自己的代理加上的那段 `X-Forwarded-For`，用戶端偽造的不算；平台加在最右邊的內網位址（Render 的 10.x）會先跳過。
- 被鎖時回 429，訊息一律是「嘗試太多次，請稍後再試」，不透露帳號存不存在。
- 登入成功、失敗、鎖定都寫稽核（分類 `login`，超管稽核頁可以篩「登入」），不記密碼。示範站的一鍵登入不走這裡。

## 忘記密碼

`foundation/accounts/services/password_reset.py`，畫面在 `/accounts/password-reset/`（三個入口的登入頁都有「忘記密碼？」連結）。

- 重設連結用 Django 的 `PasswordResetTokenGenerator`：token 是用使用者目前的密碼雜湊、最後登入時間和產生時間算出的 HMAC，
  **不存資料庫**。密碼一改（包括用這條連結改）或之後登入過，舊連結就失效；有效期 `PASSWORD_RESET_TIMEOUT` 是 30 分鐘。
- 申請時不論 Email 有沒有註冊都回同一句話，不能拿來查帳號。
- 限流：同一個 Email 一小時最多寄 3 封，超過就不寄但回應一樣；同一個 IP 一小時 10 次，超過回 429。計數同樣用 `cache.incr()`。
- 設定新密碼要過 `AUTH_PASSWORD_VALIDATORS`。成功後：密碼雜湊改變，其他裝置的 session 自動失效，裝置清單也全部結束；
  後台人員可以勾「同時撤銷這個帳號所有 API 權杖」（預設勾）；清掉登入鎖定；稽核記「密碼.申請重設」「密碼.重設」（分類 `login`）。
- 信用 `MAILERS["default"]`（環境變數 `EMAIL_BACKEND`）寄出。示範站不接寄信服務：**示範帳號**申請時，連結直接顯示在畫面上，
  不寄信；其他帳號照常交給 backend（示範站是印在主控台）。正式環境 `DEMO_MODE` 關掉，畫面上永遠不會出現連結。
- 取捨：帳號存在時多了寄信的時間，回應時間可能透露帳號存不存在；要更嚴可以改成丟給 Celery 背景寄。

## 登入裝置與閒置逾時

`foundation/accounts/services/devices.py` 和 `DeviceSessionMiddleware`（放在 `AuthenticationMiddleware` 後面）。

- 每次登入（`user_logged_in` 訊號）建一列 `LoginSession`：入口、瀏覽器、IP、登入與最後活動時間。session 裡只放這一列的 id；
  session key 本身才是秘密，不存進資料庫。
- 個人資料頁的「登入中的裝置」列出還在用的裝置，可以登出單一裝置或「登出其他所有裝置」，都寫稽核（分類 `login`）。
- 中介層每個請求檢查自己這台裝置還在不在：先看 Redis 的 `bo:dev:<id>`（5 分鐘），沒有才查資料庫；被結束就當場登出。
  撤銷以資料庫為準，Redis 清掉也不會讓被踢掉的裝置復活。
- 閒置逾時 `SESSION_IDLE_TIMEOUT`：後台 8 小時、超管 1 小時，前台不限（只看 session 本身的 2 週有效期）。
  最後活動時間每 5 分鐘才寫一次 session 和資料庫，不讓每個請求都寫。
- 修改密碼時，Django 會讓其他 session 失效（密碼雜湊變了）；這裡同時把其他裝置標成「密碼變更」結束，清單才不會留著假的裝置。
- 這個功能上線前就登入的 session 沒有裝置 id，第一次經過中介層時補建一列。
- 取捨：每個已登入的請求多一次 Redis 讀取。不用「存 session key、直接刪 session」的做法，是因為那等於在資料庫多存一份可以直接登入的憑證。

## 雙重驗證（TOTP）

`foundation/accounts/services/two_factor.py`，用 `pyotp` 算碼、`segno` 畫 QR code、`cryptography` 的 Fernet 加密密鑰。

- 啟用（個人資料頁「雙重驗證」）：產生密鑰並顯示 QR code → 輸入一次正確的 6 位數才算啟用 → 顯示 10 組備援碼，只顯示這一次。
- 密鑰要能還原（伺服器自己要算碼），所以不能只存雜湊：用 Fernet 加密存，金鑰是環境變數 `TWO_FACTOR_KEY`，
  沒設就由 `SECRET_KEY` 導出（換 `SECRET_KEY` 會讓已啟用的雙重驗證失效，正式環境建議另外設）。備援碼只存 SHA-256。
- 登入：密碼對了先發一張 5 分鐘的挑戰（Redis），再輸入驗證碼或備援碼才建立 session。同一張挑戰錯 5 次作廢，要重打密碼；
  帳號層的登入嘗試計數也照算，所以不能無限換挑戰猜碼。
- 擋重放：容許前後各一個 30 秒時間窗的誤差，用過的時間窗記在 `last_used_step`，同一個碼不能用第二次。
  比對和寫入在 `select_for_update` 鎖住的交易裡，兩個請求同時拿同一個碼也只成功一個。備援碼用一組少一組。
- 停用要輸入密碼。啟用、停用、使用備援碼、驗證碼錯誤都寫稽核（分類 `login`）。
- 強制啟用：`TWO_FACTOR_REQUIRED` 列出的入口（例如 `superadmin`），沒啟用的人登入後只能進個人資料頁和登出。
  **示範站（`DEMO_MODE`）一律不強制**，一鍵登入也不走密碼和驗證碼，訪客不會被擋住；每日重置會清掉訪客幫示範帳號開的雙重驗證。
- 為什麼不用簡訊：有 SIM 卡被盜轉的風險，也要花錢。
## 個資欄位加密

手機和地址在資料庫裡存密文（`Customer.phone`、`Customer.address`、`Order.recipient_phone`、`Order.shipping_address`）；Webhook 的簽章密鑰（`WebhookEndpoint.secret`）也是。
資料庫備份外流、或有人直接連資料庫，看到的都是 `fe1:gAAAA…`。

- **只加密指定的欄位**：在 model 上把欄位宣告成 `EncryptedCharField`（`foundation/core/fields.py`），就這樣標記。
  寫入資料庫前加密（`get_prep_value`）、讀出時解密（`from_db_value`），view、service、序列化器拿到的都是明文，不用改。
  `crypto.encrypted_fields()` 從所有 model 找出加密欄位，金鑰輪替和測試都依這份清單；新增加密欄位時 `test_field_encryption.py` 的清單要一起改。
- **演算法**：Fernet（AES-128-CBC 加 HMAC-SHA256，每次加密有隨機 IV），同一支手機每次的密文都不同，看不出兩位客戶手機一樣。
  `fe1:` 前綴分得出密文和加密上線前留下的明文：舊明文照樣讀得出來，遷移或輪替時補加密。
- **不能直接查**：密文不能比對也不能模糊搜尋，對加密欄位下 `filter(phone=...)`、`phone__icontains` 會直接丟 `FieldError`，
  只允許 `isnull` 和「等於空字串」（有沒有填）。要用手機找人時查 `phone_hash`：手機只留數字後的 HMAC-SHA256（blind index），
  存檔時自動算（`bulk_create` 也會）。後台客戶列表輸入完整手機（至少 8 個數字）就用它比對，取代原本的模糊搜尋；手機末三碼這種部分搜尋做不到，這是加密的代價。
- **金鑰**：`FIELD_ENCRYPTION_KEYS`（逗號分隔）第一把加密、每一把都能解密（`MultiFernet`）。雜湊金鑰 `FIELD_HASH_KEY` 另外一把：
  拿到雜湊金鑰的人只能確認「某支手機在不在」，解不開地址。兩個都沒設時由 `SECRET_KEY` 導出（本機、示範站），
  正式環境沒設會被 system check（`backoffice.E014`、`E015`）擋下。
- **輪替**：新金鑰放第一位部署 → `manage.py rotate_field_keys` 分批（每批 500 列）重新加密 → `--check` 顯示 0 → 拿掉舊金鑰。
  從預設金鑰搬到正式金鑰時設 `新金鑰,@secret_key`（`@secret_key` 代表 `SECRET_KEY` 導出的那把）。換雜湊金鑰後跑 `--rehash`。
- **遷移**：`customers 0003`、`orders 0004` 先把欄位改成 text（密文比明文長），再用原始 SQL 分批加密既有資料、算好 `phone_hash`；
  反向遷移會解密回明文。遮罩和「顯示全文要權限、寫稽核」的規則不變，加密管的是資料庫這一層，遮罩管的是畫面這一層。
- **沒做的**：Email 不加密（登入、通知要用它查人），姓名不加密（列表要能搜尋、排序）；沒有接 KMS（金鑰放環境變數，正式環境可以換成 KMS 的資料金鑰）。

## 角色與部門範圍

`Role` 有三種資料範圍（`Role.Scope`）：

| 值 | 名稱 | `scoped()` 的條件 |
| --- | --- | --- |
| `own_dept` | 只看本部門 | `{department_field}: user.department_id` |
| `dept_tree` | 本部門與下層 | `{department_field}__path__startswith: user.department.path` |
| `all` | 全部 | 不過濾 |

`Department.path` 是從根到自己的代碼串（例如 `/hq/cs/cs-1/`），在 `save()` 時由上層的 path 算出。

有效權限（`backoffice/foundation/accounts/permissions.py`）：

- `_compute(user)` 回傳 `{權限碼: 最寬的範圍}`。同一個碼出現在多個角色時，用 `SCOPE_RANK` 取最寬的。只算身分和使用者相同的角色與碼，停用的帳號回空。
- `grants(user)` 先看 request 內的 `_bo_grants`，再看 cache（鍵是 `bo:perms:<user_id>`，`CACHE_TTL` 一小時），最後才計算。
- `invalidate(user_ids)` 清快取。`accounts/signals.py` 在使用者的角色變更、角色的權限碼變更、`User` 或 `Role` 儲存時自動呼叫。
- `has_perm(user, code)`、`scope_for(user, code)`、`effective_codes(user)` 都讀 `grants()`。

## `scoped()` 與 `authorize()`

`backoffice/foundation/accounts/scoping.py` 的 `scoped(user, queryset, code)`：

1. 找 `queryset.model` 的 `ScopeRule`，沒有規則就原樣回傳。
2. 使用者沒登入回 `queryset.none()`。
3. 規則有 `owner_field`：只留 `owner_field == user` 的資料（例如通知的 `recipient`、匯入的 `uploaded_by`）。
4. 規則有 `department_field`：超管回全部；否則用 `scope_for(user, code)` 取範圍，`all` 回全部；使用者沒有部門或沒有這個碼就回 `none()`；其他依上表過濾。

範圍規則都宣告在各 app 的 `registry.py`：`accounts.user`、`aftersales.ticket`、`tasks.taskrun`、`inventory.warehouse` 用 `department`；`inventory.stocklevel`、`inventory.stockmovement`、`inventory.purchaseorder`、`inventory.stockcount`、`inventory.returnreceipt` 用 `warehouse__department`；`notifications.notification` 用 `recipient`，`dataio.importjob` 用 `uploaded_by`。沒有宣告規則的 model（例如訂單、客戶、商品）不做部門過濾。

`authorize(user, code, obj=None)` 是寫入前唯一的檢查：

```python
def authorize(user, code: str, obj=None) -> None:
    """沒碼 → 403（MissingPermission）；示範站唯讀的碼 → 403（DemoReadOnly）；
    有碼但物件不在範圍內 → 404，不讓人猜出它存在。"""
    if not has_perm(user, code):
        raise MissingPermission(code)
    if code in DEMO_READONLY_CODES and demo_readonly():
        raise DemoReadOnly(code)
    if obj is not None:
        from .scoping import scoped

        model = type(obj)
        if not scoped(user, model._default_manager.filter(pk=obj.pk), code).exists():
            raise Http404
```

所以：

- **沒有碼 → 403**。`MissingPermission` 帶 `code`，畫面的 403 頁（`HtmxErrorMiddleware`）與 API 的 problem+json（`missing_permission` 欄位）都會寫出缺哪個碼。
- **示範站唯讀 → 403**。`DEMO_READONLY` 開著時，改全站設定的四個碼（`DEMO_READONLY_CODES`：系統設定、角色、人員、Webhook 端點）一律擋下，
  有碼也一樣；畫面跳說明 Toast，API 回 `demo_read_only`。擋在 `authorize()` 而不是各個 view，所以畫面、API、批次動作一次擋住。
- **有碼但不在範圍 → 404**。讀取也一樣：selectors 經過 `scoped()`，範圍外的資料查不到，view 用 `get_object_or_404` 或 `.get()` 就是 404。

一個動作可以連續呼叫多次 `authorize()`。例如 `integration/flows/services.py` 的 `ship_order()` 先檢查 `orders.order.ship`，再用 `authorize(actor, "inventory.stock.view", warehouse)` 確認出貨倉在自己的範圍內。

view 層的入口檢查在 `accounts/access.py` 的 `check_access()`：沒登入轉登入頁（htmx 請求回 401 加 `HX-Redirect`），身分和入口不同丟 `WrongIdentity`，缺碼丟 `MissingPermission`。class view 用 `RequiredPermMixin`，function view 用 `@requires(code, menu=...)`。

模板裡判斷按鈕要不要出現，用 `can` 篩選器或 `<c-can perm="...">` 元件，不寫角色名稱。

## 欄位層級權限

有兩個碼控制欄位，不控制頁面：

**成本 `catalog.sku.view_cost`**

- `domain/catalog/selectors.py` 的 `can_view_cost(user)`。
- 寫入：`domain/catalog/services` 的 `create_product()` 與 `update_sku()` 在沒有這個碼時帶了 `cost` 就丟錯。
- 畫面：`console/pages/products/forms.py` 的表單在 `can_view_cost=False` 時拿掉成本欄位；訂單、進貨、價格規則頁用 `show_cost`／`can_view_cost` 決定要不要顯示。
- API：`interfaces/api/v1/catalog.py` 的 `SkuOut.to_representation()` 在 context 沒有 `can_view_cost` 時直接移除 `cost`。

**個資 `customers.pii.view`**

- 遮罩實作在 `foundation/core/pii.py`（`mask_phone`、`mask_email`、`mask_address`、`scrub_text`），`domain/customers/pii.py` 轉出口。
- `domain/customers/selectors.py`：`masked_contact()` 一律遮罩，`can_reveal()` 判斷有沒有碼。
- 看全文只能透過 `domain/customers/services` 的 `reveal_pii(actor, customer)`：先 `authorize(actor, "customers.pii.view")`，再寫一筆 `category="pii"` 的稽核。
- 畫面：客戶頁按「顯示全文」的 view 宣告 `required_perm = "customers.pii.view"`。
- API：`CustomerViewSet.list()` 一律遮罩；`retrieve()` 有碼時呼叫 `reveal_pii()`。

## 敏感權限碼

`sensitive=True` 是給人看的標記：權限矩陣顯示「敏感」徽章並可只篩敏感碼，後台的角色頁用警告色顯示，`permissions.lock` 也記錄這個欄位。程式不會因為碼是敏感的而多做檢查，要另外留紀錄的動作由 service 自己寫稽核（例如 `reveal_pii()`）。

目前的敏感碼：`accounts.role.edit`、`accounts.user.edit`、`aftersales.ticket.approve`、`catalog.sku.view_cost`、`customers.pii.view`、`dataio.import.run`、`inventory.stock.adjust`、`inventory.stocktake.approve`、`orders.refund.create`、`pricing.rule.approve`、`sysconfig.setting.edit`、`webhooks.endpoint.manage`。

## `permissions.lock`

專案根目錄的 `permissions.lock` 是 JSON 快照，記錄每個碼的名稱、身分、是否敏感、開啟的頁面（含選單位置）與 API 端點。內容由 `foundation/core/catalog.py` 的 `resources_by_perm()` 產生：

```json
"accounts.role.edit": {
  "name": "編輯角色與權限碼",
  "identity": "superadmin",
  "sensitive": true,
  "pages": [
    "superadmin /superadmin/permissions/ [選單 設定/權限矩陣]",
    ...
  ],
  "api": []
}
```

管理指令 `backoffice/foundation/accounts/management/commands/permissions_lock.py`：

```bash
uv run python manage.py permissions_lock          # 重寫快照
uv run python manage.py permissions_lock --check  # 只比對，不同就失敗
```

`--check` 不一致時丟 `CommandError("permissions.lock 過期了：請執行 manage.py permissions_lock")`，CI 用它確認 PR 有更新快照，審閱時在 diff 就看得到權限影響。

## 超管的權限矩陣

`/superadmin/permissions/`（`interfaces/web/superadmin/views.py`，都要 `accounts.role.edit`）：

- `PermissionMatrixView`：列是權限碼（依「分類 › 功能」分組），欄是角色。可以搜尋、篩分類、只看敏感碼；`HX-Target` 是 `matrix-body` 時只回 `#matrix` partial。頁面帶 `matrix_version()` 算出的版本，並列出 `backoffice.E001` 的頁面。
- 勾格子只改前端 Alpine 的 `pending`；按「檢視差異並儲存」才送出。
- `MatrixSaveView`：第一次送出（沒有 `confirm=1`）回確認 Modal（`superadmin/matrix_confirm.html`），列出每一格的變更與 `preview()` 算出的受影響人員；確認時要填原因。
- `services/roles.py` 的 `apply_matrix(actor, changes, reason=, version=)`：`authorize(actor, "accounts.role.edit")`、原因必填、`select_for_update` 鎖住角色表、版本不符丟 `StaleMatrix`（畫面回 412 與 Toast），每個角色寫一筆 `角色.權限碼變更` 稽核，清快取，發 `accounts.permissions_changed` 事件通知受影響的人。
- `PermissionImpactView`（`/superadmin/permissions/<code>/`）：一個碼開啟的頁面、API 端點與用到它的角色。
- `RoleCreateView`：建立角色（`create_role()`，同樣寫稽核）。

後台的 `/console/settings/people/roles/`（`RolesView`）只唯讀顯示後台角色有哪些碼。

## API 權杖與 scope

為什麼對外用 session 加 PAT、不用 JWT，見[決策 0011](../adr/0011-session-pat-not-jwt.md)。

API 認證有兩種（`REST_FRAMEWORK` 設定）：`interfaces/api/auth.py` 的 `PATAuthentication`（`Authorization: Bearer bo_pat_...`）與 DRF 的 `SessionAuthentication`。

個人存取權杖（`foundation/accounts/services/tokens.py`）：

- 明碼只在建立當下回傳一次，資料庫存 SHA-256 雜湊與前 8 碼（`PersonalAccessToken.prefix`）。
- 只有 `User.Kind.STAFF` 能建立（`create_token()`）。
- scope 就是權限碼，可以用萬用字元（`fnmatchcase`），例如 `aftersales.*`、`*.view`。`_clean_scopes()` 要求每個 scope 至少對到一個自己目前擁有的碼。
- 認證成功後在 user 上設 `_bo_token_scopes`；`grants()` 會把結果和 scope 取交集，所以**有效權限 = 角色的碼 ∩ 權杖 scope**，權杖永遠不會比人大，角色被拿掉時權杖也立刻失去權限。
- 內建範本 `PRESETS`：`readonly`（`*.view`）與 `tickets`（`aftersales.*`、`catalog.*.view`、`orders.order.view`、`customers.customer.view`）。
- 有效天數上限在後台建立頁讀系統設定 `api.token_max_days`；`create_token()` 本身限制 1 到 `MAX_DAYS = 365` 天。
- 示範站權杖由 `issue_demo_token()` 發給 `console/pages/api_docs/views.py` 的 `DEMO_TOKEN_USERS`，scope 是 `DEMO_TOKEN_SCOPES = ["*.view", "aftersales.ticket.reply", "aftersales.ticket.edit"]`，明碼由 `SECRET_KEY` 和重灌時間以 HMAC 推出。

每支端點的權限檢查在 `interfaces/api/permissions.py` 的 `HasPerm`：

1. 從 ViewSet 的 `required_perms`（action → 碼）取碼，沒宣告丟 `MissingPermission("（未宣告）")`。
2. `feature` 關閉回 404。
3. 檢查帳號種類：`audience = "portal"` 的端點只收 `customer`，其他只收 `staff`。
4. `has_perm()` 不過就丟 `MissingPermission(code)`，例外處理器回 403 problem+json。

資料範圍不在 `HasPerm` 判斷，一律透過 selectors，所以範圍外回 404。

## 所有權限碼

依 `registry.py` 整理，共 55 個。「身分」的後台、前台、超管分別是 `console`、`portal`、`superadmin`。

### 帳號與權限（`foundation/accounts/registry.py`）

| 權限碼 | 名稱 | 身分 | 敏感 |
| --- | --- | --- | --- |
| `accounts.user.view` | 檢視人員與部門 | 後台 | 否 |
| `accounts.user.edit` | 管理人員 | 後台 | 是 |
| `accounts.role.edit` | 編輯角色與權限碼 | 超管 | 是 |
| `accounts.audit.view` | 查詢稽核紀錄 | 超管 | 否 |

### 平台（`platform/*/registry.py`）

| 權限碼 | 名稱 | 身分 | 敏感 |
| --- | --- | --- | --- |
| `tasks.run.manage` | 管理部門的任務 | 後台 | 否 |
| `sysconfig.setting.view` | 檢視系統設定 | 後台 | 否 |
| `sysconfig.setting.edit` | 修改系統設定 | 超管 | 是 |
| `dataio.report.view` | 開報表中心 | 後台 | 否 |
| `dataio.export.run` | 匯出報表 | 後台 | 否 |
| `dataio.import.run` | 批次匯入 | 後台 | 是 |
| `ai.classify.run` | 重新跑 AI 分類 | 後台 | 否 |
| `ai.report.view` | 看 AI 分類準確率 | 後台 | 否 |
| `ai.reply_draft.run` | 產生 AI 回覆草稿 | 後台 | 否 |
| `webhooks.endpoint.manage` | 管理 Webhook 端點 | 超管 | 是 |
| `webhooks.delivery.replay` | 重播 Webhook | 超管 | 否 |

### 商品（`domain/catalog/registry.py`）

| 權限碼 | 名稱 | 身分 | 敏感 |
| --- | --- | --- | --- |
| `catalog.category.view` | 檢視商品分類 | 後台 | 否 |
| `catalog.sku.view` | 檢視商品與 SKU | 後台 | 否 |
| `catalog.sku.create` | 新增商品 | 後台 | 否 |
| `catalog.sku.edit` | 編輯商品 | 後台 | 否 |
| `catalog.sku.view_cost` | 看成本 | 後台 | 是 |

### 客戶（`domain/customers/registry.py`）

| 權限碼 | 名稱 | 身分 | 敏感 |
| --- | --- | --- | --- |
| `customers.customer.view` | 檢視客戶 | 後台 | 否 |
| `customers.pii.view` | 看客戶個資全文 | 後台 | 是 |
| `customers.segment.view` | 看客戶分群 | 後台 | 否 |
| `customers.segment.recompute` | 手動重算客戶分群 | 後台 | 否 |
| `customers.tier.recompute` | 手動執行會員等級升級 | 後台 | 否 |
| `customers.interaction.view` | 看客戶互動紀錄 | 後台 | 否 |
| `customers.interaction.create` | 新增客戶互動紀錄 | 後台 | 否 |

### 訂單（`domain/orders/registry.py`）

| 權限碼 | 名稱 | 身分 | 敏感 |
| --- | --- | --- | --- |
| `orders.order.view` | 檢視訂單 | 後台 | 否 |
| `orders.order.ship` | 出貨 | 後台 | 否 |
| `orders.order.create` | 代客下單 | 後台 | 否 |
| `orders.refund.create` | 退款 | 後台 | 是 |
| `portal.order.view` | 看自己的訂單 | 前台 | 否 |

### 庫存（`domain/inventory/registry.py`）

| 權限碼 | 名稱 | 身分 | 敏感 |
| --- | --- | --- | --- |
| `inventory.stock.view` | 檢視庫存與異動紀錄 | 後台 | 否 |
| `inventory.stock.adjust` | 調整庫存 | 後台 | 是 |
| `inventory.stock.transfer` | 倉庫間調撥 | 後台 | 否 |
| `inventory.po.view` | 檢視進貨單 | 後台 | 否 |
| `inventory.po.edit` | 建立與下單進貨單 | 後台 | 否 |
| `inventory.po.receive` | 收貨入庫 | 後台 | 否 |
| `inventory.return.inspect` | 退貨驗收 | 後台 | 否 |
| `inventory.stocktake.view` | 檢視盤點單 | 後台 | 否 |
| `inventory.stocktake.edit` | 建立盤點單與填寫實盤數 | 後台 | 否 |
| `inventory.stocktake.approve` | 核准盤點差異並調整庫存 | 後台 | 是 |

### 定價（`domain/pricing/registry.py`）

| 權限碼 | 名稱 | 身分 | 敏感 |
| --- | --- | --- | --- |
| `pricing.rule.view` | 檢視價格與折扣規則 | 後台 | 否 |
| `pricing.rule.edit` | 建立與修改價格規則 | 後台 | 否 |
| `pricing.rule.approve` | 核准價格規則 | 後台 | 是 |
| `pricing.quote.run` | 報價試算 | 後台 | 否 |

### 售後（`domain/aftersales/registry.py`）

| 權限碼 | 名稱 | 身分 | 敏感 |
| --- | --- | --- | --- |
| `aftersales.ticket.view` | 檢視工單 | 後台 | 否 |
| `aftersales.ticket.create` | 代客建立工單 | 後台 | 否 |
| `aftersales.ticket.edit` | 修改工單分類、審核 AI 建議 | 後台 | 否 |
| `aftersales.ticket.assign` | 分派工單 | 後台 | 否 |
| `aftersales.ticket.approve` | 核准或駁回退換貨 | 後台 | 是 |
| `aftersales.ticket.close` | 結案 | 後台 | 否 |
| `aftersales.ticket.reply` | 回覆顧客與內部備註 | 後台 | 否 |
| `portal.ticket.create` | 申請售後與回覆客服 | 前台 | 否 |

`catalog.sku.view_cost` 與 `tasks.run.manage` 在 `permissions.lock` 裡沒有對應頁面，因為它們只在 view 或 service 內部用 `has_perm()` 判斷。

## 示範角色

`backoffice/integration/demo/org.py` 的 `ROLES` 定義角色，`ACCOUNTS` 定義帳號，`seed_org()` 每次重灌都用這份把角色的碼還原。兩組常用碼：`TICKET_WORK`（工單的 view、create、edit、assign、reply、close，加上 `ai.reply_draft.run`）、`STOCK_WORK`（stock 的 view、adjust、transfer，po 的 view、receive，`inventory.return.inspect`，stocktake 的 view、edit）；`CATALOG_VIEW` 是 `catalog.category.view` 與 `catalog.sku.view`。

| key | 名稱 | 身分 | 範圍 | 示範帳號（部門） | 權限碼 |
| --- | --- | --- | --- | --- | --- |
| `customer` | 顧客 | 前台 | `own_dept` | 林小晴 | `portal.order.view`、`portal.ticket.create` |
| `agent` | 客服專員 | 後台 | `own_dept` | 陳客服、黃客服（客服一組）、張客服（客服二組） | `TICKET_WORK`、`orders.order.view`、`orders.refund.create`、`orders.order.create`、`pricing.quote.run`、`customers.customer.view`、`CATALOG_VIEW`、`customers.interaction.view`、`customers.interaction.create` |
| `cs-lead` | 客服主管 | 後台 | `dept_tree` | 王主管（客服部） | `TICKET_WORK`、`aftersales.ticket.approve`、`orders.order.view`、`orders.refund.create`、`customers.customer.view`、`customers.pii.view`、`CATALOG_VIEW`、`ai.classify.run`、`ai.report.view`、`tasks.run.manage`、`accounts.user.view`、`dataio.report.view`、`dataio.export.run`、`customers.segment.view`、`customers.interaction.view`、`customers.interaction.create` |
| `warehouse` | 倉管 | 後台 | `own_dept` | 李倉管（北倉） | `CATALOG_VIEW`、`orders.order.view`、`orders.order.ship`、`STOCK_WORK`、`dataio.report.view`、`dataio.export.run`、`dataio.import.run` |
| `sales` | 業務 | 後台 | `own_dept` | 吳業務（業務部） | `customers.customer.view`、`customers.pii.view`、`orders.order.view`、`orders.order.create`、`pricing.rule.view`、`pricing.rule.edit`、`pricing.quote.run`、`CATALOG_VIEW`、`dataio.report.view`、`customers.segment.view`、`customers.interaction.view`、`customers.interaction.create`、`customers.segment.recompute`、`dataio.export.run` |
| `manager` | 店長 | 後台 | `all` | 周店長（總經理室） | 工單的 view、approve、assign；`orders.order.view`；`customers.customer.view`、`customers.pii.view`；`CATALOG_VIEW`、`catalog.sku.create`、`catalog.sku.edit`、`catalog.sku.view_cost`；`ai.report.view`、`ai.classify.run`；`tasks.run.manage`；`accounts.user.view`、`accounts.user.edit`；`sysconfig.setting.view`；`inventory.stock.view`、`inventory.po.view`、`inventory.stocktake.view`、`inventory.stocktake.approve`；`pricing.rule.view`、`pricing.rule.approve`、`pricing.quote.run`；`dataio.report.view`、`dataio.export.run`、`dataio.import.run`；`customers.segment.view`、`customers.segment.recompute`、`customers.interaction.view` |
| `ops-lead` | 營運主管 | 後台 | `all` | 許營運（營運部） | `pricing.rule.view`、`pricing.rule.edit`、`pricing.rule.approve`、`pricing.quote.run`、`orders.order.view`、`customers.customer.view`、`CATALOG_VIEW`、`catalog.sku.view_cost`、`inventory.stock.view`、`sysconfig.setting.view`、`dataio.report.view`、`dataio.export.run`、`customers.segment.view` |
| `purchaser` | 採購 | 後台 | `all` | 鄭採購（採購部） | `CATALOG_VIEW`、`catalog.sku.create`、`catalog.sku.edit`、`catalog.sku.view_cost`、`inventory.stock.view`、`inventory.po.view`、`inventory.po.edit`、`dataio.report.view`、`dataio.export.run`、`dataio.import.run` |

另有一個超級管理員帳號（系統管理者，`superadmin@demo.test`），不屬於任何角色。部門樹是 `DEPARTMENTS`：總經理室底下有客服部（客服一組、客服二組）、業務部、營運部、物流部（北倉、南倉）、採購部。

登入頁的一鍵登入清單在 `interfaces/web/shared/auth_views.py` 的 `DEMO_ACCOUNTS`（9 個：顧客、客服專員、客服主管、倉管、採購、業務、營運主管、店長、超級管理員），只在 `DEMO_MODE` 開著時可用。
