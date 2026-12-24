---
summary: 對外事件為什麼先寫 outbox 表再用 webhook 送出，以及簽章、重試、去重怎麼做
kind: adr
status: stable
updated: 2026-12-24
audience: developer
---

# 0013 對外事件用交易式 outbox，webhook 簽章並至少送一次

**狀態：** 採用（第 5 期）

## 背景

訂單付款、出貨、工單建立這類事件，外部系統（ERP、物流、行銷工具）想即時知道。
原本的事件匯流排（`foundation/core/events.py`）只在程序內、交易提交後呼叫 handler，有兩個問題：

- **雙寫**：如果 service 寫完資料庫再直接打外部 HTTP，資料庫成功、HTTP 失敗（或反過來）就不一致。
- **程序掛掉就沒了**：交易提交後、handler 跑完前 worker 重啟，事件不會再送。

## 決定

1. **交易式 outbox**：registry 宣告成 `outbox_event` 的事件，`events.publish()` 在**同一個交易**裡寫一筆 `OutboxEvent`。交易回滾，事件也不見；交易成功，事件一定在表裡。
2. **派送和寫入分開**：交易提交後馬上排一次 `webhooks.relay`（兩秒內只排一次），把還沒派送的事件展開成每個訂閱端點一筆 `WebhookDelivery`；每分鐘的 `webhooks.sweep` 補送沒被即時處理的。展開時用 `SELECT … FOR UPDATE SKIP LOCKED`，兩個 worker 同時跑也不會重複。
3. **至少送一次（at-least-once）**：送出前用條件式 `UPDATE` 搶租約（`next_attempt_at` 往後推 60 秒），打 HTTP 時不握資料列鎖。失敗照 30 秒、2 分、10 分、30 分、1 小時退避，次數到了（`webhooks.max_attempts`，預設 5）進失敗區，可以在超管頁手動重播。
4. **簽章**：`X-Qingmu-Signature: sha256=HMAC(密鑰, "時間戳.內容")`，時間戳另外放 `X-Qingmu-Timestamp`，接收端拒收超過 5 分鐘的請求（擋重放）。密鑰用欄位加密存（`EncryptedCharField`）。
5. **接收端用事件編號去重**：同一事件重試、重播會再送，`X-Qingmu-Event-Id`（也是內容裡的 `id`）不變。內建收件匣（`/hooks/inbox/<端點>/`）示範這個做法。
6. **瘦事件**：內容只放編號（例如 `order_id`），接收端要細節再打 API，避免個資跟著 webhook 外流，也避免送出時的資料和接收時不一致。
7. **擋 SSRF**：外部端點只收 https，主機解析出來的位址不能是內網、loopback、link-local；每次送出前重新解析，擋 DNS rebinding。不跟隨轉址。示範站的端點管理是唯讀，訪客只能用內建收件匣。

## 為什麼不選其他方案

- **service 裡直接打 HTTP**：雙寫問題；外部慢或掛掉會拖垮使用者的請求。
- **只用 Celery 任務送**：交易提交和排任務之間掛掉就遺失；Redis 免費方案重啟會清空佇列（見[決策 0010](0010-task-log-tiers.md) 的任務遺失問題）。outbox 在資料庫裡，掛掉也還在。
- **CDC（Debezium 讀 WAL）**：可靠但要多一套 Kafka／Connect，免費方案放不下，規模也用不到。
- **恰好一次（exactly-once）**：跨系統做不到，實務上都是至少一次加接收端去重。

## 後果

- 每個對外事件多一次 INSERT，量很大時 outbox 表要定期清（目前跟示範資料一起重灌）。
- 送達順序不保證：重試的會比新的晚到。接收端用 `occurred_at` 判斷先後。
- 新增對外事件只要在模組的 `registry.py` 加一行 `r.outbox_event(...)`，service 照常 `events.publish()`。
