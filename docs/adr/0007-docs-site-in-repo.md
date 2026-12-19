---
summary: 說明文件為什麼放在 repo、用 MkDocs 建置、由 Django 在 /docs/ 提供，並和畫面綁在一起
kind: adr
status: stable
updated: 2026-12-19
audience: developer
---

# 0007 說明文件放在 repo，用 MkDocs 建置、由 Django 提供

**狀態：** 採用（第 2 期之後）

## 背景

README 已經長到三百行，混著導覽、架構、各期功能和 API 範例。使用者需要的是「這個畫面怎麼用」，開發者需要的是架構和步驟，兩種讀者擠在同一份檔案裡。
文件也容易和程式脫節：畫面改了，說明沒改。

## 決定

- 文件放在 `docs/`，依 Diátaxis 分成頁面參考、情境教學、概念說明、決策紀錄，每類有固定段落（見 [寫文件](../guides/writing-docs.md)）。
- 用 Material for MkDocs 建置，嚴格模式：壞連結和缺欄位都讓建置失敗。
- 頁面參考的 front-matter 寫 `pages: [url_name]`。`manage.py docs_catalog` 從程式的資源目錄產生 `docs/_generated/pages.json`，
  建置時用它產生「你在這裡」區塊、檢查畫面存在、算覆蓋率，並輸出 `manual_map.json`。
- Docker 映像在建置階段產生文件站，由 Django 在 `/docs/` 提供；每個畫面頁首的「說明」依 `manual_map.json` 連到對應的頁面。

## 為什麼不選其他方案

- **只用 Markdown 放在 GitHub：** 使用者看不到，也沒辦法從畫面連過去。
- **Zensical：** 是 Material for MkDocs 團隊的後繼工具、直接讀 `mkdocs.yml`，但版本還很早；之後穩定了可以直接換。
- **Sphinx：** 對使用手冊來說太重，Markdown 寫起來比較快。

## 後果

- 好處：文件和程式同一個 PR 改，CI 擋下過期的畫面目錄和壞連結；系統裡就能看到說明。
- 代價：映像多一個建置階段；新增畫面時要記得重產 `pages.json`（CI 會提醒）。
- 文件站目前公開，不需要登入，因為內容都是示範資料；正式使用時可以改成登入才看得到。
