---
summary: 六個業務模組和四個整合模組各自擁有的資料、狀態、規則和畫面
kind: explanation
status: stable
updated: 2026-12-19
audience: developer
---

# 業務模組

這份文件說明 `backoffice/domain/` 底下六個業務模組，以及 `backoffice/integration/` 底下四個整合模組（flows、crm、reporting、demo）：
各自擁有哪些資料表、狀態怎麼走、主要的 service、重要規則，以及哪些頁面和 API 端點用到它。
分層與 import 規則見 [architecture.md](overview.md)，權限碼與資料範圍見 [permissions.md](permissions.md)，
任務中心、通知、系統設定等平台功能見 [platform.md](platform.md)。

共通的寫法：

- 每個模組都有 `registry.py`（權限碼、系統設定、通知類型、資料範圍規則）、`models.py`、`selectors.py`（讀）
  和 `services/__init__.py`（寫）。畫面與 API 只呼叫 selectors 和 services。
- 給人用的寫入函式開頭呼叫 `authorize(user, code, obj)`：沒有碼回 403，物件不在範圍內回 404。
- 給跨模組流程用的函式以 `record_`、`mark_` 開頭，不檢查權限，由 `integration/flows` 在已授權的動作之後呼叫。
- 模組之間的 import 方向由 `pyproject.toml` 的 import-linter 合約限制：定價、訂單、庫存互不 import；
  庫存不 import 訂單和售後；要一起動的事情寫在 `integration/flows`。

## catalog 商品主檔

位置：`backoffice/domain/catalog/`

| Model | 重點欄位 | 狀態 |
| --- | --- | --- |
| `Category` | `code`、`parent`、`path`（自動由上層的 path 加上自己的 code 組成） | 無 |
| `Product` | `code`、`category`、`brand`；繼承 `SoftDeleteModel` | 軟刪除 |
| `SKU` | `code`、`options`（JSON 規格）、`barcode`、`list_price`、`cost` | `SKU.Status`：`active` 上架、`inactive` 下架、`draft` 草稿 |
| `Supplier` | `code`、`lead_days`（平均交期）、`is_active` | 無 |

主要 service（`services/__init__.py`）：`create_product`、`update_sku`、`set_status`。
`_check_price` 擋下售價小於等於 0 或成本為負數。

規則：

- 成本是欄位層級權限。只有 `catalog.sku.view_cost` 能看到並修改成本（`selectors.can_view_cost`）。
- 其他模組一律以 SKU 為單位記數量和價格。

權限碼：`catalog.category.view`、`catalog.sku.view`、`catalog.sku.create`、`catalog.sku.edit`、`catalog.sku.view_cost`。

使用者：後台 `/console/products/`（列表、`new/`、`batch/`、`<code>/` 編輯）；
API `GET /skus`、`GET /skus/{sku_id}`、`GET /categories`；
匯入格式 `catalog.sku_price`（見下方 reporting）。

## customers 客戶

位置：`backoffice/domain/customers/`

| Model | 重點欄位 | 狀態 |
| --- | --- | --- |
| `Customer` | `number`、`user`（前台帳號，一對一）、`phone`、`email`、`city`、`address`、`tags`、`source_ref`；目前的分群 `segment`、`r_score`、`f_score`、`m_score`、`segment_scored_at` | `Customer.Tier`：`regular` 一般、`silver` 銀卡、`gold` 金卡、`business` 企業客戶 |
| `Interaction` | `customer`、`kind`、`summary`（120 字）、`body`（4000 字）、`occurred_at`、`follow_up_on`、`created_by` | `Interaction.Kind`：`call_in` 來電、`call_out` 去電、`email` Email、`visit` 業務拜訪、`note` 備註。只新增，不改不刪 |
| `SegmentRun` | 一次 RFM 計算：`computed_at`、`window_days`、`customers`（有消費的客戶數）、`counts`（各分群人數）、`task_run_id` | 無 |
| `SegmentSnapshot` | 某次計算裡一位客戶的 `recency_days`、`frequency`、`monetary`、`r_score`、`f_score`、`m_score`、`segment`；`(run, customer)` 唯一 | 無 |

