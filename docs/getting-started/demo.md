---
summary: 示範站的帳號、角色、示範資料和示範腳本，以及怎麼重置
kind: explanation
status: stable
updated: 2026-12-19
audience: user
---

# 示範資料與示範站

示範資料寫在 `backoffice/integration/demo/`。它在整合層，可以用所有業務模組的 service。
公開示範站：<https://django-htmx-backoffice.onrender.com/accounts/login/>（`README.md`）。部署方式見 [deployment.md](../deployment/index.md)。

## 組織與帳號（`org.py`）

部門（`DEPARTMENTS`）：

```text
總經理室 hq
├── 客服部 cs
│   ├── 客服一組 cs-1
│   └── 客服二組 cs-2
├── 業務部 sales
├── 營運部 ops
├── 物流部 logistics
│   ├── 北倉 wh-north
│   └── 南倉 wh-south
└── 採購部 purchasing
```

`seed_org` 另外把 `cs` 的主管設成王主管、`hq` 的主管設成周店長。

角色（`ROLES`，欄位是 key、名稱、身分、範圍、說明）：

| key | 名稱 | 身分 | 範圍 | 說明 |
| --- | --- | --- | --- | --- |
| `customer` | 顧客 | `portal` | `own_dept` | 前台顧客（`portal.order.view`、`portal.ticket.create`） |
| `agent` | 客服專員 | `console` | `own_dept` | 處理本組的工單、驗收後退款（超過門檻送主管）、代客下單 |
| `cs-lead` | 客服主管 | `console` | `dept_tree` | 分派、核准退換貨與大額退款、看 AI 準確率 |
| `warehouse` | 倉管 | `console` | `own_dept` | 本倉的庫存、收貨入庫、退貨驗收、出貨、調撥、盤點、庫存報表、批次設定安全庫存 |
| `sales` | 業務 | `console` | `own_dept` | 客戶與訂單、建立客戶專屬價（大折扣送營運主管核准）、代客下單 |
| `manager` | 店長 | `console` | `all` | 看全部報表與人員、核准盤點、批次調整售價 |
| `ops-lead` | 營運主管 | `console` | `all` | 核准超過門檻的折扣、看價格規則與毛利 |
| `purchaser` | 採購 | `console` | `all` | 商品主檔與成本、進貨單、各倉庫存、批次調整售價 |

每個角色的完整權限碼清單在 `ROLES` 裡；重灌或 `--org-only` 時用這份把角色的權限碼還原。

帳號（`ACCOUNTS`）：

| Email | 姓名 | 身分 | 部門 | 角色 | 登入頁一鍵登入 |
| --- | --- | --- | --- | --- | --- |
| `customer@demo.test` | 林小晴 | 顧客 | 無 | `customer` | 顧客 |
| `agent@demo.test` | 陳客服 | 後台 | `cs-1` | `agent` | 客服專員 |
| `agent2@demo.test` | 張客服 | 後台 | `cs-2` | `agent` | 無 |
| `agent3@demo.test` | 黃客服 | 後台 | `cs-1` | `agent` | 無 |
| `cs-lead@demo.test` | 王主管 | 後台 | `cs` | `cs-lead` | 客服主管 |
| `warehouse@demo.test` | 李倉管 | 後台 | `wh-north` | `warehouse` | 倉管 |
| `sales@demo.test` | 吳業務 | 後台 | `sales` | `sales` | 業務 |
| `manager@demo.test` | 周店長 | 後台 | `hq` | `manager` | 店長 |
| `ops@demo.test` | 許營運 | 後台 | `ops` | `ops-lead` | 營運主管 |
| `purchaser@demo.test` | 鄭採購 | 後台 | `purchasing` | `purchaser` | 採購 |
| `superadmin@demo.test` | 系統管理者 | 超級管理員 | 無 | 無 | 超級管理員 |

登入頁把示範帳號放在帳號密碼表單上面，「店長」單獨一排、標「推薦先看這個」，因為店長看得到最多畫面。一鍵登入的按鈕清單是 `backoffice/interfaces/web/shared/auth_views.py` 的 `DEMO_ACCOUNTS`（9 個），只在 `DEMO_MODE` 開著時顯示；
`DemoLoginView` 在 `DEMO_MODE` 關掉時回 404。

