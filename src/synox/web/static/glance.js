/* 🔔 面板的「工具」分頁：裝的工具給的摘要卡（ADR 0060；伺服器那一層在 synox/web/glance.py，格式在 synox/packs/glance.py）。
 *
 * - 打開分頁才讀 GET /api/glances、按「重新整理」再讀；不輪詢。
 * - 卡片是 SYNOX 自己畫的：字一律 textContent（作者的 HTML、網址都只是字），工具名稱與警告標記是 SYNOX 的。
 * - 讀不到（逾時、工具壞掉、格式不對）＝那一張寫「暫時讀不到」，其他照常。
 * - 動作按鈕：會改資料的（write）先出 SYNOX 畫的確認，寫的是真正會送出的指令（不是作者寫的按鈕字）；
 *   送出走 POST /api/glances/<pack>/do（跟工具頁一樣進「🧰 工具頁」），結果與確認卡用 renderMessage 畫在那張卡下面。
 * - 工具列（側欄上方、⏰「下一個」旁邊）：釘上去的工具一個小標籤（圖示＋摘要最上層的 badge，例如「✅ 3」）；
 *   最多 6 個、其他收進「⋯」；〔＋〕挑要釘哪些、排順序（存在每個人的網頁偏好，GET／POST /api/toolbar）。
 *   不會自己釘：新裝的工具在安裝完成頁、工具頁的卡上出一次「可以放到工具列」（hint）。
 *   標籤的字只在載入頁面、分頁回到前景（超過 5 分鐘）、面板重新整理、按了動作之後讀（只讀釘上去的那幾個，不輪詢）。
 * notify.js 的分頁叫 window.SynoxGlance.load(box, ctx)；ctx = { api, toast, renderMessage, close, alive, only, all }。
 * 工具列：initBar({ api, toast, open(pack) })；提示：hint(box, pack, ctx)。
 * node 測試（tests/js/test_glance.js）給 ctx.doc（假的 DOM）。
 */
