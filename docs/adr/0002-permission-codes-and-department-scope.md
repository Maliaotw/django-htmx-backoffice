---
summary: 為什麼自訂「分類.功能.動作」權限碼和部門範圍，而不用 Django 的 model 權限
kind: adr
status: stable
updated: 2026-12-19
audience: developer
---

# 0002 自訂權限碼加部門範圍，不用 Django 內建權限

**狀態：** 採用（第 0 期）

## 背景

後台的權限不只是「能不能改這個 model」：客服一組不能看客服二組的工單、北倉倉管只看北倉、倉管看不到成本、
客服專員不能核准退款。同一份規則還要同時決定選單、頁面、按鈕和 API。

## 決定

- 權限碼寫成「分類.功能.動作」（例如 `aftersales.ticket.approve`），由各模組在 `registry.py` 宣告，每個碼只屬於一種身分（前台、後台、超管）。
- 角色勾權限碼，並設定資料範圍：只看本部門、本部門與下層、全部。
- 讀取一律經過 `scoped(user, queryset, code)`，寫入的 service 開頭呼叫 `authorize(user, code, obj)`：沒有碼回 403，資料在範圍外回 404。
- view 宣告 `required_perm`，選單、權限矩陣、`permissions.lock`、system check 都從這份宣告推出來。

## 為什麼不選其他方案

- **Django 內建的 model 權限：** 只有 add、change、delete、view，表達不了「核准」「看成本」，也沒有資料範圍。
- **django-guardian 這類物件權限：** 每筆資料各存一份權限，資料量大時難維護，也不符合「依部門」的管理方式。

## 後果

- 好處：權限規則集中在一處，畫面和 API 共用；PR 改到權限時，`permissions.lock` 的差異讓審閱者一眼看到。
- 代價：每個新頁面都要宣告權限碼，沒宣告的 view 會被 system check 擋下；有效權限要快取，角色一改就要讓快取失效。
- 細節見 [權限與資料範圍](../architecture/permissions.md)。
