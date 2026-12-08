// 工具摘要卡的分頁（src/synox/web/static/glance.js，ADR 0060）：只用 textContent、鬧鐘分頁的版面、按鈕只在按了才送、
// 帶輸入格的按鈕、SYNOX 的確認框、工具自己的確認卡、釘選的分頁最多 4 個與「⋯」、側欄小標籤。
// tests/test_glance.py 用 node 跑這個檔（不開瀏覽器、不開埠、不連網；DOM 是下面的小假貨）；退出碼 0＝全過。
"use strict";
const assert = require("assert");
const path = require("path");
const G = require(path.join(__dirname, "..", "..", "src", "synox", "web", "static", "glance.js"));

const tests = [];
function test(name, fn) { tests.push([name, fn]); }

// ── 小假 DOM：innerHTML 一碰就丟（確定沒有人用）──────────────────────
function fakeDoc() {
  const doc = { listeners: {}, hidden: false };
  doc.addEventListener = (t, fn) => { (doc.listeners[t] = doc.listeners[t] || []).push(fn); };
  doc.createElement = (tag) => node(tag);
  return doc;
}
function node(tag) {
  const set = new Set();
  const n = {
    tagName: tag, attrs: {}, children: [], parentNode: null, listeners: {}, disabled: false, textContent: "", id: "", value: "",
    get className() { return Array.from(set).join(" "); },
    set className(v) { set.clear(); String(v).split(/\s+/).filter(Boolean).forEach((c) => set.add(c)); },
    classList: {
      add: (...c) => c.forEach((x) => set.add(x)), remove: (...c) => c.forEach((x) => set.delete(x)),
      contains: (c) => set.has(c),
      toggle: (c, on) => { const v = on === undefined ? !set.has(c) : !!on; if (v) { set.add(c); } else { set.delete(c); } return v; }
    },
    get firstChild() { return this.children[0] || null; },
    get nextSibling() { const p = this.parentNode; if (!p) { return null; } return p.children[p.children.indexOf(this) + 1] || null; },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); },
    click() {
      if (this.disabled) { return; }
      (this.listeners.click || []).forEach((fn) => fn({ target: this }));
      if (this.type === "submit") {                       // 送出按鈕：往上找 form 送出
        let p = this.parentNode;
        while (p && p.tagName !== "form") { p = p.parentNode; }
        if (p) { (p.listeners.submit || []).forEach((fn) => fn({ target: p, preventDefault() {} })); }
      }
    },
    appendChild(c) { if (c.parentNode) { c.parentNode.removeChild(c); } c.parentNode = this; this.children.push(c); return c; },
    insertBefore(c, ref) { c.parentNode = this; const i = ref ? this.children.indexOf(ref) : -1; this.children.splice(i < 0 ? this.children.length : i, 0, c); return c; },
    removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; return c; },
    focus() { n.focused = true; }
  };
  Object.defineProperty(n, "innerHTML", { set() { throw new Error("innerHTML used"); }, get() { throw new Error("innerHTML used"); } });
  return n;
}
function all(root) { const out = []; (function walk(p) { p.children.forEach((c) => { out.push(c); walk(c); }); })(root); return out; }
function byClass(root, cls) { return all(root).filter((n) => n.classList.contains(cls)); }
function texts(root) { return all(root).map((n) => n.textContent).filter(Boolean); }
function button(root, label) { return all(root).filter((n) => n.tagName === "button" && n.textContent === label)[0]; }
function field(root, name) { return all(root).filter((n) => (n.tagName === "input" || n.tagName === "select") && n.name === name)[0]; }
const tick = () => new Promise((ok) => setTimeout(ok, 0));
async function settle() { for (let i = 0; i < 12; i += 1) { await tick(); } }

function fakeApi(routes) {
  const calls = [];
  const api = (method, url, body) => {
    calls.push([method, url, body]);
    const fn = routes[method + " " + url.split("?")[0]];
    if (!fn) { return Promise.reject(new Error("no route " + method + " " + url)); }
    try { return Promise.resolve(fn(url, body)); } catch (e) { return Promise.reject(e); }
  };
  api.calls = calls;
  api.posts = () => calls.filter((c) => c[0] === "POST");
  return api;
}

