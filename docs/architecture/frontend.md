---
summary: htmx 互動模式、partials、Modal 表單、選單、cotton 元件、主題與 CSS 建置
kind: explanation
status: stable
updated: 2026-12-19
audience: developer
---

# 前端寫法

畫面由伺服器渲染：Django 6 模板加上 template partials、htmx 負責局部更新、Alpine.js 只管局部 UI 狀態（Modal、勾選、Toast），樣式是 Tailwind v4 加 DaisyUI 5，元件用 django-cotton。共用的程式在 `backoffice/interfaces/web/shared/`，模板在 `backoffice/interfaces/web/templates/`，靜態檔在 `backoffice/interfaces/web/static/`。

## 載入順序

`templates/base.html`：

1. `<head>` 裡的小段 script 先決定主題，避免閃一下亮色。
2. 載入 `static/css/app.css`、`js/vendor/htmx.min.js`、`js/app.js`，`js/vendor/alpine.min.js` 用 `defer`。
3. `<body>` 設 `hx-headers='{"X-CSRFToken": "{{ csrf_token }}"}'`，所有 htmx 請求都帶 CSRF。
4. 頁面最後放 `<c-modal />` 與 `<c-toast-stack />`，全站共用一個 Modal 與一組 Toast。

ECharts 不在 base 載入，只有用到圖表的頁面（`console/dashboard.html`、`console/reports/detail.html`、`console/reports/ai_accuracy.html`）自己載 `js/vendor/echarts.min.js`。

模板設定在 `config/settings/base.py`：用 cached loader 包住 `django_cotton.cotton_loader.Loader`，`builtins` 加入 cotton 的標籤與 `backoffice.interfaces.web.shared.templatetags.backoffice`，所以模板不用 `{% load %}` 就能用 `{% icon %}`、`{% qs %}`、`can` 等。

## htmx 回應的慣例

`static/js/app.js` 改了 `htmx.config.responseHandling`：

| 狀態碼 | 是否換畫面 |
| --- | --- |
| 204，或 200 加 `HX-Reswap: none` | 不換。伺服器的「沒有內容」一律用 `no_content()` 回後者：示範站（Render）前面的代理對 204 回 5xx，瀏覽器會跳「伺服器出了點問題」，Django 卻沒有任何錯誤紀錄 |
| 2xx、3xx | 換 |
| 422、429 | 換（表單驗證失敗時把錯誤留在欄位旁） |
| 401、403、404、409、412 | 不換 |
| 其他 4xx、5xx | 不換，當成錯誤 |

另外 `historyCacheSize = 0`。5xx 時跳「伺服器出了點問題」的 Toast，連線失敗跳「連不上伺服器」。

`shared/htmx.py` 的工具函式：

- `is_htmx(request)`：`HX-Request` 標頭是不是 `"true"`。
- `toast(message, level="success", **extra)`：Toast 的內容 dict。
- `trigger(response, events)`：合併寫入 `HX-Trigger` 標頭，用 `ensure_ascii=True` 讓中文能放進標頭。
- `done(message, *changed, level="success")`：回 `no_content()`（200 加 `HX-Reswap: none`），觸發 `toast`、`modal:close` 與傳入的事件名稱（例如 `"people:changed"`）。
- `querystring(base, **updates)`：保留目前的網址參數，只改指定的。

前端在 `body` 上監聽這些事件（`app.js`）：`toast` 推一則 Toast，`modal:close` 關掉 Modal，`theme:set` 套用主題。列表區塊用 `hx-trigger="<事件> from:body"` 監聽自己的 changed 事件並重抓。

### 錯誤與中介層

`shared/middleware.py` 的 `HtmxErrorMiddleware.process_exception()`：

- `MissingPermission`、`WrongIdentity`：htmx 請求回 `errors/403_fragment.html`（403）並觸發錯誤 Toast；一般請求回 `errors/403.html`，頁面寫出缺哪個碼。
- `DomainError`（含 `InvalidTransition`、`StaleVersion`）且是 htmx 請求：回 `no_content()` 加錯誤 Toast，畫面不換。

`FeatureGateMiddleware` 見 [platform.md](platform.md) 的功能開關。

未登入時，`foundation/accounts/access.py` 的 `_login_redirect()` 對 htmx 請求回 401 加 `HX-Redirect`，一般請求回 302。

404 與 500 頁由 `config/urls.py` 的 `handler404`、`handler500` 指到 `shared/errors.py` 的 `not_found()`、`server_error()`。