(function (root) {
  "use strict";
  var TEXT = {
    intro: "這裡是各工具自己給的摘要（內容是工具作者的，不是 SYNOX 的）。",
    none: "還沒有工具在這裡放摘要。裝的工具可以在這裡給你看今天的東西（例如今天的待辦、今天花了多少）。",
    loading: "讀取中…",
    unavailable: "暫時讀不到",
    tooNew: "這個工具的摘要要較新的 SYNOX 才看得懂。",
    empty: "目前沒有東西。",
    open: "打開工具",
    refresh: "重新整理",
    all: "看全部工具",
    bar: "工具列",
    add: "編輯工具列",
    more: "其他釘上去的工具",
    editTitle: "工具列：要放哪些工具的摘要",
    pin: "放上去",
    unpin: "拿掉",
    up: "往前",
    down: "往後",
    done: "完成",
    noneToPin: "還沒有工具可以放（裝的工具要有摘要卡才行）。",
    hint: "💡 這個工具可以放到工具列（側欄上方）：不用打開它，就看得到它的摘要。",
    hintPin: "放到工具列",
    hintNo: "不用",
    pinned: "放上去了：在側欄上方。",
    chipBad: "{tool}：暫時讀不到",
    ask: "要執行這個指令嗎？（會改資料）",
    yes: "確定執行",
    no: "取消",
    sent: "送出了。結果也在對話頁的「🧰 工具頁」。",
    pressed: "按了；結果在對話頁的「🧰 工具頁」",
    failed: "沒做成：{e}"
  };
  var outs = {};                  // pack → 最近一次動作的結果（DOM；重新整理之後還留著，畫在那張卡下面）

  function fmt(s, v) { return s.replace(/\{(\w+)\}/g, function (_m, k) { return v[k] === undefined ? "" : String(v[k]); }); }
  function mk(ctx) {
    var doc = ctx.doc || root.document;
    function el(tag, cls, text) {
      var e = doc.createElement(tag);
      if (cls) { e.className = cls; }
      if (text !== undefined && text !== null) { e.textContent = String(text); }
      return e;
    }
    function btn(label, cls, fn) {
      var b = el("button", cls || "sm", label);
      b.type = "button";
      b.addEventListener("click", fn);
      return b;
    }
    return { el: el, btn: btn };
  }
  function clear(n) { while (n.firstChild) { n.removeChild(n.firstChild); } }

  function load(box, ctx) {
    var d = mk(ctx);
    clear(box);
    box.appendChild(d.el("p", "muted", TEXT.loading));
    var url = "/api/glances" + (ctx.only ? "?only=" + encodeURIComponent(ctx.only) : "");
    return ctx.api("GET", url).then(function (data) {
      if (ctx.alive && !ctx.alive()) { return; }
      paint(box, data, ctx);
      if (ctx.only && ctx.all) {
        var row = d.el("div", "gl-acts");
        row.appendChild(d.btn(TEXT.all, "sm ghost", ctx.all));
        box.appendChild(row);
      }
      if (bar.ctx) { refreshBar(); }               // 面板重新整理＝工具列的字也跟著更新
    }, function (e) {
      if (ctx.alive && !ctx.alive()) { return; }
      clear(box);
      box.appendChild(d.el("p", "muted", e && e.message ? e.message : TEXT.unavailable));
    });
  }

  function paint(box, data, ctx) {
    var d = mk(ctx);
    clear(box);
    var cards = (data && Array.isArray(data.cards)) ? data.cards : [];
    if (!cards.length) { box.appendChild(d.el("p", "muted", TEXT.none)); return; }
    box.appendChild(d.el("p", "muted gl-intro", TEXT.intro));
    var list = d.el("div", "gl-list");
    cards.forEach(function (c) { list.appendChild(card(c, box, ctx, d)); });
    box.appendChild(list);
  }

  function card(c, box, ctx, d) {
    var wrap = d.el("section", "gl-card");
    wrap.setAttribute("data-pack", String(c.pack || ""));
    var head = d.el("div", "gl-head");
    var name = d.el("div", "gl-name");
    name.appendChild(d.el("span", "gl-tool", c.tool || c.pack));
    if (c.warning_badge) { name.appendChild(d.el("span", "gl-warn", c.warning_badge)); }
    head.appendChild(name);
    var open = d.el("a", "btn ghost sm gl-open", TEXT.open);
    open.href = "#tools";                                   // 唯一的連結：SYNOX 自己的工具頁（不帶作者給的任何東西）
    open.addEventListener("click", function () { if (ctx.close) { ctx.close(); } });
    head.appendChild(open);
    wrap.appendChild(head);
    if (c.state === "ok") {
      if (c.title) { wrap.appendChild(d.el("div", "gl-title", c.title)); }
      var items = Array.isArray(c.items) ? c.items : [];
      if (!items.length) { wrap.appendChild(d.el("p", "muted gl-empty", c.empty || TEXT.empty)); }
      var ul = d.el("ul", "gl-items");
      items.forEach(function (it) { ul.appendChild(item(it, c, box, ctx, d)); });
      if (items.length) { wrap.appendChild(ul); }
      if (c.more) { wrap.appendChild(d.el("p", "muted gl-more", c.more)); }
    } else {
      wrap.appendChild(d.el("p", "muted gl-bad", c.state === "too_new" ? TEXT.tooNew : TEXT.unavailable));
    }
    var out = d.el("div", "gl-out");
    (outs[c.pack] || []).forEach(function (n) { out.appendChild(n); });
    wrap.appendChild(out);
    return wrap;
  }

  function item(it, c, box, ctx, d) {
    var li = d.el("li", "gl-item");
    var row = d.el("div", "gl-row");
    row.appendChild(d.el("span", "gl-text", it.text));
    if (it.badge) { row.appendChild(d.el("span", "gl-badge", it.badge)); }
    li.appendChild(row);
    if (it.sub) { li.appendChild(d.el("div", "gl-sub", it.sub)); }
    var acts = Array.isArray(it.actions) ? it.actions : [];
    if (acts.length) {
      var bar = d.el("div", "gl-acts");
      var ask = d.el("div", "gl-ask hidden");
      acts.forEach(function (a) {
        bar.appendChild(d.btn(a.label, "sm", function () {
          if (a.write) { confirmBox(ask, a, function () { run(a, c, box, ctx, d); }, d); }
          else { run(a, c, box, ctx, d); }
        }));
      });
      li.appendChild(bar);
      li.appendChild(ask);
    }
    return li;
  }

  // 會改資料的動作：SYNOX 自己畫的確認，寫出真正會送出去的那一行指令
  function confirmBox(ask, a, go, d) {
    clear(ask);
    ask.classList.remove("hidden");
    ask.appendChild(d.el("p", "", TEXT.ask));
    var line = d.el("p", "");
    line.appendChild(d.el("code", "", a.text));
    ask.appendChild(line);
    var row = d.el("div", "gl-acts");
    var yes = d.btn(TEXT.yes, "sm primary", function () { ask.classList.add("hidden"); clear(ask); go(); });
    row.appendChild(yes);
    row.appendChild(d.btn(TEXT.no, "sm ghost", function () { ask.classList.add("hidden"); clear(ask); }));
    ask.appendChild(row);
    if (yes.focus) { yes.focus(); }
  }

  function run(a, c, box, ctx, d) {
    return ctx.api("POST", "/api/glances/" + encodeURIComponent(c.pack) + "/do", { command: a.command, args: a.args || {} })
      .then(function (r) {
        return wait(ctx.delay === undefined ? 500 : ctx.delay).then(function () {
          return ctx.api("GET", "/api/chat/tools/events?since=" + (r.since || 0));
        });
      })
      .then(function (ev) {
        var nodes = [];
        var replies = ((ev && ev.messages) || []).filter(function (m) { return m.from !== "me" && !m.hidden; });
        replies.forEach(function (m) {
          if (ctx.renderMessage) {
            nodes.push(ctx.renderMessage(m, "tools", function () {
              if (ctx.toast) { ctx.toast(TEXT.pressed); }
              load(box, ctx);
            }));
          } else {
            nodes.push(d.el("div", "gl-reply", m.text || ""));
          }
        });
        if (!nodes.length && ctx.toast) { ctx.toast(TEXT.sent); }
        outs[c.pack] = nodes;
        return load(box, ctx);
      })
      .catch(function (e) { if (ctx.toast) { ctx.toast(fmt(TEXT.failed, { e: e && e.message ? e.message : e })); } });
  }
  function wait(ms) { return new Promise(function (ok) { setTimeout(ok, ms); }); }

  // ── 工具列 ─────────────────────────────────────────────────────
  var bar = { ctx: null, node: null, pins: [], packs: [], cards: {}, max: 6, at: 0, open: "" };
  var STALE_MS = 5 * 60 * 1000;

  function chipText(card, pack) {
    // 標籤上的字：SYNOX 給的圖示＋作者的 badge（伺服器已經截到 8 字）。讀不到＝只有圖示
    var icon = (card && card.icon) || (pack && pack.icon) || "•";
    var badge = card && card.state === "ok" && card.badge ? card.badge : "";
    return badge ? icon + " " + badge : icon;
  }
  function chipLabel(card, pack) {
    var tool = (pack && pack.tool) || (card && card.tool) || "";
    if (!card || card.state !== "ok") { return fmt(TEXT.chipBad, { tool: tool }); }
    return tool + (card.badge ? "：" + card.badge : "") + (card.title ? "（" + card.title + "）" : "");
  }

  function initBar(ctx) {
    bar.ctx = ctx;
    var doc = ctx.doc || root.document;
    var row = ctx.anchor || (doc.querySelector ? doc.querySelector(".brand-row") : null);
    if (!row || !row.parentNode || bar.node) { return; }
    var node = doc.createElement("div");
    node.id = "gl-bar";
    node.className = "gl-bar hidden";
    node.setAttribute("role", "toolbar");
    node.setAttribute("aria-label", TEXT.bar);
    row.parentNode.insertBefore(node, row.nextSibling);
    bar.node = node;
    if (doc.addEventListener) {
      doc.addEventListener("visibilitychange", function () {
        if (!doc.hidden && Date.now() - bar.at > STALE_MS) { refreshBar(); }
      });
      doc.addEventListener("keydown", function (e) { if (e.key === "Escape" && bar.open) { bar.open = ""; paintBar(); } });
    }
    return refreshBar();
  }

  function refreshBar() {
    var ctx = bar.ctx;
    if (!ctx || !bar.node) { return Promise.resolve(); }
    bar.at = Date.now();
    return ctx.api("GET", "/api/toolbar").then(function (t) {
      bar.pins = t.pins || []; bar.packs = t.packs || []; bar.max = t.max_chips || 6;
      if (!bar.pins.length) { bar.cards = {}; return null; }
      return ctx.api("GET", "/api/glances?only=pinned").then(function (g) {
        var cards = {};
        ((g && g.cards) || []).forEach(function (c) { cards[c.pack] = c; });
        bar.cards = cards;
      }, function () { bar.cards = {}; });
    }).then(paintBar, function () { /* 讀不到工具列：先不畫，下次再試 */ });
  }

  function packOf(name) { return bar.packs.filter(function (p) { return p.pack === name; })[0] || null; }

  function chip(name, d) {
    var pack = packOf(name), card = bar.cards[name];
    var b = d.btn(chipText(card, pack), "gl-chip" + (card && card.state === "ok" ? "" : " bad"), function () {
      bar.open = ""; paintBar();
      if (bar.ctx.open) { bar.ctx.open(name); }
    });
    b.title = chipLabel(card, pack);
    b.setAttribute("aria-label", chipLabel(card, pack));
    return b;
  }

  function paintBar() {
    if (!bar.node) { return; }
    var d = mk(bar.ctx);
    var node = bar.node;
    clear(node);
    node.classList.toggle("hidden", !bar.packs.length);
    if (!bar.packs.length) { return; }
    var pins = bar.pins.filter(function (n) { return !!packOf(n); });
    pins.slice(0, bar.max).forEach(function (n) { node.appendChild(chip(n, d)); });
    var rest = pins.slice(bar.max);
    if (rest.length) {
      var moreBtn = d.btn("⋯", "gl-chip gl-more-btn", function () { bar.open = bar.open === "more" ? "" : "more"; paintBar(); });
      moreBtn.setAttribute("aria-label", TEXT.more);
      moreBtn.setAttribute("aria-expanded", bar.open === "more" ? "true" : "false");
      node.appendChild(moreBtn);
    }
    var add = d.btn("＋", "gl-chip gl-add", function () { bar.open = bar.open === "edit" ? "" : "edit"; paintBar(); });
    add.setAttribute("aria-label", TEXT.add);
    add.title = TEXT.add;
    add.setAttribute("aria-expanded", bar.open === "edit" ? "true" : "false");
    node.appendChild(add);
    if (bar.open === "more" && rest.length) {
      var menu = d.el("div", "gl-menu");
      menu.setAttribute("role", "menu");
      rest.forEach(function (n) { var c = chip(n, d); c.setAttribute("role", "menuitem"); menu.appendChild(c); });
      node.appendChild(menu);
    }
    if (bar.open === "edit") { node.appendChild(editor(pins, d)); }
  }

  function savePins(pins) {
    return bar.ctx.api("POST", "/api/toolbar", { pins: pins }).then(function () { return refreshBar(); }, function (e) {
      if (bar.ctx.toast) { bar.ctx.toast(fmt(TEXT.failed, { e: e && e.message ? e.message : e })); }
    });
  }

  function editor(pins, d) {
    var box = d.el("div", "gl-menu gl-edit");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", TEXT.editTitle);
    box.appendChild(d.el("div", "gl-edit-title", TEXT.editTitle));
    if (!bar.packs.length) { box.appendChild(d.el("p", "muted", TEXT.noneToPin)); }
    var order = pins.concat(bar.packs.map(function (p) { return p.pack; }).filter(function (n) { return pins.indexOf(n) < 0; }));
    order.forEach(function (n) {
      var p = packOf(n), at = pins.indexOf(n);
      var row = d.el("div", "gl-edit-row");
      row.appendChild(d.el("span", "gl-edit-name", (p.icon ? p.icon + " " : "") + p.tool));
      if (at >= 0) {
        var up = d.btn("↑", "sm ghost", function () { var x = pins.slice(); x.splice(at, 1); x.splice(at - 1, 0, n); savePins(x); });
        up.setAttribute("aria-label", TEXT.up + "：" + p.tool); up.disabled = at === 0;
        var down = d.btn("↓", "sm ghost", function () { var x = pins.slice(); x.splice(at, 1); x.splice(at + 1, 0, n); savePins(x); });
        down.setAttribute("aria-label", TEXT.down + "：" + p.tool); down.disabled = at === pins.length - 1;
        row.appendChild(up); row.appendChild(down);
        row.appendChild(d.btn(TEXT.unpin, "sm", function () { savePins(pins.filter(function (x) { return x !== n; })); }));
      } else {
        row.appendChild(d.btn(TEXT.pin, "sm primary", function () { savePins(pins.concat([n])); }));
      }
      box.appendChild(row);
    });
    var end = d.el("div", "gl-acts");
    end.appendChild(d.btn(TEXT.done, "sm", function () { bar.open = ""; paintBar(); }));
    box.appendChild(end);
    return box;
  }

  // 「這個工具可以放到工具列」：安裝完成頁、工具頁的卡。按了放或不用就不再出（伺服器記在 hinted）
  function hint(box, pack, ctx) {
    var d = mk(ctx);
    var wrap = d.el("div", "gl-hint");
    wrap.appendChild(d.el("span", "", TEXT.hint));
    var row = d.el("div", "gl-acts");
    function answer(pin) {
      return ctx.api("POST", "/api/toolbar/hint", { pack: pack, pin: pin }).then(function () {
        if (wrap.parentNode) { wrap.parentNode.removeChild(wrap); }
        if (pin && ctx.toast) { ctx.toast(TEXT.pinned); }
        return refreshBar();
      }, function (e) { if (ctx.toast) { ctx.toast(fmt(TEXT.failed, { e: e && e.message ? e.message : e })); } });
    }
    row.appendChild(d.btn(TEXT.hintPin, "sm primary", function () { answer(true); }));
    row.appendChild(d.btn(TEXT.hintNo, "sm ghost", function () { answer(false); }));
    wrap.appendChild(row);
    box.appendChild(wrap);
    return wrap;
  }

  var api = { load: load, paint: paint, initBar: initBar, refreshBar: refreshBar, hint: hint, chipText: chipText,
              TEXT: TEXT, _outs: outs, _bar: bar };
  if (typeof module === "object" && module && module.exports) { module.exports = api; }
  else { root.SynoxGlance = api; }
})(typeof window !== "undefined" ? window : this);
