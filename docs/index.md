---
summary: 文件首頁，依讀者分三個入口
kind: explanation
status: stable
updated: 2026-12-19
audience: user
---

# 晴木選物後台說明文件

這是 django-htmx-backoffice 的說明文件。示範情境是一家虛構的台灣網路商店「晴木選物」：顧客在前台申請退換貨，
客服、倉管、業務、主管在後台處理售後、庫存、價格和客戶關係，系統管理者在超級管理員介面管權限和設定。

系統每個畫面的頁首都有「說明」，按下去會直接打開記載那個畫面的頁面。

## 我要用系統

- 第一次來：[開始使用](getting-started/index.md)，再看 [三個入口與權限](getting-started/concepts.md)。
- 想照著做一件事：[情境教學](manual/scenarios/index.md)，例如顧客退貨到退款結案、業務建客戶專屬價、業務從分群找回流客戶。
- 想知道某個畫面每個欄位和按鈕：[前台](manual/portal/index.md)、[後台](manual/console/index.md)、[超級管理員](manual/superadmin/index.md)。
- 看到看不懂的訊息：[錯誤訊息總表](appendix/errors.md)。

## 我要改程式

- [架構說明](architecture/overview.md)：分層、註冊表、service 慣例。
- [權限與資料範圍](architecture/permissions.md)：權限碼、部門範圍、403 和 404。
- [開發指南](guides/development.md)：本機啟動、品質檢查、新增模組或報表的步驟。
- [測試](guides/testing.md)、[API](api/index.md)、[寫文件](guides/writing-docs.md)。
- [決策紀錄](adr/index.md)：為什麼這樣設計，以及放棄了什麼。

## 我要部署或維運

- [部署](deployment/index.md)：Docker 映像、Render 與 Neon 免費方案、每日重置。
- [示範帳號與資料](getting-started/demo.md)：示範站怎麼重置、公開權杖能做什麼。

## 這份文件怎麼維護

原稿在 repo 的 `docs/`，跟程式同一個 PR 改。建置時會檢查每頁的分類和欄位、畫面連結是否存在，
也會算出還有哪些畫面沒有說明（[文件覆蓋率](appendix/coverage.md)）。寫法見 [寫文件](guides/writing-docs.md)。