## 列表：同一支 view 回整頁或片段

`HtmxListView`（`shared/htmx.py`）是所有列表的基底。子類別給 `template_name`、`get_queryset()`、`search_fields`、`filters`（`Filter` 物件）、`sort_fields`（白名單）、`default_sort`、`changed_event`。

- 搜尋（`q`）、篩選、排序（`sort`，可以逗號分隔多欄、`-` 表示倒序）、頁碼（`page`）、每頁筆數（`size`，限定 `page_sizes = (20, 50, 100)`）都在網址參數，可以收藏與分享。
- 排序只接受 `sort_fields` 裡的鍵，篩選只接受 `Filter.choices` 裡的值。
- 請求是 htmx 而且 `HX-Target` 是 `list-region` 時，`get_template_names()` 回 `"<模板>#table"`，只渲染 `table` partial。
- `render_to_response()` 加上 `Vary: HX-Request, HX-Target`，整頁和片段的快取分開。

模板的寫法（`templates/console/people/list.html`，第 0 期的完整範例）：

```django
{% partialdef table inline %}
<div id="list-region" ...
     hx-get="{{ request.get_full_path }}" hx-trigger="{{ changed_event }} from:body" hx-target="this" hx-swap="outerHTML">
  ...
  {% if is_htmx %}<span id="list-count" hx-swap-oob="true" ...>{{ page_obj.paginator.count }} 筆</span>{% include "cotton/pager.html" %}{% endif %}
</div>
{% endpartialdef %}
{% include "cotton/pager.html" %}
```

`{% partialdef ... inline %}` 讓同一段在整頁時照常輸出，在 `#table` 時單獨輸出。搜尋表單用 `hx-get="{{ list_url }}" hx-target="#list-region" hx-swap="outerHTML" hx-push-url="true"`。

其他用 partial 的地方：`PermissionMatrixView` 在 `HX-Target` 是 `matrix-body` 時回 `superadmin/permissions.html#matrix`；`FeatureToggleView` 回 `superadmin/features.html#card`；`TaskRowView` 回 `console/tasks/list.html#row`。

### OOB 更新

片段請求時，表格以外還要更新的地方用 `hx-swap-oob="true"`：

- 頁首的筆數 `#list-count`（`cotton/page_header.html` 在整頁時輸出，片段裡用同 id 的 `span` 替換）。
- 分頁列 `#pager`：`cotton/pager.html` 在 `is_htmx` 時自己加上 `hx-swap-oob="true"`，所以整頁時在 partial 外 include 一次，片段時在 partial 內 include 一次。

### 批次動作

`BatchActionView`：子類別給 `actions`（action key → 顯示名稱）、`get_queryset(ids)`、`perform(action, objects)`，`perform()` 回傳 `{"ok": 數量, "failed": [(名稱, 原因)]}`。回應是 `no_content()`，Toast 寫出成功幾筆、失敗幾筆與前三個原因，並觸發 `batch:clear` 與 `changed_events`。勾選狀態由 Alpine 的 `selected` 管理，`@batch:clear.window` 清空。

## Modal 表單

`ModalFormView`（`shared/htmx.py`）是新增與編輯共用的 Modal 表單：

- `GET`：渲染 `shared/modal_form.html`（標題、非欄位錯誤、每個欄位用 `<c-field>`、取消與送出按鈕）。
- `POST`：`form.is_valid()` 後呼叫 `form_valid(form)`。成功回 `done(get_success_message(), *changed_events)`，也就是 200 加 `HX-Reswap: none` 與 `HX-Trigger`（`toast`、`modal:close`、例如 `people:changed`）。表單驗證失敗，或 `form_valid()` 丟 `ValueError`（錯誤加到非欄位錯誤），就回 422 重繪表單。
- 子類別給 `form_class`、`title`、`submit_label`、`changed_events`，需要時覆寫 `get_object()`、`get_form_kwargs()`。

例子（`console/pages/people/views.py`）：

```python
class StaffEditView(ModalFormView):
    required_perm = "accounts.user.edit"
    form_class = StaffForm
    title = "編輯人員"
    changed_events = ("people:changed",)

    def get_object(self):
        return get_object_or_404(_staff(self.request.user), pk=self.kwargs["pk"])
```

