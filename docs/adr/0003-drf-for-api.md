---
summary: REST API 為什麼最後選 DRF，而不是一開始評估推薦的 Django Ninja
kind: adr
status: stable
updated: 2026-12-19
audience: developer
---

# 0003 REST API 用 Django REST framework

**狀態：** 採用（第 1 期）

## 背景

API 要和畫面共用同一套權限碼與資料範圍，也要產生 OpenAPI 規格給對接方。規格階段評估過 Django Ninja 和 Django REST framework（DRF）：
Ninja 比較輕、型別提示好；DRF 的 ViewSet、serializer、permission 類別較成熟，在台灣的職缺描述裡也較常出現。

## 決定

用 DRF，只放在 `interfaces/api/`（import-linter 契約保證只有這層能 import DRF）。
`HasPerm` 依 ViewSet 宣告的 `required_perms`（動作 → 權限碼）檢查，每個端點在 OpenAPI 標 `x-permission`；
規格用 drf-spectacular 產生成 `docs/openapi.json`，CI 檢查它和程式一致。

## 為什麼不選其他方案

- **Django Ninja：** 評估時推薦的選項，但專案負責人偏好 DRF 的寫法，且 DRF 更常被要求，作品集較有說服力。
- **只做畫面不做 API：** 前台 App 和外部對接都需要 API，第 2 期的前台 API 就是用同一套權限做的。

## 後果

- 好處：ViewSet、分頁、節流、瀏覽器可讀的 API 頁都現成；權限和畫面共用。
- 代價：DRF 的預設行為要調整才能配合本專案的規則，例如錯誤一律回 problem+json、瀏覽器開 API 網址時的權限探測（第 2 期修過一次誤報 403）。
- 細節見 [API](../api/index.md)。
