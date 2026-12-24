# django-htmx-backoffice

Django + htmx 的後台模板，示範情境是一家虛構的台灣網路商店「晴木選物」的電商售後。
這是作品集：重點在分層、權限設計、可重複使用的 htmx 互動模式，以及把耗時工作安全地丟到背景。

第 0 到 3 期完成，第 4 期（打磨展示）進行中，細節見[更新紀錄](docs/appendix/changelog.md)。示範站：<https://django-htmx-backoffice.onrender.com/accounts/login/>
（免費主機，閒置 15 分鐘會休眠，第一次打開要等 1 分鐘左右）。

**說明文件**：示範站的 [/docs/](https://django-htmx-backoffice.onrender.com/docs/)（原稿在 [`docs/`](docs/index.md)）。
使用手冊照 Diátaxis 分成頁面參考與情境教學，另有架構、開發、API、部署與決策紀錄；系統每個畫面頁首的「說明」直接連到對應的文件頁。

| 店長的儀表板 | 權限矩陣 |
| --- | --- |
| ![店長登入後的儀表板：營收、逾時工單、等你核准、庫存與客戶分群卡片](docs/assets/readme/dashboard.jpg) | ![權限矩陣：列是權限碼、欄是角色，依選單分組](docs/assets/readme/permission-matrix.jpg) |

## 技術重點

| 主題 | 做法 | 看哪裡 |
| --- | --- | --- |
| 分層 | 模組化單體，foundation → platform → domain → integration → interfaces 只能往下依賴；庫存、定價、訂單、售後互不 import，跨模組流程放 `integration/flows` | [架構](docs/architecture/overview.md)、[ADR 0001](docs/adr/0001-modular-monolith.md) |
| 權限 | 權限碼「分類.功能.動作」同時管選單、頁面、API 與資料範圍；寫入前 `authorize()`：沒碼 403、範圍外 404；`permissions.lock` 讓 PR 看得到權限變化 | [權限設計](docs/architecture/permissions.md) |
| htmx | 列表、篩選、Modal 表單、批次動作、Toast 都是共用模式，前端不用框架 | [前端](docs/architecture/frontend.md) |
| 背景任務 | Celery 任務中心、執行日誌三層儲存、完成通知；佇列可換 RabbitMQ | [平台](docs/architecture/platform.md) |
| AI | 獨立 FastAPI 服務、JWT、個資遮罩、花費上限、AI 只給建議由人採用 | [ADR 0009](docs/adr/0009-ai-svc-fastapi.md) |
| 安全 | 帳號與 IP 兩層防暴力破解、雙重驗證、登入裝置管理、手機地址加密入庫（雜湊查詢、金鑰輪替）、示範站全站設定唯讀 | [權限設計](docs/architecture/permissions.md) |
| API | DRF、problem+json、樂觀鎖（ETag／If-Match）、Idempotency-Key、版本與棄用標頭、OpenAPI 由程式產生並在 CI 比對 | [API](docs/api/index.md) |
| 品質 | 400 多個單元與整合測試（覆蓋率 90%，低於 88% 擋下）、真瀏覽器 e2e 含手機、pyright 只擋新增錯誤、ruff、import-linter | [測試](docs/guides/testing.md) |

## 3 分鐘看重點

[![3 分鐘操作影片（沒有旁白，有字幕）](docs/assets/demo/demo-poster.jpg)](docs/assets/demo/demo.mp4)

點圖看影片（3 分鐘、有字幕）。影片由 [`scripts/demo_video.py`](scripts/demo_video.py) 照劇本自動錄製，改了劇本的 PR 會自動重錄。

頁首的「示範：角色」按鈕可以隨時換成另一個示範角色，不用登出。

1. **前台申請換貨**：用「顧客」一鍵登入 → 我的訂單 → 申請售後 → 選品項、說明、送出。
2. **AI 分類建議**：用「客服專員」登入 → 售後工單 → 打開剛剛那張單。右欄的 AI 建議是背景任務產生的
   ，客服可以全部採用、依勾選採用或忽略；**AI 不會自己改工單**。
3. **送主管核准**：指派給自己、回覆顧客、送主管核准。客服專員看不到「核准」按鈕。
4. **主管核准**：用「客服主管」登入 → 待核准 → 核准。顧客在前台看到結果和系統通知。
5. **權限邊界**：客服一組看不到客服二組的工單（網址直接打也是 404）；後台帳號進不了 `/superadmin/`；
   超級管理員的稽核紀錄看得到上面每一步。
6. **API**：後台「API」頁有示範站的公開權杖（每天換），貼到 `/api/v1/docs` 的 Authorize 就能試。

示範站每天清晨 4 點重灌資料（網站休眠錯過的話，下次開機時補做），所以可以放心亂按。

## 架構

一個 Django 模組化單體，加一個獨立的 AI 服務。執行時的樣子：

```mermaid
flowchart LR
  browser[瀏覽器<br>htmx + Alpine.js] -->|HTML 片段| web
  client[API 用戶端] -->|REST + 權杖| web
  subgraph app[Django（gunicorn）]
    web[三個入口：前台、後台、超管<br>REST API（DRF）]
  end
  web --> pg[(PostgreSQL<br>個資欄位加密)]
  web --> redis[(Redis<br>快取、權限、任務日誌尾段)]
  web -->|派工作| mq[[RabbitMQ 或 Redis]]
  mq --> worker[Celery worker + beat<br>匯出、匯入、AI 分類、RFM、每日重置]
  worker --> pg
  web -->|JWT 60 秒| ai[ai-svc（FastAPI）<br>工單分類、報表問答]
  worker -->|JWT 60 秒| ai
```

- **AI 拆成獨立服務**：Django 只送遮罩過個資的內容，帶 60 秒 JWT 與 Idempotency-Key；每次呼叫寫 `AICall`、有每日花費上限，AI 只給建議、不直接改資料。示範站用假模型，不花錢。
- **背景任務**：任務中心記每次執行，日誌分三層（資料庫摘要、Redis 即時尾段、gzip 分段檔），畫面用 htmx 輪詢。
- **部署**（全部免費方案）：Render 免費網站服務一個容器跑 gunicorn、Celery worker、beat 與 ai-svc（512 MB 內）、Render Key Value（Redis）、Neon PostgreSQL。

程式的分層（只能往下依賴，`import-linter` 在 CI 擋）：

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
    crm[crm 客戶 360、RFM 分群]
    reporting[reporting 報表與匯入格式]
    demo[demo 示範資料（可以用所有業務 app）]
  end
  subgraph domain
    aftersales[aftersales 售後工單、AI 建議與審核]
    orders[orders 訂單與出貨]
    inventory[inventory 倉庫、庫存流水帳、進貨、盤點、退貨驗收]
    pricing[pricing 價格規則、核准、報價試算]
    catalog[catalog 商品、供應商]
    customers[customers 客戶、互動紀錄、分群快照]
  end
  subgraph platform
    ai[ai AI 閘道（遮罩、驗證、花費上限，呼叫 ai-svc）]
    tasks[tasks 任務中心與執行日誌]
    notifications[notifications 通知中心]
    sysconfig[sysconfig 系統設定與功能開關]
    dataio[dataio 報表註冊表、匯出、匯入]
  end
  subgraph foundation
    accounts[accounts 使用者、部門、角色、權限碼]
    core[core 基底 model、稽核、事件、註冊表、欄位加密]
  end
  interfaces --> integration --> domain --> platform --> foundation
  api --> domain
  aftersales --> orders --> catalog
  inventory --> catalog
  orders --> customers
  flows --> aftersales
  flows --> inventory
  flows --> pricing
  crm --> customers
  reporting --> dataio
  pricing --> catalog
  accounts --> core
```

- 三個入口互不 import，只共用 `web/shared`；網頁層和 API 層也互不 import，兩邊都只是 service 的薄殼。
- 寫入動作都在 service 層：開頭呼叫 `authorize(user, code, obj)`，碼和資料範圍一起檢查；沒碼回 403，不在範圍內回 404（不讓人猜出資料存在）。
- 有效權限快取在 Redis，角色、部門或成員一改就讓受影響的人失效。
- 事件匯流排是同步的、在交易提交後派送；耗時的工作交給 Celery（例如 `ticket.created` → AI 分類任務）。對外的事件（訂單付款、出貨、工單建立…）在同一個交易寫進 outbox 表，再用簽章過的 webhook 送出，失敗會重試（[決策 0013](docs/adr/0013-transactional-outbox-webhooks.md)）。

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
以 Playwright 在真的瀏覽器裡跑每一期的驗收流程，桌面與 Pixel 7 手機都跑（截圖存成 artifact）；
最後用 Render 一樣的 512 MB 單一容器，一邊瀏覽一邊重置示範資料，確認不會被 OOM 砍掉。

`permissions.lock` 記每個權限碼開啟哪些頁面與選單；PR 改到權限時，審閱者在 diff 裡就看得到。

## 分期

| 期 | 內容 |
| --- | --- |
| 0 骨架 | core、accounts、RBAC、三入口、htmx 模式、CRUD 基底、Celery 基底、任務中心、通知中心、系統設定、權限矩陣基本版、compose、CI |
| 1 售後 | 商品、基本客戶、訂單（狀態與查詢）、售後工單、AI 分類與準確率報表、seed_demo 完整資料、DRF 最小版 API、公開 demo 站 |
| 2 庫存與定價 | 庫存、跨模組流程、客戶專屬折扣、代客下單、報表註冊表、匯入匯出、前台 API、工單的待收貨／驗收／退款 |
| 3 客戶關係與 AI 查詢 | RFM 分群、客戶 360、中文問報表、AI 服務拆成 FastAPI、前台會員首頁、手機版驗證、可換 RabbitMQ |
| 追加 | 逐頁驗收、配色與 UI/UX、任務執行日誌、一頁式首頁、登入安全（防暴力破解、忘記密碼、裝置管理、雙重驗證）、API（樂觀鎖、Idempotency、版本與棄用）、個資欄位加密 |
| **4 打磨展示（進行中）** | 示範站唯讀、頁首切換角色、覆蓋率與型別檢查進 CI、表單錯誤焦點、權限矩陣查使用者、README 與操作影片 |
| 5 補功能（進行中） | 會員自動升級、AI 客服回覆草稿與串流、真的 AI 模型（自備金鑰）（已上線）；outbox 與 webhook |

每一期的細節表格與「試試看」步驟在 [各期功能細節](docs/appendix/phases.md)，第 3 期以後見[更新紀錄](docs/appendix/changelog.md)。

## 資料來源與授權

- 程式碼：MIT。
- 示範客戶的購買節奏取自 [UCI Online Retail II](https://doi.org/10.24432/C5CG6D)（Chen, D., 2012，CC BY 4.0）的抽樣，
  只用匿名客戶代號、發票、日期、商品代碼與數量；日期壓縮到最近 6 個月，商品對應到晴木選物的虛構商品。
  抽樣檔由 `scripts/build_uci_sample.py` 產生（GitHub Actions 的「產生 UCI 購買行為抽樣檔」）。
- 客戶姓名、電話、地址由 Faker（zh_TW）生成，都是假的；商品、品牌、店名都是虛構的。
- ECharts（Apache-2.0）、Tailwind CSS 與 DaisyUI（MIT）、htmx 與 Alpine.js（BSD／MIT）。
