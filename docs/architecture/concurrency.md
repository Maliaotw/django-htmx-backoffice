---
summary: 同時有很多人改同一筆資料時怎麼不出錯：庫存的列鎖、固定鎖順序、版本號（ETag）、訂單編號的排隊點與死結的處理
kind: explanation
status: stable
updated: 2026-12-22
audience: developer
---

# 並發控制

這個系統用三種做法處理「很多人同時改同一筆資料」，每種都有測試證明：

| 做法 | 用在哪裡 | 怎麼做 | 衝突時 |
| --- | --- | --- | --- |
| 悲觀鎖 | 庫存預留、出貨、調整、退款 | 交易裡用 `select_for_update()` 鎖住那一列，其他交易排隊 | 後來的交易等到鎖放開，看到最新數量再判斷 |
| 版本號（ETag／If-Match） | 工單、進貨單、價格規則 | 先鎖列再比對 `If-Match` 帶來的版本，改完版本加 1 | 版本不符回 412 |
| 資料庫檢查條件 | 庫存水位 | `CheckConstraint`：在庫和保留量都不能是負數 | 就算程式有漏洞，資料庫也會拒絕寫入 |

## 庫存：不會超賣

所有改庫存數量的動作都經過 `domain/inventory/services` 的 `_move()`：在同一個交易裡鎖住
`StockLevel`、檢查可用量、更新結存、寫一筆流水帳。檢查和寫入之間別人插不進來，所以不會兩個人都看到「還有 1 件」。

`tests/test_concurrency.py::test_twenty_reservations_race_at_the_stock_layer` 開 20 條執行緒、每條用自己的資料庫連線，
同時預留只剩 1 件的大衣：只有 1 個成功，其餘 19 個是「庫存不夠」。把 `_lock_level()` 裡的 `select_for_update()` 拿掉再跑，
同一個測試會有 8 個左右成功（超賣）。

## 多個品項：固定鎖的順序

一張單有好幾個品項時，`record_reserve_many()` 先依 SKU 的 id 排序再逐一上鎖。

沒排序的話，A 單「T 恤、大衣」和 B 單「大衣、T 恤」同時進來，A 鎖住 T 恤、B 鎖住大衣，接著互相等對方手上的那一把：
Postgres 會偵測到死結並砍掉其中一個交易（`deadlock detected ... while locking tuple ... in relation "inventory_stocklevel"`）。
`test_reserving_items_in_opposite_order_does_not_deadlock` 在兩邊都拿到第一把鎖之後讓它們會合，確定會交錯；排序之後兩張單都成功。

所有交易用同一個順序拿鎖，是避免死結最根本的方法。其他配套：

- 交易越短越好：代客下單先在鎖外算好價格，鎖內只檢查和寫入。
- 真的遇到死結或可序列化衝突（SQLSTATE `40P01`、`40001`），API 回 `409 concurrency_conflict` 加 `Retry-After: 1`，
  讓用戶端重送，不是 500。
- 不想等鎖的地方可以用 `select_for_update(nowait=True)` 立刻失敗；消化工作佇列可以用 `skip_locked=True` 跳過別人正在處理的列。

## 訂單編號：一個排隊點

`foundation/core/ids.py` 的 `next_number("O")` 用 `select_for_update()` 鎖住當天的 `Sequence` 列再加 1。
這把鎖在外層交易（整張下單）結束前都不會放開，所以**同一天的所有下單其實是一張一張排隊**：

- 好處：代客下單的整個流程（建單、預留庫存）自然序列化，`test_twenty_buyers_race_for_the_last_coat_only_one_wins`
  從 API 打 20 個請求也只成立 1 張。
- 代價：這是一個熱點列，下單量大時會成為瓶頸；也代表從 `place_order` 進來永遠碰不到上面的死結，
  但換貨、之後的前台下單或批次匯入只要不經過編號就會直接遇到，所以鎖順序還是要固定。
- 之後要提高吞吐量，可以把編號改成 Postgres 的 `SEQUENCE`（`nextval()` 不跟著交易鎖住，代價是取消的單會留下跳號），
  或先在獨立的短交易裡取號。

## 防重送：Idempotency-Key 的原子佔位

同一把 Idempotency-Key 同時送好幾次，執行前先用 `cache.add()`（Redis 的 `SET NX`）搶一筆「處理中」佔位，
只有搶到的請求會執行，其他回 409 `idempotency_in_progress`。細節與測試見 [API 的冪等段](../api/index.md#idempotency-key)。

## 什麼時候才需要 Redis 分散式鎖

要保護的東西不在同一個資料庫交易裡才需要，例如同一個排程任務不能在兩台機器同時跑：
任務中心的 `non_reentrant` 就是用 Redis 的 `cache.add()`（SETNX）加逾時當鎖（見[平台功能](platform.md)）。
資料都在 Postgres 的時候，用資料庫的列鎖比較簡單也比較可靠；Redis 鎖要另外處理逾時、續約和主從切換時鎖不見的問題。
