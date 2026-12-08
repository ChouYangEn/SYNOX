/* 🔔 面板裡的工具分頁：裝的工具給的摘要卡＋按鈕（ADR 0060；伺服器那一層在 synox/web/glance.py，合約在 synox/packs/glance.py）。
 *
 * - 釘上去的工具在「通知」「鬧鐘」後面各一個分頁（最多 max_tabs 個）；其他的、還有釘選與順序的管理在「⋯」分頁。
 *   不會自己釘：新裝的工具在安裝完成頁、工具頁的卡上出一次「可以放到面板」（hint）。
 * - 分頁的樣子跟「鬧鐘」一樣：上面一行標題（ntf-where）、卡片上的按鈕（第一顆是主要的）、一列一列的項目（ntf-list）、
 *   最下面一行小字（ntf-note）。字一律 textContent（作者的 HTML、網址都只是字），工具名稱與警告標記是 SYNOX 的。
 * - 讀不到（逾時、工具壞掉、格式不對）＝那一頁寫「暫時讀不到」，其他照常。打開分頁才讀、按「重新整理」再讀；不輪詢。
 * - 按鈕＝你自己下這個工具的指令：網頁只送伺服器給的代號＋指令名＋輸入格的值（固定的值在伺服器）。
 *   POST /api/glances/<pack>/do；DANGER 或要確認的，伺服器先回 confirm → 這裡畫 SYNOX 自己的確認框，按「確定」才再送一次。
 *   結果：第一句回覆用 toast 顯示、卡片重新讀；工具自己出的確認卡用 renderMessage 畫在那一頁裡（按 ✅ 才真的做）。
 * - 側欄 ⏰ 旁邊的小標籤（選用）：釘上去的工具一個（圖示＋摘要的 badge，例如「✅ 3」），點了打開面板的那一頁；
 *   〔＋〕打開「⋯」分頁。標籤的字只在載入頁面、分頁回到前景（超過 5 分鐘）、面板重新整理、按了按鈕之後讀（只讀釘上去的）。
 * notify.js：initBar({ api, toast, open(pack), manage(), onBar() })、tabs()、hasTools()、
 *            loadOne(box, pack, ctx)、loadMore(box, ctx)；ctx = { api, toast, renderMessage, close, alive, focus, repaint }。
 * 提示：hint(box, pack, ctx)。node 測試（tests/js/test_glance.js）給 ctx.doc（假的 DOM）。
 */