觸發按鈕寫 `hx-get="..." hx-target="#modal-content"`。`app.js` 在 `htmx:afterSwap` 目標是 `modal-content` 時呼叫 `showModal()`，有錯誤欄位就把焦點移到第一個 `aria-invalid=true` 的欄位，沒有才是第一個輸入框；Modal 關閉時把焦點還給觸發的元素。

表單類別加上 `shared/forms.py` 的 `StyledFormMixin`，自動給 widget 加 DaisyUI 的 class（`input`、`select`、`textarea`、`checkbox`）、`aria-describedby`，驗證後在有錯的欄位加 `aria-invalid="true"`。錯誤欄位的 `aria-describedby` 會加上錯誤訊息的 id（`id_<欄位>_error`，和 `cotton/field.html` 一致），聚焦時螢幕閱讀器連錯誤一起念。
頁面上的表單送出失敗（htmx 回 422，或整頁重新顯示）時，`app.js` 的 `focusFirstError()` 把畫面捲到第一個錯誤欄位並給它焦點，Modal 裡和頁面上用同一個函式。

## 載入提示

htmx 請求進行中，htmx 會在發出請求的元素加上 `htmx-request`。`app.css` 只用 CSS 接這個 class：

- `html:has(.htmx-request)` 時頁面頂端出現 3 px 的進度條（info 色）。
- `.btn.htmx-request`、送出中的表單的送出鈕：轉圈、不能再按，避免重複送出。

兩者都延遲 300 ms 才顯示，快的請求不會閃；`hx-trigger` 含 `every` 的輪詢不算。因為只看 class，元素被換掉時提示就跟著消失，不會卡住。Render 免費方案冷啟動要幾十秒，這條進度條讓人知道「有在跑」。

## Toast

`cotton/toast_stack.html` 讀 Alpine store `toasts`（在 `app.js` 的 `alpine:init` 建立）。每則預設 4 秒消失，帶 `undo_url` 的 8 秒；滑鼠移上去暫停。`error` 用 `role="alert"`，其他用 `role="status"`。伺服器端用 `trigger(response, {"toast": toast("訊息", "error")})` 或 `done()` 觸發。

## 選單

選單從 view 推出來，不另外維護。view 宣告 `required_perm` 和 `menu`：

```python
class PeopleListView(HtmxListView):
    required_perm = "accounts.user.view"
    menu = MenuItem("設定", "部門、人員與角色", icon="users", order=20)
```

`MenuItem(group, label, icon="dot", order=100)` 定義在 `foundation/core/registry.py`。`shared/menu.py` 的 `build(request, realm)`：

1. 從 `catalog.pages()` 取這個入口、有 `menu` 和 `url_name` 的頁面。
2. 跳過 `has_perm(user, page.required_perm)` 不成立或 `feature_enabled(page.feature)` 不成立的頁面，所以整組都沒權限時整組不出現。
3. 組內依 `order`、`label` 排序，組依 `MENU_GROUP_ORDER`（首頁、訂單、售後、庫存、客戶、價格、報表、平台、設定）排序。
4. 目前的 view 名稱相同的項目標成 active；都沒有時，取網址前綴最長的那一項（子頁也會亮起所屬選單）。

`breadcrumb(realm_label, groups)` 產生頂列的位置（入口 › 分組 › 頁面）。`shared/context.py` 的 context processor `shell()` 只在使用者身分和入口相同時放 `menu_groups`、`breadcrumb`、`user_theme`，另外放 `realm`、`realm_shell`、`shop_name`、`demo_mode`、`default_theme`、`features`。

後台頁面由 `console/discovery.py` 的 `page_urlpatterns()` 自動掛上：掃 `settings.CONSOLE_PAGE_PACKAGES` 底下每個子套件的 `urls.py`，用模組的 `PREFIX`（沒寫就用套件名稱加 `/`），長的前綴先比對。

## 三個入口的版型

`templates/shell/` 各有一個版型，都繼承 `base.html`：

| 版型 | 用在 | 內容 |
| --- | --- | --- |
| `shell/console.html` | 後台頁面（`templates/console/`） | 左側選單（`menu_groups`，可收合成只有圖示；收合鈕固定在選單底部，狀態存在 `localStorage` 的 `bo-nav-mini`；桌機時選單 sticky 滿版高度，選單項目多時只有選單本身捲動）、`<c-topbar />`、訊息區；`DEMO_MODE` 時加 `<c-demo-banner />` |
| `shell/superadmin.html` | 超管頁面（`templates/superadmin/`） | 深色側欄（`bg-neutral`）、`<c-topbar />` |
| `shell/portal.html` | 前台頁面（`templates/portal/`） | 頂部列，會員選單（我的訂單、客服工單、通知、個人資料）直接寫在模板裡，最大寬度 `max-w-5xl` |

