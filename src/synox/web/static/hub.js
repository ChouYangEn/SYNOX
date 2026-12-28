/* 📨 命令列與外部 AI（設定 → 🔐 安全；ADR 0071）：外部入口的開關、直接寫入的開關、最近的任務。API 在 hub/web.py。
 *
 * - 只有擁有者看得到（app.html 在拿到 /api/me 之後叫 window.SynoxHub.init({ api, toast, me })）。
 * - 打開、打開「直接寫入」只能在跑 SYNOX 的這台電腦上做（伺服器看 here；開了「危險的動作要先解鎖」會先跳出解鎖）。
 *   關掉在哪裡都可以。
 * - 字一律 textContent；字串集中在 TEXT。任務那一段對話用 #chat:<段> 打開。
 */
(function (root) {
  "use strict";
  var TEXT = {
    off: "🔒 關著。這台電腦上的程式（終端機、Claude Code、Codex…）都叫不到 SYNOX。",
    on: "🔓 開著，到 {until}。",
    write: "外部呼叫可以直接寫入（危險的動作仍然要你按核准卡）。",
    noWrite: "外部呼叫要寫入時，會先出一張核准卡給你按。",
    blockedElevated: "⚠️ SYNOX 現在以系統管理員身分在跑，所以外部入口不收任何請求。用一般權限重開 SYNOX。",
    blockedSpool: "⚠️ 收發資料夾的位置不安全（是連結，或不是這個帳號的），外部入口不使用它。",
    notHere: "要打開，請在跑 SYNOX 的這台電腦上打開這一頁（手機或別台電腦只能關掉、看清單）。",
    risks: "打開之後：這台電腦上用你的帳號跑的程式都能叫 SYNOX 的工具、把事情交給 SYNOX 的 AI（用的是你的 AI 額度）。" +
      "工具的結果會交給叫的那個程式——如果它是雲端的 AI，資料會送到那家公司。私人工具不給；寫入與危險的動作會出核准卡給你按；" +
      "驗證碼永遠不經過它們。到期會自動關。",
    days: "有效",
    dayUnit: " 天",
    writeBox: "外部呼叫可以直接寫入（不建議；不勾＝寫入時出核准卡）",
    turnOn: "打開",
    turnOff: "關掉",
    writeOn: "讓外部呼叫可以直接寫入",
    writeOff: "寫入改回要核准卡",
    how: "用法：在終端機打 synox call（直接執行工具）、synox do \"要做的事\"（交給 SYNOX 的 AI）、synox task（看任務）；" +
      "給 Claude Code 等的 MCP 設定指令是 synox mcp。說明在 docs/cli-and-other-ais.md。",
    noTasks: "還沒有外部交辦的任務。",
    open: "打開對話",
    cancel: "停",
    saved: "存好了",
    failed: "沒有成功：",
    noAi: "（SYNOX 沒有設定 AI：只能直接執行工具，不能交辦。）"
  };

  /* 純函式（tests/js/test_hub.js） */
  function statusLines(d) {
    var lines = [];
    if (!d || !d.enabled) { lines.push(TEXT.off); return lines; }
    lines.push(TEXT.on.replace("{until}", dateText(d.expires_at)));
    lines.push(d.write ? TEXT.write : TEXT.noWrite);
    if (d.blocked === "elevated") { lines.push(TEXT.blockedElevated); }
    else if (d.blocked === "spool_unsafe") { lines.push(TEXT.blockedSpool); }
    if (d.ai === false) { lines.push(TEXT.noAi); }
    return lines;
  }

  function dateText(epoch) {
    if (typeof epoch !== "number" || !isFinite(epoch)) { return "?"; }
    var t = new Date(epoch * 1000);
    function two(n) { return (n < 10 ? "0" : "") + n; }
    return t.getFullYear() + "-" + two(t.getMonth() + 1) + "-" + two(t.getDate()) + " " + two(t.getHours()) + ":" +
      two(t.getMinutes());
  }

  function chatHash(chat) {
    return (typeof chat === "string" && /^c\d{1,6}$/.test(chat)) ? "#chat:" + chat : "";
  }

  function canCancel(task) {
    return !!task && (task.status === "working" || task.status === "input_required");
  }

  /* 畫面 */
  var ctx = null;

  function el(doc, tag, text, cls) {
    var n = doc.createElement(tag);
    if (text) { n.textContent = text; }
    if (cls) { n.className = cls; }
    return n;
  }

  function render(d) {
    var doc = root.document;
    var card = doc.getElementById("set-hub");
    var body = doc.getElementById("set-hub-body");
    if (!card || !body) { return; }
    card.classList.remove("hidden");
    while (body.firstChild) { body.removeChild(body.firstChild); }
    statusLines(d).forEach(function (line) { body.appendChild(el(doc, "p", line, "note-line")); });
    var row = el(doc, "div", "", "hub-actions");
    if (!d.enabled) {
      body.appendChild(el(doc, "p", TEXT.risks, "muted"));
      if (!d.here) {
        body.appendChild(el(doc, "p", TEXT.notHere, "muted"));
      } else {
        var label = el(doc, "label", TEXT.days + " ");
        var pick = doc.createElement("select");
        (d.days || [30]).forEach(function (n) {
          var o = el(doc, "option", n + TEXT.dayUnit);
          o.value = String(n);
          if (n === d.default_days) { o.selected = true; }
          pick.appendChild(o);
        });
        label.appendChild(pick);
        row.appendChild(label);
        var wl = el(doc, "label", "");
        var wb = doc.createElement("input");
        wb.type = "checkbox";
        wl.appendChild(wb);
        wl.appendChild(doc.createTextNode(" " + TEXT.writeBox));
        var on = el(doc, "button", TEXT.turnOn, "primary");
        on.type = "button";
        on.addEventListener("click", function () {
          save({ enabled: true, days: parseInt(pick.value, 10), write: !!wb.checked });
        });
        row.appendChild(on);
        body.appendChild(row);
        body.appendChild(wl);
      }
    } else {
      var off = el(doc, "button", TEXT.turnOff, "");
      off.type = "button";
      off.addEventListener("click", function () { save({ enabled: false }); });
      row.appendChild(off);
      if (d.write || d.here) {
        var w = el(doc, "button", d.write ? TEXT.writeOff : TEXT.writeOn, "");
        w.type = "button";
        w.addEventListener("click", function () { save({ write: !d.write }); });
        row.appendChild(w);
      }
      body.appendChild(row);
    }
    body.appendChild(el(doc, "p", TEXT.how, "muted"));
    renderTasks(doc, body, d.tasks || [], d.states || {});
  }

  function renderTasks(doc, body, tasks, states) {
    if (!tasks.length) { body.appendChild(el(doc, "p", TEXT.noTasks, "muted")); return; }
    var wrap = el(doc, "div", "", "tablewrap");
    var table = doc.createElement("table");
    var tbody = doc.createElement("tbody");
    tasks.forEach(function (t) {
      var tr = doc.createElement("tr");
      tr.appendChild(el(doc, "td", t.task || ""));
      tr.appendChild(el(doc, "td", states[t.status] || t.status || ""));
      tr.appendChild(el(doc, "td", t.title || ""));
      tr.appendChild(el(doc, "td", t.client || ""));
      var act = doc.createElement("td");
      var hash = chatHash(t.chat);
      if (hash) {
        var a = el(doc, "a", TEXT.open);
        a.href = hash;
        act.appendChild(a);
      }
      if (canCancel(t)) {
        var b = el(doc, "button", TEXT.cancel, "");
        b.type = "button";
        b.addEventListener("click", function () { cancel(t.task); });
        act.appendChild(doc.createTextNode(" "));
        act.appendChild(b);
      }
      tr.appendChild(act);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    body.appendChild(wrap);
  }

  function load() {
    if (!ctx) { return; }
    ctx.api("GET", "/api/hub").then(render).catch(function () { /* 不是擁有者或沒有裝上：卡片留著藏起來 */ });
  }

  function save(change) {
    ctx.api("POST", "/api/hub/settings", change).then(function (d) { ctx.toast(TEXT.saved); render(d); })
      .catch(function (e) { ctx.toast(TEXT.failed + (e && e.message ? e.message : "")); });
  }

  function cancel(id) {
    ctx.api("POST", "/api/hub/cancel", { id: id }).then(function () { load(); })
      .catch(function (e) { ctx.toast(TEXT.failed + (e && e.message ? e.message : "")); });
  }

  function init(opts) {
    ctx = opts || null;
    if (!ctx || !ctx.me || !ctx.me.owner) { return; }
    load();
  }

  var api = { init: init, load: load, statusLines: statusLines, dateText: dateText, chatHash: chatHash,
              canCancel: canCancel, TEXT: TEXT };
  if (typeof module === "object" && module && module.exports) { module.exports = api; }
  else { root.SynoxHub = api; }
})(typeof window !== "undefined" ? window : this);