登入後，三個入口的頁首都有「示範：目前角色」按鈕（`cotton/demo_switcher.html`），列出同樣 9 個帳號，按一下就換角色，不用登出：表單送到同一個 `DemoLoginView`，換到別的入口時一樣走 60 秒、只能用一次的交接票。
帳號密碼是 `seed_demo --password` 的預設值 `demo-password-2026`。

## 產生哪些資料

`reset.seed_all(customers=2000, seed=42, ...)` 用固定亂數種子 `random.Random(seed)`，每次結果相同。順序與內容：

| 步驟 | 函式 | 內容 |
| --- | --- | --- |
| 組織 | `org.seed_org` | 上面的部門、角色、帳號 |
| 商品 | `business.seed_catalog` | 讀 `fixtures/catalog.yaml`：3 個大分類、8 個子分類、48 個商品，依規格組合展開成 147 個 SKU |
| 客戶與訂單 | `business.seed_customers_and_orders` | 預設 2000 位客戶加上林小晴（`C-000000`，金卡）。購買節奏取自 `fixtures/uci_sample.csv.gz`（UCI Online Retail II 抽樣，CC BY 4.0），日期線性壓縮到最近 6 個月；檔案不在時改用生成的序列。姓名、電話、地址用 Faker `zh_TW`。等級比例 `TIER_WEIGHTS`：一般 70、銀卡 18、金卡 9、企業 3 |
| 林小晴的訂單 | `business._demo_customer_orders` | 3 張：2 天前送達（T 恤 M 號 1 件加廚房用品 2 件，給換尺寸用）、配送中的耳機、35 天前完成的寢具（已超過退換貨期限） |
| 工單 | `business.seed_tickets` | `fixtures/tickets.yaml` 的 300 則已標註繁中描述。前 80%（`history_ratio`）是已結案的歷史工單，有 AI 建議與人工審核紀錄；其餘分佈在新建、待分派、處理中、待顧客回覆、待核准。顧客選的類型八成正確。AI 結果用 `FakeLLMClient` 產生 |
| 林小晴的工單 | `business.seed_demo_customer_ticket` | 一張待顧客回覆的耳機配送詢問，由張客服處理 |
| 庫存 | `inventory_seed.seed_inventory` | 見下方 |
| 退換貨 | `returns_seed.seed_returns` | 見下方「腳本 2」 |
| 定價 | `pricing_seed.seed_pricing` | 見下方「腳本 3」，另有分群活動「需喚回客戶回流 9 折」（見「腳本 4」） |
| 客戶關係 | `crm_seed.seed_crm` | 見下方「腳本 4」 |
| 權杖 | `tokens.issue_demo_token` | 陳客服與王主管各一把公開權杖 |

`business.py` 直接寫資料表（不走 service），因為要回填過去的時間；`returns_seed.py`、`pricing_seed.py` 與 `crm_seed.py` 全部走真的 service
和流程 handler，所以庫存異動、通知、稽核都和線上操作一樣。

庫存（`inventory_seed.py` 的說明）：

- 倉庫：北倉 `WH-N`、北倉瑕疵倉 `WH-N-D`、南倉 `WH-S`；供應商 4 家（`SUPPLIERS`）。
- 近 30 天（`WINDOW_DAYS`）的訂單寫「銷售預留」與「出貨」異動；還沒出貨的訂單只寫預留。
- 進貨單：已入庫、部分入庫、在途（其中一張過了預計到貨日）、草稿各有幾張。
- 盤點：北倉一張已核准（含兩筆差異）、南倉一張待審核。
- 期初 = 目標結存減窗口內所有異動，所以每一列「異動後在庫」都是真的累計值。
- 刻意讓 5 個 SKU 低於安全庫存。

最後一次重灌的時間與統計寫在 `DemoState`（`key="default"`），`summary` 裡有 `seed_version`。
超管的 `/superadmin/demo/` 頁顯示這份摘要和目前的客戶、訂單、工單數。

## 示範腳本

腳本編號沿用規格文件，程式裡出現的是 1、2、3、4、5。

### 腳本 1：前台申請換貨到主管核准

`README.md` 的「3 分鐘看重點」第 1 到 4 步，`tests/e2e/test_phase1_flows.py` 自動走一次：