主要 service：`reveal_pii`（要 `customers.pii.view`，每次都寫一筆 `category="pii"` 的稽核）、
`update_own_contact`（顧客在前台改自己的手機與地址；稽核只記哪些欄位改了，不記內容）、
`add_interaction`（要 `customers.interaction.create`；發生時間不能晚於現在；稽核 `category="crm"` 只記類型，不記內容）、
`save_segments`（不檢查權限，由 `integration/crm` 交進算好的 R、F、M 數值：打分、分群、存快照、更新客戶目前的分群，
期間內沒消費的客戶分群清空，只留最近 `customers.rfm_keep_runs` 次計算）。

分群（`segments.py`，純函式，不碰資料庫）：

- `quantile_scorer`：數值在所有有消費的客戶裡排第幾，換成 1 到 5 分，同值同分。R 用天數的負值，越近越高分。
- `classify(r, f, m)` 由上往下比對 `SEGMENTS` 的 7 條規則（冠軍客戶、需喚回、忠誠客戶、新客、潛力客戶、需關注、沉睡客戶），
  最後一條一定符合。每條規則帶畫面用的 `rule`、`meaning`、`action` 與徽章 `tone`。
- `explain()` 把天數、次數、金額寫成一句給業務看的話。

selectors：`latest_run`、`segment_overview`（分群頁卡片）、`rf_heatmap`（R × F 人數矩陣）、`snapshots_for`（客戶最近兩次快照）、
`interactions_for`、`segment_members`（某次計算裡某一群，依 M 分數、金額排序）。

規則：

- 列表與預設畫面一律遮罩（`selectors.masked_contact`）。遮罩函式實作在 `backoffice/foundation/core/pii.py`，
  AI 閘道送資料前也用同一份。
- 手機格式由 `PHONE` 正規式檢查（09 開頭 10 碼）。

權限碼：`customers.customer.view`、`customers.pii.view`、`customers.segment.view`、`customers.segment.recompute`、
`customers.interaction.view`、`customers.interaction.create`。

系統設定（群組「客戶」）：`customers.rfm_hour`（每天幾點重算，預設 3）、`customers.rfm_window_days`（看幾天內的訂單，預設 365）、
`customers.rfm_keep_runs`（保留幾次計算，預設 14）、`customers.tier_upgrade_hour`（每天幾點檢查會員等級升級，預設 5）。

會員等級：`tiers.py` 的 `upgrade_target(tier, spend)` 是純函式，依近一年消費決定升到哪一級（可以一次跳兩級，企業客戶與金卡回 `None`）；
`services.apply_tier_upgrades(spends)` 在一個交易裡鎖住候選客戶、只升不降，每位升級的客戶寫一筆 `TierChange`、一筆稽核「客戶.等級自動升級」、
通知有前台帳號的顧客（`customers.tier_upgraded`），並發 `customer.tier_upgraded` 事件。同一天重跑不會重複升級。

使用者：後台 `/console/customers/`、`/console/customers/<number>/`、`<number>/reveal/`、`<number>/interactions/new/`、
`/console/segments/` 與 `segments/recompute/`；前台 `/me/profile/`；API `GET /customers`（遮罩）、`GET /customers/{customer_id}`
（有 `customers.pii.view` 時回全文並寫稽核）、`GET /customers/{customer_id}/overview`、`GET`／`POST /customers/{customer_id}/interactions`、
`GET /segments`、`GET /segments/{key}/customers`。

## orders 訂單

位置：`backoffice/domain/orders/`

| Model | 重點欄位 | 狀態 |
| --- | --- | --- |
| `Order` | `number`、`customer`、`channel`、`kind`、`source_ref`、金額欄位、收件資訊、`created_by` | `status` 見下圖；`payment_status`：`unpaid`、`paid`、`refunded` |
| `OrderLine` | `sku`、`quantity`、`unit_price`、`list_price`、`pricing`（下單當下的價格說明，一行一步） | 無 |
| `Refund` | `amount`、`source_ref`（工單編號）、`decided_by`、`decision_reason` | `pending_approval` 待主管核准、`refunded` 已退款、`rejected` 已退回 |
| `Shipment` | `carrier`、`tracking_no`、`delivered_at` | `preparing`、`in_transit`、`delivered` |

`Order.Channel`：`web`、`app`、`phone`。`Order.Kind`：`sale` 一般訂單、`exchange` 換貨出貨（金額 0）。

訂單狀態只走 `services.transition()`，合法的轉換寫在 `TRANSITIONS`：

