// 📨 命令列與外部 AI（src/synox/web/static/hub.js）的純函式：狀態的字、日期、對話連結、能不能停。
// tests/test_hub_web.py 用 node 跑這個檔（不開瀏覽器、不開埠、不連網）；退出碼 0＝全過。
"use strict";
const assert = require("assert");
const path = require("path");
const H = require(path.join(__dirname, "..", "..", "src", "synox", "web", "static", "hub.js"));

const tests = [];
function test(name, fn) { tests.push([name, fn]); }

test("off says nobody can reach SYNOX", () => {
  assert.deepStrictEqual(H.statusLines({ enabled: false }), [H.TEXT.off]);
  assert.deepStrictEqual(H.statusLines(null), [H.TEXT.off]);
});

test("on shows the expiry, the write rule, and why it cannot listen", () => {
  const lines = H.statusLines({ enabled: true, write: false, expires_at: 1800000000, blocked: "elevated", ai: false });
  assert.ok(lines[0].indexOf("開著") >= 0 && lines[0].indexOf("?") < 0);
  assert.strictEqual(lines[1], H.TEXT.noWrite);
  assert.ok(lines.indexOf(H.TEXT.blockedElevated) >= 0 && lines.indexOf(H.TEXT.noAi) >= 0);
  assert.strictEqual(H.statusLines({ enabled: true, write: true, expires_at: 1 })[1], H.TEXT.write);
});

test("dates are plain and bad input is a question mark", () => {
  assert.ok(/^\d{4}-\d\d-\d\d \d\d:\d\d$/.test(H.dateText(1800000000)));
  assert.strictEqual(H.dateText("x"), "?");
  assert.strictEqual(H.dateText(NaN), "?");
});

test("only real chat ids become links", () => {
  assert.strictEqual(H.chatHash("c12"), "#chat:c12");
  assert.strictEqual(H.chatHash("mother"), "");
  assert.strictEqual(H.chatHash("javascript:alert(1)"), "");
  assert.strictEqual(H.chatHash(null), "");
});

test("only unfinished tasks can be stopped", () => {
  assert.ok(H.canCancel({ status: "working" }) && H.canCancel({ status: "input_required" }));
  assert.ok(!H.canCancel({ status: "completed" }) && !H.canCancel(null));
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); console.log("ok - " + name); }
  catch (err) { failed += 1; console.log("not ok - " + name + "\n" + (err && err.stack)); }
}
process.exit(failed ? 1 : 0);