(function (root) {
  "use strict";
  var TEXT = {
    loading: "讀取中…",
    unavailable: "暫時讀不到",
    tooNew: "這個工具的摘要要較新的 SYNOX 才看得懂。",
    empty: "目前沒有東西。",
    open: "打開工具",
    refresh: "重新整理",
    note: "這一頁的內容是「{tool}」給的，不是 SYNOX 的；按鈕＝你自己下這個工具的指令。",
    more: "其他工具與分頁",
    moreIntro: "前 {n} 個釘上去的工具在上面各有一個分頁；其他的在這裡。",
    noneToPin: "還沒有工具可以放（裝的工具要有摘要卡才行）。",
    tabbed: "分頁",
    inMore: "在「⋯」",
    pin: "放到面板",
    unpin: "拿掉",
    up: "往前",
    down: "往後",
    show: "看",
    hide: "收起來",
    add: "管理面板上的工具",
    unpinHere: "從面板拿掉",
    hint: "💡 這個工具可以放到 🔔 面板當一個分頁：不用打開它，就看得到它的摘要、按它的按鈕。",
    hintPin: "放到面板",
    hintNo: "不用",
    pinned: "放上去了：在 🔔 面板裡。",
    chipBad: "{tool}：暫時讀不到",
    need: "{label} 要填",
    yes: "確定",
    no: "取消",
    sent: "送出了。結果也在對話頁的「🧰 工具頁」。",
    check: "要你確認一下（在下面）。",
    pressed: "按了；結果在對話頁的「🧰 工具頁」",
    choose: "選一個",
    failed: "沒做成：{e}"
  };
  var TOAST_MAX = 80;
  var outs = {};                  // pack → 工具自己出的確認卡（DOM；重新讀之後還留著，畫在那一頁下面）

  function fmt(s, v) { return s.replace(/\{(\w+)\}/g, function (_m, k) { return v[k] === undefined ? "" : String(v[k]); }); }
  function mk(ctx) {
    var doc = (ctx && ctx.doc) || root.document;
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
  function clip(s, n) { s = String(s || "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; }
  function errText(e) { return e && e.message ? e.message : String(e); }

  // ── 一個工具的分頁 ────────────────────────────────────────────────
  function loadOne(box, pack, ctx) {
    var d = mk(ctx);
    clear(box);
    box.appendChild(d.el("p", "muted", TEXT.loading));
    return ctx.api("GET", "/api/glances?only=" + encodeURIComponent(pack)).then(function (data) {
      if (ctx.alive && !ctx.alive()) { return; }
      var c = ((data && data.cards) || [])[0];
      clear(box);
      if (!c) { box.appendChild(d.el("p", "muted", TEXT.unavailable)); return; }
      paintOne(box, c, ctx);
    }, function (e) {
      if (ctx.alive && !ctx.alive()) { return; }
      clear(box);
      box.appendChild(d.el("p", "muted", errText(e)));
    });
  }

  function paintOne(box, c, ctx) {
    var d = mk(ctx);
    var reload = function () { return loadOne(box, c.pack, ctx); };
    var where = d.el("p", "ntf-where");
    where.appendChild(d.el("span", "", c.state === "ok" && c.title ? c.title : c.tool || c.pack));
    if (c.warning_badge) { where.appendChild(d.el("span", "gl-warn", " " + c.warning_badge)); }
    box.appendChild(where);
    var ask = d.el("div", "gl-ask hidden");
    if (c.state === "ok") {
      var acts = Array.isArray(c.actions) ? c.actions : [];
      var plain = d.el("div", "ntf-acts gl-card-acts");
      acts.forEach(function (a, i) {
        var cls = i === 0 ? "sm primary" : "sm";
        if (a.inputs && a.inputs.length) { box.appendChild(form(a, c, cls, ask, reload, ctx, d)); }
        else { plain.appendChild(d.btn(a.label, cls, function (ev) { press(a, c, {}, ev && ev.target, ask, reload, ctx, d); })); }
      });
      if (plain.firstChild) { box.appendChild(plain); }
      box.appendChild(ask);
      var items = Array.isArray(c.items) ? c.items : [];
      if (!items.length) { box.appendChild(d.el("p", "muted", c.empty || TEXT.empty)); }
      if (items.length) {
        var ul = d.el("ul", "ntf-list gl-items");
        items.forEach(function (it) { ul.appendChild(item(it, c, ask, reload, ctx, d)); });
        box.appendChild(ul);
      }
      if (c.more) { box.appendChild(d.el("p", "muted gl-more", c.more)); }
    } else {
      box.appendChild(d.el("p", "muted gl-bad", c.state === "too_new" ? TEXT.tooNew : TEXT.unavailable));
    }
    var out = d.el("div", "gl-out");
    (outs[c.pack] || []).forEach(function (n) { out.appendChild(n); });
    box.appendChild(out);
    var foot = d.el("div", "ntf-acts");
    var open = d.el("a", "btn ghost sm", TEXT.open);
    open.href = "#tools";                                   // 唯一的連結：SYNOX 自己的工具頁（不帶作者給的任何東西）
    open.addEventListener("click", function () { if (ctx.close) { ctx.close(); } });
    foot.appendChild(open);
    if (bar.pins.indexOf(c.pack) >= 0) {
      foot.appendChild(d.btn(TEXT.unpinHere, "sm ghost", function () {
        savePins(bar.pins.filter(function (x) { return x !== c.pack; })).then(function () { if (ctx.repaint) { ctx.repaint("more"); } });
      }));
    }
    box.appendChild(foot);
    box.appendChild(d.el("p", "muted ntf-note", fmt(TEXT.note, { tool: c.tool || c.pack })));
  }

  function item(it, c, ask, reload, ctx, d) {
    var li = d.el("li", "gl-item");
    var row = d.el("div", "ntf-text gl-row");
    row.appendChild(d.el("span", "gl-text", it.text));
    if (it.badge) { row.appendChild(d.el("span", "gl-badge", it.badge)); }
    li.appendChild(row);
    if (it.sub) { li.appendChild(d.el("div", "ntf-time", it.sub)); }
    var acts = Array.isArray(it.actions) ? it.actions : [];
    if (acts.length) {
      var r = d.el("div", "ntf-acts");
      acts.forEach(function (a) {
        if (a.inputs && a.inputs.length) { li.appendChild(form(a, c, "sm", ask, reload, ctx, d)); }
        else { r.appendChild(d.btn(a.label, "sm", function (ev) { press(a, c, {}, ev && ev.target, ask, reload, ctx, d); })); }
      });
      if (r.firstChild) { li.appendChild(r); }
    }
    return li;
  }

  // 帶輸入格的按鈕：一個小表單（Enter 也送）。格子的種類與上限是伺服器給的；伺服器還會再驗一次
  function form(a, c, cls, ask, reload, ctx, d) {
    var f = d.el("form", "ntf-acts gl-form");
    f.setAttribute("novalidate", "");
    var fields = [];
    a.inputs.forEach(function (s) {
      var lab = d.el("label", "gl-field");
      lab.appendChild(d.el("span", "gl-flabel", s.label || s.field));
      var input;
      if (s.kind === "choice") {
        input = d.el("select", "");
        var none = d.el("option", "", TEXT.choose);
        none.value = "";
        input.appendChild(none);
        (s.options || []).forEach(function (o) { var op = d.el("option", "", o); op.value = o; input.appendChild(op); });
      } else {
        input = d.el("input", "");
        input.type = s.kind === "number" ? "number" : s.kind === "date" ? "date" : s.kind === "time" ? "time" : "text";
        if (s.kind === "text") { input.maxLength = s.maxlen || 200; input.setAttribute("autocomplete", "off"); }
        if (s.kind === "number") {
          input.setAttribute("inputmode", "decimal");
          ["min", "max", "step"].forEach(function (k) { if (s[k] !== undefined) { input.setAttribute(k, String(s[k])); } });
        }
        if (s.placeholder) { input.placeholder = s.placeholder; }
      }
      input.name = s.field;
      input.setAttribute("aria-label", s.label || s.field);
      lab.appendChild(input);
      f.appendChild(lab);
      fields.push([s, input]);
    });
    var go = d.el("button", cls, a.label);
    go.type = "submit";
    f.appendChild(go);
    f.addEventListener("submit", function (ev) {
      if (ev && ev.preventDefault) { ev.preventDefault(); }
      var values = {};
      for (var i = 0; i < fields.length; i++) {
        var v = String(fields[i][1].value || "").trim();
        if (!v) {
          if (ctx.toast) { ctx.toast(fmt(TEXT.need, { label: fields[i][0].label || fields[i][0].field })); }
          if (fields[i][1].focus) { fields[i][1].focus(); }
          return;
        }
        values[fields[i][0].field] = v;
      }
      press(a, c, values, go, ask, reload, ctx, d).then(function (ok) {
        if (ok) { fields.forEach(function (p) { p[1].value = ""; }); }
      });
    });
    return f;
  }

  // 按下去：伺服器說要確認＝先畫 SYNOX 的確認框；送出後拿回覆（toast＋工具自己的確認卡）、重新讀卡片
  function press(a, c, values, button, ask, reload, ctx, d, confirmed) {
    if (button && button.disabled) { return Promise.resolve(false); }
    if (button) { button.disabled = true; }
    var body = { action: a.action, command: a.command, values: values };
    if (confirmed) { body.confirm = true; }
    return ctx.api("POST", "/api/glances/" + encodeURIComponent(c.pack) + "/do", body).then(function (r) {
      if (button) { button.disabled = false; }
      if (r && r.confirm) {
        confirmBox(ask, r, function () { press(a, c, values, null, ask, reload, ctx, d, true); }, d);
        return false;
      }
      return wait(ctx.delay === undefined ? 500 : ctx.delay).then(function () {
        return ctx.api("GET", "/api/chat/tools/events?since=" + (r.since || 0));
      }).then(function (ev) {
        var replies = ((ev && ev.messages) || []).filter(function (m) { return m.from !== "me" && !m.hidden; });
        var cards = replies.filter(function (m) { return m.buttons && m.buttons.length; });
        outs[c.pack] = cards.map(function (m) {
          if (!ctx.renderMessage) { return d.el("div", "gl-reply", m.text || ""); }
          return ctx.renderMessage(m, "tools", function () {
            outs[c.pack] = [];
            if (ctx.toast) { ctx.toast(TEXT.pressed); }
            reload(); refreshBar();
          });
        });
        if (ctx.toast) { ctx.toast(cards.length ? TEXT.check : replies.length ? clip(replies[0].text, TOAST_MAX) : TEXT.sent); }
        refreshBar();
        return Promise.resolve(reload()).then(function () { return true; });
      });
    }, function (e) {
      if (button) { button.disabled = false; }
      if (ctx.toast) { ctx.toast(fmt(TEXT.failed, { e: errText(e) })); }
      if (e && e.data && e.data.stale) { reload(); }       // 卡片舊了（代號過期、宣告改了）：重新讀
      return false;
    });
  }

  function confirmBox(ask, r, go, d) {
    clear(ask);
    ask.classList.remove("hidden");
    ask.appendChild(d.el("p", "", r.confirm));
    if (r.text) { var line = d.el("p", ""); line.appendChild(d.el("code", "", r.text)); ask.appendChild(line); }
    var row = d.el("div", "ntf-acts");
    var yes = d.btn(TEXT.yes, "sm primary", function () { ask.classList.add("hidden"); clear(ask); go(); });
    row.appendChild(yes);
    row.appendChild(d.btn(TEXT.no, "sm ghost", function () { ask.classList.add("hidden"); clear(ask); }));
    ask.appendChild(row);
    if (yes.focus) { yes.focus(); }
  }
  function wait(ms) { return new Promise(function (ok) { setTimeout(ok, ms); }); }

  // ── 「⋯」分頁：其他工具＋釘選與順序 ───────────────────────────────
  function loadMore(box, ctx) {
    var d = mk(ctx);
    clear(box);
    box.appendChild(d.el("p", "muted", TEXT.loading));
    return refreshBar().then(function () {
      if (ctx.alive && !ctx.alive()) { return; }
      clear(box);
      paintMore(box, ctx, d);
    });
  }

  function paintMore(box, ctx, d) {
    box.appendChild(d.el("p", "ntf-where", TEXT.more));
    if (!bar.packs.length) { box.appendChild(d.el("p", "muted", TEXT.noneToPin)); return; }
    var pins = bar.pins.filter(function (n) { return !!packOf(n); });
    var order = pins.concat(bar.packs.map(function (p) { return p.pack; }).filter(function (n) { return pins.indexOf(n) < 0; }));
    var ul = d.el("ul", "ntf-list gl-manage");
    order.forEach(function (n) {
      var p = packOf(n), at = pins.indexOf(n);
      var li = d.el("li", "gl-item");
      li.setAttribute("data-pack", n);
      li.appendChild(d.el("div", "ntf-text", (p.icon && String(p.tool).indexOf(p.icon) !== 0 ? p.icon + " " : "") + p.tool));
      li.appendChild(d.el("div", "ntf-time", at < 0 ? "" : at < bar.maxTabs ? TEXT.tabbed : TEXT.inMore));
      var row = d.el("div", "ntf-acts");
      var sub = d.el("div", "gl-sub-card");
      var shown = ctx.focus === n;
      var look = d.btn(shown ? TEXT.hide : TEXT.show, "sm", function () {
        shown = !shown;
        look.textContent = shown ? TEXT.hide : TEXT.show;
        if (shown) { loadOne(sub, n, ctx); } else { clear(sub); }
      });
      row.appendChild(look);
      if (at >= 0) {
        var up = d.btn("↑", "sm ghost", function () { move(pins, at, -1, ctx); });
        up.setAttribute("aria-label", TEXT.up + "：" + p.tool); up.disabled = at === 0;
        var down = d.btn("↓", "sm ghost", function () { move(pins, at, 1, ctx); });
        down.setAttribute("aria-label", TEXT.down + "：" + p.tool); down.disabled = at === pins.length - 1;
        row.appendChild(up); row.appendChild(down);
        row.appendChild(d.btn(TEXT.unpin, "sm ghost", function () {
          savePins(pins.filter(function (x) { return x !== n; })).then(function () { if (ctx.repaint) { ctx.repaint("more"); } });
        }));
      } else {
        row.appendChild(d.btn(TEXT.pin, "sm primary", function () {
          savePins(pins.concat([n])).then(function () { if (ctx.repaint) { ctx.repaint("more"); } });
        }));
      }
      li.appendChild(row);
      li.appendChild(sub);
      if (shown) { loadOne(sub, n, ctx); }
      ul.appendChild(li);
    });
    box.appendChild(ul);
    box.appendChild(d.el("p", "muted ntf-note", fmt(TEXT.moreIntro, { n: bar.maxTabs })));
  }

  function move(pins, at, by, ctx) {
    var x = pins.slice(), n = x[at];
    x.splice(at, 1); x.splice(at + by, 0, n);
    return savePins(x).then(function () { if (ctx.repaint) { ctx.repaint("more"); } });
  }

  // ── 釘選（分頁＋側欄小標籤）──────────────────────────────────────
  var bar = { ctx: null, node: null, pins: [], packs: [], cards: {}, maxTabs: 4, maxChips: 6, at: 0 };
  var STALE_MS = 5 * 60 * 1000;

  function packOf(name) { return bar.packs.filter(function (p) { return p.pack === name; })[0] || null; }
  function shortName(tool, icon) {
    var t = String(tool || "");
    if (icon && t.indexOf(icon) === 0) { t = t.slice(icon.length).trim(); }
    return clip(t, 6);
  }
  function chipText(card, pack) {
    // 小標籤上的字：SYNOX 給的圖示＋作者的 badge（伺服器已經截到 8 字）。讀不到＝只有圖示
    var icon = (card && card.icon) || (pack && pack.icon) || "•";
    var badge = card && card.state === "ok" && card.badge ? card.badge : "";
    return badge ? icon + " " + badge : icon;
  }
  function chipLabel(card, pack) {
    var tool = (pack && pack.tool) || (card && card.tool) || "";
    if (!card || card.state !== "ok") { return fmt(TEXT.chipBad, { tool: tool }); }
    return tool + (card.badge ? "：" + card.badge : "") + (card.title ? "（" + card.title + "）" : "");
  }
  // 面板上的工具分頁（前 maxTabs 個釘上去的）：[{ pack, text, label }]
  function tabs() {
    return bar.pins.filter(function (n) { return !!packOf(n); }).slice(0, bar.maxTabs).map(function (n) {
      var p = packOf(n), card = bar.cards[n];
      var badge = card && card.state === "ok" && card.badge ? " " + card.badge : "";
      return { pack: n, text: (p.icon ? p.icon + " " : "") + shortName(p.tool, p.icon) + badge, label: chipLabel(card, p) };
    });
  }
  function hasTools() { return bar.packs.length > 0; }

  function initBar(ctx) {
    bar.ctx = ctx;
    var doc = ctx.doc || root.document;
    var row = ctx.anchor || (doc.querySelector ? doc.querySelector(".brand-row") : null);
    if (row && row.parentNode && !bar.node) {
      var node = doc.createElement("div");
      node.id = "gl-bar";
      node.className = "gl-bar hidden";
      node.setAttribute("role", "toolbar");
      node.setAttribute("aria-label", TEXT.more);
      row.parentNode.insertBefore(node, row.nextSibling);
      bar.node = node;
      if (doc.addEventListener) {
        doc.addEventListener("visibilitychange", function () {
          if (!doc.hidden && Date.now() - bar.at > STALE_MS) { refreshBar(); }
        });
      }
    }
    return refreshBar();
  }

  function refreshBar() {
    var ctx = bar.ctx;
    if (!ctx) { return Promise.resolve(); }
    bar.at = Date.now();
    return ctx.api("GET", "/api/toolbar").then(function (t) {
      bar.pins = t.pins || []; bar.packs = t.packs || [];
      bar.maxTabs = t.max_tabs || 4; bar.maxChips = t.max_chips || 6;
      if (!bar.pins.length) { bar.cards = {}; return null; }
      return ctx.api("GET", "/api/glances?only=pinned").then(function (g) {
        var cards = {};
        ((g && g.cards) || []).forEach(function (c) { cards[c.pack] = c; });
        bar.cards = cards;
      }, function () { bar.cards = {}; });
    }).then(function () {
      paintBar();
      if (ctx.onBar) { ctx.onBar(); }
    }, function () { /* 讀不到：先不畫，下次再試 */ });
  }

  function chip(name, d) {
    var pack = packOf(name), card = bar.cards[name];
    var b = d.btn(chipText(card, pack), "gl-chip" + (card && card.state === "ok" ? "" : " bad"), function () {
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
    pins.slice(0, bar.maxChips).forEach(function (n) { node.appendChild(chip(n, d)); });
    var manage = function () { if (bar.ctx.manage) { bar.ctx.manage(); } };
    if (pins.length > bar.maxChips) {
      var moreBtn = d.btn("⋯", "gl-chip gl-more-btn", manage);
      moreBtn.setAttribute("aria-label", TEXT.more);
      node.appendChild(moreBtn);
    }
    var add = d.btn("＋", "gl-chip gl-add", manage);
    add.setAttribute("aria-label", TEXT.add);
    add.title = TEXT.add;
    node.appendChild(add);
  }

  function savePins(pins) {
    return bar.ctx.api("POST", "/api/toolbar", { pins: pins }).then(function () { return refreshBar(); }, function (e) {
      if (bar.ctx.toast) { bar.ctx.toast(fmt(TEXT.failed, { e: errText(e) })); }
    });
  }

  // 「這個工具可以放到面板」：安裝完成頁、工具頁的卡。按了放或不用就不再出（伺服器記在 hinted）
  function hint(box, pack, ctx) {
    var d = mk(ctx);
    var wrap = d.el("div", "gl-hint");
    wrap.appendChild(d.el("span", "", TEXT.hint));
    var row = d.el("div", "ntf-acts");
    function answer(pin) {
      return ctx.api("POST", "/api/toolbar/hint", { pack: pack, pin: pin }).then(function () {
        if (wrap.parentNode) { wrap.parentNode.removeChild(wrap); }
        if (pin && ctx.toast) { ctx.toast(TEXT.pinned); }
        return refreshBar();
      }, function (e) { if (ctx.toast) { ctx.toast(fmt(TEXT.failed, { e: errText(e) })); } });
    }
    row.appendChild(d.btn(TEXT.hintPin, "sm primary", function () { answer(true); }));
    row.appendChild(d.btn(TEXT.hintNo, "sm ghost", function () { answer(false); }));
    wrap.appendChild(row);
    box.appendChild(wrap);
    return wrap;
  }

  var api = { loadOne: loadOne, paintOne: paintOne, loadMore: loadMore, tabs: tabs, hasTools: hasTools,
              initBar: initBar, refreshBar: refreshBar, hint: hint, chipText: chipText,
              TEXT: TEXT, _outs: outs, _bar: bar };
  if (typeof module === "object" && module && module.exports) { module.exports = api; }
  else { root.SynoxGlance = api; }
})(typeof window !== "undefined" ? window : this);
