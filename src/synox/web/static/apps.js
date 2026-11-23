/* 工具服務的主機台畫面（ADR 0024、計畫 C7、C10、WP4）：工具頁的「完整畫面」卡片、側欄的常駐標記、閒置設定。樣式在 static/apps.css。
 *
 * - 「打開」是一個表單：<form method="post" action="/apps/<名>/open" target="_blank" rel="noopener noreferrer">＋隱藏的 csrf 欄位。
 *   不用程式開新視窗、不用 fetch：真的導覽才不會被擋彈出視窗，交接票也不經過這個頁面的程式。開服務與打開畫面是兩個動作。
 * - 畫面上不顯示 app 的網址；埠只在「進階」的小字。字一律 textContent；字串集中在 TEXT。
 * - 頁面看得到時每 30 秒抓一次 GET /api/apps（document.hidden 時不抓）。
 * app.html 在拿到 /api/me 之後叫 window.SynoxApps.init({ api, toast, csrf })；tools.js 的 renderTool 叫 SynoxApps.card(panel, tool)。
 */
(function (root) {
  "use strict";
  var TEXT = {
    cardTitle: "完整畫面",
    open: "打開",
    start: "開始用",
    stop: "關掉",
    keep: "先不要關",
    starting: "開啟中…",
    stopping: "關閉中…",
    working: "處理中…",
    stopAll: "全部關掉",
    whatIs: "這是什麼？為什麼要關？",
    inUseTitle: "怎樣算「有在用」：",
    on: "開著・{n} 分鐘沒動",
    onFresh: "開著",
    off: "關著",
    keepTag: "不會自動關",
    ownerOnly: "只有擁有者可以打開和關掉。",
    policyNow: "忘了關的話：{text}",
    change: "改設定",
    save: "存起來",
    cancel: "取消",
    custom: "自己填：",
    customUnit: "分鐘沒動就自動關",
    keepWarn: "選這個，我就不會自動關。它會一直開著，直到你按「關掉」，或 SYNOX 重新啟動。開著的時候，這台電腦上別的程式、別的使用者有機會碰到它。用完記得關。",
    keepOk: "我知道，不要自動關",
    blockAsk: "它現在開著。我會先把它關掉，可以嗎？",
    blocked: "這個工具的完整畫面現在設成「不給開」。要用的話，先按「改設定」。",
    firstTitle: "第一次用完整畫面，先看一下：",
    firstOk: "知道了，開始用",
    firstNo: "先不要",
    side: "● {n} 個工具的畫面開著",
    sideIdle: "● {title}的畫面很久沒動了",
    log: "最近做了什麼",
    advanced: "進階",
    failed: "沒有成功：",
    problem: "這個工具的畫面現在打不開：",
    unavailable: "現在不能用：",
    events: { start: "開了", stop: "關了", auto_stop: "自動關了", suggest: "提醒你很久沒動了", keep: "按了先不要關",
              policy: "改了自動關的設定", handoff: "打開了畫面", enter: "進到畫面", leave: "離開畫面", action: "在畫面上做了一個動作",
              "export": "匯出了資料", denied: "擋下一個不對勁的動作", error: "出錯" },
    // 手機入口（ADR 0026）
    remoteRow: "📱 手機入口",
    remoteMissing: "還差這幾件事：",
    remoteNeed: { stepup: "先設定手機驗證器（設定 → 🔐 安全）", disabled: "打開手機入口的總開關（設定 → 🔐 安全）",
                  binary: "同意使用連線用的小程式（設定 → 🔐 安全）", declared: "這個工具不能從手機用",
                  allowed: "打開這個工具的「可以從手機用」" },
    remoteAllow: "可以從手機用",
    remoteOpen: "開手機入口",
    remoteCode: "手機驗證器上現在的 6 個數字",
    remoteLink: "用手機打開下面這個連結。它只能用一次，5 分鐘內要打開。打開後，還要再輸入一次 6 個數字。",
    remoteLeft: "手機入口開著，還剩 {m} 分鐘",
    remoteClose: "關掉手機入口",
    remoteNote: "從手機連進來時，資料會經過 Cloudflare 這家公司的機器。為了安全，在手機上不能做危險的動作，也不能匯出資料。"
  };
  /* 給幫忙處理問題的人看的技術細節：只出現在收起來的「進階」裡（不算在給一般人看的 TEXT 裡） */
  var SUPPORT = { where: "給幫你處理問題的人看：本機位址 127.0.0.x，第 {n} 號埠。" };
  /* 給幫忙處理問題的人看的技術細節：只出現在收起來的「進階」裡（不算在給一般人看的 TEXT 裡） */
  var SUPPORT = { where: "給幫你處理問題的人看：本機位址 127.0.0.x，第 {n} 號埠。" };
  var POLICY_CHOICES = [
    { key: "auto120", label: "2 小時沒動就自動關，30 分鐘先提醒（建議）", body: { mode: "auto", close_min: 120 } },
    { key: "auto30", label: "30 分鐘沒動就自動關", body: { mode: "auto", close_min: 30 } },
    { key: "custom", label: "自己填幾分鐘", body: null },
    { key: "suggest", label: "只提醒我，不自動關", body: { mode: "suggest" } },
    { key: "keep", label: "不要自動關", body: { mode: "keep", understood: true } },
    { key: "blocked", label: "不給開這個工具的完整畫面", body: { mode: "blocked" } }
  ];

  function fill(text, vars) {
    return String(text).replace(/\{(\w+)\}/g, function (_m, k) { return vars[k] === undefined ? "" : String(vars[k]); });
  }

  /* 純函式（tests/js/test_apps.js） */
  function policyBody(key, minutes) {
    if (key === "custom") {
      var n = Number(minutes);
      if (!isFinite(n) || Math.floor(n) !== n || n < 5 || n > 1440) { return null; }
      return { mode: "auto", close_min: n };
    }
    var c = POLICY_CHOICES.filter(function (x) { return x.key === key; })[0];
    return c ? c.body : null;
  }

  function stateLine(view) {
    if (view.state !== "on") { return TEXT.off; }
    return view.idle_min > 0 ? fill(TEXT.on, { n: view.idle_min }) : TEXT.onFresh;
  }

  function sideText(data) {
    var on = (data.apps || []).filter(function (a) { return a.state === "on"; });
    var idle = on.filter(function (a) { return a.suggest_close; })[0];
    if (idle) { return { text: fill(TEXT.sideIdle, { title: idle.title }), warn: true, count: on.length }; }
    var keep = on.some(function (a) { return a.policy && a.policy.mode === "keep"; });
    return { text: fill(TEXT.side, { n: on.length }), warn: keep, count: on.length };
  }

  function make(doc) {
    function el(tag, cls, text) {
      var e = doc.createElement(tag);
      if (cls) { e.className = cls; }
      if (text !== undefined && text !== null) { e.textContent = String(text); }
      return e;
    }
    return el;
  }

  function openForm(doc, name, csrf) {
    var el = make(doc);
    var f = el("form", "app-open");
    f.method = "post";
    f.action = "/apps/" + encodeURIComponent(name) + "/open";
    f.target = "_blank";
    f.rel = "noopener noreferrer";
    f.setAttribute("rel", "noopener noreferrer");
    var hidden = el("input");
    hidden.type = "hidden";
    hidden.name = "csrf";
    hidden.value = csrf || "";
    f.appendChild(hidden);
    var b = el("button", "primary", TEXT.open);
    b.type = "submit";
    f.appendChild(b);
    // 送出後短暫停用，免得連按開出好幾張交接票；要等表單真的送出去才停用（放到下一輪，不擋這次送出）
    f.addEventListener("submit", function () {
      if (typeof setTimeout !== "function") { return; }
      setTimeout(function () {
        b.disabled = true;
        setTimeout(function () { b.disabled = false; }, 2000);
      }, 0);
    });
    return f;
  }

  /* 按下去之後：請求真的開始時（mark()）把這一列的按鈕都停用、按下的那顆改字；請求結束（成功或失敗）都還原。
   * 成功時 refresh 會重畫整張卡片，舊的這列就不見了；還原是給 refresh 失敗、卡片沒被重畫的時候，不讓按鈕永遠卡住。 */
  function whileBusy(row, button, label, run) {
    var saved = null;
    function mark() {
      if (saved) { return; }
      saved = { text: button.textContent, list: [] };
      // row.children 在瀏覽器裡是 HTMLCollection（沒有 forEach）：先轉成陣列，不然 mark() 丟錯、請求根本沒送出去
      Array.prototype.slice.call(row.children || []).forEach(function (n) {
        if (n.tagName && String(n.tagName).toLowerCase() === "button") { saved.list.push([n, n.disabled]); n.disabled = true; }
      });
      button.textContent = label;
      button.setAttribute("aria-busy", "true");
    }
    function restore() {
      if (!saved) { return; }
      saved.list.forEach(function (p) { p[0].disabled = p[1]; });
      button.textContent = saved.text;
      button.setAttribute("aria-busy", "false");
      saved = null;
    }
    var p;
    try { p = run(mark); } catch (e) { restore(); throw e; }
    if (p && typeof p.then === "function") { p.then(restore, restore); } else { restore(); }
    return p;
  }

  /* ctx：{ canManage, csrf, explain, onStart(view), onStop(view), onKeep(view), onPolicy(view, body), confirm(text) → Promise } */
  function renderCard(doc, view, ctx) {
    var el = make(doc);
    var card = el("section", "app-card");
    card.appendChild(el("div", "section-label", TEXT.cardTitle));
    var policy = view.policy || {};
    var line = el("p", "app-policy", fill(TEXT.policyNow, { text: policy.text || "" }));
    if (policy.mode === "keep") { line.appendChild(el("span", "badge warn app-keep", TEXT.keepTag)); }
    card.appendChild(line);
    if (view.problem) {
      card.appendChild(el("p", "app-problem", TEXT.problem + view.problem));
    } else if (view.state === "error") {
      card.appendChild(el("p", "app-problem", view.error || TEXT.failed));
    }
    var row = el("div", "app-row");
    var state = el("span", "badge " + (view.state === "on" ? (view.suggest_close ? "warn" : "ok") : ""), stateLine(view));
    row.appendChild(state);
    if (view.state === "on" && view.open) { row.appendChild(openForm(doc, view.name, ctx.csrf)); }
    if (ctx.canManage) {
      if (view.state === "on") {
        var stop = el("button", "", TEXT.stop);
        stop.addEventListener("click", function () { whileBusy(row, stop, TEXT.stopping, function (mark) { return ctx.onStop(view, mark); }); });
        row.appendChild(stop);
        if (view.suggest_close) {
          var keep = el("button", "", TEXT.keep);
          keep.addEventListener("click", function () { whileBusy(row, keep, TEXT.working, function (mark) { return ctx.onKeep(view, mark); }); });
          row.appendChild(keep);
        }
      } else if (policy.mode !== "blocked" && !view.problem) {
        var start = el("button", "primary", TEXT.start);
        start.addEventListener("click", function () { whileBusy(row, start, TEXT.starting, function (mark) { return ctx.onStart(view, mark); }); });
        row.appendChild(start);
      }
    }
    card.appendChild(row);
    if (view.state !== "on" && ctx.explain && policy.mode !== "blocked") { card.appendChild(el("p", "sub", ctx.explain.what)); }
    if (policy.mode === "blocked") { card.appendChild(el("p", "sub", TEXT.blocked)); }
    if (!ctx.canManage) { card.appendChild(el("p", "sub", TEXT.ownerOnly)); }
    if (ctx.canManage) { card.appendChild(policyEditor(doc, view, ctx)); }
    if (ctx.explain) {
      var more = el("details", "app-more");
      more.appendChild(el("summary", "", TEXT.whatIs));
      ["what", "why_close", "restart"].forEach(function (k) { more.appendChild(el("p", "", ctx.explain[k])); });
      more.appendChild(el("p", "sub", TEXT.inUseTitle + (ctx.explain.in_use || "")));
      if (view.port) {                      // 給幫忙處理問題的人看的；收在「進階」裡，平常看不到
        var adv = el("details", "app-adv");
        adv.appendChild(el("summary", "muted", TEXT.advanced));
        adv.appendChild(el("small", "muted", fill(SUPPORT.where, { n: view.port })));
        more.appendChild(adv);
      }
      card.appendChild(more);
    }
    return card;
  }

  function policyEditor(doc, view, ctx) {
    var el = make(doc);
    var box = el("div", "app-policy-edit");
    var toggle = el("button", "ghost", TEXT.change);
    var form = el("div", "app-policy-form hidden");
    var picked = "auto120";
    var number = el("input");
    number.type = "number";
    number.min = "5";
    number.max = "1440";
    POLICY_CHOICES.forEach(function (c) {
      var label = el("label", "app-choice");
      var radio = el("input");
      radio.type = "radio";
      radio.name = "policy-" + view.name;
      radio.value = c.key;
      radio.addEventListener("change", function () { picked = c.key; });
      label.appendChild(radio);
      label.appendChild(el("span", "", c.key === "custom" ? TEXT.custom : c.label));
      if (c.key === "custom") {
        label.appendChild(number);
        label.appendChild(el("span", "", TEXT.customUnit));
      }
      form.appendChild(label);
    });
    var warn = el("p", "app-warn hidden", TEXT.keepWarn);
    form.appendChild(warn);
    var save = el("button", "primary", TEXT.save);
    var cancel = el("button", "ghost", TEXT.cancel);
    save.addEventListener("click", function () {
      var body = policyBody(picked, number.value);
      if (!body) { return; }
      if (picked === "keep") {
        return ctx.confirm(TEXT.keepWarn, TEXT.keepOk).then(function (yes) { if (yes) { ctx.onPolicy(view, body); } });
      }
      if (picked === "blocked" && view.state === "on") {
        return ctx.confirm(TEXT.blockAsk).then(function (yes) { if (yes) { ctx.onPolicy(view, body); } });
      }
      ctx.onPolicy(view, body);
    });
    cancel.addEventListener("click", function () { form.classList.add("hidden"); });
    form.appendChild(save);
    form.appendChild(cancel);
    toggle.addEventListener("click", function () { form.classList.toggle("hidden"); });
    box.appendChild(toggle);
    box.appendChild(form);
    return box;
  }

  /* 接上主機台 ───────────────────────────────────────────────────── */
  var deps = null, last = null, cards = {}, timer = null;

  function refresh() {
    if (!deps) { return Promise.resolve(null); }
    return deps.api("GET", "/api/apps").then(function (d) {
      last = d;
      drawSide(d);
      Object.keys(cards).forEach(function (name) { drawCard(name); });
      return d;
    }, function () { return null; });
  }

  function viewOf(name) {
    return ((last && last.apps) || []).filter(function (a) { return a.name === name; })[0];
  }

  function act(path, body) {
    return deps.api("POST", path, body || {}).then(refresh, function (e) {
      if (deps.toast) { deps.toast(TEXT.failed + (e && e.message ? e.message : "")); }
      return refresh();
    });
  }

  function confirmBox(text, okText) {
    var doc = root.document;
    var el = make(doc);
    return new Promise(function (resolve) {
      var back = el("div", "app-modal");
      var box = el("div", "app-modal-box");
      box.setAttribute("role", "dialog");
      String(text).split("\n").forEach(function (t) { box.appendChild(el("p", "", t)); });
      var ok = el("button", "primary", okText || TEXT.save);
      var no = el("button", "ghost", TEXT.cancel);
      box.appendChild(ok);
      box.appendChild(no);
      back.appendChild(box);
      doc.body.appendChild(back);
      function done(v) { back.parentNode.removeChild(back); resolve(v); }
      ok.addEventListener("click", function () { done(true); });
      no.addEventListener("click", function () { done(false); });
    });
  }

  function ctxFor() {
    return {
      canManage: !!(last && last.can_manage), csrf: deps.csrf ? deps.csrf() : "", explain: last && last.explain,
      confirm: confirmBox,
      onStart: function (view, mark) {
        var first = last && !last.explained;
        var go = function () { if (mark) { mark(); } return act("/api/apps/" + view.name + "/start", { explained: true }); };
        if (!first) { if (mark) { mark(); } return act("/api/apps/" + view.name + "/start", {}); }
        var e = last.explain || {};
        return confirmBox([TEXT.firstTitle, e.what, e.why_close, e.restart].join("\n"), TEXT.firstOk).then(function (yes) {
          if (yes) { return go(); }
        });
      },
      onStop: function (view, mark) { if (mark) { mark(); } return act("/api/apps/" + view.name + "/stop"); },
      onKeep: function (view, mark) { if (mark) { mark(); } return act("/api/apps/" + view.name + "/keep"); },
      onPolicy: function (view, body) { return act("/api/apps/" + view.name + "/policy", body); }
    };
  }

  function drawCard(name) {
    var slot = cards[name];
    var view = viewOf(name);
    if (!slot || !view) { return; }
    while (slot.firstChild) { slot.removeChild(slot.firstChild); }
    slot.appendChild(renderCard(root.document, view, ctxFor()));
    if (last && last.can_manage) {
      if (view.remote) {
        deps.api("GET", "/api/remote").then(function (st) { slot.appendChild(renderRemote(root.document, view, st)); },
                                            function () {});
      }
      drawLog(slot, name);
    }
  }

  /* 手機入口那一列（ADR 0026）：前提沒齊就列出缺哪一樣與去哪裡做；齊了有「開手機入口」→ 問碼 → 網址、QR、關閉 */
  function remoteMissing(view, st) {
    var tool = (st.tools || {})[view.name] || {};
    var out = [];
    if (!st.stepup) { out.push("stepup"); }
    if (!st.enabled) { out.push("disabled"); }
    if (!st.binary) { out.push("binary"); }
    if (!tool.declared) { out.push("declared"); } else if (!tool.allowed) { out.push("allowed"); }
    return out;
  }

  function renderRemote(doc, view, st) {
    var el = make(doc);
    var box = el("div", "app-remote");
    box.appendChild(el("div", "section-label", TEXT.remoteRow));
    var open = st.open && st.open.name === view.name ? st.open : null;
    if (open) {
      box.appendChild(el("p", "", fill(TEXT.remoteLeft, { m: open.minutes_left })));
      var close = el("button", "", TEXT.remoteClose);
      close.addEventListener("click", function () { act("/api/remote/close"); });
      box.appendChild(close);
      return box;
    }
    var missing = remoteMissing(view, st);
    if (missing.length) {
      box.appendChild(el("p", "sub", TEXT.remoteMissing));
      var ul = el("ul");
      missing.forEach(function (k) { ul.appendChild(el("li", "", TEXT.remoteNeed[k])); });
      box.appendChild(ul);
      if (missing.length === 1 && missing[0] === "allowed") {
        var allow = el("button", "", TEXT.remoteAllow);
        allow.addEventListener("click", function () { act("/api/remote/allow", { name: view.name, on: true }); });
        box.appendChild(allow);
      }
      return box;
    }
    var code = el("input");
    code.setAttribute("inputmode", "numeric");
    code.setAttribute("aria-label", TEXT.remoteCode);
    code.placeholder = TEXT.remoteCode;
    var go = el("button", "primary", TEXT.remoteOpen);
    var out = el("div", "app-remote-out");
    go.addEventListener("click", function () {
      deps.api("POST", "/api/remote/open", { name: view.name, code: String(code.value || "").trim() }).then(function (d) {
        while (out.firstChild) { out.removeChild(out.firstChild); }
        out.appendChild(el("p", "", TEXT.remoteLink));
        out.appendChild(el("p", "app-remote-url", d.url));
        if (d.qr) {
          var canvas = el("canvas", "app-remote-qr");
          drawGrid(canvas, d.qr);
          out.appendChild(canvas);
        }
      }, function (e) { if (deps.toast) { deps.toast(TEXT.failed + (e && e.message ? e.message : "")); } });
    });
    box.appendChild(code);
    box.appendChild(go);
    box.appendChild(out);
    box.appendChild(el("p", "sub", TEXT.remoteNote));
    return box;
  }

  function drawGrid(canvas, grid) {
    var n = grid.length, pad = 4, scale = 4;
    canvas.width = canvas.height = (n + pad * 2) * scale;
    var ctx = canvas.getContext ? canvas.getContext("2d") : null;
    if (!ctx) { return; }
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#000";
    for (var y = 0; y < n; y++) {
      for (var x = 0; x < n; x++) {
        if (grid[y].charAt(x) === "1") { ctx.fillRect((x + pad) * scale, (y + pad) * scale, scale, scale); }
      }
    }
  }

  function drawLog(slot, name) {
    deps.api("GET", "/api/apps/log?limit=50").then(function (d) {
      var mine = (d.events || []).filter(function (e) { return e.app === name; }).slice(0, 5);
      if (!mine.length) { return; }
      var el = make(root.document);
      var box = el("details", "app-log");
      box.appendChild(el("summary", "", TEXT.log));
      mine.forEach(function (e) {
        box.appendChild(el("p", "sub", String(e.at || "").slice(11, 16) + " " + (TEXT.events[e.event] || e.event)));
      });
      slot.appendChild(box);
    }, function () {});
  }

  function drawSide(d) {
    var doc = root.document;
    var badge = doc.getElementById("apps-side");
    if (!badge) { return; }
    var s = sideText(d);
    badge.textContent = s.text;
    badge.classList.toggle("hidden", s.count === 0);
    badge.classList.toggle("warn", !!s.warn);
  }

  function card(panel, tool) {
    if (!tool || !tool.app || !deps) { return; }
    var slot = make(root.document)("div", "app-slot");
    panel.appendChild(slot);
    cards[tool.name] = slot;
    if (last) { drawCard(tool.name); }
    refresh();
  }

  function init(d) {
    deps = d;
    refresh();
    if (timer === null && root.setInterval) {
      timer = root.setInterval(function () { if (!root.document.hidden) { refresh(); } }, 30000);
    }
  }

  var api = { TEXT: TEXT, SUPPORT: SUPPORT, POLICY_CHOICES: POLICY_CHOICES, policyBody: policyBody, stateLine: stateLine, sideText: sideText,
              openForm: openForm, renderCard: renderCard, init: init, card: card, refresh: refresh,
              remoteMissing: remoteMissing, renderRemote: renderRemote };
  if (typeof module === "object" && module && module.exports) { module.exports = api; }
  else { root.SynoxApps = api; }
})(typeof window !== "undefined" ? window : this);