三個入口共用的頁面（`shared/profile.html`、`shared/notifications/list.html`）用 `{% extends realm_shell %}`，`realm_shell` 是 `shell/<入口>.html`。登入與註冊在 `templates/auth/`，錯誤頁在 `templates/errors/`。

## cotton 元件

`templates/cotton/` 底下的每個檔案就是一個 `<c-...>` 元件（檔名的底線在標籤裡寫成連字號）：

| 檔案 | 用途 |
| --- | --- |
| `badge.html` | 小徽章。`tone` 為 success、info、warning、error、primary 時是淡底深字（`badge-soft`，字色與框線用 `--bo-*-text`、`--bo-*-line`）；加 `-solid`（如 `warning-solid`）是實心，只給要有人處理的狀態（逾時、緊急、待分派、待核准）。另有 info-outline、ai（紫色虛線框）和預設 ghost（加 base-300 框線，放在斑馬紋列上也看得到） |
| `can.html` | 有 `perm` 權限碼才輸出內容（用 `can` 篩選器） |
| `chart.html` | ECharts 包裝，參數 `id`、`option`、`caption`、`height`，內建「以表格檢視」切換，slot 放表格 |
| `demo_banner.html` | 示範模式時頂端的深青細條，加一段螢幕閱讀器文字（紫色只留給 AI） |
| `empty.html` | 沒有資料時的空狀態，`title` 加說明 slot |
| `field.html` | 表單欄位：一般欄位、單一勾選、多選各自的排法，含說明文字與錯誤訊息 |
| `modal.html` | 全站共用的 `<dialog id="modal">`，內容區是 `#modal-content` |
| `no_results.html` | 篩選後沒有結果，列出目前條件與「清除篩選」 |
| `page_header.html` | 頁首：`title`、`count`（輸出 `#list-count`）、`subtitle`、`actions` slot |
| `pager.html` | 分頁列 `#pager`：筆數範圍、上下頁、每頁筆數；htmx 時自己 OOB |
| `progress.html` | 進度條加百分比，參數 `value`、`label` |
| `readonly_bar.html` | 「唯讀：你可以看，但不能修改」提示列 |
| `stat.html` | 數字卡片，參數 `label`、`value`、`hint` |
| `th.html` | 可排序的表頭：有 `key` 時產生排序連結與 `aria-sort` |
| `toast_stack.html` | Toast 容器，讀 Alpine store `toasts` |
| `topbar.html` | 頂列：手機選單按鈕、麵包屑、通知鈴鐺（每 30 秒輪詢）、主題切換、使用者選單 |

模板標籤（`shared/templatetags/backoffice.py`）常用的有：`can`（權限）、`{% qs %}`（保留篩選只改參數）、`{% sort_link %}` 與 `{% aria_sort %}`（給 `th.html`）、`get_item`、`json_attr`、`{% icon %}`（內嵌 SVG）、`money`，以及各種狀態轉顏色的篩選器（`task_tone`、`ticket_tone`、`order_tone` 等）。

## Tailwind 建置

`scripts/build-css.sh` 不需要 Node：

- 下載固定版本的 Tailwind standalone CLI（`TAILWIND_VERSION`，預設 `v4.3.5`）到 `.bin/`，依平台選 Linux 或 macOS 的 x64、arm64 版本。
- 下載 DaisyUI 的 `daisyui.mjs`、`daisyui-theme.mjs`（`DAISYUI_VERSION`，預設 `v5.8.3`）到 `static_src/vendor/`。
- 編譯 `backoffice/interfaces/web/static_src/app.css` 到 `backoffice/interfaces/web/static/css/app.css`，預設 `--minify`；加 `--watch` 參數就監看。

```bash
scripts/build-css.sh          # 編譯一次（壓縮）
scripts/build-css.sh --watch  # 開發時監看
```

`static_src/app.css` 用 `@source "../templates"` 與 `@source "../shared"` 掃描 class，`@plugin` 載入 DaisyUI 並關掉內建主題（`themes: false`）。

## 主題

`app.css` 用 `daisyui-theme.mjs` 定義兩個主題：

- `shop-light`（預設）：主色 `--color-primary` 是深青，`--color-secondary` 是 AI 專用的紫色。
- `shop-dark`（`prefersdark: true`）：同樣的色系調亮。