const TODO = {
  pack: "todo", tool: "✅ 待辦", icon: "✅", warning_badge: "", state: "ok", title: "今天的待辦", badge: "2",
  actions: [
    { label: "加一件", command: "add", action: "tok-add", write: true, confirm: false,
      inputs: [{ field: "text", kind: "text", label: "內容", placeholder: "例如：買牛奶", maxlen: 50 }] },
    { label: "看全部", command: "show", action: "tok-show", write: false, confirm: false, inputs: [] },
    { label: "全部刪掉", command: "wipe", action: "tok-wipe", write: true, confirm: true, inputs: [] }],
  items: [{ text: "<b>繳費</b> https://x.example", sub: "今天", badge: "急",
            actions: [{ label: "完成", command: "done", action: "tok-done", write: true, confirm: false, inputs: [] }] }],
  empty: "", more: "還有 3 項"
};
const MONEY = {
  pack: "money", tool: "💰 記帳", icon: "💰", warning_badge: "⚠️ 官方不保證安全", state: "ok", title: "", badge: "今天 120",
  actions: [{ label: "記一筆", command: "spend", action: "tok-spend", write: true, confirm: false, inputs: [
    { field: "amount", kind: "number", label: "金額", placeholder: "120", min: 0, max: 100000, step: 1 },
    { field: "cat", kind: "choice", label: "分類", placeholder: "", options: ["餐", "交通"] }] }],
  items: [], empty: "今天還沒花錢", more: ""
};

function ctxFor(api, extra) { return Object.assign({ doc: fakeDoc(), api, delay: 0, toasts: [], toast(t) { this.toasts.push(t); } }, extra || {}); }
function routes(card, more) {
  return Object.assign({
    "GET /api/glances": () => ({ cards: [card] }),
    "GET /api/toolbar": () => ({ pins: [], packs: [], max_tabs: 4, max_chips: 6 }),
    "GET /api/chat/tools/events": () => ({ messages: [] })
  }, more || {});
}

test("a tab is drawn like the alarm tab, with textContent only; html and links stay text", () => {
  const box = node("div");
  G.paintOne(box, TODO, ctxFor(() => Promise.reject()));
  const t = texts(box);
  assert.ok(t.includes("<b>繳費</b> https://x.example") && t.includes("急") && t.includes("今天") && t.includes("還有 3 項"));
  assert.strictEqual(byClass(box, "ntf-where")[0].children[0].textContent, "今天的待辦");
  assert.strictEqual(byClass(box, "ntf-list").length, 1);
  assert.ok(byClass(box, "ntf-note")[0].textContent.includes("「✅ 待辦」給的"));
  assert.ok(button(box, "看全部").className === "sm");
  const add = button(box, "加一件");
  assert.ok(add.classList.contains("primary") && add.type === "submit");        // 第一顆是主要的
  const links = all(box).filter((n) => n.tagName === "a");
  assert.ok(links.length === 1 && links[0].href === "#tools");                  // 唯一的連結：SYNOX 的工具頁
});

test("unavailable, too new and the warning badge", () => {
  for (const [state, line] of [["unavailable", G.TEXT.unavailable], ["too_new", G.TEXT.tooNew]]) {
    const box = node("div");
    G.paintOne(box, { pack: "x", tool: "🐢 慢", warning_badge: "⚠️ 官方不保證安全", state }, ctxFor(null));
    assert.ok(texts(box).includes(line) && texts(box).includes(" ⚠️ 官方不保證安全") && texts(box).includes("🐢 慢"));
  }
});

test("a plain button runs only on click; reply is a short toast and the card reloads", async () => {
  const box = node("div");
  const long = "清單：" + "很長".repeat(60);
  const api = fakeApi(routes(TODO, { "POST /api/glances/todo/do": () => ({ ok: true, since: 7 }),
    "GET /api/chat/tools/events": () => ({ messages: [{ from: "me", text: "/todo_show" }, { from: "bot", text: long }] }) }));
  const ctx = ctxFor(api);
  G.paintOne(box, TODO, ctx);
  await settle();
  assert.strictEqual(api.calls.length, 0);
  button(box, "看全部").click();
  await settle();
  assert.deepStrictEqual(api.posts()[0], ["POST", "/api/glances/todo/do", { action: "tok-show", command: "show", values: {} }]);
  assert.ok(api.calls.some((c) => c[1] === "/api/chat/tools/events?since=7"));
  assert.ok(api.calls.some((c) => c[1] === "/api/glances?only=todo"));            // 卡片重新讀
  assert.strictEqual(ctx.toasts[0].length, 80);
  assert.ok(ctx.toasts[0].startsWith("清單：") && ctx.toasts[0].endsWith("…"));
});

