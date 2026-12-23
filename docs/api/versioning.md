---
summary: API 的版本規則：什麼算破壞性變更、什麼時候開 v2、怎麼棄用一個端點（Deprecation／Sunset 標頭、410、180 天預告）
kind: reference
status: stable
updated: 2026-12-23
audience: developer
---

# 版本與棄用規則

API 都在 `/api/v1/` 底下。這頁寫清楚什麼改動可以直接上 v1、什麼改動要走棄用流程，以及棄用的端點對呼叫端長什麼樣。

## 什麼改動可以直接上 v1

不會讓現有呼叫端壞掉的改動，直接加在 v1：

- 新增端點、新增選填的 query 參數或請求欄位。
- 回應多一個欄位（呼叫端要忽略不認得的欄位）。
- 新增錯誤碼的種類（`code` 本來就要當成可能有新的值）。
- 放寬驗證（例如欄位長度上限變大）。

## 什麼算破壞性變更

下面這些會讓現有呼叫端壞掉，不能直接改：

- 拿掉或改名端點、欄位、參數；改欄位的型別或意義。
- 必填的請求欄位變多，或驗證變嚴。
- 改錯誤碼、HTTP 狀態碼、分頁方式。
- 改權限碼，讓原本能呼叫的權杖不能呼叫。

能用「新增一個端點或欄位、舊的照常運作」的方式做，就走下面的棄用流程，留在 v1。
整批介面都要換（例如資源模型重新設計）才開 `/api/v2/`，v1 和 v2 並存到 v1 的下線日。

## 棄用流程

1. 先做好替代的端點，上線。
2. 在舊的 APIView／ViewSet 類別或某個動作加上 `@deprecated(since=…, sunset=…, successor=…)`
   （`backoffice/interfaces/api/deprecation.py`）。`since` 到 `sunset` 至少 180 天，少於這個天數 system check `backoffice.E013` 會擋下。
3. 在下面的「目前棄用中的端點」加一列，在 [更新紀錄](../appendix/changelog.md) 寫一行。
4. 下線日之後，端點回 410；再過一個版本把程式碼刪掉。

## 呼叫端看到什麼

棄用期間照常回應，另外加三個標頭：

```http
Deprecation: @1767225600
Sunset: Thu, 31 Dec 2026 00:00:00 GMT
Link: </api/v1/new-thing>; rel="successor-version", </docs/api/versioning/>; rel="deprecation"
```

- `Deprecation`（RFC 9745）：從哪天開始棄用，`@` 加 Unix 秒數。
- `Sunset`（RFC 8594）：哪天下線。
- `Link`：替代端點，和這份規則。

過了下線日回 410，錯誤格式和其他錯誤一樣是 problem+json：

```json
{"code": "endpoint_sunset", "status": 410, "title": "這個端點已經下線", "successor": "/api/v1/new-thing", "request_id": "…"}
```

OpenAPI（`/api/v1/openapi.json`、`/api/v1/docs`）裡，棄用的操作標 `deprecated: true`，另外帶 `x-sunset` 和 `x-successor`。
Swagger UI 會把它畫成刪除線。

建議呼叫端：在自己的 HTTP 用戶端記下收到 `Deprecation` 標頭的端點，排進待辦；不要等到 410 才發現。

## 目前棄用中的端點

目前沒有。

| 端點 | 開始棄用 | 下線 | 改用 |
| --- | --- | --- | --- |
| （無） | | | |

## 為什麼這樣做

- 用標準標頭，不自創：HTTP 用戶端和 API 閘道都認得，呼叫端不用讀文件也能在日誌裡看到。
- 180 天：外部系統通常一季排一次改版，半年才來得及。
- 下線後回 410 而不是 404：說清楚「以前有、現在刻意拿掉了」，並帶替代端點。
