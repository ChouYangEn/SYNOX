// 🔗 接本機服務（src/synox/web/static/links.js）的純邏輯：哪些按鈕、確認鈕什麼時候能按、改過了的細節怎麼排。
// tests/test_pack_link_web.py 用 node 跑這個檔（不開瀏覽器、不開埠、不連網）；退出碼 0＝全過。
"use strict";
const assert = require("assert");
const path = require("path");
const L = require(path.join(__dirname, "..", "..", "src", "synox", "web", "static", "links.js"));

const tests = [];
function test(name, fn) { tests.push([name, fn]); }

test("not this computer: no buttons at all", () => {
  for (const item of [{ name: "a", status: "ok", writer: false }, { name: "b", status: "changed", writer: true }]) {
    assert.deepStrictEqual(L.rowActions(item, false), []);
  }
});

test("this computer: writer on/off, unlink; changed also gets show", () => {
  assert.deepStrictEqual(L.rowActions({ status: "ok", writer: false }, true), ["writer-on", "unlink"]);
  assert.deepStrictEqual(L.rowActions({ status: "ok", writer: true }, true), ["writer-off", "unlink"]);
  assert.deepStrictEqual(L.rowActions({ status: "changed", writer: false }, true), ["show", "writer-on", "unlink"]);
});

test("services with long jobs also get the output-counts-as-alive switch (owner 2026-12-29, provisional)", () => {
  assert.deepStrictEqual(L.rowActions({ status: "ok", writer: true, long: true, output_alive: false }, true),
    ["writer-off", "alive-on", "unlink"]);
  assert.deepStrictEqual(L.rowActions({ status: "ok", writer: false, long: true, output_alive: true }, true),
    ["writer-on", "alive-off", "unlink"]);
  assert.deepStrictEqual(L.rowActions({ status: "ok", writer: false, long: false, output_alive: true }, true),
    ["writer-on", "unlink"]);
  assert.deepStrictEqual(L.rowActions({ status: "ok", long: true }, false), []);
});

test("writer on only when the approval is valid", () => {
  assert.strictEqual(L.canWriterOn({ status: "ok", writer: false }), true);
  for (const s of ["changed", "missing", "invalid", "blocked-elevated"]) {
    assert.strictEqual(L.canWriterOn({ status: s, writer: false }), false, s);
  }
  assert.strictEqual(L.canWriterOn({ status: "ok", writer: true }), false);
});

test("confirm needs ok + token + exact publisher + every warning ticked", () => {
  const f = { ok: true, token: "t".repeat(24), publisher: "example-dev", warnings: [{ code: "w1" }, { code: "w2" }] };
  assert.strictEqual(L.canConfirm(f, "example-dev", ["w1", "w2"]), true);
  assert.strictEqual(L.canConfirm(f, "  example-dev ", ["w2", "w1"]), true);
  assert.strictEqual(L.canConfirm(f, "Example-Dev", ["w1", "w2"]), false);
  assert.strictEqual(L.canConfirm(f, "example-dev", ["w1"]), false);
  assert.strictEqual(L.canConfirm(f, "", ["w1", "w2"]), false);
  assert.strictEqual(L.canConfirm({ ...f, ok: false }, "example-dev", ["w1", "w2"]), false);
  assert.strictEqual(L.canConfirm({ ...f, token: "" }, "example-dev", ["w1", "w2"]), false);
  assert.strictEqual(L.canConfirm({ ...f, publisher: "" }, "", ["w1", "w2"]), false);
});

test("alert lines are the red ones from the terminal report", () => {
  assert.strictEqual(L.isAlertLine("🔴 要跑的程式：x"), true);
  assert.strictEqual(L.isAlertLine("  ❌ 不連接"), true);
  assert.strictEqual(L.isAlertLine("   · month：READ"), false);
});

test("changed lines: red first, then the rest, files, scan", () => {
  const lines = L.changedLines({
    manifest: [{ text: "說明改了", alert: false }, { text: "多了 DANGER 指令 revert", alert: true }],
    binding: ["{python} 換了"], files: ["~ pack.json"], only_docs: false, scan: { ok: false, problems: ["指令沒寫 effect"] }
  });
  assert.deepStrictEqual(lines.map((l) => l.alert), [true, true, false, false, true]);
  assert.ok(lines[0].text.includes("DANGER") && lines[1].text.includes("{python}"));
  assert.ok(lines[3].text.includes("pack.json") && lines[4].text.includes("指令沒寫 effect"));
  const docs = L.changedLines({ manifest: [], binding: [], files: ["~ SKILL.md"], only_docs: true, scan: { ok: true } });
  assert.ok(docs[0].text.includes("只有說明改了") && docs[1].text === L.TEXT.scanOk);
  assert.deepStrictEqual(L.changedLines({ error: "沒有叫 x 的連接的服務" }), [{ text: "沒有叫 x 的連接的服務", alert: true }]);
});

test("remote note says to do it on this computer", () => {
  assert.ok(L.TEXT.remote.includes("要在這台電腦上操作"));
});

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("ok   " + name); }
    catch (e) { failed += 1; console.log("FAIL " + name + "\n" + (e && e.stack)); }
  }
  process.exit(failed ? 1 : 0);
})();