test("a button with inputs: empty is not sent, values are trimmed and cleared after", async () => {
  const box = node("div");
  const api = fakeApi(routes(TODO, { "POST /api/glances/todo/do": () => ({ ok: true, since: 1 }) }));
  const ctx = ctxFor(api);
  G.paintOne(box, TODO, ctx);
  const input = field(box, "text");
  assert.ok(input.type === "text" && input.maxLength === 50 && input.placeholder === "例如：買牛奶");
  button(box, "加一件").click();
  await settle();
  assert.strictEqual(api.posts().length, 0);
  assert.deepStrictEqual(ctx.toasts, ["內容 要填"]);
  input.value = "  買牛奶  ";
  button(box, "加一件").click();
  await settle();
  assert.deepStrictEqual(api.posts()[0][2], { action: "tok-add", command: "add", values: { text: "買牛奶" } });
  assert.strictEqual(input.value, "");
  assert.strictEqual(ctx.toasts[1], G.TEXT.sent);
});

test("number and choice inputs carry the limits from the server", async () => {
  const box = node("div");
  const api = fakeApi(routes(MONEY, { "POST /api/glances/money/do": () => ({ ok: true, since: 1 }) }));
  G.paintOne(box, MONEY, ctxFor(api));
  const amount = field(box, "amount"), cat = field(box, "cat");
  assert.ok(amount.type === "number" && amount.attrs.min === "0" && amount.attrs.max === "100000" && amount.attrs.step === "1");
  assert.strictEqual(cat.tagName, "select");
  assert.deepStrictEqual(cat.children.map((o) => o.value), ["", "餐", "交通"]);
  assert.ok(texts(box).includes("今天還沒花錢"));
  amount.value = "120"; cat.value = "餐";
  button(box, "記一筆").click();
  await settle();
  assert.deepStrictEqual(api.posts()[0][2].values, { amount: "120", cat: "餐" });
});

test("confirm: SYNOX's own box first; cancel sends nothing, OK sends confirm: true", async () => {
  const box = node("div");
  const api = fakeApi(routes(TODO, { "POST /api/glances/todo/do": (_u, body) => body.confirm
    ? { ok: true, since: 2 } : { ok: false, confirm: "確定要執行「全部刪掉」嗎？這是「危險」的動作。", text: "/todo_wipe" } }));
  G.paintOne(box, TODO, ctxFor(api));
  button(box, "全部刪掉").click();
  await settle();
  const ask = byClass(box, "gl-ask")[0];
  assert.ok(!ask.classList.contains("hidden") && texts(ask).includes("/todo_wipe"));
  button(box, G.TEXT.no).click();
  await settle();
  assert.strictEqual(api.posts().length, 1);
  button(box, "全部刪掉").click();
  await settle();
  button(box, G.TEXT.yes).click();
  await settle();
  const posts = api.posts();
  assert.strictEqual(posts.length, 3);
  assert.deepStrictEqual(posts[2][2], { action: "tok-wipe", command: "wipe", values: {}, confirm: true });
});

test("the tool's own confirm card is drawn inside the tab with renderMessage", async () => {
  const box = node("div");
  const api = fakeApi(routes(TODO, { "POST /api/glances/todo/do": () => ({ ok: true, since: 3 }),
    "GET /api/chat/tools/events": () => ({ messages: [{ from: "bot", text: "要清掉 1 件", buttons: [[{ text: "✅" }]] }] }) }));
  const drawn = [];
  const ctx = ctxFor(api, { renderMessage: (m, chat) => { const n = node("div"); n.textContent = "card:" + m.text; drawn.push(chat); return n; } });
  G.paintOne(box, TODO, ctx);
  button(box, "完成").click();
  await settle();
  assert.deepStrictEqual(drawn, ["tools"]);
  assert.deepStrictEqual(ctx.toasts, [G.TEXT.check]);
  assert.strictEqual(G._outs.todo.length, 1);
  G._outs.todo = [];
});