後台側邊選單的目前頁用 `--bo-primary-soft` 淡底、`--bo-primary-text` 字和左邊主色色條，鍵盤焦點是 2px 主色外框（規則在 `app.css`，只套在 `aria-label="主選單"` 的選單）。主題的 accent 沒有地方用，值設成和 primary 相同。暗色的 base-300 是 32%，比規格寫的底色範圍（20–28%）亮，因為它當分隔線和框線用，太暗會看不到。

`<c-badge tone="ai">` 用的就是 `badge-secondary`。紫色只給 AI：示範模式細條、一般按鈕、權限矩陣的待存檔勾選都不用紫色。

### 用途色

DaisyUI 的 `/60`、`/20` 這類透明度在亮色主題對比不夠（次要文字只有 4.2:1、欄位框線 1.5:1），所以 `app.css` 另外定義幾個用途色，亮暗各一組，每個都標了對 `base-100` 的對比：

| CSS 變數 | Tailwind class | 用在 | 亮／暗對比 |
| --- | --- | --- | --- |
| `--bo-muted` | `text-muted` | 次要文字、說明、表頭 | 5.9／6.3 |
| `--bo-field` | （自動套到 input、select、textarea、checkbox、radio 的框線） | 欄位框線 | 3.6／3.6 |
| `--bo-warning-text` | `text-warning-text` | 黃色狀態的文字（`text-warning` 在亮色只有 2.2:1） | 5.6／8.2 |
| `--bo-chart-2`、`--bo-chart-3` | （圖表第二、三色） | ECharts | 4.8／5.8、4.0／8.1 |
| `--bo-{success,info,error,primary}-soft／-text／-line`、`--bo-warning-soft／-text-2／-line` | （`badge-soft` 自動套用） | 淡底徽章的底、字、框線 | 字對淡底 6.2 以上／7.6 以上 |

完整的色票、徽章 tone 與對比數字見 [設計 token](design-tokens.md)。

次要文字一律用 `text-muted`，不要寫 `text-base-content/60`；`tests/test_contrast.py` 會讀 `app.css` 算每一組的 WCAG 對比，也會擋模板裡的 `text-base-content/30–60`。設計上參考 Radix Colors 的 12 階用途與 Material 3 的色彩角色：每個用途有自己的顏色，不靠透明度。

主題的選擇順序（`base.html` 的開頭 script）：這台瀏覽器 `localStorage` 的 `bo-theme`，其次 `<html data-theme-pref>`（使用者 `User.theme`，沒有就用系統設定 `appearance.default_theme`），`system` 時依 `prefers-color-scheme`。結果寫進 `data-theme`。`window.bo.toggleTheme()`（頂列按鈕）在亮暗之間切換並存進 `localStorage`；伺服器觸發 `theme:set` 時清掉 `localStorage` 的選擇，改用新的偏好。

## ECharts 圖表

圖表的 option 由後端組好，轉成 JSON 放進 context，再交給 `<c-chart>`：

```django
<c-chart id="report-chart" :option="chart_json" caption="{{ definition.title }}（數字請看右邊或下面的表格）" height="320px">
  ...表格...
</c-chart>
```

報表的 option 來自報表函式回傳的 `Result.chart`（見 [platform.md](platform.md)），`ReportView` 用 `json.dumps(result.chart, ensure_ascii=False)` 放進 `chart_json`。

`chart.html` 用 `x-init="window.bo.chart($el, {{ option }})"` 初始化。`app.js` 的 `window.bo.chart()`：

- 依目前主題選 ECharts 的 `dark` 主題，`renderer: "svg"`，背景透明。
- 用元件的 `aria-label`（即 `caption`）設定 ECharts 的 `aria` 說明，因為內建的無障礙文字是簡體字。
- 沒指定顏色時從主題讀：主色深青、`--bo-chart-2` 冷灰、`--bo-chart-3` 淺青；`palette: "ai"` 的圖用紫色加冷灰。CSS 變數是 oklch，畫在 1×1 的 canvas 上讀回 rgb 再交給 ECharts；顏色在建圖時讀，改 `app.css` 不用改 JS，切換亮暗後重新整理才換色。
- 用 `ResizeObserver` 跟著容器縮放。

圖表旁一定有「以表格檢視」按鈕（Alpine 的 `table` 狀態切換），slot 裡的表格就是圖表的文字替代。
