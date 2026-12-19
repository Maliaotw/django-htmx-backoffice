---
summary: 打開示範站或在本機跑起來，五分鐘看完重點
kind: tutorial
status: stable
updated: 2026-12-19
audience: user
---

# 開始使用

## 打開示範站

示範站在 <https://django-htmx-backoffice.onrender.com/accounts/login/>。登入頁下方有示範帳號，按一下就登入，不用密碼。
免費主機閒置一段時間會休眠，第一次打開要等大約 1 分鐘。示範資料每天清晨 4 點（台北時間）重灌，可以放心操作。

換角色時從右上角登出，再按另一個示範帳號。每個帳號是誰、能做什麼，見 [示範帳號與資料](demo.md)。

## 五分鐘看重點

1. 用「顧客」林小晴登入，到「我的訂單」挑一張已送達的訂單申請退貨（[顧客申請退貨](../manual/scenarios/portal-return.md)）。
2. 用「客服專員」登入，在工單收件匣打開那張工單，看右邊的 AI 分類建議，採用後送主管核准（[客服處理新工單與 AI 建議](../manual/scenarios/triage-ticket.md)）。
3. 用「客服主管」登入，在儀表板的「等你核准」核准（[主管核准退換貨](../manual/scenarios/approve-return.md)）。
4. 用「倉管」登入，在「退貨驗收」把收到的商品分成良品和瑕疵（[倉管退貨驗收](../manual/scenarios/inspect-return.md)）。
5. 用「店長」登入，打開報表中心，匯出一張報表到任務中心下載（[看報表與匯出 CSV](../manual/scenarios/export-report.md)）。

每一步做完，可以用「系統管理者」登入超級管理員的「稽核紀錄」，看到每個動作是誰、何時、改了什麼。

## 在自己電腦上跑

需要 Docker。在 repo 根目錄執行：

```bash
docker compose up --build
```

打開 <http://localhost:8000/accounts/login/>，一樣用示範帳號登入。不用 Docker 的做法見 [開發指南](../guides/development.md)。
