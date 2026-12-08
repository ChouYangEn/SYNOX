/* SYNOX 網頁「排程與自動化」（docs/adr/0061；API 合約 docs/runtime-api.md「排程與自動化」）。
 *
 * 伺服器把這個檔原地塞進 app.html 的 INCLUDE:agenda.js（同一個 CSP nonce）。現在掛在「主控」頁最上面
 * （control.js 的 open／leave 叫 SynoxAgenda.open／leave）；畫面之後會重新設計，所以這裡刻意簡單：
 * 上半部是純函式（不碰 DOM，tests/js/test_agenda.js 用 node 跑），下半部才畫畫面。文字一律 textContent。
 *
 * API：
 *   GET  /api/agenda                 {agenda: 1, generated_at, next, items: [...]}
 *   POST /api/agenda/<id>/<action>   action＝run_now｜pause｜resume｜delete｜dismiss｜reset（照每一項的 actions）
 */
(function (root) {
  "use strict";

  var POLL_MS = 30000;
  var GROUPS = [
    { key: "waiting", title: "等你處理", empty: "沒有在等你的事。" },
    { key: "soon", title: "即將發生", empty: "接下來沒有排定的事。" },
    { key: "rules", title: "規則與週期任務", empty: "沒有規則或週期任務。" }
  ];
  var ACTION_LABELS = {
    run_now: "現在執行", pause: "暫停", resume: "恢復", delete: "刪掉", dismiss: "略過", reset: "重設"
  };
  var STATE_LABELS = {
    active: { tone: "ok", label: "排著" },
    paused: { tone: "idle", label: "暫停中" },
    blocked: { tone: "bad", label: "不會跑" },
    waiting: { tone: "run", label: "等你處理" },
    done: { tone: "idle", label: "結束了" }
  };
  var KIND_ICONS = {
    alarm: "⏰", task: "🗓", heartbeat: "🫀", rule: "🔗", pending: "✋", retry: "🔁", pack_schedule: "🧩"
  };
  var RESULT_LABELS = { ok: "成功", failed: "失敗", pending: "等你處理", blocked: "沒有跑", skipped: "略過" };
  var DANGER_ACTIONS = { delete: true };

  // ── 純函式 ──────────────────────────────────────────────────────────

  function arr(x) { return Array.isArray(x) ? x : []; }

  // 三組：等你處理（waiting）、即將發生（時間觸發、有下一次）、規則與週期任務（其他）
  function groupOf(it) {
    if (!it || typeof it !== "object") { return "rules"; }
    if (it.state === "waiting") { return "waiting"; }
    var type = it.trigger && it.trigger.type;
    if (it.next_at && it.state === "active" && (it.kind === "alarm" || it.kind === "pack_schedule" ||
        (type === "time" && it.kind !== "heartbeat"))) { return "soon"; }
    return "rules";
  }

  function group(items) {
    var out = { waiting: [], soon: [], rules: [] };
    arr(items).forEach(function (it) {
      if (it && typeof it === "object" && typeof it.id === "string") { out[groupOf(it)].push(it); }
    });
    return out;
  }

  function stateLabel(state) { return STATE_LABELS[state] || { tone: "idle", label: "不明" }; }
  function actionLabel(action) { return ACTION_LABELS[action] || action; }
  function kindIcon(kind) { return KIND_ICONS[kind] || "•"; }

  function pad2(n) { return (n < 10 ? "0" : "") + n; }

  // 「今天 08:00」「明天 08:00」「11/20 08:00」
  function whenText(iso, now) {
    if (!iso) { return ""; }
    var t = new Date(iso);
    if (isNaN(t.getTime())) { return ""; }
    now = now || new Date();
    var day = function (d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(); };
    var diff = Math.round((day(t) - day(now)) / 86400000);
    var clock = pad2(t.getHours()) + ":" + pad2(t.getMinutes());
    if (diff === 0) { return "今天 " + clock; }
    if (diff === 1) { return "明天 " + clock; }
    return (t.getMonth() + 1) + "/" + t.getDate() + " " + clock;
  }

  function sourceText(source) {
    if (typeof source === "string" && source.indexOf("pack:") === 0) { return "工具 " + source.slice(5); }
    return "SYNOX";
  }

  // 一列的說明：什麼時候／聽什麼、上一次怎樣、為什麼
  function lineFor(it, now) {
    var bits = [];
    var at = whenText(it.next_at, now);
    if (at) { bits.push("下一次 " + at); }
    if (it.every) { bits.push(it.every); }
    if (it.trigger && it.trigger.event) { bits.push("當 " + it.trigger.event); }
    if (it.last_result) { bits.push("上次：" + (RESULT_LABELS[it.last_result] || it.last_result)); }
    bits.push(sourceText(it.source));
    return bits.join(" · ");
  }

  // 頂上那顆「⏰ 下一個…」
  function nextText(data, now) {
    var n = data && data.next;
    if (!n || !n.next_at) { return ""; }
    return "⏰ 下一個：" + whenText(n.next_at, now) + " " + (n.title || "");
  }

  function humanError(e) {
    var status = e && e.status, msg = (e && e.serverMessage) || "";
    if (!status) { return "連不到 SYNOX，等一下再試。"; }
    if (status === 401) { return "登入過期了，請重新登入。"; }
    if (status === 403 && e && e.code === "stepup") { return msg || "要先在這台解鎖（🔐）才能做這件事。"; }
    if (status === 403) { return msg || "你不能做這件事。"; }
    if (status === 404) { return msg || "找不到了（可能已經處理掉了），重新整理看看。"; }
    if (status >= 500) { return "SYNOX 那邊出了問題，等一下再試。"; }
    return msg || "沒有成功，請再試一次。";
  }

  function makeClient(fetchImpl, getCsrf) {
    function call(method, path) {
      var opts = { method: method, credentials: "same-origin", headers: {} };
      if (method !== "GET") {
        opts.headers["X-SYNOX-CSRF"] = (getCsrf && getCsrf()) || "";
        opts.headers["Content-Type"] = "application/json";
        opts.body = "{}";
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
      list: function () { return call("GET", "/api/agenda"); },
      act: function (id, action) {
        return call("POST", "/api/agenda/" + encodeURIComponent(String(id)) + "/" + encodeURIComponent(String(action)));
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

  function build(container) {
    clear(container);
    var c = el("section", "card agd");
    var head = el("div", "card-head");
    var tile = el("span", "tile", "🗓"); tile.setAttribute("aria-hidden", "true");
    var txt = el("div", "txt");
    txt.appendChild(el("h2", "", "排程與自動化"));
    txt.appendChild(el("p", "sub", "時間到了、或某件事做完了會自動發生的事，都在這裡：鬧鐘、排程、連動規則、工具的排程，" +
      "還有在等你按的。"));
    head.appendChild(tile); head.appendChild(txt);
    c.appendChild(head);
    var next = el("p", "agd-next");
    var msg = el("p", "msgline"); msg.setAttribute("aria-live", "polite");
    c.appendChild(next); c.appendChild(msg);
    var lists = {};
    GROUPS.forEach(function (g) {
      var box = el("div", "agd-group");
      box.appendChild(el("h3", "", g.title));
      var ul = el("ul", "agd-list");
      box.appendChild(ul);
      c.appendChild(box);
      lists[g.key] = { ul: ul, empty: g.empty };
    });
    container.appendChild(c);
    return { next: next, msg: msg, lists: lists };
  }

  function row(it, now) {
    var li = el("li", "agd-item");
    var main = el("div", "agd-main");
    var st = stateLabel(it.state);
    var title = el("div", "agd-title");
    title.appendChild(el("span", "agd-icon", kindIcon(it.kind)));
    title.appendChild(el("b", "", it.title || it.id));
    title.appendChild(el("span", "badge ctl-" + st.tone, st.label));
    main.appendChild(title);
    main.appendChild(el("div", "sub", lineFor(it, now)));
    if (it.detail) { main.appendChild(el("div", "sub agd-detail", it.detail)); }
    li.appendChild(main);
    var acts = el("div", "row agd-acts");
    arr(it.actions).forEach(function (a) {
      if (!ACTION_LABELS[a]) { return; }
      var b = el("button", "sm" + (DANGER_ACTIONS[a] ? " danger" : ""), actionLabel(a));
      b.type = "button";
      b.addEventListener("click", function () { act(it, a, b); });
      acts.appendChild(b);
    });
    li.appendChild(acts);
    return li;
  }

  function render(data) {
    if (!ui) { return; }
    var now = new Date();
    ui.dom.next.textContent = nextText(data, now);
    var groups = group(data && data.items);
    GROUPS.forEach(function (g) {
      var slot = ui.dom.lists[g.key];
      clear(slot.ul);
      if (!groups[g.key].length) { slot.ul.appendChild(el("li", "agd-empty sub", slot.empty)); return; }
      groups[g.key].forEach(function (it) { slot.ul.appendChild(row(it, now)); });
    });
  }

  function refresh() {
    if (!ui) { return Promise.resolve(); }
    return ui.client.list().then(render, function (e) { ui.dom.msg.textContent = humanError(e); });
  }

  function act(it, action, button) {
    if (action === "delete" && root.confirm && !root.confirm("確定要刪掉「" + (it.title || it.id) + "」？")) { return; }
    button.disabled = true;
    ui.client.act(it.id, action).then(function (r) {
      ui.dom.msg.textContent = (r && r.message) || "好了。";
      return refresh();
    }, function (e) {
      ui.dom.msg.textContent = humanError(e);
    }).then(function () { button.disabled = false; });
  }

  function open(container, ctx) {
    if (!container) { return; }
    ctx = ctx || {};
    if (!ui || ui.container !== container) {
      ui = { container: container, ctx: ctx, timer: null };
      ui.client = makeClient(ctx.fetch || function (p, o) { return root.fetch(p, o); },
        function () { return ui.ctx.me ? ui.ctx.me.csrf : ""; });
      ui.dom = build(container);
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
    groupOf: groupOf, group: group, stateLabel: stateLabel, actionLabel: actionLabel, kindIcon: kindIcon,
    whenText: whenText, lineFor: lineFor, nextText: nextText, humanError: humanError, makeClient: makeClient,
    GROUPS: GROUPS, ACTION_LABELS: ACTION_LABELS,
    open: open, leave: leave
  };
  if (typeof module === "object" && module && module.exports) { module.exports = api; }
  else { root.SynoxAgenda = api; }
})(typeof window !== "undefined" ? window : this);
