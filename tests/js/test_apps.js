// 工具服務的主機台畫面（src/synox/web/static/apps.js）：卡片、打開的表單、閒置設定。假 DOM，不開瀏覽器、不開埠。
// tests/test_app_console.py 用 node 跑；退出碼 0＝全過。
"use strict";
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const FILE = path.join(__dirname, "..", "..", "src", "synox", "web", "static", "apps.js");
const A = require(FILE);

class Elem {
  constructor(tag) { this.tagName = tag; this.children = []; this._text = ""; this.className = ""; this.attrs = {}; this.listeners = {};
    const self = this; this.classList = { add(c) { self.className += " " + c; }, remove(c) { self.className = self.className.replace(c, ""); },
      toggle(c, on) { if (on === undefined ? !self.className.includes(c) : on) { this.add(c); } else { this.remove(c); } },
      contains(c) { return self.className.includes(c); } }; }
  appendChild(c) { this.children.push(c); c.parentNode = this; return c; }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); }
  set textContent(t) { this.children = []; this._text = String(t); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  click() { (this.listeners.click || []).forEach((f) => f({})); }
}
const doc = { createElement: (t) => new Elem(t) };
function walk(n, out = []) { out.push(n); n.children.forEach((c) => walk(c, out)); return out; }
const tests = [];
function test(n, f) { tests.push([n, f]); }
const EXPLAIN = { what: "WHAT", why_close: "WHY", restart: "RESTART", in_use: "INUSE" };
function view(over) {
  return Object.assign({ name: "money", title: "💰 記帳", state: "off", open: "", port: 8841, idle_min: 0, suggest_close: false,
                         policy: { mode: "auto", close_min: 120, suggest_min: 30, text: "30 分鐘沒動它，我會先提醒你；2 小時沒動，我就自動關掉。" },
                         problem: "", error: "" }, over || {});
}
function ctx(over) {
  const calls = [];
  return Object.assign({ canManage: true, csrf: "C1", explain: EXPLAIN, calls,
    onStart: (v) => calls.push(["start", v.name]), onStop: (v) => calls.push(["stop", v.name]),
    onKeep: (v) => calls.push(["keep", v.name]), onPolicy: (v, b) => calls.push(["policy", b]),
    confirm: () => Promise.resolve(false) }, over || {});
}
function buttons(card) { return walk(card).filter((n) => n.tagName === "button").map((b) => b._text); }

test("off card: start button, explanation, no open form", () => {
  const card = A.renderCard(doc, view(), ctx());
  assert.ok(buttons(card).includes(A.TEXT.start));
  assert.ok(!walk(card).some((n) => n.tagName === "form"));
  assert.ok(card.textContent.includes("WHAT") && card.textContent.includes("2 小時沒動，我就自動關掉"));
});

test("on card: open is a post form to self with csrf, target _blank, rel noopener", () => {
  const card = A.renderCard(doc, view({ state: "on", open: "/apps/money/open", idle_min: 12 }), ctx());
  const form = walk(card).find((n) => n.tagName === "form");
  assert.strictEqual(form.method, "post");
  assert.strictEqual(form.action, "/apps/money/open");
  assert.strictEqual(form.target, "_blank");
  assert.ok(String(form.rel).includes("noopener"));
  const hidden = form.children.find((c) => c.name === "csrf");
  assert.strictEqual(hidden.value, "C1");
  assert.ok(card.textContent.includes("開著・12 分鐘沒動"));
  assert.ok(buttons(card).includes(A.TEXT.stop) && !buttons(card).includes(A.TEXT.keep));
  const idle = A.renderCard(doc, view({ state: "on", open: "/apps/money/open", suggest_close: true }), ctx());
  assert.ok(buttons(idle).includes(A.TEXT.keep));
});

test("error/problem cards show the reason and no start", () => {
  const p = A.renderCard(doc, view({ problem: "畫面的動作 rm 沒有同名的指令" }), ctx());
  assert.ok(p.textContent.includes("沒有同名的指令") && !buttons(p).includes(A.TEXT.start));
  const e = A.renderCard(doc, view({ state: "error", error: "打不開：這台電腦上有別的程式占住了它要用的位置。把 SYNOX 重新啟動再試一次。" }), ctx());
  assert.ok(e.textContent.includes("占住") && e.textContent.includes("重新啟動"));
});

test("member: only the open form when on and the one line", () => {
  const off = A.renderCard(doc, view(), ctx({ canManage: false }));
  assert.deepStrictEqual(buttons(off), []);
  assert.ok(off.textContent.includes(A.TEXT.ownerOnly) && off.textContent.includes("忘了關的話"));
  const on = A.renderCard(doc, view({ state: "on", open: "/apps/money/open" }), ctx({ canManage: false }));
  assert.deepStrictEqual(buttons(on), [A.TEXT.open]);
});