test("a stale card is reloaded after the error toast", async () => {
  const box = node("div");
  const stale = new Error("這張卡已經更新了，重新整理再按一次。");
  stale.data = { stale: true };
  const api = fakeApi(routes(TODO, { "POST /api/glances/todo/do": () => { throw stale; } }));
  const ctx = ctxFor(api);
  G.paintOne(box, TODO, ctx);
  button(box, "完成").click();
  await settle();
  assert.ok(ctx.toasts[0].includes("這張卡已經更新了"));
  assert.ok(api.calls.some((c) => c[1] === "/api/glances?only=todo"));
});

test("pinned tabs: at most 4, icon + short name + badge; the rest live in ⋯", async () => {
  const packs = ["a", "b", "c", "d", "e"].map((n) => ({ pack: n, tool: "✅ 工具" + n + "很長的名字", icon: "✅" }));
  const api = fakeApi({
    "GET /api/toolbar": () => ({ pins: ["e", "a", "b", "c", "d", "gone"], packs, max_tabs: 4, max_chips: 6 }),
    "GET /api/glances": () => ({ cards: [{ pack: "e", icon: "✅", state: "ok", badge: "3" }, { pack: "a", icon: "✅", state: "unavailable" }] })
  });
  let bars = 0;
  await G.initBar({ doc: fakeDoc(), api, onBar: () => { bars += 1; } });
  const tabs = G.tabs();
  assert.deepStrictEqual(tabs.map((t) => t.pack), ["e", "a", "b", "c"]);
  assert.strictEqual(tabs[0].text, "✅ 工具e很長… 3");
  assert.strictEqual(tabs[1].text, "✅ 工具a很長…");
  assert.ok(G.hasTools() && bars === 1);
  const box = node("div"), repaints = [];
  await G.loadMore(box, { doc: fakeDoc(), api, repaint: (t) => repaints.push(t) });
  const rows = byClass(box, "gl-item");
  assert.deepStrictEqual(rows.map((r) => r.getAttribute("data-pack")), ["e", "a", "b", "c", "d"]);
  assert.ok(texts(rows[0]).includes(G.TEXT.tabbed) && texts(rows[4]).includes(G.TEXT.inMore));
});

test("⋯ manages pins: pin, unpin, reorder; then the panel repaints", async () => {
  const packs = [{ pack: "todo", tool: "✅ 待辦", icon: "✅" }, { pack: "money", tool: "💰 記帳", icon: "💰" }];
  let pins = ["todo"];
  const api = fakeApi({
    "GET /api/toolbar": () => ({ pins, packs, max_tabs: 4, max_chips: 6 }),
    "POST /api/toolbar": (_u, body) => { pins = body.pins; return { pins }; },
    "GET /api/glances": () => ({ cards: [] })
  });
  await G.initBar({ doc: fakeDoc(), api });
  const box = node("div"), repaints = [];
  const ctx = { doc: fakeDoc(), api, repaint: (t) => repaints.push(t) };
  await G.loadMore(box, ctx);
  button(box, G.TEXT.pin).click();
  await settle();
  assert.deepStrictEqual(pins, ["todo", "money"]);
  assert.deepStrictEqual(repaints, ["more"]);
  await G.loadMore(box, ctx);
  const ups = all(box).filter((n) => n.tagName === "button" && n.textContent === "↑");
  assert.ok(ups[0].disabled && !ups[1].disabled);
  ups[1].click();
  await settle();
  assert.deepStrictEqual(pins, ["money", "todo"]);
  await G.loadMore(box, ctx);
  button(box, G.TEXT.unpin).click();
  await settle();
  assert.deepStrictEqual(pins, ["todo"]);
});

