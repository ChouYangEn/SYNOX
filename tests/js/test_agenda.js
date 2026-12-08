// 排程與自動化（src/synox/web/static/agenda.js）的純函式與 API 呼叫，用假 fetch 測。
// tests/test_agenda_ui.py 用 node 跑這個檔（不開瀏覽器、不開埠、不連網）；退出碼 0＝全過。
"use strict";
const assert = require("assert");
const path = require("path");
const A = require(path.join(__dirname, "..", "..", "src", "synox", "web", "static", "agenda.js"));

const tests = [];
function test(name, fn) { tests.push([name, fn]); }

function fakeFetch(responses) {
  const calls = [];
  const fn = (url, opts) => {
    calls.push({ url, method: opts.method, headers: opts.headers, body: opts.body });
    const r = responses.shift();
    if (r === "network") { return Promise.reject(new TypeError("Failed to fetch")); }
    const status = r && r.status ? r.status : 200;
    const json = r && r.json !== undefined ? r.json : r;
    return Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(json) });
  };
  fn.calls = calls;
  return fn;
}

const NOW = new Date(2026, 10, 12, 14, 5, 0);
const at = (days, h, m) => new Date(2026, 10, 12 + days, h, m, 0).toISOString();
const item = (over) => Object.assign({ id: "x", kind: "task", source: "core", title: "t", next_at: null, every: null,
  trigger: { type: "time", event: null }, state: "active", last_at: null, last_result: null, owner: null,
  actions: [], detail: "" }, over);

test("three groups: waiting, soon, rules", () => {
  const items = [
    item({ id: "alarm:1", kind: "alarm", next_at: at(1, 8, 0) }),
    item({ id: "auto:ab12cd34", kind: "pending", state: "waiting", trigger: { type: "time", event: null } }),
    item({ id: "heartbeat", kind: "heartbeat", next_at: at(0, 15, 0), trigger: { type: "interval", event: null } }),
    item({ id: "rule:system.x", kind: "rule", trigger: { type: "event", event: "pack.a 變成 ok" } }),
    item({ id: "sched:demo.daily", kind: "pack_schedule", next_at: at(1, 8, 0) }),
    item({ id: "sched:demo.off", kind: "pack_schedule", state: "paused" }),
    item({ id: "command:3", kind: "task", next_at: at(0, 21, 0) }),
    item({ id: "task:system.schedule", kind: "task", next_at: at(0, 14, 6), trigger: { type: "interval", event: null } }),
    null, { no: "id" }
  ];
  const g = A.group(items);
  assert.deepStrictEqual(g.waiting.map((i) => i.id), ["auto:ab12cd34"]);
  assert.deepStrictEqual(g.soon.map((i) => i.id), ["alarm:1", "sched:demo.daily", "command:3"]);
  assert.deepStrictEqual(g.rules.map((i) => i.id), ["heartbeat", "rule:system.x", "sched:demo.off", "task:system.schedule"]);
  assert.deepStrictEqual(A.group(undefined), { waiting: [], soon: [], rules: [] });
});

test("labels in plain words", () => {
  assert.strictEqual(A.actionLabel("run_now"), "現在執行");
  assert.strictEqual(A.actionLabel("dismiss"), "略過");
  assert.strictEqual(A.stateLabel("blocked").label, "不會跑");
  assert.strictEqual(A.stateLabel("nope").label, "不明");
  assert.strictEqual(A.kindIcon("pack_schedule"), "🧩");
});

test("when text and line", () => {
  assert.strictEqual(A.whenText(at(0, 21, 0), NOW), "今天 21:00");
  assert.strictEqual(A.whenText(at(1, 8, 0), NOW), "明天 08:00");
  assert.strictEqual(A.whenText(at(5, 8, 0), NOW), "11/17 08:00");
  assert.strictEqual(A.whenText("garbage", NOW), "");
  const line = A.lineFor(item({ next_at: at(1, 8, 0), every: "每天 08:00", last_result: "failed", source: "pack:demo" }), NOW);
  assert.strictEqual(line, "下一次 明天 08:00 · 每天 08:00 · 上次：失敗 · 工具 demo");
  const ev = A.lineFor(item({ trigger: { type: "event", event: "pack.a#done 變成 ok" } }), NOW);
  assert.strictEqual(ev, "當 pack.a#done 變成 ok · SYNOX");
  assert.strictEqual(A.nextText({ next: item({ title: "吃藥", next_at: at(1, 8, 0) }) }, NOW), "⏰ 下一個：明天 08:00 吃藥");
  assert.strictEqual(A.nextText({ next: null }, NOW), "");
});

test("client: GET list, POST action with CSRF", async () => {
  const f = fakeFetch([{ agenda: 1, items: [] }, { ok: true, message: "好" }]);
  const c = A.makeClient(f, () => "tok");
  const d = await c.list();
  assert.strictEqual(d.agenda, 1);
  await c.act("sched:demo.daily", "run_now");
  assert.deepStrictEqual([f.calls[0].method, f.calls[0].url], ["GET", "/api/agenda"]);
  assert.deepStrictEqual([f.calls[1].method, f.calls[1].url], ["POST", "/api/agenda/sched%3Ademo.daily/run_now"]);
  assert.strictEqual(f.calls[1].headers["X-SYNOX-CSRF"], "tok");
});

test("errors become plain sentences", async () => {
  const f = fakeFetch([{ status: 403, json: { error: "要先解鎖", code: "stepup" } }, "network"]);
  const c = A.makeClient(f, () => "tok");
  let err = null;
  try { await c.act("heartbeat", "pause"); } catch (e) { err = e; }
  assert.strictEqual(err.status, 403);
  assert.strictEqual(A.humanError(err), "要先解鎖");
  err = null;
  try { await c.list(); } catch (e) { err = e; }
  assert.strictEqual(A.humanError(err), "連不到 SYNOX，等一下再試。");
  assert.strictEqual(A.humanError({ status: 404 }), "找不到了（可能已經處理掉了），重新整理看看。");
});

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("ok   " + name); }
    catch (e) { failed += 1; console.log("FAIL " + name + "\n     " + (e && e.message)); }
  }
  console.log(failed ? failed + " failed" : "all " + tests.length + " passed");
  process.exit(failed ? 1 : 0);
})();