test("six idle choices; keep needs the warning confirmed; blocked hides start", async () => {
  assert.deepStrictEqual(A.POLICY_CHOICES.map((c) => c.key), ["auto120", "auto30", "custom", "suggest", "keep", "blocked"]);
  assert.deepStrictEqual(A.policyBody("keep"), { mode: "keep", understood: true });
  assert.deepStrictEqual(A.policyBody("custom", "45"), { mode: "auto", close_min: 45 });
  assert.strictEqual(A.policyBody("custom", "4"), null);
  assert.strictEqual(A.policyBody("custom", "1441"), null);
  const c = ctx({ confirm: () => Promise.resolve(false) });
  const card = A.renderCard(doc, view(), c);
  const radios = walk(card).filter((n) => n.tagName === "input" && n.type === "radio");
  assert.strictEqual(radios.length, 6);
  const keepRadio = radios.find((r) => r.value === "keep");
  keepRadio.listeners.change[0]();
  walk(card).find((n) => n.tagName === "button" && n._text === A.TEXT.save).click();
  await new Promise((r) => setImmediate(r));
  assert.deepStrictEqual(c.calls, []);                                // 沒按確認不送
  const c2 = ctx({ confirm: () => Promise.resolve(true) });
  const card2 = A.renderCard(doc, view(), c2);
  walk(card2).filter((n) => n.type === "radio").find((r) => r.value === "keep").listeners.change[0]();
  walk(card2).find((n) => n.tagName === "button" && n._text === A.TEXT.save).click();
  await new Promise((r) => setImmediate(r));
  assert.deepStrictEqual(c2.calls, [["policy", { mode: "keep", understood: true }]]);
  const blocked = A.renderCard(doc, view({ policy: { mode: "blocked", text: "這個工具的完整畫面現在不給開。" } }), ctx());
  assert.ok(!buttons(blocked).includes(A.TEXT.start));
  const keepTag = A.renderCard(doc, view({ policy: { mode: "keep", text: "我不會自動關，要你自己按「關掉」。" } }), ctx());
  assert.ok(walk(keepTag).some((n) => n._text === A.TEXT.keepTag));
});

test("side badge text", () => {
  assert.strictEqual(A.sideText({ apps: [] }).count, 0);
  assert.strictEqual(A.sideText({ apps: [view({ state: "on" })] }).text, "● 1 個工具的畫面開著");
  const s = A.sideText({ apps: [view({ state: "on", suggest_close: true })] });
  assert.ok(s.warn && s.text.includes("很久沒動"));
});

test("phone entry row: missing list, then the open button", () => {
  const st = { stepup: true, enabled: false, binary: null, tools: { money: { declared: true, allowed: false } }, open: null };
  assert.deepStrictEqual(A.remoteMissing(view(), st), ["disabled", "binary", "allowed"]);
  const row = A.renderRemote(doc, view(), st);
  assert.ok(row.textContent.includes(A.TEXT.remoteNeed.disabled) && !buttons(row).includes(A.TEXT.remoteOpen));
  const ready = A.renderRemote(doc, view(), { stepup: true, enabled: true, binary: { sha256: "x" },
                                             tools: { money: { declared: true, allowed: true } }, open: null });
  assert.ok(buttons(ready).includes(A.TEXT.remoteOpen));
  const opened = A.renderRemote(doc, view(), { open: { name: "money", minutes_left: 12 }, tools: {} });
  assert.ok(opened.textContent.includes("12 分鐘") && buttons(opened).includes(A.TEXT.remoteClose));
});

test("file rules: no window.open, no 127.0.0.2, texts without jargon", () => {
  const src = fs.readFileSync(FILE, "utf8");
  assert.ok(!src.includes("window.open") && !src.includes("127.0.0.2"));
  const words = JSON.stringify(Object.values(A.TEXT).map((v) => (typeof v === "object" ? Object.values(v) : v)));
  const banned = ["port", "session", "token", "CSRF", "csrf", "Port", "服務", "網址", "埠", "127.0.0", "閒置", "常駐", "API", "JSON",
                  "參數", "登入進不來", "門", "localhost", "URL", "url"];
  for (const w of banned) { assert.ok(!words.includes(w), w); }
  const labels = JSON.stringify(A.POLICY_CHOICES.map((c) => c.label));
  for (const w of banned) { assert.ok(!labels.includes(w), w); }
});

test("technical detail only inside the collapsed 進階 line, never first", () => {
  const card = A.renderCard(doc, view({ state: "on", open: "/apps/money/open" }), ctx());
  const adv = walk(card).find((n) => n.tagName === "details" && n.className.includes("app-adv"));
  assert.ok(adv && adv.children[0].tagName === "summary" && adv.children[0]._text === A.TEXT.advanced);
  assert.ok(adv.textContent.includes("8841") && !adv.open);
  const outside = walk(card).filter((n) => !walk(adv).includes(n) && n._text).map((n) => n._text).join("|");
  for (const w of ["8841", "127.0.0", "埠"]) { assert.ok(!outside.includes(w), w); }
  assert.ok(walk(card).find((n) => n.tagName === "details" && n.className.includes("app-more")).children.includes(adv));
});

