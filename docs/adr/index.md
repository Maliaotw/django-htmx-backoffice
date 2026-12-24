---
summary: 重要設計決定的紀錄：當時的背景、選了什麼、放棄了什麼、代價是什麼
kind: explanation
status: stable
updated: 2026-12-19
audience: developer
---

# 決策紀錄

每份紀錄寫一個決定：狀態、背景、決定、為什麼不選其他方案、後果。決定改了就新寫一份，舊的狀態改成「已取代」並連過去，不改寫舊的內容。

| 編號 | 決定 | 狀態 |
| --- | --- | --- |
| [0001](0001-modular-monolith.md) | 模組化單體，五層只能往下 import | 採用 |
| [0002](0002-permission-codes-and-department-scope.md) | 自訂權限碼加部門範圍，不用 Django 內建權限 | 採用 |
| [0003](0003-drf-for-api.md) | REST API 用 Django REST framework | 採用 |
| [0004](0004-fake-ai-on-demo.md) | 示範站用假的 AI 模型 | 採用 |
| [0005](0005-free-tier-hosting.md) | 示範站部署在 Render 與 Neon 的免費方案 | 採用 |
| [0006](0006-csv-only-export.md) | 匯出和匯入只做 CSV | 採用 |
| [0007](0007-docs-site-in-repo.md) | 說明文件放在 repo，用 MkDocs 建置、由 Django 提供 | 採用 |
| [0008](0008-rabbitmq-broker.md) | 背景任務的佇列可以換成 RabbitMQ | 採用 |
| [0009](0009-ai-svc-fastapi.md) | AI 呼叫拆成 FastAPI 服務，示範站放在同一個容器 | 採用 |
| [0010](0010-task-log-tiers.md) | 任務執行日誌分三層存：資料庫摘要、Redis 即時尾段、gzip 分段檔 | 採用 |
| [0011](0011-session-pat-not-jwt.md) | 對外用 session 加 PAT，JWT 只用在服務之間 | 採用 |
| [0012](0012-byo-ai-key.md) | 真的 AI 模型用訪客自備的金鑰 | 採用 |
| [0013](0013-transactional-outbox-webhooks.md) | 對外事件用交易式 outbox，webhook 簽章並至少送一次 | 採用 |
