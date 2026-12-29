/* SYNOX 網頁「📥 在等你的」與「🧩 SYNOX 開的外部程式」（docs/adr/0075）。
 *
 * 伺服器把這個檔原地塞進 app.html 的 INCLUDE:waiting.js（同一個 CSP nonce）；掛在「主控」頁（control.js 的 open／leave 叫
 * SynoxWaiting.open／leave）。上半部是純函式（不碰 DOM，tests/js/test_waiting.js 用 node 跑），下半部才畫畫面。文字一律 textContent。
 *
 * API：
 *   GET  /api/waiting                          {waiting: 1, full, count, items: [{id, kind, title, state, where?, detail?, expires?}]}
 *                                              **這張卡沒有任何按鈕**：要處理就回到原本那個地方（卡、指令、排程與自動化那一列）
 *   GET  /api/settings/procs                   {here, items}；不是擁有者＝403（整塊不顯示）
 *   POST /api/settings/procs/<id>/stop         {"confirm": true}：只有 here 才有「停掉」按鈕，按了先問
 */
(function (root) {
  "use strict";

  var POLL_MS = 30000;
  var KIND_ICONS = { approval: "⚠️", question: "❓", schedule: "🗓", retry: "🔁", job: "⏳", inbox: "📮" };
  var STATE_LABELS = {
    waiting: { tone: "run", label: "等你處理" },
    paused: { tone: "idle", label: "暫停中" },
    queued: { tone: "ok", label: "排著" },
    running: { tone: "ok", label: "在跑" }
  };

  // ── 純函式 ──────────────────────────────────────────────────────────

  function arr(x) { return Array.isArray(x) ? x : []; }
  function kindIcon(kind) { return KIND_ICONS[kind] || "•"; }
  function stateLabel(state) { return STATE_LABELS[state] || { tone: "idle", label: "不明" }; }

  function countText(data) {
    var n = arr(data && data.items).length;
    return n ? ("有 " + n + " 件在等你") : "現在沒有在等你的事。";
  }

  // 一列的說明：去哪裡處理 · 說明（不是這台電腦的請求，伺服器本來就不給這兩個）
  function lineFor(it) {
    var bits = [];
    if (it && it.where) { bits.push("→ " + it.where); }
    if (it && it.detail) { bits.push(it.detail); }
    return bits.join(" · ");
  }

  function ageText(sec) {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    if (sec < 60) { return "剛開"; }
    if (sec < 3600) { return Math.floor(sec / 60) + " 分鐘"; }
    return Math.floor(sec / 3600) + " 小時 " + Math.floor((sec % 3600) / 60) + " 分";
  }

  function procLine(p, here) {
    if (!here) { return (p.kind_text || "") + " · " + (p.state || "在跑"); }
    var bits = [p.kind_text || p.kind || ""];
    if (p.pid) { bits.push("pid " + p.pid); }
    bits.push("開了 " + ageText(p.age_s));
    return bits.join(" · ");
  }

  function humanError(e) {
    var status = e && e.status, msg = (e && e.serverMessage) || "";
    if (!status) { return "連不到 SYNOX，等一下再試。"; }
    if (status === 401) { return "登入過期了，請重新登入。"; }
    if (status === 403 && e && e.code === "stepup") { return msg || "要先在這台解鎖（🔐）才能做這件事。"; }
    if (status === 403) { return msg || "你不能做這件事。"; }
    if (status === 404) { return msg || "找不到了，重新整理看看。"; }
    if (status >= 500) { return "SYNOX 那邊出了問題，等一下再試。"; }
    return msg || "沒有成功，請再試一次。";
  }

  function makeClient(fetchImpl, getCsrf) {
    function call(method, path, body) {
      var opts = { method: method, credentials: "same-origin", headers: {} };
      if (method !== "GET") {
        opts.headers["X-SYNOX-CSRF"] = (getCsrf && getCsrf()) || "";
        opts.headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(body || {});
      }
      var p;
      try { p = fetchImpl(path, opts); } catch (x) { return Promise.reject({ status: 0, serverMessage: "" }); }
      return Promise.resolve(p).then(function (r) {
        return Promise.resolve(r.json ? r.json().catch(function () { return {}; }) : {}).then(function (d) {
          if (!r.ok) { throw { status: r.status || 500, serverMessage: (d && (d.error || d.message)) || "", code: d && d.code }; }
          return d;
        });
      }, function () { throw { status: 0, serverMessage: "" }; });
    }
    return {
      waiting: function () { return call("GET", "/api/waiting"); },
      procs: function () { return call("GET", "/api/settings/procs"); },
      stop: function (id) {
        return call("POST", "/api/settings/procs/" + encodeURIComponent(String(id)) + "/stop", { confirm: true });
      }
    };
  }

  // ── 畫面 ────────────────────────────────────────────────────────────

  var ui = null;

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; }
    if (text !== undefined && text !== null) { e.textContent = String(text); }
    return e;
  }
  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }

  function card(container, icon, title, sub) {
    clear(container);
    var c = el("section", "card agd");
    var head = el("div", "card-head");
    var tile = el("span", "tile", icon); tile.setAttribute("aria-hidden", "true");
    var txt = el("div", "txt");
    txt.appendChild(el("h2", "", title));
    txt.appendChild(el("p", "sub", sub));
    head.appendChild(tile); head.appendChild(txt);
    c.appendChild(head);
    var msg = el("p", "msgline"); msg.setAttribute("aria-live", "polite");
    var ul = el("ul", "agd-list");
    c.appendChild(msg); c.appendChild(ul);
    container.appendChild(c);
    return { box: c, msg: msg, ul: ul };
  }

  function waitingRow(it) {
    var li = el("li", "agd-item");
    var main = el("div", "agd-main");
    var st = stateLabel(it.state);
    var title = el("div", "agd-title");
    title.appendChild(el("span", "agd-icon", kindIcon(it.kind)));
    title.appendChild(el("b", "", it.title || it.id));
    title.appendChild(el("span", "badge ctl-" + st.tone, st.label));
    main.appendChild(title);
    var line = lineFor(it);
    if (line) { main.appendChild(el("div", "sub", line)); }
    li.appendChild(main);
    return li;
  }

  function renderWaiting(data) {
    if (!ui) { return; }
    var d = ui.dom.waiting;
    d.msg.textContent = countText(data) + (data && data.full === false ? "（不是在這台電腦：只顯示名字與狀態）" : "");
    clear(d.ul);
    arr(data && data.items).forEach(function (it) {
      if (it && typeof it === "object" && typeof it.id === "string") { d.ul.appendChild(waitingRow(it)); }
    });
  }

  function procRow(p, here) {
    var li = el("li", "agd-item");
    var main = el("div", "agd-main");
    var title = el("div", "agd-title");
    title.appendChild(el("span", "agd-icon", "🧩"));
    title.appendChild(el("b", "", p.label || p.kind_text || "外部程式"));
    title.appendChild(el("span", "badge ctl-ok", "在跑"));
    main.appendChild(title);
    main.appendChild(el("div", "sub", procLine(p, here)));
    li.appendChild(main);
    if (here && p.id !== undefined) {
      var acts = el("div", "row agd-acts");
      var b = el("button", "sm danger", "停掉");
      b.type = "button";
      b.addEventListener("click", function () { stop(p, b); });
      acts.appendChild(b);
      li.appendChild(acts);
    }
    return li;
  }

  function renderProcs(data) {
    if (!ui || !ui.dom.procs) { return; }
    var d = ui.dom.procs;
    d.box.hidden = false;
    var items = arr(data && data.items);
    d.msg.textContent = (items.length ? "" : "SYNOX 現在沒有開任何外部程式。") +
      (data && data.here === false ? (data.why_not || "要在這台電腦上才能停。") : "");
    clear(d.ul);
    items.forEach(function (p) { d.ul.appendChild(procRow(p, !!(data && data.here))); });
  }

  function refresh() {
    if (!ui) { return Promise.resolve(); }
    var a = ui.client.waiting().then(renderWaiting, function (e) { ui.dom.waiting.msg.textContent = humanError(e); });
    var b = !ui.dom.procs ? Promise.resolve() : ui.client.procs().then(renderProcs, function (e) {
      if (e && e.status === 403 && e.code !== "stepup") { ui.dom.procs.box.hidden = true; return; }   // 不是擁有者：整塊不顯示
      ui.dom.procs.msg.textContent = humanError(e);
    });
    return Promise.all([a, b]);
  }

  function stop(p, button) {
    var name = p.label || p.kind_text || "這個程式";
    if (root.confirm && !root.confirm("確定要停掉「" + name + "」？它開的程式會一起停。正在做的事會中斷。")) { return; }
    button.disabled = true;
    ui.client.stop(p.id).then(function (r) {
      ui.dom.procs.msg.textContent = (r && r.message) || "停掉了。";
      return refresh();
    }, function (e) {
      ui.dom.procs.msg.textContent = humanError(e);
    }).then(function () { button.disabled = false; });
  }

  function open(waitingSlot, procsSlot, ctx) {
    if (!waitingSlot) { return; }
    ctx = ctx || {};
    if (!ui || ui.container !== waitingSlot) {
      ui = { container: waitingSlot, ctx: ctx, timer: null };
      ui.client = makeClient(ctx.fetch || function (p, o) { return root.fetch(p, o); },
        function () { return ui.ctx.me ? ui.ctx.me.csrf : ""; });
      ui.dom = {
        waiting: card(waitingSlot, "📥", "在等你的",
          "確認卡、AI 的提問、排程裡在等你的、等重跑的、在跑的長工作、收件夾。這裡只看；要處理請回到原本那張卡或那個指令。"),
        procs: procsSlot ? card(procsSlot, "🧩", "SYNOX 開的外部程式",
          "只列 SYNOX 自己開的（AI 來源、工具伺服器、長工作、手機通道）。停掉只能在這台電腦上按，會先問你。") : null
      };
      if (ui.dom.procs) { ui.dom.procs.box.hidden = true; }
    }
    ui.ctx = ctx;
    refresh();
    if (ui.timer) { clearInterval(ui.timer); }
    ui.timer = setInterval(function () {
      if (!root.document || !root.document.hidden) { refresh(); }
    }, POLL_MS);
  }
  function leave() {
    if (ui && ui.timer) { clearInterval(ui.timer); ui.timer = null; }
  }

  var api = {
    kindIcon: kindIcon, stateLabel: stateLabel, countText: countText, lineFor: lineFor, ageText: ageText,
    procLine: procLine, humanError: humanError, makeClient: makeClient,
    open: open, leave: leave
  };
  if (typeof module === "object" && module && module.exports) { module.exports = api; }
  else { root.SynoxWaiting = api; }
})(typeof window !== "undefined" ? window : this);