function btn(card, text) { return walk(card).find((n) => n.tagName === "button" && n._text === text); }
function deferred() { let res, rej; const p = new Promise((a, b) => { res = a; rej = b; }); return { p, res, rej }; }

test("stop: row buttons disabled and text 關閉中… while the request runs, restored after", async () => {
  const d = deferred();
  const c = ctx({ onStop: (v, mark) => { mark(); return d.p; } });
  const card = A.renderCard(doc, view({ state: "on", open: "/apps/money/open", suggest_close: true }), c);
  const stop = btn(card, A.TEXT.stop), keep = btn(card, A.TEXT.keep);
  stop.click();
  assert.strictEqual(stop._text, A.TEXT.stopping);
  assert.ok(stop.disabled && keep.disabled && stop.attrs["aria-busy"] === "true");
  d.rej(new Error("x")); await d.p.catch(() => {}); await null;
  assert.strictEqual(stop._text, A.TEXT.stop);
  assert.ok(!stop.disabled && !keep.disabled);
});

test("keep shows 處理中…; start shows 開啟中…", async () => {
  const d = deferred();
  const card = A.renderCard(doc, view({ state: "on", open: "/apps/money/open", suggest_close: true }),
                            ctx({ onKeep: (v, mark) => { mark(); return d.p; } }));
  const keep = btn(card, A.TEXT.keep); keep.click();
  assert.strictEqual(keep._text, A.TEXT.working);
  const off = A.renderCard(doc, view(), ctx({ onStart: (v, mark) => { mark(); return d.p; } }));
  const start = btn(off, A.TEXT.start); start.click();
  assert.ok(start._text === A.TEXT.starting && start.disabled);
  d.res(null); await d.p; await null;
  assert.ok(start._text === A.TEXT.start && !start.disabled);
});

// 真的瀏覽器裡 element.children 是 HTMLCollection：有 length、可以用索引，但沒有 forEach。
// 假 DOM 用陣列，會把「按了開始用卻什麼都沒送出」這種錯藏起來；這裡把那一列換成跟瀏覽器一樣的樣子。
function asHTMLCollection(arr) {
  const hc = { length: arr.length, item: (i) => arr[i] || null };
  arr.forEach((x, i) => { hc[i] = x; });
  return hc;
}

test("start / stop still send when row.children is an HTMLCollection (no forEach), like a real browser", async () => {
  for (const [state, label, busy, key] of [["off", A.TEXT.start, A.TEXT.starting, "onStart"],
                                            ["on", A.TEXT.stop, A.TEXT.stopping, "onStop"]]) {
    const d = deferred();
    let sent = 0;
    const c = ctx({ [key]: (v, mark) => { mark(); sent += 1; return d.p; } });
    const card = A.renderCard(doc, view(state === "on" ? { state: "on", open: "/apps/money/open" } : {}), c);
    const b = btn(card, label);
    const row = walk(card).find((n) => n.className === "app-row");
    const kids = row.children;
    Object.defineProperty(row, "children", { get: () => asHTMLCollection(kids) });
    try { b.click(); } catch (e) { /* 舊程式在這裡丟 TypeError；下面的 sent 會抓到 */ }
    assert.strictEqual(sent, 1, label + ": the request was never sent");
    assert.ok(b._text === busy && b.disabled, label + ": busy state not shown");
    d.res(null); await d.p; await null;
    assert.ok(b._text === label && !b.disabled, label + ": button not restored");
  }
});

test("start: confirm cancelled (mark never called) leaves the button as is", async () => {
  const card = A.renderCard(doc, view(), ctx({ onStart: () => Promise.resolve(undefined) }));
  const start = btn(card, A.TEXT.start); start.click();
  assert.ok(start._text === A.TEXT.start && !start.disabled);
});

test("open form: submit briefly disables the button, form stays a post to _blank", async () => {
  const f = A.openForm(doc, "money", "C1");
  const b = f.children.find((n) => n.tagName === "button");
  (f.listeners.submit || []).forEach((fn) => fn({}));
  assert.ok(!b.disabled);                 // 不在送出當下停用
  await new Promise((r) => setTimeout(r, 5));
  assert.ok(b.disabled && f.method === "post" && f.target === "_blank");
});

(async () => {
  let failed = 0;
  for (const [n, f] of tests) {
    try { await f(); console.log("ok - " + n); } catch (e) { failed += 1; console.log("FAIL - " + n + "\n" + e.stack); }
  }
  process.exit(failed ? 1 : 0);
})();
