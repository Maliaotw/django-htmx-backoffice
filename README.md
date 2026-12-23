# django-htmx-backoffice

Django + htmx 的後台模板，示範情境是一家虛構的台灣網路商店「晴木選物」的電商售後。
這是作品集：重點在分層、權限設計、可重複使用的 htmx 互動模式，以及把耗時工作安全地丟到背景。

目前做到**第 3 期（客戶關係、AI 服務拆分、手機版）**，之後又加了登入安全、欄位加密和任務執行日誌，細節見[更新紀錄](docs/appendix/changelog.md)。示範站：<https://django-htmx-backoffice.onrender.com/accounts/login/>
（免費主機，閒置 15 分鐘會休眠，第一次打開要等 1 分鐘左右）。

**說明文件**：示範站的 [/docs/](https://django-htmx-backoffice.onrender.com/docs/)（原稿在 [`docs/`](docs/index.md)）。
使用手冊照 Diátaxis 分成頁面參考與情境教學，另有架構、開發、API、部署與決策紀錄；系統每個畫面頁首的「說明」直接連到對應的文件頁。

## 3 分鐘看重點

1. **前台申請換貨**：用「顧客」一鍵登入 → 我的訂單 → 申請售後 → 選品項、說明、送出。
2. **AI 分類建議**：用「客服專員」登入 → 售後工單 → 打開剛剛那張單。右欄的 AI 建議是背景任務產生的
   ，客服可以全部採用、依勾選採用或忽略；**AI 不會自己改工單**。
3. **送主管核准**：指派給自己、回覆顧客、送主管核准。客服專員看不到「核准」按鈕。
4. **主管核准**：用「客服主管」登入 → 待核准 → 核准。顧客在前台看到結果和系統通知。
5. **權限邊界**：客服一組看不到客服二組的工單（網址直接打也是 404）；後台帳號進不了 `/superadmin/`；
   超級管理員的稽核紀錄看得到上面每一步。
6. **API**：後台「API」頁有示範站的公開權杖（每天換），貼到 `/api/v1/docs` 的 Authorize 就能試。

示範站每天清晨 4 點重灌資料（網站休眠錯過的話，下次開機時補做），所以可以放心亂按。

## 一條指令跑起來

```bash
docker compose up --build
```

打開 <http://localhost:8000/console/login/>，在登入頁下方用示範帳號一鍵登入（9 個帳號，涵蓋每個角色）。
web 啟動時會自動 migrate 並灌示範資料（資料不存在或超過 20 小時才重灌）。

| 入口 | 網址 | 給誰 |
| --- | --- | --- |
| 前台 | `/accounts/login/` → `/me/` | 顧客 |
| 後台 | `/console/` | 員工（客服、主管、倉管、業務、店長…） |
| 超級管理員 | `/superadmin/` | 系統管理者 |

三個入口共用一個登入頁，但 **session 分開**：前台登入的顧客打不了後台，後台帳號再大也進不了超管。
在共用登入頁用後台帳號登入時，不會留下前台 session，而是發一張 60 秒、只能用一次的簽章票交給後台建立自己的 session。

### 不用 Docker 的本機開發

需要 Python 3.13、[uv](https://docs.astral.sh/uv/)、PostgreSQL 與 Redis。

```bash
uv sync
scripts/build-css.sh                     # 下載 Tailwind standalone CLI + DaisyUI，編譯 CSS（不需要 Node）
export DATABASE_URL=postgres://postgres@localhost:5432/backoffice
uv run python manage.py migrate
uv run python manage.py seed_demo
uv run python manage.py runserver
uv run celery -A config worker -l info   # 另一個終端機：任務中心需要
```

## 第 2 期 2d：報表中心、匯入匯出、功能開關、前台 API

| 項目 | 內容 |
| --- | --- |
| 報表註冊表 | `platform/dataio/reports.py`：每張報表宣告一次（標題、分組、權限碼、參數），報表中心、CSV 匯出、API 都讀同一份。報表本身寫在 `integration/reporting`，用各模組的 selectors，所以資料範圍跟其他頁一樣（北倉倉管只看北倉） |
| 9 張報表 | 銷售：每日營收、品類銷售排行、代客下單與折扣；售後：退換貨原因分布（含退換貨率）、客服 SLA 達成、退款彙總；庫存：低於安全庫存、庫存異動彙總；客戶：會員等級與消費。另有第 1 期的 AI 分類準確率 |
| 匯出 | 報表頁按「匯出 CSV」→ 背景任務產生 UTF-8（含 BOM，Excel 不亂碼）→ 任務中心下載，完成會通知 |
| 匯入 | 匯入格式註冊表 `platform/dataio/imports.py`：上傳 CSV 先逐列檢查、給預覽（會改什麼、哪一列錯在哪），按「套用」才交給背景任務，每列再檢查一次後呼叫模組的 service（權限、稽核都在那裡）。內建「SKU 售價批次調整」、「安全庫存批次設定」（只能改自己負責的倉） |
| 功能開關 | 超管 `/superadmin/features/`：view 或 ViewSet 宣告 `feature = "pricing"`，關掉後選單消失、網址回 404、API 回 404（problem+json），資料不刪。內建價格規則與代客下單、報表中心、批次匯入、前台 API 四個開關 |
| 前台 API | `/api/v1/portal/orders`、`/portal/orders/{number}`、`/portal/tickets`（列表、開工單）、`/portal/tickets/{number}`、`/portal/tickets/{number}/messages`。用顧客的 session，只收顧客帳號、只看得到本人的資料；system check 會擋「前台 API 用了後台權限碼」 |
| API | `/reports`（我看得到的報表與參數）、`/reports/{key}`（同步跑一張，回表格和 ECharts 設定）、`POST /reports/{key}/runs`（背景匯出）、`/exports`、`/import-formats`、`/imports`（上傳預覽、`apply`、`discard`）。OpenAPI 共 70 支 |
| 權限 | 新權限碼 `dataio.report.view`、`dataio.export.run`、`dataio.import.run`；每張報表、每種匯入格式另外要各自的碼（例如改售價要 `catalog.sku.edit`） |

試試看：「店長」登入 → 報表中心 → 每日營收，期間改近 7 天 → 匯出 CSV → 任務中心下載；
匯入匯出 → 下載「SKU 售價批次調整」範本、改一個價格上傳 → 看預覽 → 套用；
「超級管理員」登入 → 功能開關，關掉報表中心再用店長看看選單。

## 第 2 期 2c：定價與代客下單

| 項目 | 內容 |
| --- | --- |
| 價格規則 | 客戶專屬價、等級折扣、數量級距；可設分類或單一 SKU、期間、優先序、能不能疊加。折扣一律用「打幾折」表示，業務、主管、顧客看到的說法一樣 |
| 核准門檻 | 折扣超過系統設定 `pricing.approval_percent`（預設 10%，也就是比 9 折更低）送出後轉「待核准」並通知營運主管；不能核准自己建立的規則；改了已生效的規則要重新送出 |
| 怎麼算 | 不可疊加的規則只取最優惠的一條，可疊加的依優先序再往下打折；每一步都記下來，沒套用的規則也寫出原因（例如「同品項要 5 件以上」「已經套用更優惠的…」） |
| 試算 | 規則編輯頁右邊：用表單上還沒存的內容加上現在生效的規則算一次；有成本權限的人看得到低於成本的警告 |
| 代客下單 | 客服或業務替電話、企業客戶下單；改客戶或品項就重算右邊的價格明細，顯示「為什麼是這個價」和出貨倉可用量；送出時用當下規則再算一次（不信任畫面數字），庫存不夠整張不建，建好就預留庫存 |
| 分層 | `pricing` 只認得商品和客戶；定價、訂單、庫存互不 import，代客下單由 `integration/flows.place_order` 在同一個交易裡試算、建單、預留 |
| 角色 | 新增「營運主管」（核准折扣、看成本）；業務可以建規則與代客下單，客服專員可以代客下單 |
| API | `/price-rules`（列表、單筆、建立、修改要 If-Match、送出、核准、退回）、`/pricing/quote`（報價試算，回每一步的規則與說明）、`POST /orders`（代客下單，價格由規則算，可帶 Idempotency-Key）、`POST /orders/{id}/ship`（狀態不能出貨回 409） |
| 示範資料 | 銀卡 97 折、金卡 95 折、企業客戶 92 折、3C 配件 5 件以上再 95 折（可疊加）、森野設計年度合約 88 折（已核准）、光合室內設計 8 折（等核准） |

試試看（規格的 demo 腳本 3）：「業務」登入 → 客戶搜尋「鹿角咖啡」→ 建立專屬價 85 折、先試算再送出 →
「營運主管」登入，儀表板核准 → 「客服專員」代客下單，右邊寫出套用了哪幾條規則。

## 第 2 期 2b：退換貨流程

核准之後的退貨、換貨由 `integration/flows` 串起來：售後只管工單狀態，庫存只管數量，兩邊互不 import，
流程訂閱事件後分別呼叫兩邊的 service。

```mermaid
flowchart LR
  A[主管核准] -->|ticket.return_approved| B[建退貨入庫單<br>工單轉待收貨]
  A -->|ticket.exchange_approved| C{新品可用量夠?}
  C -->|夠| D[建金額 0 的換貨出貨單並預留<br>建退貨入庫單]
  C -->|不夠| E[退回客服處理中<br>通知負責人和主管]
  B --> F[倉管驗收<br>良品回原倉、瑕疵進瑕疵倉]
  D --> F
  F -->|return_receipt.inspected| G[退貨：待退款<br>換貨：已驗收]
  G -->|退款 ≤ NT$3,000| H[直接退款、結案]
  G -->|退款 > NT$3,000| I[主管核准退款] --> H
```

| 項目 | 內容 |
| --- | --- |
| 退貨入庫單 | 依客戶資料上的縣市決定寄回北倉或南倉；倉管逐品項填良品、瑕疵（不能超過應收，沒收到的不填），送出就寫庫存異動 |
| 退款 | 金額 = 實收件數 × 原單價（少收不退）；超過門檻（系統設定 `aftersales.approval_threshold`，預設 NT$3,000）送主管核准，可退回並寫原因；同一張訂單累計退款不能超過訂單金額 |
| 換貨 | 換成同商品的其他規格（依顧客寫的「想換成」先猜一個，客服可以改）；核准當下檢查出貨倉可用量並預留，出貨單由倉管在訂單頁出貨（保留量轉出貨，同一個交易） |
| 提前結案 | 顧客一直沒寄回：寫原因才能結案，還沒驗收的退貨入庫單一起取消 |
| 冪等 | 每個流程 handler 用 `ProcessedEvent`（事件名稱 + 對象 id）記錄，同一個事件只處理一次 |
| 畫面 | 工單處理頁的「退換貨流程」卡（進度、入庫單、換貨出貨單、退款）、`/console/returns/` 退換貨進度、`/console/stock/returns/` 退貨驗收、訂單頁的出貨與退款紀錄、前台工單頁的進度說明 |
| API | `/return-receipts`（列表、單筆）、`/return-receipts/{id}/inspect` |
| 示範資料 | 全部走真的 service：林小晴的 2 件退貨等寄回北倉、一張大額退款等主管核准、一張小額退款已結案、北倉換貨已驗收待出貨、南倉換貨等寄回 |

試試看（規格的 demo 腳本 2）：「倉管」登入 → 退貨驗收 → 林小晴的退貨填一件良品一件瑕疵 → 異動紀錄看得到兩個倉 →
「顧客」登入看到待退款 → 「客服專員」在退換貨進度按退款 → 「客服主管」儀表板核准大額退款。

## 第 2 期 2a：庫存

| 項目 | 內容 |
| --- | --- |
| 倉庫 | 北倉、北倉瑕疵倉（不可售）、南倉；資料範圍跟著倉庫的負責部門走，北倉的倉管只看得到北倉 |
| 流水帳 | 數量只能經過 service 改：每筆異動寫一列 `StockMovement`（在庫變動、保留變動、異動後結存、來源單據、操作者），同一個交易裡 `select_for_update` 更新結存；異動紀錄頁唯讀 |
| 庫存總覽 | 每 SKU 每倉的在庫、已保留、可用、在途（已下單未入庫）、安全庫存；篩低庫存、有在途；調整（原因必填、單次上限）、安全庫存、調撥都是 Modal |
| 進貨單 | 草稿 → 下單 → 分批收貨入庫（收超過未收量會被擋）→ 已入庫；收貨通知建單人；版本號防兩人同時收 |
| 盤點 | 建單時凍結系統數 → 盤點表（大輸入框、掃條碼跳到該列、Enter 跳下一列、離開就存）→ 送審 → 店長核准才調整；差異 = 實盤 − 建單時系統數，盤點期間的出貨不會被蓋掉；可退回重盤 |
| 補貨提醒 | 每天早上檢查可用低於安全庫存的 SKU，每倉一則通知給該倉倉管與採購，附建議採購量（近 30 天日均出貨 × 天數 + 安全庫存 − 可用 − 在途）；同一筆約一天內不重複（23 小時） |
| 分層 | 庫存只認得商品主檔；庫存和訂單、售後互不 import（import-linter 擋），退貨入庫、換貨預留和出貨由 integration 層串起來（見 2b） |
| API | `/warehouses`、`/stock-levels`、`/stock-movements`（游標分頁）、`/stock-adjustments`（冪等）、`/purchase-orders`（建立、收貨，ETag） |
| 示範資料 | 由近 30 天的訂單反推預留與出貨，加上進貨入庫與盤點；期初 = 結存 − 窗口內異動，所以每一列的結存都是真的累計；刻意讓 5 個 SKU 低於安全庫存 |

試試看：用「採購」登入 → 儀表板「最缺的 5 個」按補貨 → 建進貨單、下單；換「倉管」登入收貨入庫（可以先收一部分）→
庫存總覽和異動紀錄看得到；倉管建盤點單、填數量送審，換「店長」核准，差異會寫進異動紀錄。

## 第 1 期做了什麼

| 項目 | 內容 |
| --- | --- |
| 商品 | 3 大類（服飾、3C 配件、居家）、48 個商品、147 個 SKU；成本是欄位層級權限（`catalog.sku.view_cost`），沒有碼的人畫面和 API 都看不到 |
| 客戶 | 列表一律遮罩電話、Email、地址；有 `customers.pii.view` 的人按「顯示全文」才看得到，每次都寫稽核 |
| 訂單 | 狀態與查詢（唯讀）、出貨與送達；代客下單在第 2 期 |
| 售後工單 | 退貨、換貨、客訴、詢問；收件匣分頁（指派給我、未指派、即將逾時、待核准）、批次指派、處理頁三欄工作台、內部備註與顧客回覆分開、附件、SLA（依急迫度）、逾時每 15 分鐘檢查並通知、退換貨要主管核准、駁回要寫理由 |
| 前台 | 我的訂單、送達 7 天內申請退換貨（分三步）、沒有訂單的問題直接聯絡客服、我的工單與對話；看不到內部備註 |
| AI 分類 | 建單後背景任務呼叫 AI 閘道，產生類型、子原因、急迫度、負責部門的建議與理由；客服採用、修改、忽略都記下來，算出準確率報表（每個欄位的採納率、最常被改成什麼、信心度分桶） |
| AI 閘道 | 送出前遮罩電話和 Email、回應用 pydantic 驗證格式、失敗重試一次、每日花費上限（超過就停用並通知超管）、每次呼叫都留紀錄 |
| 並行修改 | 工單有版本號；畫面上兩個人同時改，後送出的會看到「已重新載入最新內容」，API 回 412 |
| REST API | DRF，33 個端點（見下方）；Swagger 在 `/api/v1/docs` |
| 示範資料 | `seed_demo`：固定亂數種子、每次結果相同；300 張已標註工單（80% 已結案且有 AI 審核紀錄，報表一打開就有數字） |

### AI 用的是假模型

示範站用 `FakeLLMClient`：以關鍵字規則分類，不花錢、不需要金鑰、結果可重現。介面和真的模型一樣
（`LLMClient.classify_ticket`），換成真模型只要實作一個 client。
**誠實說明**：關鍵字規則是對著那 300 張標註工單調出來的，所以報表上的準確率（類型約 9 成、子原因約 9 成、
急迫度約 6 成）是樂觀的，不能拿來代表真實模型的表現。

## REST API

```bash
TOKEN=bo_pat_...   # 後台「API」頁建立，或用示範站的公開權杖
curl -H "Authorization: Bearer $TOKEN" https://django-htmx-backoffice.onrender.com/api/v1/me
curl -H "Authorization: Bearer $TOKEN" "https://django-htmx-backoffice.onrender.com/api/v1/tickets?status=new&sort=-priority"

# 改工單要帶 If-Match（取自 GET 的 ETag），版本過期回 412、沒帶回 428
curl -X PATCH -H "Authorization: Bearer $TOKEN" -H 'If-Match: "3"' -H "Content-Type: application/json" \
     -d '{"priority": 3}' https://django-htmx-backoffice.onrender.com/api/v1/tickets/<id>
```

| 規則 | 說明 |
| --- | --- |
| 權限 | 和畫面共用同一份權限碼；每個端點在 OpenAPI 標 `x-permission`。權杖的有效權限 = 角色的碼 ∩ 權杖 scope（可用 `*.view` 這種萬用字元），scope 不能超過自己的角色 |
| 資料範圍 | 和畫面一樣套部門範圍；範圍外的資料回 404 |
| 錯誤 | 一律 `application/problem+json`（RFC 9457），帶 `code`；403 會寫出缺哪個碼 |
| 冪等 | 建工單可帶 `Idempotency-Key`，24 小時內重送回同一張 |
| 分頁 | 一般列表 limit/offset；訊息與歷程用游標分頁 |
| 限流 | 每分鐘次數在系統設定裡可調，超過回 429 帶 `Retry-After` |
| 規格 | `docs/openapi.json`，CI 檢查它和程式一致；測試依 `x-permission` 逐一確認少一個碼就是 403 |

示範站的公開權杖可以讀資料、留言、採納 AI 建議、改工單分類和請顧客補資料，不能核准、不能退款。

## 第 0 期做了什麼

| 項目 | 內容 |
| --- | --- |
| 分層 | foundation → platform → domain → integration → interfaces，只能往下 import，由 import-linter 在 CI 擋 |
| 權限 | 一份權限碼註冊表（「分類.功能.動作」），同時決定選單、頁面、資料範圍；每個碼只屬於一種身分（前台、後台、超管） |
| 部門範圍 | 角色可設「只看本部門」「本部門與下層」「全部」，`scoped(user, queryset, code)` 統一套用，不在 view 裡各寫各的 |
| 三入口 | 前台／後台／超級管理員各自的版型、選單與 session cookie |
| htmx 模式 | 列表與片段同一支 view（Django 6 template partials）、OOB 分頁與筆數、共用 Modal 表單（422／204 + HX-Trigger）、批次動作摘要、401 轉登入 |
| 範例頁 | 「部門、人員與角色」：搜尋、篩選、排序、分頁、Modal 新增編輯、批次啟用停用、部門範圍、稽核 |
| 稽核與軟刪除 | service 層寫入時記誰、何時、改了哪些欄位（前後值）；軟刪除預設濾掉（model 有 `restore()`，還沒有還原畫面） |
| 任務中心 | Celery 任務基底自動留執行紀錄（進度、耗時、錯誤、重試）、non_reentrant 鎖、取消、重試、結果檔 7 天內可下載、完成時通知 |
| 通知中心 | 站內鈴鐺（30 秒輪詢）、未讀數、全部標為已讀、個人偏好；Email 先做介面 |
| 系統設定 | 各模組宣告設定鍵與型別，超管分組修改，型別驗證、快取、改值寫稽核；後台唯讀 |
| 權限矩陣 | 超管頁：角色 × 權限碼勾選、看一個碼開啟哪些頁面、儲存前列出差異與受影響的人、原因必填、別人先存過回 412 |
| 系統檢查 | Django system check 擋下：view 沒宣告權限碼、宣告不存在的碼、頁面用了別種身分的碼、正式環境開著示範登入 |
| 前端 | Tailwind + DaisyUI 5（standalone CLI）、Alpine.js、django-cotton 元件、亮暗兩個主題（深青主色、AI 用紫色） |

### 新增一個業務模組要做什麼

只要「註冊」，不用改平台的程式或模板：

1. 在 `backoffice/domain/<模組>/registry.py` 宣告權限碼、系統設定、通知類型、資料範圍規則。
2. 在 `backoffice/interfaces/web/console/pages/<模組>/urls.py` 寫 `PREFIX` 和 `urlpatterns`；
   view 宣告 `required_perm` 與 `menu = MenuItem(...)`。

選單、權限矩陣、system check、`permissions.lock` 都會自動看到它。
`tests/blankapp` 是驗收用的空白業務 app，測試證明它只靠註冊就掛出選單、權限和設定。

## 架構

```mermaid
flowchart TB
  subgraph interfaces
    portal[web/portal 前台]
    console[web/console 後台]
    superadmin[web/superadmin 超管]
    shared[web/shared 共用元件與 htmx 模式]
  end
  api[api REST API（DRF，只有這層能 import DRF）]
  subgraph integration
    flows[flows 跨模組流程：退換貨、換貨預留、出貨、代客下單]
    reporting[reporting 報表與匯入格式]
    demo[demo 示範資料（可以用所有業務 app）]
  end
  subgraph domain
    aftersales[aftersales 售後工單、AI 建議與審核]
    orders[orders 訂單與出貨]
    inventory[inventory 倉庫、庫存流水帳、進貨、盤點、退貨驗收]
    pricing[pricing 價格規則、核准、報價試算]
    catalog[catalog 商品、供應商]
    customers[customers 客戶]
  end
  subgraph platform
    ai[ai AI 閘道（遮罩、驗證、花費上限）]
    tasks[tasks 任務中心]
    notifications[notifications 通知中心]
    sysconfig[sysconfig 系統設定與功能開關]
    dataio[dataio 報表註冊表、匯出、匯入]
  end
  subgraph foundation
    accounts[accounts 使用者、部門、角色、權限碼]
    core[core 基底 model、稽核、事件、註冊表]
  end
  interfaces --> integration --> domain --> platform --> foundation
  api --> domain
  aftersales --> orders --> catalog
  inventory --> catalog
  orders --> customers
  flows --> aftersales
  flows --> inventory
  flows --> pricing
  reporting --> dataio
  pricing --> catalog
  accounts --> core
```

- 三個入口互不 import，只共用 `web/shared`；網頁層和 API 層也互不 import，兩邊都只是 service 的薄殼。
- 寫入動作都在 service 層：開頭呼叫 `authorize(user, code, obj)`，碼和資料範圍一起檢查；沒碼回 403，不在範圍內回 404（不讓人猜出資料存在）。
- 有效權限快取在 Redis，角色、部門或成員一改就讓受影響的人失效。
- 事件匯流排是同步的、在交易提交後派送；耗時的工作交給 Celery（例如 `ticket.created` → AI 分類任務）。第 2 期可升級成 outbox 表。

部署（全部免費方案）：Render 免費網站服務（gunicorn、Celery worker、beat 跑在同一個容器）、
Render Key Value（Redis）、Neon 免費 PostgreSQL。

## 品質檢查

```bash
uv run ruff check . && uv run ruff format --check .
uv run lint-imports                                  # 分層規則
uv run python scripts/pyright_check.py               # 型別檢查：既有錯誤記在 pyright-baseline.json，只擋新增
uv run python manage.py check                        # 權限宣告檢查
uv run python manage.py permissions_lock --check     # 權限碼 → 頁面的快照是否最新
uv run pytest --cov                                  # 需要 PostgreSQL（DATABASE_URL）；--cov 印出覆蓋率
uv run python manage.py docs_catalog --check         # 文件站的畫面目錄是最新的
uv run --group docs mkdocs build                     # 文件站嚴格建置（壞連結、缺欄位會失敗）
```

測試覆蓋率 **90%**（含分支，2026-12-23；`pyproject.toml` 的 `fail_under = 88`，CI 低於就失敗，每次執行的摘要列出各層的數字）。

CI（GitHub Actions）跑以上全部，另外建一次 Docker 映像檔，再用 docker compose 起整套服務，
以 Playwright 在真的瀏覽器裡走第 0、1、2 期的驗收流程（截圖存成 artifact）。

`permissions.lock` 記每個權限碼開啟哪些頁面與選單；PR 改到權限時，審閱者在 diff 裡就看得到。

## 分期

| 期 | 內容 |
| --- | --- |
| 0 骨架 | core、accounts、RBAC、三入口、htmx 模式、CRUD 基底、Celery 基底、任務中心、通知中心、系統設定、權限矩陣基本版、compose、CI |
| 1 售後 | 商品、基本客戶、訂單（狀態與查詢）、售後工單、AI 分類與準確率報表、seed_demo 完整資料、DRF 最小版 API、公開 demo 站 |
| 2 庫存與定價 | 庫存、跨模組流程、客戶專屬折扣、代客下單、報表註冊表、匯入匯出、前台 API、工單的待收貨／驗收／退款 |
| **3 客戶關係與 AI 查詢（完成，等驗收）** | RFM 分群、客戶 360、中文問報表、AI 服務拆成 FastAPI、前台會員首頁、手機版驗證、可換 RabbitMQ |

## 資料來源與授權

- 程式碼：MIT。
- 示範客戶的購買節奏取自 [UCI Online Retail II](https://doi.org/10.24432/C5CG6D)（Chen, D., 2012，CC BY 4.0）的抽樣，
  只用匿名客戶代號、發票、日期、商品代碼與數量；日期壓縮到最近 6 個月，商品對應到晴木選物的虛構商品。
  抽樣檔由 `scripts/build_uci_sample.py` 產生（GitHub Actions 的「產生 UCI 購買行為抽樣檔」）。
- 客戶姓名、電話、地址由 Faker（zh_TW）生成，都是假的；商品、品牌、店名都是虛構的。
- ECharts（Apache-2.0）、Tailwind CSS 與 DaisyUI（MIT）、htmx 與 Alpine.js（BSD／MIT）。
