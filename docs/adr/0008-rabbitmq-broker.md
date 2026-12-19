---
summary: 背景任務的佇列為什麼可以換成 RabbitMQ、為什麼 Redis 仍然要留著，以及免費方案帶來的限制
kind: adr
status: stable
updated: 2026-12-19
audience: operator
---

# 0008 背景任務的佇列可以換成 RabbitMQ

**狀態：** 採用（第 3 期）

## 背景

第 0 到 2 期的 Celery broker 是 Redis。示範站用的 Render 免費 Key Value 沒有持久化，服務重啟時佇列會被清空，
排隊中的任務從此停在「排隊中」。另外，作品集想展示常見的生產架構：任務放在專門的訊息佇列，Redis 只做快取和鎖。

## 決定

- `CELERY_BROKER_URL` 沒設就用 `REDIS_URL`，設成 `amqp://` 或 `amqps://` 就走 RabbitMQ。兩種都要能跑，不寫死。
- 本機與 CI 的 `docker-compose.yml` 多一個 `rabbitmq:4-alpine` 服務，worker 和 beat 走它；CI 的 e2e 會檢查 worker 真的連上 RabbitMQ。
- 示範站要用的話，接 CloudAMQP 的免費方案（Little Lemur）。註冊和把網址貼到 Render 是帳號擁有者的步驟，沒做之前照舊用 Redis。
- Redis 留著：快取、`non_reentrant` 的鎖、有效權限快取都用它。
- 不管 broker 是誰，任務都可能遺失（換 broker、worker 被停掉），所以加上 `recover_stale`：開機時跑一次，之後每 15 分鐘檢查，
  把排隊太久或執行太久的紀錄標成失敗並通知建立者，讓人按重試。

## 為什麼不選其他方案

- **只用 Redis 並開持久化：** Render 免費 Key Value 不提供持久化。
- **RabbitMQ 自己架在同一個容器：** 免費網站服務的記憶體很少，而且容器重啟一樣會清空。
- **Amazon SQS 等雲端佇列：** 要信用卡或付費帳號，違反「先用免費額度」的前提。

## 後果

- 好處：任務改放在有持久化的佇列，服務重啟不再丟任務；本機和 CI 跑的是和正式環境同一種架構。
- 代價：多一個外部服務要管。CloudAMQP 免費方案的連線數與每月訊息數有上限，所以每個程序最多開 2 條連線、不送任務事件，
  worker 關掉 gossip、mingle、heartbeat；Flower 之類需要任務事件的監控工具在這個設定下看不到即時事件。
- 設定步驟見[部署](../deployment/index.md#rabbitmqcloudamqp)。
