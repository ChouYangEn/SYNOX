// 隱私瀏覽的按鈕與那一條（src/synox/web/static/privacy.js；docs/adr/0078）的純函式 plan。
// tests/test_privacy_mode.py 用 node 跑這個檔（不開瀏覽器、不開埠、不連網）；退出碼 0＝全過。
"use strict";
const assert = require("assert");
const path = require("path");
const P = require(path.join(__dirname, "..", "..", "src", "synox", "web", "static", "privacy.js")).SynoxPrivate;

const off = P.plan({ on: false, can: true, label: "🕶 隱私瀏覽", title: "說明", command: "/private on" });
assert.deepStrictEqual([off.bar, off.button, off.command, off.label], [false, true, "/private on", "🕶 隱私瀏覽"]);

const cannot = P.plan({ on: false, can: false });
assert.deepStrictEqual([cannot.bar, cannot.button], [false, false]);

const mine = P.plan({ on: true, mine: true, title: "🕶 隱私瀏覽中", lines: ["a", "b"], end: "結束", command: "/private off" });
assert.deepStrictEqual([mine.bar, mine.mine, mine.button, mine.command, mine.lines.length], [true, true, false, "/private off", 2]);

const other = P.plan({ on: true, mine: false, text: "只有開它的那個瀏覽器" });
assert.deepStrictEqual([other.bar, other.mine, other.command, other.lines[0]], [true, false, "", "只有開它的那個瀏覽器"]);

// 伺服器給的指令不是這兩個（被改過）：不給按鈕、不送
const forged = P.plan({ on: false, can: true, label: "x", command: "/money_clear" });
assert.strictEqual(forged.button, false);
const forged2 = P.plan({ on: true, mine: true, command: "/money_clear" });
assert.strictEqual(forged2.command, "");
assert.deepStrictEqual(P.plan(null).bar, false);
console.log("privacy.js ok");
