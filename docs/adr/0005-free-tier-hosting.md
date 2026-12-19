---
summary: 示範站為什麼部署在 Render 免費網站服務加 Neon 免費 PostgreSQL，以及因此接受的限制
kind: adr
status: stable
updated: 2026-12-19
audience: operator
---

# 0005 示範站部署在 Render 與 Neon 的免費方案

**狀態：** 採用（第 0 期）

## 背景

作品集要有一個能直接打開的示範站，但不花錢。需要網站、Celery 背景任務、Redis 和 PostgreSQL。

## 決定

- Render 免費網站服務跑 Docker 映像，gunicorn、Celery worker、beat 用 `entrypoint.sh all-in-one` 放在同一個容器。
- Render 免費 Key Value 當 Redis。
- 資料庫用 Neon 免費 PostgreSQL，因為 Render 的免費 PostgreSQL 30 天後會被刪除。
- 設定寫在 `render.yaml`，main 分支更新後自動部署。

## 為什麼不選其他方案

- **自己的主機或付費方案：** 違反「先用免費額度」的前提。
- **web 和 worker 分開兩個服務：** 免費方案只給一個網站服務，背景 worker 要付費。

## 後果

- 好處：零成本，部署設定都在 repo 裡。
- 代價：閒置 15 分鐘會休眠，第一次打開要等大約 1 分鐘；休眠時背景任務也停，所以每日重置改成「開機時發現資料超過 20 小時就重灌」。
- 細節見 [部署](../deployment/index.md)。
