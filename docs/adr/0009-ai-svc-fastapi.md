---
summary: AI 呼叫為什麼拆成 FastAPI 服務 ai-svc、怎麼和 Django 溝通，以及示範站為什麼把它放在同一個容器
kind: adr
status: stable
updated: 2026-12-19
audience: developer
---

# 0009 AI 呼叫拆成 FastAPI 服務，示範站放在同一個容器

**狀態：** 採用（第 3 期）

## 背景

AI 呼叫的特性和後台其他部分不一樣：要等外部模型、可能很慢、會花錢、之後會有串流回應。
作品集也想展示「Django 為主、另一個小服務專做一件事」的常見架構，以及兩個服務之間的契約、驗證與失敗處理。

## 決定

- 新增 `ai_svc/`（FastAPI）。它不連資料庫、不 import Django，只收結構化請求、回結構化結果。後台的權限、遮罩、成本上限、呼叫紀錄仍在 Django 的 `platform/ai/gateway.py`。
- 兩邊共用 `ai_contracts/`（Pydantic schema），一改兩邊的測試一起跑。
- Django 每次呼叫簽一張 60 秒的 JWT（HS256、audience `ai-svc`、subject 是用途）；`Idempotency-Key` 讓重送不會重複呼叫模型；逾時與 5xx 重送、4xx 不重送；連續失敗就暫停呼叫。
- 示範站：ai-svc 跑在同一個 Render 免費容器裡，由 honcho 啟動、只綁 `127.0.0.1`。compose 裡是獨立服務。
- 灌示範資料時在 Django 程序裡直接用 ai-svc 的假模型規則，不經過 HTTP。

## 為什麼不選其他方案

- **另開一個 Render 免費網站服務：** 免費服務閒置會休眠，第一次 AI 呼叫要多等一次冷啟動；而且 ai-svc 會變成公開網址，要另外擋。
- **ai-svc 放在 Django 裡的另一個 app：** 看不出服務之間的契約與失敗處理，也就失去拆分要展示的東西。
- **獨立 repo 與獨立套件（uv workspace）：** 契約和服務都還小，同一個 repo、同一個映像、同一份 `uv.lock` 比較好維護。
  `ai_contracts` 和 `ai_svc` 是 repo 根目錄的兩個套件，邊界由 import-linter 擋著；要拆出去時只要搬目錄。

## 後果

- 好處：AI 的邊界清楚；Django 不知道背後是哪個模型；ai-svc 掛掉時工單照常由人處理，總覽頁看得到狀態。
- 代價：同一個 512 MB 容器多一個約 58 MB 的程序；Idempotency 的紀錄只放在 ai-svc 的記憶體，ai-svc 重啟後同一個請求可能再呼叫一次模型。
- 細節見[架構：AI 閘道](../architecture/platform.md#ai-svcai_svc)。