```mermaid
stateDiagram-v2
  [*] --> pending_payment
  pending_payment --> paid
  pending_payment --> cancelled
  paid --> picking
  paid --> cancelled
  picking --> shipped
  picking --> cancelled
  shipped --> completed
  completed --> [*]
  cancelled --> [*]
  pending_payment: pending_payment 待付款
  paid: paid 已付款
  picking: picking 揀貨中
  shipped: shipped 已出貨
  completed: completed 已完成
  cancelled: cancelled 已取消
```

每次轉換都發 `order.<狀態>` 事件，並把對應的時間欄位（`TIMESTAMP`）填上。

主要 service：

- `create_order`：代客下單存單。價格由呼叫端（`integration/flows.place_order`）先算好；付款方式限 `PAYMENT_METHODS`，
  「月結（企業客戶）」只開放 `business` 等級；單子直接建成 `paid`。
- `ship`：要 `orders.order.ship`；`paid` 先轉 `picking` 再轉 `shipped`，建 `Shipment`。扣庫存由 `flows.ship_order` 包在同一個交易做。
- `create_exchange_order`：換貨出貨單，金額 0、直接 `paid`。
- `create_refund`、`decide_refund`：同一張訂單已退加待退的金額不能超過 `order.total`；退回要寫原因；
  退滿 `order.total` 時把 `payment_status` 改成 `refunded`。這兩組由售後 service 授權之後呼叫，本身不再 `authorize`。

權限碼：`orders.order.view`、`orders.order.create`、`orders.order.ship`、`orders.refund.create`、`portal.order.view`。

使用者：後台 `/console/orders/`、`/console/orders/<number>/`、`<number>/ship/`、`new/` 與 `new/quote/`（代客下單，`feature = "pricing"`）；
前台 `/me/orders/`、`/me/orders/<number>/`；API `GET /orders`、`POST /orders`、`GET /orders/{order_id}`、
`POST /orders/{order_id}/ship`、`GET /portal/orders`、`GET /portal/orders/{order_number}`。

## aftersales 售後工單

位置：`backoffice/domain/aftersales/`

| Model | 用途 |
| --- | --- |
| `Ticket` | 工單。`Type`：`return`、`exchange`、`complaint`、`inquiry`；`SubReason` 13 種；`Channel`：`portal`、`console`、`api`；`priority` 1 到 4（低、中、高、緊急）；`version` 做樂觀鎖 |
| `TicketLine` | 退換貨的品項，含 `exchange_sku`（換成哪個 SKU）、`received_good`、`received_defect` |
| `TicketMessage` | 對話；`visibility` 是 `public`（回覆顧客）或 `internal`（內部備註） |
| `TicketAttachment` | 附件 |
| `TicketEvent` | 只增不改的歷程，畫面時間軸與 `GET /tickets/{id}/events` 都讀它 |
| `AISuggestion` | 每張工單一筆 AI 建議：`pending`、`ready`、`failed`、`reviewed`、`unavailable` |
| `AISuggestionReview` | 人員採納（`accept`）、修改後採用（`modify`）、忽略（`ignore`）的紀錄，準確率報表讀這張表 |

工單狀態（`services/__init__.py` 的 `_move`、`close`、`mark_*`、`record_inspection`、`_finish_refund`）：

```mermaid
stateDiagram-v2
  [*] --> new: create_ticket
  new --> pending_assign: 確認分類或採納 AI 建議
  new --> in_progress: assign
  pending_assign --> in_progress: assign
  in_progress --> awaiting_customer: request_info
  awaiting_customer --> in_progress: customer_reply
  in_progress --> approved: approve
  awaiting_customer --> approved: approve
  in_progress --> rejected: reject
  awaiting_customer --> rejected: reject
  approved --> awaiting_receipt: flows 建退貨入庫單
  approved --> in_progress: 換貨庫存不足
  awaiting_receipt --> awaiting_refund: 退貨驗收
  awaiting_receipt --> inspected: 換貨驗收
  awaiting_refund --> closed: 退款完成
  approved --> closed: close
  rejected --> closed: close
  inspected --> closed: close
  awaiting_receipt --> closed: close（要寫原因）
  awaiting_refund --> closed: close（要寫原因）
  pending_assign --> closed: close（客訴、詢問）
  in_progress --> closed: close（客訴、詢問）
  awaiting_customer --> closed: close（客訴、詢問）
  closed --> [*]
```

