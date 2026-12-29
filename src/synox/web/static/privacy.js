/* SYNOX 網頁的隱私瀏覽模式（docs/adr/0078）：對話上方的 🕶 按鈕與「隱私瀏覽中」那一條。
 *
 * 伺服器把這個檔原地塞進 app.html 的 INCLUDE:privacy.js（同一個 CSP nonce）。app.html 的 poll() 每次拿到
 * GET /api/chat/<段>/events 就叫 SynoxPrivate.update(段, d.private)。字全部由伺服器給（照 lang.txt 的語言），這裡只用 textContent 畫。
 *
 * d.private 的形狀（web/server.py _private_state）：
 *   {on: false, can: true, label, title, command: "/private on"}       這一段可以開：顯示 🕶 按鈕
 *   {on: false, can: false}                                             不能開（工具頁、常駐助理、不是這台電腦、不是擁有者）：什麼都不顯示
 *   {on: true, mine: true, title, lines: [...], end, command: "/private off", left_s}   開著、是這個瀏覽器開的：顯示那一條＋「結束」
 *   {on: true, mine: false, text}                                      開著、但不是這個瀏覽器開的：只顯示一句
 *
 * 按鈕不打 API：丟一個 "synox:private" 事件（detail 只能是 "/private on" 或 "/private off"），app.html 照一般訊息送出
 * （同一個 dispatcher、同一個權限判斷）。
 */
(function (root) {
  "use strict";

  var ALLOWED = { "/private on": true, "/private off": true };

  function plan(state) {
    var s = state && typeof state === "object" ? state : {};
    if (s.on && s.mine) {
      return { bar: true, mine: true, button: false, title: String(s.title || ""),
               lines: Array.isArray(s.lines) ? s.lines.map(String) : [], end: String(s.end || ""),
               command: ALLOWED[s.command] ? s.command : "" };
    }
    if (s.on) {
      return { bar: true, mine: false, button: false, title: "", lines: [String(s.text || "")], end: "", command: "" };
    }
    if (s.can && ALLOWED[s.command]) {
      return { bar: false, mine: false, button: true, label: String(s.label || ""), hint: String(s.title || ""),
               command: s.command };
    }
    return { bar: false, mine: false, button: false };
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) { n.className = cls; }
    if (text != null) { n.textContent = text; }
    return n;
  }

  function fire(command) {
    if (!ALLOWED[command]) { return; }
    document.dispatchEvent(new CustomEvent("synox:private", { detail: command }));
  }

  var last = "";
  function update(chatId, state) {
    if (typeof document === "undefined") { return; }
    var p = plan(state);
    var key = JSON.stringify([chatId, p]);
    if (key === last) { return; }
    last = key;
    var bar = document.getElementById("private-bar");
    var btn = document.getElementById("private-btn");
    var main = document.getElementById("chat-main");
    if (main) { main.classList.toggle("private-on", !!(p.bar && p.mine)); }
    if (btn) {
      btn.classList.toggle("hidden", !p.button);
      btn.textContent = p.button ? p.label : "";
      btn.title = p.button ? p.hint : "";
      btn.onclick = p.button ? function () { fire(p.command); } : null;
    }
    if (!bar) { return; }
    while (bar.firstChild) { bar.removeChild(bar.firstChild); }
    bar.classList.toggle("hidden", !p.bar);
    if (!p.bar) { return; }
    if (p.title) { bar.appendChild(el("div", "t", p.title)); }
    p.lines.forEach(function (line) { if (line) { bar.appendChild(el("div", "l", line)); } });
    if (p.mine && p.command) {
      var end = el("button", "ghost", p.end);
      end.type = "button";
      end.addEventListener("click", function () { fire(p.command); });
      bar.appendChild(end);
    }
  }

  root.SynoxPrivate = { update: update, plan: plan };
})(typeof window !== "undefined" ? window : this);
