---
summary: 晴木選物的色票、每個顏色用在哪裡、亮暗主題的 WCAG 對比數字，以及 CI 怎麼擋對比不夠的改動
kind: reference
status: stable
updated: 2026-12-22
audience: developer
---

# 設計 token

所有顏色都定義在 `backoffice/interfaces/web/static_src/app.css`：DaisyUI 的兩個主題 `shop-light`、`shop-dark`，加上專案自己的用途色（`--bo-*`）。這頁列出每個顏色的值、用在哪裡，和對背景的 WCAG 2.2 對比。數字由 `tests/test_contrast.py` 用同一套公式算出來，CI 每次都跑，低於標準就失敗。

## 三條規則

1. **主色深青，紫色只給 AI。** AI 建議、AI 準確率、用中文問報表才用紫色（`secondary`）；示範模式細條、一般按鈕、權限矩陣的待存檔勾選都不用紫色。
2. **其他顏色只表達狀態，而且一定配文字。** 徽章一定有字、數量一定有正負號，不只靠顏色。
3. **不用透明度調淡。** `text-base-content/60` 這種寫法在亮色只有 4.2:1；每個用途有自己的顏色，對比在定義時就算好。模板裡出現 `text-base-content/30–60` 測試會失敗。

## 主題色

| Token | 亮色 | 暗色 | 用在 |
| --- | --- | --- | --- |
| `base-100` | `oklch(99.5% 0.002 230)` | `oklch(26% 0.015 240)` | 卡片、表格底色 |
| `base-200` | `oklch(97% 0.005 230)` | `oklch(22% 0.015 240)` | 頁面底色、斑馬紋 |
| `base-300` | `oklch(91% 0.008 230)` | `oklch(32% 0.015 240)` | 分隔線與框線（裝飾，不要求對比） |
| `base-content` | `oklch(26% 0.02 240)` | `oklch(93% 0.008 240)` | 內文 |
| `primary` | `oklch(47% 0.085 200)` | `oklch(68% 0.09 200)` | 主要按鈕、連結、選中狀態 |
| `secondary` | `oklch(50% 0.2 295)` | `oklch(70% 0.16 295)` | 只給 AI |
| `accent` | 同 `primary` | 同 `primary` | 沒有地方用；設成主色，避免冒出第二種青色 |
| `info` | `oklch(55% 0.13 245)` | `oklch(70% 0.12 245)` | 進行中的狀態 |
| `success` | `oklch(52% 0.13 155)` | `oklch(70% 0.13 155)` | 完成、生效 |
| `warning` | `oklch(75% 0.15 75)` | `oklch(80% 0.14 75)` | 待處理、快到期（當底色用；當文字用 `warning-text`） |
| `error` | `oklch(52% 0.19 25)` | `oklch(68% 0.17 25)` | 逾時、失敗、駁回 |

暗色的 `base-300` 是 32%，比規格寫的底色範圍（20–28%）亮，因為它當分隔線用，太暗會看不到。

## 用途色

| CSS 變數 | Tailwind class | 用在 |
| --- | --- | --- |
| `--bo-muted` | `text-muted` | 次要文字、說明、表頭 |
| `--bo-field` | 自動套到 input、select、textarea、checkbox、radio | 欄位框線 |
| `--bo-warning-text` | `text-warning-text` | 黃色狀態的文字 |
| `--bo-chart-2`、`--bo-chart-3` | 圖表第二、三色 | ECharts（`app.js` 的 `themeColor()` 讀進去） |
| `--bo-{tone}-soft`、`-text`、`-line` | `badge-soft` 自動套用 | 淡底徽章的底、字、框線；tone 是 success、info、warning、error、primary |

## 狀態徽章

`<c-badge tone="…">` 的 tone：

| tone | 長相 | 用在 |
| --- | --- | --- |
| `success`、`info`、`warning`、`error`、`primary` | 淡底深字加同色框線 | 一般狀態 |
| 加 `-solid`（例如 `warning-solid`） | 實心 | 只給要有人處理的：逾時、緊急、待分派、待核准、盤點待審核、待核准退款、冠軍客戶與需喚回 |
| `info-outline` | 藍色外框 | 和 `info` 同頁時分開兩個分群（潛力客戶） |
| `ai` | 紫色虛線外框 | AI 建議，還沒有人確認 |
| 預設 | 灰色加框線 | 中性資訊（類型、已結案、已取消） |

急迫度：緊急 `error-solid`、高 `error`、中與低是灰色。SLA：剩 2 小時以內淡黃、逾時實心紅。

## 對比數字

文字要 4.5:1，欄位框線和圖表顏色要 3:1（WCAG 2.2 的 1.4.3 與 1.4.11）。

| 前景 | 背景 | 亮色 | 暗色 | 標準 |
| --- | --- | --- | --- | --- |
| `base-content` | `base-100` | 15.3 | 12.6 | 4.5 |
| `text-muted` | `base-100` | 5.9 | 6.3 | 4.5 |
| `text-warning-text` | `base-100` | 5.6 | 8.1 | 4.5 |
| `primary`（連結） | `base-100` | 6.4 | 5.6 | 4.5 |
| `primary`（斑馬紋列上的連結） | `base-200` | 6.0 | 6.2 | 4.5 |
| `secondary`（AI 文字） | `base-100` | 6.5 | 5.5 | 4.5 |
| `primary-content` | `primary` | 6.2 | 6.5 | 4.5 |
| `secondary-content` | `secondary` | 6.2 | 6.5 | 4.5 |
| `info-content` | `info` | 4.5 | 6.8 | 4.5 |
| `success-content` | `success` | 4.9 | 7.1 | 4.5 |
| `warning-content` | `warning` | 7.1 | 9.1 | 4.5 |
| `error-content` | `error` | 5.7 | 5.9 | 4.5 |
| 淡底徽章字（success／info／warning／error／primary） | 各自的淡底 | 6.7／6.9／6.2／7.0／7.4 | 8.1／8.1／8.3／7.6／8.1 | 4.5 |
| 欄位框線 | `base-100` | 3.6 | 3.6 | 3 |
| 圖表第二色 | `base-100` | 4.8 | 5.8 | 3 |
| 圖表第三色 | `base-100` | 4.0 | 8.1 | 3 |

算法：把 oklch 換成 sRGB（超出色域的截掉），算 WCAG 相對亮度比。改了 `app.css` 的顏色後跑：

```bash
uv run pytest tests/test_contrast.py
```

哪一組不夠，錯誤訊息會寫主題、前景、背景和實際的比值。

## 參考

設計上參考 Radix Colors 的 12 階用途（底、元件底、框線、實心、次要文字、主要文字各有一階）與 Material 3 的色彩角色（surface、outline、on-surface-variant、*-container）：每個用途有自己的顏色，不靠透明度。前端寫法見 [前端與 htmx 模式](frontend.md)。