`Ticket.OPEN` 是 `new`、`pending_assign`、`in_progress`、`awaiting_customer` 四個狀態。

主要 service：`create_ticket`、`update_classification`、`review_suggestion`、`request_rerun`、`assign`、`batch_assign`、
`request_info`、`request_approval`、`approve`、`reject`、`close`、`add_message`、`customer_reply`、`add_attachment`、
`flag_overdue`、`set_exchange_sku`、`request_refund`、`decide_refund`；流程用的 `mark_awaiting_receipt`、
`mark_exchange_blocked`、`record_inspection`。

規則：

- 版本：每次變更 `version + 1`，API 拿它當 ETag。帶了 `expected_version` 而不符就丟 `StaleVersion`（API 回 412）。
- 建立：新工單進 `aftersales.intake_department`（預設 `cs-1`）；顧客建單受 `aftersales.portal_daily_limit`（預設每天 10 張）限制；
  退換貨要訂單已送達，且在 `aftersales.return_window_days`（預設 7 天）內。建完發 `ticket.created`，
  `tasks.py` 訂閱後送出 `aftersales.classify_ticket` 背景任務。
- AI：`run_classification` 最多試 `MAX_ATTEMPTS = 2` 次，失敗把建議標成 `failed`，工單照常由人處理。AI 不直接改工單，
  只有 `review_suggestion` 選 `accept` 或 `modify` 才會改分類欄位。
- SLA：`sla_hours(priority)` 讀系統設定 `aftersales.sla_first_response_hours_p1` 到 `p4` 與 `aftersales.sla_resolve_hours_p1` 到 `p4`。
  預設（首次回覆／結案，小時）：低 24／120、中 8／72、高 4／48、緊急 1／24；沒有急迫度時當作中。
  改急迫度會重算期限。`flag_overdue` 每 `aftersales.sla_check_minutes`（預設 15）分鐘跑一次，每張逾時工單只通知一次。
- 核准：只有退貨與換貨需要核准（`Ticket.needs_decision`）。`request_approval` 要 `aftersales.ticket.edit`，
  `approve`／`reject` 要 `aftersales.ticket.approve`，駁回一定要寫理由。核准後發 `ticket.return_approved` 或 `ticket.exchange_approved`。
- 退款：金額是 `TicketLine.refundable_amount` 的合計（實收件數乘原單價，少收不退）。超過 `aftersales.approval_threshold`
  （預設 3000 元）時建 `pending_approval` 的退款並通知主管；門檻以內直接退款並結案。
- 換貨品項：`guess_exchange_sku` 依顧客寫的「想換成」猜同商品的其他規格；`set_exchange_sku` 只能換成同一個商品的 SKU。
- 附件：只收 `ALLOWED_TYPES`（JPEG、PNG、WebP、GIF、PDF），單檔上限 `aftersales.attachment_max_mb`（預設 5 MB）。

使用者：後台 `/console/tickets/`（收件匣分頁 `mine`、`unassigned`、`due`、`approval`、`all`、`closed`，
`due` 是兩小時內到期）、`/console/tickets/<number>/` 處理頁與其下的動作網址、`/console/returns/` 退換貨進度；
前台 `/me/orders/<number>/return/`、`/me/tickets/`、`/me/tickets/new/`、`/me/tickets/<number>/`；
API `/tickets` 底下 16 個操作、`GET /ai/accuracy`、`/portal/tickets` 底下 4 個操作（見 [api.md](../api/index.md)）。

## inventory 庫存

位置：`backoffice/domain/inventory/`

| Model | 用途 | 狀態 |
| --- | --- | --- |
| `Warehouse` | 倉庫，`department` 決定資料範圍 | `Kind`：`normal` 一般倉、`defect` 瑕疵倉（不可售） |
| `StockLevel` | 每 SKU 每倉一列：`on_hand`、`reserved`、`safety_stock`；可用 = 在庫減保留 | 資料庫約束：在庫與保留不能是負數 |
| `StockMovement` | 只增不改不刪的流水帳；`quantity`、`reserved_delta`、`on_hand_after`、`reserved_after`、來源單據 | `Type` 11 種（期初、進貨入庫、銷售預留、預留釋放、出貨、退貨入庫、瑕疵轉倉、調撥轉出、調撥轉入、盤點差異、手動調整）；`Reason` 6 種 |
| `PurchaseOrder`、`PurchaseOrderLine` | 進貨單，`version` 做樂觀鎖 | `draft`、`ordered`、`partial`、`received`、`cancelled` |
| `GoodsReceipt`、`GoodsReceiptLine` | 一次收貨（一張進貨單可以分批收） | 無 |
| `StockCount`、`StockCountLine` | 盤點；`system_quantity` 是建單時凍結的系統數 | `counting`、`review`、`approved`、`cancelled` |
| `ReturnReceipt`、`ReturnReceiptLine` | 退貨入庫單；只記 `source_ref`，不認得工單 | `awaiting`、`inspected`、`cancelled` |

