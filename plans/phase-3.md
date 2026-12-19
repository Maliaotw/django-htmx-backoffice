# 第 3 期計畫：客戶關係與 AI 查詢（已完成，2026-12-20）

格式照 AGENTS.md 的「多段計畫」：一個 PR 一個可驗證的改變，每段的勾選框都要有證據才算完成。
來源：系統規格的分期路線圖第 3 期（完成標準：demo 腳本 4 點得完）、API 規格第 3 期、第 1 期報告加的前台會員首頁、
2026-12-19 使用者要求的手機版功能驗證。

## 這期改什麼

業務可以看 RFM 分群、從客戶 360 頁看完一位客戶、把「需喚回」名單匯出；店長可以在報表中心用中文問資料；
顧客登入前台先看到會員首頁；AI 呼叫拆成獨立的 FastAPI 服務；桌面與手機都實際驗證過。

## 落地順序與相依

```
P0 工作流與計畫 ──┐
3a 客戶關係 ──────┼─→ 3m 手機版驗證 ─→ 3q RabbitMQ ─→ 3b ai-svc ─→ 3c 中文問報表 ─→ 3d 會員首頁與交付
```

- P0 與 3a 互不相依（P0 只動文件與設定），各自從 main 開分支。
- 3m 在 3a 之後，讓手機測試也涵蓋新的客戶頁。
- 3c 要用 3b 的 `/v1/report-query/plan`，所以排在 3b 後。
- 3d 的會員首頁要用 3a 的分群與定價規則。

## 不做（之後）

- webhook（要先有 outbox 才可靠）、客服回覆草稿與 SSE 串流（所以 Django 先不改 ASGI）。
- 自訂分群條件建立器、報表問答「存成報表」、超過 5 秒轉背景任務。
- ai-svc 在 Render 上不另開服務：跟 web、worker 同一個免費容器，只聽 127.0.0.1；compose 裡是獨立服務。
  理由：不用開新服務、沒有第二次冷啟動；代價是共用 512 MB 記憶體（3b 要量）。

---

## P0 chore(agents)：AI 代理工作流與第 3 期計畫

- [x] 相依：無
- [x] 檔案：`AGENTS.md`、`CLAUDE.md`、`.claude/settings.json`、`docs/guides/agent-workflow.md`、`mkdocs.yml`、`plans/phase-3.md`
- [x] 改變：寫下 repo 的工作流（參考 pstack），Claude Code 開這個資料夾時會讀到；建議安裝 pstack plugin（不代裝）
- [x] 驗證：`mkdocs build --strict` 通過；CI 綠（#11 已合併）

## 3a feat(customers)：RFM 分群、客戶 360、互動紀錄、分群名單匯出

- [x] 相依：無
- [x] 檔案：`domain/customers`（Interaction、SegmentRun、SegmentSnapshot、segments.py）、`integration/crm`（rfm、overview、每晚任務）、
  `domain/pricing`（分群活動規則）、`integration/reporting`（分群客戶名單）、`interfaces/web/console`（分群頁、客戶列表、客戶 360、儀表板）、
  `interfaces/api/v1/customers.py`、示範資料、文件、測試
- [x] 改變：每晚依 R／F／M 打 1–5 分分 7 群；分群頁有卡片與 R×F 熱度圖，點了跳到篩好的客戶列表；
  客戶 360 有頁籤（概覽時間軸、訂單、工單、互動）、分群說明、適用的價格規則；列表可直接匯出這個分群的名單
- [x] 結果：吳業務登入 → 客戶分群 → 點「需喚回」→ 匯出名單 → 任務中心完成 → 通知附下載連結（腳本 4）
- [x] 單元：分數與分群規則、重算、互動權限、範圍、匯出遮罩、API
- [x] 實測（桌面）：示範站跑完腳本 4；客服看 360 只看得到自己範圍的工單
- [x] 實測（手機）：客戶列表、客戶 360、分群頁在手機寬度沒有橫向捲動、按鈕點得到
- [x] 效能：1,500 位客戶重算分群的耗時（目標 < 5 秒）

## 3m test(e2e)：手機版功能驗證

- [x] 相依：3a
- [x] 檔案：`tests/e2e/`（手機裝置設定）、有破版的 template、CI
- [x] 改變：Playwright 以手機裝置跑前台（訂單、售後申請、工單回覆、個人資料）、倉管盤點、客服主管核准（工單、大額退款）、
  營運主管核准折扣，以及每個角色的主要列表；檢查沒有橫向捲動、主要按鈕在畫面內可點
- [x] 結果：CI 的 e2e 多一組手機測試，全綠；修掉找到的破版
- [x] 實測（手機）：示範站用手機寬度點過同一組流程

## 3b feat(ai-svc)：AI 呼叫拆成 FastAPI 服務

- [x] 相依：3m
- [x] 檔案：`ai_svc/`（FastAPI）、`ai_contracts/`（兩邊共用的 Pydantic schema，uv workspace）、`platform/ai/clients.py`（RemoteLLMClient）、
  Dockerfile、compose、Procfile、CI