1. 「顧客」登入，我的訂單，申請售後，選品項、說明、送出。
2. 「客服專員」登入，打開剛建的工單。右欄的 AI 建議是背景任務產生的，可以全部採用、依勾選採用或忽略。
3. 指派給自己、回覆顧客、送主管核准。客服專員看不到「核准」按鈕。
4. 「客服主管」登入，待核准，核准。顧客在前台看到結果和通知。

後半段在 `tests/e2e/test_phase2b_returns.py`：倉管驗收舊品、在訂單頁出貨換貨出貨單、客服結案。

### 腳本 2：退貨驗收與退款

`returns_seed.py` 準備的資料：

- 林小晴退 2 件居家用品：已核准、等寄回北倉。
- 一張大額退貨已驗收，客服申請的退款超過門檻，等王主管核准。
- 一張小額退貨已退款結案。
- 換貨：北倉一張已驗收待出貨、南倉一張等顧客寄回（新品已預留）。

步驟（`README.md` 第 2 期 2b）：「倉管」登入，退貨驗收，林小晴的退貨填一件良品一件瑕疵，異動紀錄看得到兩個倉；
「顧客」登入看到待退款；「客服專員」在退換貨進度按退款；「客服主管」在儀表板核准大額退款。

### 腳本 3：客戶專屬價與代客下單

`pricing_seed.py` 準備的資料：

- 等級折扣：銀卡 97 折、金卡 95 折、企業客戶 92 折（營運主管建立，沒超過門檻直接生效）。
- 數量級距：3C 配件同品項 5 件以上再 95 折（可疊加）。
- 客戶專屬價：森野設計工作室年度合約 88 折（業務建立、營運主管核准）、光合室內設計有限公司春季專案 8 折（等營運主管核准）。
- 兩筆代客下單（陳客服替森野設計、吳業務替一位金卡客戶），庫存不夠的商品會跳過。
- 主角鹿角咖啡有限公司（企業客戶）還沒有專屬價。前 3 位企業客戶的名字改成 `COMPANIES` 這三個。

步驟（`README.md` 第 2 期 2c）：「業務」登入，客戶搜尋「鹿角咖啡」，建立 85 折專屬價，先試算再送出；
「營運主管」登入，在儀表板核准；「客服專員」代客下單，右邊寫出套用了哪幾條規則。

### 腳本 4：客戶分群、客戶 360 與匯出名單

`crm_seed.py` 準備的資料：

- 兩次 RFM 分群：`rfm.recompute(at=現在 - 14 天)` 和 `rfm.recompute(at=現在)`，所以客戶 360 頁看得到「上次分群是「…」。」。
- 林小晴（`C-000000`）3 筆互動紀錄：陳客服的來電「詢問保溫瓶換貨進度」、吳業務的 Email「寄送金卡會員年度優惠」、陳客服的備註「偏好晚上 7 點後聯絡」。
- 「需喚回」裡消費最高的 3 位，各有一筆吳業務的去電「回流關懷電話：沒接，留言」，待追蹤日期是 3 天後。
- `pricing_seed.py` 的分群活動「需喚回客戶回流 9 折」（吳業務建立，9 折沒超過門檻，直接生效）。

第 3 期 3a 調整的示範角色權限碼：

| 角色 | 加上的碼 |
| --- | --- |
| 客服專員 | `customers.interaction.view`、`customers.interaction.create` |
| 客服主管 | `customers.segment.view`、`customers.interaction.view`、`customers.interaction.create` |
| 業務 | `customers.segment.view`、`customers.segment.recompute`、`customers.interaction.view`、`customers.interaction.create`、`dataio.export.run` |
| 店長 | `customers.segment.view`、`customers.segment.recompute`、`customers.interaction.view` |
| 營運主管 | `customers.segment.view` |

步驟（`tests/e2e/test_phase3a_crm.py` 自動走一次，手動步驟見[業務從分群找回流客戶並匯出名單](../manual/scenarios/segment-export.md)）：
「業務」登入，儀表板看到「即將流失的高價值客戶」；選單「客戶分群」點「需喚回」，打開一位客戶的客戶 360 頁，
在「互動紀錄」頁籤新增一筆去電；回到名單按「匯出「需喚回」名單」，任務中心看到完成，通知中心按「下載檔案」下載 CSV。
同一個檔案也在手機寬度（390 px）檢查客戶 360 頁和客戶分群頁沒有左右捲動。

