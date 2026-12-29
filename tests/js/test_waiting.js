// 「在等你的」與「外部程式」（src/synox/web/static/waiting.js）的純函式與 API 呼叫，用假 fetch 測。
// tests/test_waiting_procs.py 用 node 跑這個檔（不開瀏覽器、不開埠、不連網）；退出碼 0＝全過。
"use strict";
const assert = require("assert");
const path = require("path");
const W = require(path.join(__dirname, "..", "..", "src", "synox", "web", "static", "waiting.js"));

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

test("count and lines", () => {
  assert.strictEqual(W.countText({ items: [] }), "現在沒有在等你的事。");
  assert.strictEqual(W.countText({ items: [{}, {}] }), "有 2 件在等你");
  assert.strictEqual(W.lineFor({ where: "按卡", detail: "AI 想執行" }), "→ 按卡 · AI 想執行");
  assert.strictEqual(W.lineFor({ id: "a", kind: "approval", title: "/x", state: "waiting" }), "");   // 經中繼：只有名字與狀態
  assert.strictEqual(W.stateLabel("paused").label, "暫停中");
  assert.strictEqual(W.kindIcon("inbox"), "📮");
});

test("process lines: here shows pid and age, remote only name and state", () => {
  assert.strictEqual(W.ageText(30), "剛開");
  assert.strictEqual(W.ageText(125), "2 分鐘");
  assert.strictEqual(W.ageText(3720), "1 小時 2 分");
  assert.strictEqual(W.procLine({ kind_text: "MCP 工具伺服器", pid: 42, age_s: 125 }, true), "MCP 工具伺服器 · pid 42 · 開了 2 分鐘");
  assert.strictEqual(W.procLine({ kind_text: "MCP 工具伺服器", state: "在跑" }, false), "MCP 工具伺服器 · 在跑");
});

test("client: waiting and procs are GET without CSRF; stop sends confirm and CSRF", async () => {
  const f = fakeFetch([{ waiting: 1, items: [] }, { here: true, items: [] }, { ok: true, message: "停掉了" }]);
  const c = W.makeClient(f, () => "tok");
  await c.waiting();
  await c.procs();
  const r = await c.stop(7);
  assert.strictEqual(r.message, "停掉了");
  assert.deepStrictEqual(f.calls.map((x) => [x.method, x.url]),
    [["GET", "/api/waiting"], ["GET", "/api/settings/procs"], ["POST", "/api/settings/procs/7/stop"]]);
  assert.strictEqual(f.calls[0].headers["X-SYNOX-CSRF"], undefined);
  assert.strictEqual(f.calls[2].headers["X-SYNOX-CSRF"], "tok");
  assert.deepStrictEqual(JSON.parse(f.calls[2].body), { confirm: true });
});

test("the client has no action for the waiting list", () => {
  const c = W.makeClient(fakeFetch([]), () => "");
  assert.deepStrictEqual(Object.keys(c).sort(), ["procs", "stop", "waiting"]);
});

test("errors become plain sentences", async () => {
  const f = fakeFetch([{ status: 403, json: { error: "只能在這台電腦", code: "not_here" } }, "network"]);
  const c = W.makeClient(f, () => "tok");
  let err = null;
  try { await c.stop(1); } catch (e) { err = e; }
  assert.strictEqual(err.status, 403);
  assert.strictEqual(W.humanError(err), "只能在這台電腦");
  err = null;
  try { await c.waiting(); } catch (e) { err = e; }
  assert.strictEqual(W.humanError(err), "連不到 SYNOX，等一下再試。");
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
