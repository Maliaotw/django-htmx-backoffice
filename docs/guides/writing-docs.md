---
summary: 文件怎麼分類、每類寫哪些段落、front-matter 怎麼填、怎麼在本機建置與檢查
kind: explanation
status: stable
updated: 2026-12-20
audience: developer
---

# 寫文件

`docs/` 是這個專案唯一的文件來源。README 只放三分鐘導覽和指向這裡的連結，不另外維護一份規範。
文件站用 Material for MkDocs 建置，由 Django 在 `/docs/` 提供，系統每個畫面頁首的「說明」直接連到記載那個畫面的頁面。

## 四種文件，每頁只屬於一種

分類參考 [Diátaxis](https://diataxis.fr/)。寫之前先說得出這頁是哪一種；說不出來，通常代表要寫的東西還沒想清楚。

| kind | 依什麼組織 | 放哪裡 | 例子 |
| --- | --- | --- | --- |
| `reference`（頁面參考） | 一頁對應一個畫面，不跨介面 | `manual/portal/`、`manual/console/`、`manual/superadmin/` | 工單收件匣 |
| `how-to`（情境教學） | 一個任務，可以跨介面、跨角色 | `manual/scenarios/` | 顧客申請退貨到退款結案 |
| `explanation`（概念說明） | 一個觀念 | `getting-started/`、`architecture/`、`guides/` | 三個入口與權限 |
| `adr`（決策紀錄） | 一個決定 | `adr/` | API 用 DRF |

另外還有 `tutorial`（照著做一次的入門）和 `sop`（出事時照著處理）兩種，目前沒有用到。

跨介面的流程只能寫成情境教學，頁面參考不寫「接著到後台……」。同一個畫面只寫一份頁面參考，其他地方用連結指過去。

## front-matter

每頁開頭都要有，建置時會檢查，缺欄位就失敗。

```yaml
---
summary: 一句話說這頁給誰、解決什麼
kind: reference            # reference / how-to / explanation / adr / tutorial / sop
status: stable             # draft 會在頁首標「撰寫中」，也不會被「說明」按鈕連到
updated: 2026-12-19
audience: user             # user（系統使用者）/ developer / operator
pages: [console:tickets:list]   # 這頁記載的畫面，用 docs/_generated/pages.json 裡的 url_name
roles: [客服專員, 客服主管]       # 誰會用；頁面參考必填
screenshot:                     # 選填：自動截圖要換畫面、角色或網址時才寫；寫 false 就不截
  role: 客服主管
---
```

- `pages` 決定三件事：頁首「說明」按鈕連到哪、「你在這裡」區塊的內容、文件覆蓋率。
- 「你在這裡」區塊（介面、網址、選單位置、需要的權限碼、功能開關、誰會用、更新日期、版本）是建置時產生的，不要手寫。
- 連到某個畫面的文件時寫 `[工單收件匣](page:console:tickets:list)`，建置時會換成實際的文件路徑；那個畫面還沒有正式的頁面參考就會失敗。

## 每類的固定段落

段落沒有內容時寫「無」，不要刪掉段落標題，讀者才能在每一頁的同一個位置找到同一種資訊。

### 頁面參考（10 段）

1. 這頁做什麼
2. 畫面導覽：主要區塊由上到下、由左到右，用 ①②③ 編號對照
3. 欄位說明：表格，欄位名稱用畫面上的標籤
4. 篩選與排序
5. 操作說明：每個按鈕做什麼、按了之後會發生什麼
6. 狀態與標記：狀態值、徽章顏色代表什麼
7. 資料維護：誰會建立、修改、刪除這些資料
8. 常見問題與錯誤訊息：引用畫面上的訊息原文
9. 權限：看得到、能操作各需要哪個權限碼，資料範圍怎麼算
10. 相關情境：連到情境教學

### 情境教學（7 段）

1. 什麼時候需要
2. 完成後長什麼樣
3. 開始前確認：帳號、權限、資料
4. 步驟：每步開頭標〔前台〕〔後台〕〔超管〕和角色，寫按哪個按鈕、預期看到什麼
5. 確認成功
6. 之後怎麼維護
7. 常見錯誤

### 決策紀錄

狀態、背景、決定、為什麼不選其他方案、後果（好處與代價）。決定改了就新寫一份，舊的狀態改成「已取代」並連過去。

## 用語

- 寫畫面上的字：「按『送出核准』」，不寫「點擊一下送出」。畫面改字時，文件一起改。
- 金額寫單位（NT$、元），時間寫時區（台北時間）。
- 示範資料的人名、店名、商品都是虛構的，直接引用即可；不寫真實公司、真實人物。
- 圖用 Mermaid，預設 `flowchart TD`，一張圖不超過 15 個節點；不畫 ASCII 框線圖。

## 在本機建置

```bash
uv sync --group docs
uv run python manage.py docs_catalog     # 畫面目錄改了（新增頁面、改網址、改權限）就要重產
uv run --group docs mkdocs serve         # http://127.0.0.1:8000/docs/ 邊寫邊看
uv run --group docs mkdocs build         # 嚴格模式；CI 和 Docker build 跑同一個指令
```

建置完會在 `site/` 產生 `manual_map.json`（畫面 → 文件網址）和 `coverage.json`（哪些畫面還沒有頁面參考）。
覆蓋率目前只列在 [文件覆蓋率](../appendix/coverage.md)；設 `DOCS_COVERAGE_MIN=80` 可以讓低於門檻的建置失敗。

## 畫面截圖（自動產生）

頁面參考的「你在這裡」下面會有一張桌機、一張手機截圖。圖不是手動截的：`scripts/docs_screenshots.py` 用 Playwright
登入示範帳號、打開每篇頁面參考記載的第一個畫面，截在 `docs/assets/screens/`（桌機 1280×800、手機 390×844），
建置時 hook 看到圖檔就插進那一篇。網址有參數的畫面（例如客戶 360）會從同一組的列表點第一筆進去。

重新截圖有三種方式：

- **本機：** 用 `docker compose up -d --wait` 起整套服務，再執行
  `E2E_BASE_URL=http://localhost:8000 uv run python scripts/docs_screenshots.py`（加 `--only manual/console/segments.md` 只截一篇）。
- **GitHub：** Actions 的「說明文件截圖」按 Run workflow。在功能分支上跑會把新圖 commit 回那個分支；在 main 上跑會開一個 PR。
- **每次 PR 的 e2e：** 也會截一次放進 e2e 證據（不會改 repo），確認每篇都截得到。

截不到的頁面（登入失敗、找不到資料、回 4xx／5xx）會讓指令失敗並列出原因。

## 改到畫面時

- 新增或改名的畫面：重跑 `docs_catalog`，在對應的頁面參考把 url_name 加進 `pages`。
- 改到按鈕、欄位或訊息：同一個 PR 一起改文件；錯誤訊息同時更新 [錯誤訊息總表](../appendix/errors.md)。
- 畫面外觀變了：合併後到 Actions 跑一次「說明文件截圖」。
- 同一個問題被問兩次，就補進那一頁的「常見問題與錯誤訊息」。

## 審稿清單

- [ ] 位置：kind 對、放在對的資料夾、`pages` 寫的畫面都存在
- [ ] 內容：段落齊全，沒內容的寫「無」；步驟照著做真的做得到
- [ ] 用語：用畫面上的字，金額有單位，時間有時區
- [ ] 連結：畫面之間用 `page:` 連結；`mkdocs build` 沒有警告
- [ ] 新人照做：找一個沒看過這段對話的人（或 agent），只拿文件照著做一次