test("⋯ shows one tool's card on demand (and opens the focused one)", async () => {
  const api = fakeApi(Object.assign(routes(TODO), {
    "GET /api/toolbar": () => ({ pins: [], packs: [{ pack: "todo", tool: "✅ 待辦", icon: "✅" }], max_tabs: 4, max_chips: 6 }) }));
  await G.initBar({ doc: fakeDoc(), api });
  const box = node("div");
  await G.loadMore(box, { doc: fakeDoc(), api, focus: "todo" });
  await settle();
  assert.ok(texts(box).includes("今天的待辦") && texts(box).includes(G.TEXT.hide));
  button(box, G.TEXT.hide).click();
  assert.ok(!texts(box).includes("今天的待辦"));
});

test("sidebar chips: at most 6, ⋯ and ＋ open the ⋯ tab, a chip opens its tab", async () => {
  const packs = ["a", "b", "c", "d", "e", "f", "g"].map((n) => ({ pack: n, tool: "工具" + n, icon: n.toUpperCase() }));
  const api = fakeApi({
    "GET /api/toolbar": () => ({ pins: packs.map((p) => p.pack), packs, max_tabs: 4, max_chips: 6 }),
    "GET /api/glances": () => ({ cards: [{ pack: "a", icon: "A", state: "ok", badge: "3", tool: "工具a", title: "今天" }] })
  });
  const doc = fakeDoc(), side = node("aside"), row = node("div");
  side.appendChild(row);
  const opened = [], managed = [];
  G._bar.node = null;
  await G.initBar({ doc, api, anchor: row, open: (p) => opened.push(p), manage: () => managed.push(1) });
  const bar = side.children[1];
  assert.ok(bar.id === "gl-bar" && !bar.classList.contains("hidden"));
  const chips = bar.children.filter((n) => n.classList.contains("gl-chip") && !n.classList.contains("gl-add") &&
                                           !n.classList.contains("gl-more-btn"));
  assert.strictEqual(chips.length, 6);
  assert.strictEqual(chips[0].textContent, "A 3");
  assert.strictEqual(chips[0].getAttribute("aria-label"), "工具a：3（今天）");
  assert.ok(chips[1].classList.contains("bad") && chips[1].textContent === "B");
  chips[0].click();
  assert.deepStrictEqual(opened, ["a"]);
  byClass(bar, "gl-more-btn")[0].click();
  byClass(bar, "gl-add")[0].click();
  assert.strictEqual(managed.length, 2);
});

test("no tools with a glance: the sidebar bar stays hidden and there is no ⋯ tab", async () => {
  const api = fakeApi({ "GET /api/toolbar": () => ({ pins: [], packs: [], max_tabs: 4, max_chips: 6 }) });
  const doc = fakeDoc(), side = node("aside"), row = node("div");
  side.appendChild(row);
  G._bar.node = null;
  await G.initBar({ doc, api, anchor: row });
  assert.ok(side.children[1].classList.contains("hidden"));
  assert.ok(!G.hasTools() && G.tabs().length === 0);
  assert.strictEqual(api.calls.filter((c) => c[1].indexOf("/api/glances") === 0).length, 0);   // 沒釘：一個工具都不叫
});

test("the one-time hint pins or dismisses and then goes away", async () => {
  const api = fakeApi({ "POST /api/toolbar/hint": () => ({}), "GET /api/toolbar": () => ({ pins: ["todo"], packs: [] }) });
  const box = node("div"), toasts = [];
  G.hint(box, "todo", { doc: fakeDoc(), api, toast: (t) => toasts.push(t) });
  assert.ok(texts(box).includes(G.TEXT.hint));
  button(box, G.TEXT.hintPin).click();
  await settle();
  assert.deepStrictEqual(api.calls[0], ["POST", "/api/toolbar/hint", { pack: "todo", pin: true }]);
  assert.strictEqual(box.children.length, 0);
  assert.deepStrictEqual(toasts, [G.TEXT.pinned]);
});

test("chip text", () => {
  assert.strictEqual(G.chipText({ icon: "✅", state: "ok", badge: "3" }), "✅ 3");
  assert.strictEqual(G.chipText({ icon: "✅", state: "unavailable", badge: "3" }), "✅");
  assert.strictEqual(G.chipText(null, { icon: "💰" }), "💰");
});

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("ok   " + name); } catch (e) { failed += 1; console.log("FAIL " + name + "\n" + (e && e.stack)); }
  }
  console.log(failed ? failed + " failed" : "all passed");
  process.exit(failed ? 1 : 0);
})();