規則：

- 流水帳是唯一的真相。數量只能經過 `services._move()` 改：同一個交易裡 `select_for_update` 鎖住 `StockLevel`、
  更新結存、寫一列 `StockMovement`。在庫或保留變負、或可用變負（盤點核准除外，`allow_oversell=True`）會丟 `DomainError`。
- 倉庫：示範資料有北倉 `WH-N`、北倉瑕疵倉 `WH-N-D`、南倉 `WH-S`。`selectors.fulfilment_warehouse(city)` 對 `SOUTH_CITIES`
  （台中到屏東 9 個縣市）回南倉，其他回北倉。`defect_warehouse_for` 找同部門的瑕疵倉。
- 資料範圍：`registry.py` 對 `stocklevel`、`stockmovement`、`purchaseorder`、`stockcount`、`returnreceipt` 用
  `warehouse__department`，倉庫本身用 `department`，所以北倉的倉管只看得到北倉。
- 手動調整（`adjust`）：原因必填，選「其他」要寫備註；單次上限 `inventory.adjust_limit`（預設 200）。
- 調撥（`transfer`）：兩個倉都要在自己的範圍內，寫一對調撥轉出、轉入。
- 進貨（`create_purchase_order`、`place_order`、`receive`、`cancel_purchase_order`）：只有草稿能下單；
  收貨不能超過未收量；收完轉 `received`，否則 `partial`；開始收貨後不能取消。`in_transit()` 算在途量。
- 盤點（`create_stock_count`、`record_counts`、`submit_stock_count`、`approve_stock_count`、`return_stock_count`、`cancel_stock_count`）：
  核准時依差異（實盤減建單時系統數）調整，所以盤點期間的出貨不會被蓋掉。
- 補貨提醒：`check_low_stock` 每天在 `inventory.low_stock_hour`（預設 7 點）跑，建議量 = 近 30 天日均出貨乘
  `inventory.reorder_cover_days`（預設 30）加安全庫存減可用減在途，最少補到安全庫存；`low_notified_at` 超過 23 小時才再通知。
- 退貨入庫（`create_return_receipt`、`inspect_return`、`cancel_return_receipt`）：同一個來源單據只會有一張待收貨的單；
  良品加瑕疵不能超過應收；良品回收貨倉，瑕疵進瑕疵倉；驗收完發 `return_receipt.inspected`。
- 流程用：`record_reserve`、`record_shipment`（另有 `record_release`、`record_return`，目前沒有呼叫端）。

使用者：後台 `/console/stock/`（總覽與 Modal 調整、安全庫存、調撥）、`/console/stock/movements/`、
`/console/stock/returns/`（退貨驗收）、`/console/purchases/`、`/console/stocktakes/`；
API `GET /warehouses`、`GET /stock-levels`、`GET /stock-movements`、`POST /stock-adjustments`、`/purchase-orders` 4 個操作、
`/return-receipts` 3 個操作；匯入格式 `inventory.safety_stock`。

## pricing 定價

位置：`backoffice/domain/pricing/`

| Model | 重點欄位 | 狀態 |
| --- | --- | --- |
| `PriceRule` | `kind`、`percent_off`（15 代表 85 折，資料庫約束 0 到 50）、`customer`、`tier`、`segment`、`category`、`sku`、`min_qty`、`starts_at`、`ends_at`、`priority`（小的先算）、`stackable`、`version` | `draft`、`pending_approval`、`active`、`rejected`、`disabled` |

`PriceRule.Kind`：`customer` 客戶專屬價、`tier` 等級折扣、`quantity` 數量級距、`segment` 分群活動（比對客戶目前的 `Customer.segment`）。`discount_label` 把 `percent_off` 轉成「幾折」的說法。

