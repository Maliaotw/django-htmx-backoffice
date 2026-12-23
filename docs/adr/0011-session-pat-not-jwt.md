---
summary: 對外的認證為什麼用 session 加個人存取權杖，不用 JWT；JWT 只用在服務之間
kind: adr
status: stable
updated: 2026-12-23
audience: developer
---

# 0011 對外用 session 加 PAT，JWT 只用在服務之間

**狀態：** 採用（API 與登入安全強化第三批）

## 背景

API 有兩種呼叫者：

- **同站的網頁**（htmx、前台顧客）：瀏覽器已經有登入的 session cookie。
- **程式**（報表腳本、外部系統）：沒有瀏覽器，需要一個能放在設定檔裡的憑證。

另外 Django 呼叫 ai-svc（[決策 0009](0009-ai-svc-fastapi.md)）時，需要讓 ai-svc 確認請求真的來自 Django。

面試常問「為什麼不用 JWT」，這份紀錄寫下這三種情況各自的選擇和理由。

## 決定

| 呼叫者 | 用什麼 | 程式位置 |
| --- | --- | --- |
| 同站網頁 | Django session（HttpOnly cookie）＋ DRF 的 `SessionAuthentication`（檢查 CSRF） | `interfaces/api/auth.py` |
| 程式 | 個人存取權杖（PAT）：`Authorization: Bearer bo_pat_…` | `foundation/accounts/services/tokens.py` |
| Django → ai-svc | 60 秒的 HS256 JWT，必帶 `aud`、`iss`、`exp`、`iat` | `platform/ai/remote.py`、`ai_svc/` |

PAT 的做法：

- 只存 SHA-256 雜湊和前 8 碼；明文只在建立時顯示一次。權杖是 32 位元組亂數，熵夠高，不需要像密碼一樣用慢的雜湊。
- 有 scope（可用萬用字元）和到期日（最多 365 天）；每次請求重算「角色的權限碼 ∩ 權杖 scope」，所以拔掉角色，權杖當下就失去權限。
- 可以撤銷；忘記密碼重設時可以一次撤銷全部（第二批）。

## 為什麼不選其他方案

- **對外也用 JWT（access token + refresh token）：**
  - **撤銷：** JWT 簽出去就收不回來。要能撤銷就得另外維護黑名單、或把 access token 縮到幾分鐘，等於每個請求又回去查伺服器狀態，失去「無狀態」的好處。這個專案的 session、PAT、登入裝置管理（第二批）都要能當場撤銷。
  - **存放位置：** 放 `localStorage` 會被 XSS 讀走；放 cookie 又要處理 CSRF，和 session 一樣。
  - **權限即時性：** 權限放在 token 裡，改了角色要等 token 過期才生效；這個專案的權限每次請求重算。
  - **規模：** 一個 Django 單體（[決策 0001](0001-modular-monolith.md)），session 存在 Postgres，沒有跨服務驗證 token 的需求。
- **服務之間也用 PAT 或共用密碼：** 長期有效的共用密碼一外洩就一直能用；60 秒的 JWT 外洩影響有限，而且 `aud` 限定只能打 ai-svc，拿去打別的服務會被拒絕。

## 如果真的要做 JWT

例如之後要給手機 App 或第三方用 OAuth，做法是：

- access token 5 到 15 分鐘、只放使用者 id 和 scope，不放權限清單。
- refresh token 放 HttpOnly、Secure、SameSite cookie，資料庫只存雜湊；每次換新都發新的 refresh token、舊的作廢（輪替）。
- 偵測重用：已作廢的 refresh token 又被拿來用，代表被偷，整個 token 家族一起撤銷。
- 簽章用非對稱金鑰（RS256 或 EdDSA），公開 JWKS 讓其他服務驗證，私鑰可以輪替（`kid`）。
- 一定要驗 `alg`（不接受 `none`）、`aud`、`iss`、`exp`。

## 後果

- 好處：撤銷、權限變更都是即時的；網頁不用處理 token 存放；面試能用實際程式說明三種情況的取捨。
- 代價：PAT 每個請求查一次資料庫（用前 8 碼加雜湊比對，有索引）；如果之後要支援第三方 OAuth，要另外做授權伺服器。
