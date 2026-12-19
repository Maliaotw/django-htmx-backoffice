# django-htmx-backoffice

Django + htmx 的後台模板，示範情境是一家虛構的台灣網路商店「晴木選物」的電商售後。
這是作品集：重點在分層、權限設計、可重複使用的 htmx 互動模式，以及把耗時工作安全地丟到背景。

目前是**第 0 期：骨架**。訂單、售後工單、AI 分類從第 1 期開始加。

## 一條指令跑起來

```bash
docker compose up --build
```

打開 <http://localhost:8000/console/login/>，在登入頁下方用示範帳號一鍵登入（每個角色一個帳號）。
web 啟動時會自動 migrate 並建立示範組織與帳號。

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

## 第 0 期做了什麼

| 項目 | 內容 |
| --- | --- |
| 分層 | foundation → platform → domain → integration → interfaces，只能往下 import，由 import-linter 在 CI 擋 |
| 權限 | 一份權限碼註冊表（「分類.功能.動作」），同時決定選單、頁面、資料範圍；每個碼只屬於一種身分（前台、後台、超管） |
| 部門範圍 | 角色可設「只看本部門」「本部門與下層」「全部」，`scoped(user, queryset, code)` 統一套用，不在 view 裡各寫各的 |
| 三入口 | 前台／後台／超級管理員各自的版型、選單與 session cookie |
| htmx 模式 | 列表與片段同一支 view（Django 6 template partials）、OOB 分頁與筆數、共用 Modal 表單（422／204 + HX-Trigger）、批次動作摘要、401 轉登入 |
| 範例頁 | 「部門、人員與角色」：搜尋、篩選、排序、分頁、Modal 新增編輯、批次啟用停用、部門範圍、稽核 |
| 稽核與軟刪除 | service 層寫入時記誰、何時、改了哪些欄位（前後值）；軟刪除預設濾掉，可還原 |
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
  integration[integration/flows 跨業務流程（第 2 期）]
  domain[domain 業務 app（第 1 期起）]
  subgraph platform
    tasks[tasks 任務中心]
    notifications[notifications 通知中心]
    sysconfig[sysconfig 系統設定]
  end
  subgraph foundation
    accounts[accounts 使用者、部門、角色、權限碼]
    core[core 基底 model、稽核、事件、註冊表]
  end
  interfaces --> integration --> domain --> platform --> foundation
  accounts --> core
```

- 三個入口互不 import，只共用 `web/shared`。
- 寫入動作都在 service 層：開頭呼叫 `authorize(user, code, obj)`，碼和資料範圍一起檢查；沒碼回 403，不在範圍內回 404（不讓人猜出資料存在）。
- 有效權限快取在 Redis，角色、部門或成員一改就讓受影響的人失效。
- 事件匯流排是同步的、在交易提交後派送；耗時的工作交給 Celery。第 2 期可升級成 outbox 表。

## 品質檢查

```bash
uv run ruff check . && uv run ruff format --check .
uv run lint-imports                                  # 分層規則
uv run python manage.py check                        # 權限宣告檢查
uv run python manage.py permissions_lock --check     # 權限碼 → 頁面的快照是否最新
uv run pytest                                        # 需要 PostgreSQL（DATABASE_URL）
```

CI（GitHub Actions）跑以上全部，另外建一次 Docker 映像檔。

`permissions.lock` 記每個權限碼開啟哪些頁面與選單；PR 改到權限時，審閱者在 diff 裡就看得到。

## 分期

| 期 | 內容 |
| --- | --- |
| **0 骨架（這一版）** | core、accounts、RBAC、三入口、htmx 模式、CRUD 基底、Celery 基底、任務中心、通知中心、系統設定、權限矩陣基本版、compose、CI |
| 1 售後 | 商品、基本客戶、訂單（狀態與查詢）、售後工單、AI 分類與準確率報表、seed_demo 完整資料、DRF 最小版 API、公開 demo 站 |
| 2 庫存與定價 | 庫存、跨模組流程、客戶專屬折扣、代客下單、報表註冊表、匯入匯出 |
| 3 客戶關係與 AI 查詢 | RFM 分群、客戶 360、自然語言問報表、Playwright 端到端測試、AI 服務拆成 FastAPI |

## 授權

MIT