規則狀態：

```mermaid
stateDiagram-v2
  [*] --> draft: create_rule
  draft --> active: submit（沒超過門檻）
  draft --> pending_approval: submit（超過門檻）
  pending_approval --> active: approve_rule
  pending_approval --> rejected: reject_rule
  rejected --> pending_approval: submit
  rejected --> active: submit
  active --> draft: update_rule 改了內容
  active --> disabled: disable_rule
  pending_approval --> disabled: disable_rule
  disabled --> active: submit
  disabled --> pending_approval: submit
```

規則：

- `_validate`：折扣 0.5% 到 50%；客戶專屬價要選客戶、等級折扣要選等級、分群活動要選 `segments.BY_KEY` 裡的分群、數量級距至少 2 件；結束要晚於開始；指定 SKU 就不看分類。
- 核准門檻：`needs_approval` 比較 `percent_off` 與 `pricing.approval_percent`（預設 10）。超過的送出後轉 `pending_approval`，
  通知有 `pricing.rule.approve` 的人（排除送出的人）。`approve_rule` 擋下核准自己建立的規則。
- `update_rule`：等核准中的規則不能改；改了已生效的規則會轉回草稿，`submit=True` 時再送出一次。
- 報價（`quote`）：只算 `active` 而且在期間內的規則（`active_rules`），依 `priority` 排序。不可疊加的規則只取折扣最大的一條，
  可疊加的依序再打折，每一步四捨五入到元（`_round`）。商品或數量不符的規則記在 `QuoteLine.skipped` 並寫出原因。
  小計低於 `pricing.free_shipping_over`（預設 1500）時加 `pricing.shipping_fee`（預設 80）。
  `extra_rules` 與 `exclude` 給規則編輯頁用尚未儲存的內容試算。
- `applicable_to(customer)`：目前生效、對象符合這位客戶的規則（專屬價、等級、分群、全部客戶的數量級距），客戶 360 頁的「適用價格」用。
- 定價只認得商品和客戶，不認得訂單。

權限碼：`pricing.rule.view`、`pricing.rule.edit`、`pricing.rule.approve`、`pricing.quote.run`。

使用者：後台 `/console/pricing/rules/`（列表、`new/`、`simulate/`、`<number>/`、`approve/`、`reject/`、`disable/`）、
`/console/pricing/tiers/`，全部 `feature = "pricing"`；API `/price-rules` 7 個操作、`POST /pricing/quote`。

## integration/flows 跨模組流程

位置：`backoffice/integration/flows/`。只訂閱事件、呼叫各模組的 service，自己只存 `ProcessedEvent`（`key` 是事件名稱加對象 id）。

`handlers.py` 的 `once(event_name, id_field)` 讓同一個事件只處理一次，處理和記錄在同一個交易裡；
另一個 worker 同時處理完時以 `IntegrityError` 判斷並略過。

| 事件 | handler | 做什麼 |
| --- | --- | --- |
| `ticket.return_approved` | `on_return_approved` | 依客戶縣市找倉庫，建退貨入庫單，呼叫 `mark_awaiting_receipt` |
| `ticket.exchange_approved` | `on_exchange_approved` | 檢查新品在出貨倉的可用量；不夠呼叫 `mark_exchange_blocked`；夠就建換貨出貨單、`record_reserve` 預留、建退貨入庫單 |
| `return_receipt.inspected` | `on_return_inspected` | 把驗收結果交給 `record_inspection`（退貨轉待退款、換貨轉已驗收） |
| `ticket.closed` | `on_ticket_closed` | 從 `awaiting_receipt` 結案時取消還沒驗收的退貨入庫單 |

`services.py` 放必須一起成功或一起失敗的同步動作：

- `ship_order`：要 `orders.order.ship`，而且出貨倉要在操作者的 `inventory.stock.view` 範圍內；訂單轉已出貨，每個品項 `record_shipment`。
- `quote_with_stock`：報價加上出貨倉可用量，代客下單畫面用。
- `place_order`：要 `orders.order.create` 與 `pricing.quote.run`；以送出當下的規則重算，任何品項庫存不夠整張不建；
  建單後在出貨倉預留。後台 `/console/orders/new/` 和 `POST /orders` 都走這裡。

## integration/crm 客戶關係

