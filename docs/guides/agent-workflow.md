---
summary: AI 代理（Claude Code 等）在這個 repo 怎麼工作：依任務類型走固定流程、先設計再寫、多角度審查、用真的畫面證明做完；參考 pstack
kind: explanation
status: stable
updated: 2026-12-19
audience: developer
---

# AI 代理工作流

這個專案大部分程式由 AI 代理寫、人來驗收，所以「代理怎麼工作」跟程式規則一樣要寫清楚。
流程參考 [pstack](https://github.com/cursor/plugins/tree/main/pstack)（Lauren Tan 的工程技能包，MIT License），
依本專案的分層、權限和文件規則改寫。代理實際讀的是 repo 根目錄的 `AGENTS.md`（Claude Code 透過 `CLAUDE.md` 載入它）。

## 為什麼要固定流程

代理最常見的失敗不是寫不出來，而是：沒讀現況就加一層、只跑單元測試就說完成、修了症狀沒修原因。
固定流程讓每一步都留下證據，人驗收時看證據，不用重做一遍。

## 依工作類型走不同流程

| 工作 | 流程 | 留下的證據 |
| --- | --- | --- |
| 調查 | 讀程式、git 歷史、PR、決策紀錄；不改檔案 | 檔案位置、commit 或 PR 編號 |
| 新功能 | 追現況 → 先設計資料形狀（比過兩種）→ 實作 → 真的畫面驗證（桌面＋手機）→ 多角度審查 → PR | 實際操作的結果 |
| 修 bug | 重現 → 排除假設找到第一個出錯處 → 修 → 原失敗案例重跑 | 失敗與通過的輸出 |
| 重構 | 先刪再改，行為不變 | 改前改後同一組測試 |
| 跨多個 PR | 寫計畫到 `plans/`，一個 PR 一個可驗證的改變 | 每段勾選框都有證據 |

對應 pstack 的 Investigation、Feature、Bug fix、Refactoring、Multi-phase plan 這幾本 playbook。

## 三個核心做法

**先設計形狀（architect）。** 寫程式前先寫出資料形狀：model、dataclass、註冊表的一筆宣告。
至少比過兩種，選每份狀態只有一個擁有者、呼叫端要知道最少的那個。例如第 3 期的 RFM 分群：
分數與分群規則放在 `customers/segments.py`（客戶 app 不認得訂單），從訂單算數值放在 `integration/crm`，兩邊用一個 `Metrics` 資料類別交接。

**多角度審查（interrogate）。** 合併前，另一個代理專門嘗試弄壞這個改動：繞過權限、看到範圍外的資料、
空資料、重複送出、手機點不到、文件和畫面不一致。每一項發現都要附上重現的指令與輸出；沒跑過的不算。
確認過的發現修掉，再審一次。

**用真的東西證明（Prove It Works）。** 「編譯過」「測試綠」不等於做完。上線的改動要部署到示範站，
用桌面與手機寬度實際點過改到的流程。完成的檢查清單在 `AGENTS.md` 的「完成的定義」。

## PR 格式

標題 `type(scope): 摘要`。內文依序是 Why、What changed、Scope、Tradeoffs、Blast Radius、Verification，
沒內容的省略。Verification 要寫在哪個畫面點了什麼、審查找到什麼、怎麼處理。

## 專案建議的 Claude Code plugin

`.claude/settings.json` 登記了三個市集，並建議啟用下面這些 plugin。用 Claude Code 打開這個資料夾並信任它時會詢問要不要安裝，
裝不裝由你決定；沒裝也照 `AGENTS.md` 做。

| plugin | 來源與授權 | 用在哪 |
| --- | --- | --- |
| `pstack@cursor-plugins` | Lauren Tan，MIT（`cursor/plugins` 的 `pstack/LICENSE`） | 依任務挑流程、`architect` 先設計、`interrogate` 多角度審查、產生驗證技能 |
| `django-expert`、`django-celery-expert`、`cdrf-expert`、`django-safe-migration`、`django-reviewer`（`@django-ai-plugins`） | Vinta Software，MIT | Django／DRF／Celery 的寫法、Postgres 安全 migration、Django 變更審查 |
| `pyright-lsp@claude-plugins-official` | Anthropic 官方 | 寫 Python 時即時看到型別錯誤 |

手動安裝：

```text
/plugin marketplace add cursor/plugins
/plugin marketplace add vintasoftware/django-ai-plugins
/plugin install pstack@cursor-plugins
/plugin install django-reviewer@django-ai-plugins    # 其他四個 Vinta plugin 同樣寫法
/plugin install pyright-lsp@claude-plugins-official
```

**pstack 的預算。** 執行 `/pstack:setup-pstack` 選各角色的模型與推理強度，它寫在你自己的 `~/.claude/rules/pstack-models.md`，不進 repo。
建議選 `medium — high reasoning` 或 `small — medium reasoning`；預設的審查小組會派一席 Fable，用量很大，可以在設定裡拿掉。

**pyright。** `pyright-lsp` 需要 `pyright-langserver`，已經放在 dev 依賴（`uv sync` 就有），型別資訊來自 `django-types`。
設定在 `pyrightconfig.json`（basic 模式，排除 migration）。既有的錯誤記在 `pyright-baseline.json`（「檔案 × 規則」的錯誤數），
CI 的 `scripts/pyright_check.py` 只擋新增：任何檔案、任何規則的錯誤數比基準多就失敗，並列出新錯誤的位置。修掉一批後跑
`uv run python scripts/pyright_check.py --update` 把基準調低。

2026-12-23 從 484 個錯誤開始：API 層 155 個大多是 DRF 沒有型別、`validated_data` 被推成 `empty | None`，
統一經過 `interfaces/api/v1/base.py` 的 `cleaned()` 後清到 0。2026-12-24 測試裡的 `HX = {...}` 改標成 `dict[str, Any]`
（`client.post(url, data, **HX)` 會被推成每個關鍵字參數都是 str，一次呼叫報 4 個錯），從 346 個降到 122 個：
57 個在測試、65 個在產品程式（多半是 `django-types` 對 TextChoices 與 DecimalField 預設值的嚴格判斷）。

常用指令：`/pstack:poteto-mode`（依任務挑流程）、`/pstack:architect`、`/pstack:interrogate`（審目前分支的 diff）、
`/pstack:how`、`/pstack:why`、`/django-reviewer:django-reviewer`。先用唯讀問題試：`/pstack:poteto-mode 這個專案的測試指令怎麼跑？不要改任何檔案。`

**雲端工作階段。** 雲端容器每次重建，plugin 要重新裝；裝在容器時是使用者範圍（`claude plugin install …`），新開的工作階段才會載入。

## 沒有採用的部分

- 指定模型與推理強度的設定：每個人的帳號不同，由 `setup-pstack` 寫在個人設定，不放 repo。
- 沒有把任何 plugin 的技能檔複製進 repo：用市集引用，版本跟著上游更新。
- Cursor 專用的功能（Automations、Bugbot、雲端代理）和 `cursor-team-kit` 的指令：這個專案用 GitHub Actions 與 PR 審查。
- 「不能復原的動作先問」照本專案更嚴的規則：刪正式資料、對外發訊息、花錢、改帳號或部署平台設定都要先問人。