- [x] 改變：假模型規則搬到 ai-svc；Django 每次簽 60 秒的 JWT 呼叫；Idempotency-Key 防重複扣費；`/healthz` `/readyz` `/metrics`；
  連續失敗暫停呼叫、工單照常由人處理
- [x] 結果：工單 AI 建議照常出現，AICall 記錄的供應商是 ai-svc
- [x] 單元：契約測試（兩邊同一份 schema）、JWT 過期與錯誤 audience 被拒、逾時與 5xx 重試、4xx 不重試
- [x] 實測：示範站顧客開單後後台出現 AI 建議；`/metrics` 只在容器內可連
- [x] 效能：all-in-one 容器的記憶體（ai-svc 的 RSS），加進去後總量要留餘裕

## 3q feat(tasks)：Celery broker 可換成 RabbitMQ（CloudAMQP 免費方案）

使用者 2026-12-19 加進第 3 期。

- [x] 相依：無（排在 3b 前）
- [x] 檔案：`config/settings`、`docker-compose.yml`、`docker/entrypoint.sh`、`Procfile.all-in-one`、`render.yaml`、`platform/tasks`、CI、部署文件、ADR
- [x] 改變：`CELERY_BROKER_URL` 可以是 amqps（沒設就沿用 Redis）；Redis 只留給快取與 non_reentrant 鎖；worker 關掉 gossip、mingle、heartbeat 省訊息額度；
  開機時把卡在「排隊中」太久的任務標失敗（可重試），因為 Key Value 免費版重啟會清空佇列
- [x] 結果：compose 與 CI 用 RabbitMQ 跑完整套 e2e；正式站在使用者貼上 CloudAMQP 網址前維持 Redis
- [x] 使用者的步驟：註冊 CloudAMQP（Little Lemur，選新加坡或東京）、把 amqps 網址貼到 Render 的 `CELERY_BROKER_URL`
- [x] 實測：換成 RabbitMQ 後示範站匯出、AI 分類照常完成

## 3c feat(reports)：報表中心用中文問 AI

- [x] 相依：3b
- [x] 檔案：`platform/ai`（report-query 用途）、`integration/reporting`（期間參數）、`interfaces/web/console/pages/reports`、API、ai-svc 的 plan 端點
- [x] 改變：模型只拿到「這個人有權限的報表」清單，回傳選哪份與參數；先顯示「我會執行『…』，參數…」條件籤，
  再走跟人工打開報表同一條路執行；答不出來就說沒有並推薦最接近的報表
- [x] 結果：店長問「上個月退貨原因」得到退換貨原因報表；客服主管問庫存問題得到「沒有你能看的報表」
- [x] 單元：模型回不存在或沒權限的報表會被拒、參數驗證、範圍註記
- [x] 實測（桌面＋手機）：示範站問三個問題（答得出、答不出、沒權限）

## 3d feat(portal)：前台會員首頁、文件、驗收清單

- [x] 相依：3a、3c
- [x] 檔案：`interfaces/web/portal`、文件、驗收清單
- [x] 改變：顧客登入先到 /me/：等級與升級進度、目前適用的優惠（等級、分群活動、專屬價）、進行中的售後、最近訂單
- [x] 實測（桌面＋手機）：林小晴登入看到會員首頁；整期驗收清單分桌面與手機

---

## 結果

| 段 | PR | 實測 |
| --- | --- | --- |
| P0 工作流 | #11 | — |
| 外掛設定 | #13 | 雲端環境裝好 7 個外掛；新 session 沒登入 Claude Code，無法實際開一次確認 |
| 3a 客戶關係 | #12 | 示範站桌面跑完腳本 4；重算 1,486 位客戶 0.36 秒 |
| 3m 手機驗證 | #14 | CI 用 Pixel 7 全綠；找到並修好手機選單打不開 |
| 3q RabbitMQ | #15 | compose 與 CI 走 RabbitMQ；示範站要接 CloudAMQP 需要帳號擁有者註冊並貼網址，還沒接 |
| 3b ai-svc | #16 | 示範站總覽顯示 ai-svc 正常；ai-svc 程序約 58 MB |
| 錯誤紀錄 | #17 | 用來查出示範站 204 的問題 |
| 3c 中文問報表 | #18 | 對抗審查找到 5 個問題，都先寫成失敗測試再修 |
| 3d 會員首頁 | #19、#21 | 示範站顧客登入直接到會員首頁；升級進度由單元測試確認（示範顧客是金卡，不顯示） |
| 204 修正 | #20 | 示範站登出、全部標為已讀、問報表「執行」都正常，不再跳錯誤 |
| 手機細修 | #22 | 示範站手機寬度：金額軸顯示「萬」、表格有千分位、Esc 關選單 |

沒做：自備 API 金鑰接真模型、等級自動升級、把問答存成報表、自訂分群條件、Webhook。
