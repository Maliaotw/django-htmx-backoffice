// 全站共用：Toast、Modal、主題、htmx 回應處理。Alpine 只管局部 UI 狀態，資料由伺服器渲染。
(function () {
  // 4xx 預設不換畫面；422（表單驗證失敗）與 429（太多次）要換，才能把錯誤留在欄位旁
  htmx.config.responseHandling = [
    { code: "204", swap: false }, // 伺服器改回 200 加 HX-Reswap: none（Render 的代理對 204 回 5xx），這行留著給 API
    { code: "[23]..", swap: true },
    { code: "(422|429)", swap: true },
    { code: "(401|403|404|409|412)", swap: false },
    { code: "[45]..", swap: false, error: true },
    { code: "...", swap: false },
  ];
  htmx.config.historyCacheSize = 0;

  var nextId = 1;
  document.addEventListener("alpine:init", function () {
    Alpine.store("toasts", {
      items: [],
      push: function (t) {
        var item = Object.assign({ id: nextId++, level: "success", paused: false }, t);
        this.items.push(item);
        var self = this;
        var ttl = t.undo_url ? 8000 : 4000;
        var tick = function () {
          if (item.paused) return setTimeout(tick, 500);
          self.remove(item.id);
        };
        setTimeout(tick, ttl);
      },
      remove: function (id) { this.items = this.items.filter(function (i) { return i.id !== id; }); },
    });
  });

  function toast(detail) {
    if (window.Alpine && Alpine.store("toasts")) Alpine.store("toasts").push(detail);
  }

  var lastTrigger = null;
  // 第一個標了 aria-invalid 的欄位：捲到畫面中間並給焦點；欄位的 aria-describedby 指向錯誤訊息，螢幕閱讀器會念出來
  function focusFirstError(root) {
    if (!root || !root.querySelectorAll) return false;
    var fields = root.querySelectorAll('[aria-invalid="true"]');
    for (var i = 0; i < fields.length; i++) {
      var el = fields[i];
      if (el.disabled || el.offsetParent === null) continue;
      el.scrollIntoView({ block: "center" });
      el.focus({ preventScroll: true });
      return true;
    }
    return false;
  }
  document.addEventListener("DOMContentLoaded", function () {
    var body = document.body;
    body.addEventListener("toast", function (e) { toast(e.detail); });
    body.addEventListener("modal:close", function () {
      var m = document.getElementById("modal");
      if (m && m.open) m.close();
    });
    body.addEventListener("theme:set", function (e) {
      localStorage.removeItem("bo-theme");
      document.documentElement.dataset.themePref = e.detail.theme;
      window.bo.applyTheme(e.detail.theme);
    });
    body.addEventListener("htmx:beforeRequest", function (e) { lastTrigger = e.detail.elt; });
    body.addEventListener("htmx:afterSwap", function (e) {
      // 「沒有內容」的回應（200 加 HX-Reswap: none）也會觸發 afterSwap：不能把剛關掉的 Modal 又打開
      var xhr = e.detail.xhr;
      if (xhr && xhr.getResponseHeader("HX-Reswap") === "none") return;
      if (e.detail.target && e.detail.target.id === "modal-content") {
        var m = document.getElementById("modal");
        if (!m.open) m.showModal();
        // 有錯就跳到第一個錯誤欄位；沒有錯才是第一個欄位（querySelector 的逗號是「文件順序第一個」，不是優先序）
        if (!focusFirstError(m)) {
          var first = m.querySelector("input:not([type=hidden]), select, textarea");
          if (first) first.focus();
        }
        return;
      }
      // 頁面上的表單送出失敗（422）：焦點跳到第一個錯誤欄位。outerHTML 換掉的 target 已經不在頁面上，
      // 所以從 main 找；頁面上只有剛送出的那個表單帶著錯誤
      if (xhr && xhr.status === 422) focusFirstError(document.querySelector("main") || body);
    });
    // 整頁送出失敗、帶著錯誤重新顯示時也一樣
    focusFirstError(document.querySelector("main") || body);
    var modal = document.getElementById("modal");
    if (modal) modal.addEventListener("close", function () {
      // 關閉後把焦點還給觸發按鈕
      if (lastTrigger && document.body.contains(lastTrigger)) lastTrigger.focus();
    });
    // 任務明細的日誌：新行接在後面時，勾著「自動捲到最新」就捲到底；往上捲看舊的就自動取消勾選
    function followLog() {
      var box = document.getElementById("log-scroll");
      var follow = document.getElementById("log-follow");
      if (box && follow && follow.checked) box.scrollTop = box.scrollHeight;
    }
    followLog();
    // 畫面上最多留 LOG_KEEP 行：大任務一次寫上萬行，全部留在頁面上會越來越慢；完整內容在下載的檔案裡
    var LOG_KEEP = 2000;
    body.addEventListener("htmx:oobAfterSwap", function (e) {
      var list = e.detail.target;
      if (!list || list.id !== "log-lines") return;
      var extra = list.children.length - LOG_KEEP;
      if (extra > 0) {
        for (var i = 0; i < extra; i++) list.removeChild(list.firstElementChild);
        var older = document.getElementById("log-earlier-lines");
        if (older) older.innerHTML = "";
        var earlier = document.getElementById("log-earlier");
        if (earlier) earlier.innerHTML = '<span class="text-xs text-muted">畫面只留最新 ' + LOG_KEEP + ' 行，更早的請下載完整日誌</span>';
      }
      followLog();
    });
    body.addEventListener("htmx:afterSwap", function (e) {
      if (e.detail.target && e.detail.target.id === "log-panel") followLog();
    });
    body.addEventListener("scroll", function (e) {
      var box = e.target;
      if (!box || box.id !== "log-scroll") return;
      var follow = document.getElementById("log-follow");
      var atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
      if (follow && follow.checked && !atBottom && box.dataset.userScroll === "1") follow.checked = false;
    }, true);
    body.addEventListener("change", function (e) {
      if (e.target && e.target.id === "log-follow" && e.target.checked) followLog();
    });
    ["wheel", "touchmove", "keydown"].forEach(function (name) {
      body.addEventListener(name, function (e) {
        var box = document.getElementById("log-scroll");
        if (box && box.contains(e.target)) box.dataset.userScroll = "1";
      }, { passive: true });
    });
    body.addEventListener("htmx:responseError", function (e) {
      var s = e.detail.xhr.status;
      if (s >= 500) toast({ level: "error", message: "伺服器出了點問題，請稍後重試" });
    });
    body.addEventListener("htmx:sendError", function () {
      toast({ level: "error", message: "連不上伺服器，請檢查網路後重試" });
    });
  });

  // 把 CSS 變數（oklch）換成 ECharts 看得懂的 rgb：畫在 1×1 的 canvas 上再讀回來
  var colorProbe;
  function themeColor(name, fallback) {
    var value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    if (!value) return fallback;
    colorProbe = colorProbe || document.createElement("canvas").getContext("2d", { willReadFrequently: true });
    if (!colorProbe) return fallback;
    colorProbe.clearRect(0, 0, 1, 1);
    colorProbe.fillStyle = fallback;
    colorProbe.fillStyle = value;
    colorProbe.fillRect(0, 0, 1, 1);
    var d = colorProbe.getImageData(0, 0, 1, 1).data;
    return "rgb(" + d[0] + "," + d[1] + "," + d[2] + ")";
  }

  function compactNumber(v) {
    var a = Math.abs(v);
    if (a >= 1e8) return Number((v / 1e8).toFixed(1)) + "億";
    if (a >= 1e4) return Number((v / 1e4).toFixed(1)) + "萬";
    return Number(v).toLocaleString("zh-TW");
  }

  // AI 回覆草稿：POST 之後讀 SSE，一段一段接到輸入框。EventSource 只能 GET，所以用 fetch 讀串流。
  // onText 每收到一段就呼叫；回傳 { done: Promise, stop() }。草稿只進輸入框，送不送由客服決定。
  function replyDraft(url, csrf, onText) {
    var ctrl = new AbortController();
    var done = fetch(url, {
      method: "POST",
      headers: { "X-CSRFToken": csrf, Accept: "text/event-stream" },
      signal: ctrl.signal,
      credentials: "same-origin",
    }).then(function (resp) {
      if (!resp.ok) {
        return resp.json().catch(function () { return {}; }).then(function (body) {
          throw new Error(body.message || "AI 暫時無法產生草稿（" + resp.status + "）");
        });
      }
      var reader = resp.body.getReader();
      var decoder = new TextDecoder();
      var buf = "";
      var failed = null;
      function handle(block) {
        var data = null;
        block.split("\n").forEach(function (line) {
          if (line.indexOf("data: ") === 0) data = JSON.parse(line.slice(6));
        });
        if (!data) return;
        if (data.type === "delta") onText(data.text);
        if (data.type === "error") failed = data.message;
      }
      function pump() {
        return reader.read().then(function (r) {
          if (r.done) {
            if (buf.trim()) handle(buf);
            if (failed) throw new Error(failed);
            return;
          }
          buf += decoder.decode(r.value, { stream: true });
          var parts = buf.split("\n\n");
          buf = parts.pop();
          parts.forEach(handle);
          return pump();
        });
      }
      return pump();
    });
    return { done: done, stop: function () { ctrl.abort(); } };
  }

  window.bo = {
    focusFirstError: focusFirstError,
    replyDraft: replyDraft,
    chart: function (el, option) {
      if (!window.echarts) return;
      var dark = document.documentElement.dataset.theme === "shop-dark";
      var chart = echarts.init(el, dark ? "dark" : null, { renderer: "svg" });
      option.backgroundColor = "transparent";
      // ECharts 內建的無障礙說明是簡體字；改用圖表的中文說明，數字請看「以表格檢視」
      var label = el.getAttribute("aria-label") || "";
      option.aria = { enabled: true, label: { description: label + "（數字請按「以表格檢視」）" } };
      // 顏色在建圖時從主題讀（改 app.css 不用改這裡；切換亮暗後重新整理才會換色）：主色深青、第二色冷灰、第三色淺青。
      // 不用琥珀（看起來像警告）；紫色只留給 AI 相關的圖（palette: "ai"）。
      if (option.color === undefined) {
        option.color = option.palette === "ai"
          ? [themeColor("--color-secondary", "#7c3aed"), themeColor("--bo-chart-2", "#64748b")]
          : [themeColor("--color-primary", "#0f766e"), themeColor("--bo-chart-2", "#64748b"), themeColor("--bo-chart-3", "#14b8a6")];
      }
      delete option.palette;
      // 預設讓繪圖區撐滿卡片寬度（ECharts 預設左右各留 10%），刻度文字算在裡面
      if (option.grid === undefined && (option.xAxis || option.yAxis)) {
        option.grid = { left: 8, right: 16, top: 16, bottom: 8, containLabel: true };
      }
      // 數值軸：大數字用「萬／億」縮寫、重疊的刻度自動藏掉，手機寬度才不會擠成一串
      [].concat(option.xAxis || [], option.yAxis || []).forEach(function (axis) {
        if (axis.type !== "value") return;
        axis.axisLabel = axis.axisLabel || {};
        if (axis.axisLabel.formatter === undefined) axis.axisLabel.formatter = compactNumber;
        if (axis.axisLabel.hideOverlap === undefined) axis.axisLabel.hideOverlap = true;
      });
      chart.setOption(option);
      new ResizeObserver(function () { chart.resize(); }).observe(el);
    },
    applyTheme: function (choice) {
      var dark = choice === "dark" || (choice === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
      document.documentElement.dataset.theme = dark ? "shop-dark" : "shop-light";
    },
    toggleTheme: function () {
      var next = document.documentElement.dataset.theme === "shop-dark" ? "light" : "dark";
      localStorage.setItem("bo-theme", next);
      this.applyTheme(next);
    },
  };
})();
