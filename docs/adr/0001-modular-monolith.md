---
summary: 為什麼用一個 Django 專案分五層，而不是拆成多個服務
kind: adr
status: stable
updated: 2026-12-19
audience: developer
---

# 0001 模組化單體，五層只能往下 import

**狀態：** 採用（第 0 期）

## 背景

後台要同時有售後工單、訂單、庫存、價格、報表，之後還要加客戶分群和 AI 查詢。這些功能彼此會呼叫（退貨要動庫存、代客下單要算價格），
但團隊只有一個人，部署只能用免費方案的一個網站服務。

## 決定

一個 Django 專案，程式分五層：`foundation` → `platform` → `domain` → `integration` → `interfaces`，只能往下 import。
業務模組之間的流程（例如退貨核准後建退貨入庫單）放在 `integration/flows`，不讓 `domain` 的 app 互相呼叫。
規則寫在 `pyproject.toml` 的 import-linter 契約，CI 的 `lint-imports` 會擋下違規的 import。

## 為什麼不選其他方案

- **微服務：** 一個人維護多個服務、多個資料庫，交易一致性要靠分散式流程；免費方案也只給一個網站服務。
- **不分層的單一 Django 專案：** 一開始最快，但模組之間的依賴會越纏越緊，之後很難把一塊拆出去。

## 後果

- 好處：一個交易就能完成跨模組的寫入；新增業務模組只要在自己的 `registry.py` 註冊（見 [架構說明](../architecture/overview.md)）。
- 代價：要遵守分層，有時候要多寫一層 integration；import-linter 契約要跟著新 app 一起維護。
- 第 3 期的 AI 呼叫拆成獨立的 FastAPI 服務 ai-svc，由 Django 呼叫，那是第一個例外（見[決策 0009](0009-ai-svc-fastapi.md)）。