位置：`backoffice/integration/crm/`。自己不存業務資料，只把訂單、售後、定價的資料組給客戶模組與畫面。

- `rfm.py`：`metrics()` 從訂單算每位客戶的 R、F、M 數值，只算 `customers.rfm_window_days` 期間內已付款、揀貨中、已出貨、已完成的一般訂單；
  `recompute()` 交給 `customers.services.save_segments`。
- `tasks.py`：`customers.compute_segments`（顯示名稱「重算客戶分群（RFM）」），`@periodic(hour_setting="customers.rfm_hour")`、
  `non_reentrant=True`。分群頁的「重算分群」用 `submit()` 送同一個任務並寫一筆稽核。
  `customers.upgrade_tiers`（「會員等級自動升級」），`@periodic(hour_setting="customers.tier_upgrade_hour")`，會員等級頁的「立即檢查升級」送同一個任務。
- `tiers.py`：`yearly_spend()` 一次 GROUP BY 算出一般、銀卡客戶近一年已付款的消費（和前台升級進度條同一個算法：`paid_at` 在一年內），交給 `customers.services.apply_tier_upgrades`。
- `overview.py`：`build(user, customer)` 組客戶 360 頁要的資料：統計、最近訂單、你範圍內的工單（`aftersales.ticket.view`）、
  互動紀錄（`customers.interaction.view`）、分群說明（`customers.segment.view`）、適用價格（`pricing.rule.view`）與時間軸。
  沒有權限的部分是 `None`。後台客戶頁和 `GET /customers/{customer_id}/overview` 共用。

## integration/reporting 報表與匯入格式

位置：`backoffice/integration/reporting/`。`apps.py` 的 `ready()` 載入 `reports.py` 與 `imports.py`，
向 `backoffice/platform/dataio/` 的兩個註冊表宣告。

報表（`@report(key, title, group=, perm=, params=, description=)`），每張都透過各模組的 selectors 取資料，所以資料範圍和畫面一樣：

| key | 標題 | 分組 | 權限碼 |
| --- | --- | --- | --- |
| `sales.daily_revenue` | 每日營收 | 銷售 | `orders.order.view` |
| `sales.category_ranking` | 品類銷售排行 | 銷售 | `orders.order.view` |
| `sales.assisted_orders` | 代客下單與折扣 | 銷售 | `pricing.rule.view` |
| `aftersales.reasons` | 退換貨原因分布 | 售後 | `aftersales.ticket.view` |
| `aftersales.sla` | 客服 SLA 達成 | 售後 | `aftersales.ticket.view` |
| `aftersales.refunds` | 退款彙總 | 售後 | `aftersales.ticket.approve` |
| `inventory.low_stock` | 低於安全庫存 | 庫存 | `inventory.stock.view` |
| `inventory.movements` | 庫存異動彙總 | 庫存 | `inventory.stock.view` |
| `customers.tiers` | 會員等級與消費 | 客戶 | `customers.customer.view` |
| `customers.segment_list` | 分群客戶名單 | 客戶 | `customers.segment.view` |

看報表要 `dataio.report.view` 加上報表自己的碼（`ReportDef.allowed`）。AI 分類準確率不在這個註冊表，
是 `/console/reports/ai-accuracy/` 與 `GET /ai/accuracy`，讀 `aftersales.selectors.ai_accuracy`。

匯入格式（`@import_format(...)`，`check()` 只讀、`apply()` 呼叫模組 service）：

| key | 標題 | 權限碼 | 欄位 |
| --- | --- | --- | --- |
| `catalog.sku_price` | SKU 售價批次調整 | `catalog.sku.edit` | `sku`、`price`（大於 0 的整數，上限 200,000） |
| `inventory.safety_stock` | 安全庫存批次設定 | `inventory.stock.adjust` | `sku`、`warehouse`、`safety_stock`（0 到 100000，只能改自己範圍內的倉） |

使用者：後台 `/console/reports/`（`feature = "reports"`）、`/console/data/`（`feature = "dataio"`）；
API `/reports`、`/exports`、`/import-formats`、`/imports`。

## integration/demo 示範資料

位置：`backoffice/integration/demo/`。整合層，所以可以用所有業務模組的 service。
擁有 `DemoState`（最後一次重灌時間與摘要）與系統設定 `demo.reset_hour`。
資料內容、帳號與重置方式見 [demo.md](../getting-started/demo.md)。
