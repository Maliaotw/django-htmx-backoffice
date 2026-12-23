# 給 AI 代理的工作說明

這份是在這個 repo 工作的 AI 代理（Claude Code、Cursor 等）要遵守的流程與規則。
人看的完整版在文件站「開發 → AI 代理工作流」（`docs/guides/agent-workflow.md`）。

工作流參考 [pstack](https://github.com/cursor/plugins/tree/main/pstack)（Lauren Tan，MIT License）的 poteto-mode 與 playbook，
這裡是依本專案改寫的摘要，不是原文。`.claude/settings.json` 建議安裝 pstack、Vinta 的 Django 技能包（MIT）和 pyright-lsp；
裝不裝由你決定，沒裝也照這份做。裝了的話：設計用 `/pstack:architect`、合併前用 `/pstack:interrogate`，
Django／DRF／Celery／migration 的寫法參考 `django-expert`、`cdrf-expert`、`django-celery-expert`、`django-safe-migration`，
審查加跑 `django-reviewer`。

## 先決定這是哪一種工作

| 工作 | 照哪個流程 | 一定要留下的證據 |
| --- | --- | --- |
| 只想知道現況（怎麼運作、為什麼這樣寫） | 調查：讀程式、`git log`、PR 與 `docs/adr/`，不改檔案 | 回答附檔案位置與 commit／PR |
| 新功能 | 功能：追現況 → 先設計形狀 → 實作 → 在真的畫面驗證 → 多角度審查 → PR | 桌面與手機實際點過的結果 |
| 修 bug | 修錯：重現 → 找到第一個出錯的地方 → 修 → 原本失敗的案例重跑通過 | 失敗與通過的輸出原文 |
| 重構 | 重構：先刪，再改；行為不變 | 改前改後同一組測試都過 |
| 跨好幾個 PR | 多段計畫：寫進 `plans/`，一個 PR 一個可驗證的改變 | 每段的勾選框都有證據 |

## 功能怎麼做

1. **追現況**：找出會碰到的 app、service、selector、registry、畫面與 API，讀完再動手。
2. **先設計形狀**：寫程式前先寫出資料形狀（model、dataclass、registry 的一筆宣告），至少比過兩種，
   選「每份狀態只有一個擁有者、呼叫端要知道的最少」的那個。跨模組的東西照分層放（見下方規則）。
3. **實作**：小步提交，每一步都跑得過測試。能用表、註冊表、狀態機表達的，不要寫成散落的 if。
4. **在真的畫面驗證**：`docker compose up` 或本機 runserver，用瀏覽器實際點完流程，桌面寬度和手機寬度都要。
   只有單元測試不算驗證。
5. **多角度審查（interrogate）**：合併前請另一個代理（或自己換角度）專門嘗試弄壞這個改動：
   權限繞過、資料範圍外洩、空資料、重複送出、手機點不到、文件與畫面不符。每一項發現都要附上重現指令和輸出，
   沒跑過的不算；確認過的發現修掉再審一次。
6. **開 PR**：見下方 PR 格式。

## 修 bug 怎麼做

1. 自己重現，不要請人重現。重現不了就加 log、縮小條件直到重現。
2. 列出可能原因，用實際執行的證據一個一個排除，找到「第一個出錯的地方」，在那裡修。
   只擋症狀的防呆不算修好，除非那個狀態本來就合法。
3. 先提交會失敗的測試，再提交修正，讓 git 歷史看得到「先紅後綠」。
4. 用原本失敗的案例重跑，貼出前後輸出。

## 完成的定義

全部通過才算完成，「應該可以」不算：

```sh
uv run ruff check . && uv run ruff format --check .
uv run lint-imports                                   # 分層規則
uv run python scripts/pyright_check.py                # 型別檢查只擋新增；修掉一批後加 --update 調低基準
uv run python manage.py check --fail-level WARNING    # view 都宣告權限碼等
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py permissions_lock --check
uv run python manage.py spectacular --format openapi-json --validate --fail-on-warn --file /tmp/openapi.json && diff -u docs/openapi.json /tmp/openapi.json
uv run python manage.py docs_catalog --check
uv run --group docs mkdocs build --strict             # 新畫面要有文件頁，覆蓋率不能掉
uv run pytest --cov                                   # 單元與整合測試（需要 Postgres），覆蓋率不能低於 fail_under
uv run pytest tests/e2e                               # 真的瀏覽器，桌面與手機（需要 E2E_BASE_URL）
```

上線的改動再加一條：部署到示範站後，用桌面與手機寬度實際點過改到的流程。

## 專案規則（CI 會擋）

- 分層只能往下依賴：foundation → platform → domain → integration → interfaces（`pyproject.toml` 的 import-linter 設定）。
  domain 內 catalog／customers 最底層；庫存、定價、訂單、售後互不 import，跨模組流程放 `integration/`。
- 寫入一律經過 `services/`（包交易、寫稽核、發事件），讀取經過 `selectors.py`；web 和 API 不直接寫 model。
- 權限碼「分類.功能.動作」在各 app 的 `registry.py` 宣告；後台 view 宣告 `required_perm`，選單從 view 推出來。
  新增或改權限碼後跑 `manage.py permissions_lock` 更新 `permissions.lock`。
- 個資（手機、Email、地址）預設遮罩，看全文要 `customers.pii.view` 而且寫稽核；送進 AI 前要遮罩。
- AI 只給建議，不直接改資料；每次呼叫寫 AICall。
- 只有 `interfaces.api` 能 import DRF；只有 `interfaces` 能 import django-cotton。
- 新畫面要在 `docs/manual/` 有頁面參考（front-matter 的 `pages` 填 url_name），跑 `manage.py docs_catalog` 更新目錄。
- 示範資料形狀改了，`integration/demo/reset.py` 的 `SEED_VERSION` 加 1。
- 介面只做繁體中文；不花錢的免費服務優先，任何要付費的方案先問人。

## PR 格式

標題 `type(scope): 摘要`，例如 `feat(customers): RFM 分群與客戶 360`。內文依序用這些標題，沒內容的就省略：

- `## Why`：要解決什麼、為什麼現在做
- `## What changed`：改了什麼（資料形狀、畫面、API）
- `## Scope`：這次不做的
- `## Tradeoffs`：考慮過但沒選的做法
- `## Blast Radius`：可能影響到哪些既有功能、怎麼確認沒壞
- `## Verification`：跑了哪些檢查、在哪個畫面點了什麼（桌面與手機），審查發現了什麼、怎麼處理

## 回報

先講對使用者有什麼改變，再講證據；每個說法標明是量到的、推論的還是猜的。能自己跑的檢查就自己跑，不要丟給人。
可以復原的工作直接做、做完再報告；不能復原的（刪正式資料、對外發訊息、花錢、改帳號或部署平台的設定）先問。