### 腳本 5：權限邊界

`README.md` 的「3 分鐘看重點」第 5 步與 `tests/e2e/test_phase1_flows.py`：客服一組看不到客服二組的工單（網址直接打也是 404）、
客服專員不能核准、後台帳號進不了 `/superadmin/`、超級管理員的稽核紀錄看得到每一步。

## 重置

| 方式 | 做什麼 |
| --- | --- |
| `uv run python manage.py seed_demo` | 清空重灌全部（`--customers`、`--seed`、`--password` 可調） |
| `uv run python manage.py seed_demo --org-only` | 只建或更新部門、角色、帳號 |
| `uv run python manage.py seed_demo --if-stale 20` | 資料不存在、版本不同或超過 20 小時才重灌，否則同 `--org-only` |
| 超管 `/superadmin/demo/` | 背景跑 `demo.reset`（`manual=True`），10 分鐘內只能按一次 |
| 每日排程 | `ENVIRONMENT=demo` 時在 `demo.reset_hour`（預設 4 點）跑 `demo.reset` |

`ENVIRONMENT=prod` 時以上全部拒絕。

`reset.wipe()` 清掉的東西：工單與 AI 審核紀錄、匯入工作、客戶互動紀錄、分群計算與快照、價格規則、已處理事件、退款、庫存的全部資料表、供應商、訂單、
客戶、商品、分類、AI 呼叫紀錄、通知與通知偏好、任務紀錄、稽核紀錄、API 權杖、系統設定（包含功能開關，回到預設值）、編號序列。
不在 `ACCOUNTS` 裡的帳號、不在 `ROLES` 裡的角色、不在 `DEPARTMENTS` 裡的部門也一起刪掉。
重灌的最後會 `cache.clear()`。`/superadmin/demo/` 按下重置後的提示寫著：完成後所有人都要重新登入。

## 公開的唯讀權杖

`backoffice/foundation/accounts/services/tokens.py`：

- 每次重灌時 `issue_demo_token` 替陳客服（`agent@demo.test`）與王主管（`cs-lead@demo.test`）各發一把，
  `is_demo=True`，有效期是重灌後 2 天。舊的示範權杖先刪掉。
- scope 是 `DEMO_TOKEN_SCOPES = ["*.view", "aftersales.ticket.reply", "aftersales.ticket.edit"]`。
  有效權限 = 角色的碼 ∩ scope，所以兩把都沒有 `aftersales.ticket.approve`，不能核准。
- 明碼不存資料庫。`demo_plaintext(email, issued_at)` 用 `SECRET_KEY` 對 email 與重灌時間做 HMAC 推出來，所以每次重灌就換一把。
- 後台 `/console/api/`（`ApiGuideView`）在 `DEMO_MODE` 開著時印出這兩把權杖的明碼。貼到 `/api/v1/docs` 的 Authorize 就能試。

```bash
TOKEN=bo_pat_...   # 從 /console/api/ 複製
curl -H "Authorization: Bearer $TOKEN" https://django-htmx-backoffice.onrender.com/api/v1/me
```

`aftersales.ticket.edit` 除了採納 AI 建議，也涵蓋修改分類、轉待顧客回覆與送主管核准（見 `backoffice/domain/aftersales/registry.py`
的說明），所以這把權杖可以做這些動作。API 的規則見 [api.md](../api/index.md)。

## 操作影片

repo 裡有一支約 3 分鐘、沒有旁白、畫面下方有字幕的操作影片（`docs/assets/demo/demo.mp4`），README 首頁有連結。
影片由 `scripts/demo_video.py` 照劇本自動錄：用 Playwright 開真的瀏覽器點過示範資料，再用 ffmpeg 轉成 mp4。
改了劇本的 PR 會由「示範影片」workflow 自動重錄，並把新影片 commit 回那個分支；本機要錄的話：

```bash
docker compose up -d --wait
E2E_BASE_URL=http://localhost:8000 uv run python scripts/demo_video.py --out docs/assets/demo
```

想配旁白，可以拿這支當底片另外錄音再合成；劇本每一段的字幕就是旁白稿。
