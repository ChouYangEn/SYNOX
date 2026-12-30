/* 🔗 接本機服務（設定 → 功能與安裝；ADR 0039 §5、ADR 0067）。API 在 packs/link_web.py，規則在 packs/link.py。
 *
 * - 清單：GET /api/packs/link。每個連接的服務一列：狀態（核准有效／改過了／資料夾不見了／宣告不合／系統管理員身分不載入）、寫入權。
 *   here=false（手機經中繼、對外網址）＝只能看：沒有任何按鈕，上面寫「要在這台電腦上操作」。
 * - 連接新的：貼路徑 →「檢查」（POST stage：只讀檔、給報告，跟終端機同一份字）→ 一字不差輸入發行者、勾過標記警告 →「確認連接」（POST confirm）。
 * - 改過了（changed）：「看改了什麼」展開（改了的檔、pack.json 改了什麼，紅字在最上面、要跑的程式）＋輸入發行者 →「重新核准」。
 * - 寫入權開／關、取消連接：都先跳確認框。要解鎖時 app.html 的 api() 會跳出輸入框、解鎖後重送（code "stepup"）。
 * - 字一律 textContent；字串集中在 TEXT。app.html 在拿到 /api/me 之後叫 SynoxLinks.init({ api, toast, changed })，
 *   設定頁載入時叫 SynoxLinks.load()；changed() 是「重新讀設定頁」（裝好的功能那張表跟著更新）。
 */
(function (root) {
  "use strict";
  var TEXT = {
    remote: "🔒 你現在不是在跑 SYNOX 的這台電腦上（例如用手機經中繼打開）：這裡只能看。連接、重新核准、取消連接、開關寫入權，要在這台電腦上操作。",
    empty: "還沒有連接任何本機服務。",
    checking: "檢查中…（只讀檔，不會連接）",
    needPath: "先貼上資料夾的完整路徑。",
    foundN: "找到 {n} 個宣告資料夾，每個各自確認。",
    cannot: "❌ 不能連接：先修好上面的問題，再按一次「檢查」。",
    publisherAsk: "要連接就一字不差輸入發行者的名字（pack.json 的 publisher：{p}）：",
    publisherLabel: "發行者",
    warnAccept: "我知道：{t}",
    dangerNote: "宣告裡有危險的指令（{list}）：要先在「🔐 安全」設定手機驗證器才能連接。",
    confirm: "確認連接",
    linking: "連接中…",
    linked: "🔗 {name} 連接好了（寫入權：關，只能讀）。",
    reloaded: "已經重新載入，現在就能用。",
    notReloaded: "但重新載入沒有成功（{why}）：到下面「裝好的功能」按「全部重新讀一次」，或重開 SYNOX。",
    close: "關掉",
    writer: { true: "開（可以寫）", false: "關（只能讀）" },
    writerOn: "打開寫入權",
    writerOff: "關掉寫入權",
    writerOnAsk: "要讓 {name} 可以改資料嗎？\n打開之後，它宣告會改資料（WRITE）和危險（DANGER）的指令就能用了（危險的照樣每次先問你）。\n隨時可以再關掉。",
    writerOffAsk: "要關掉 {name} 的寫入權嗎？關掉之後它只能讀，馬上生效。",
    writerNeedOk: "要先重新核准、狀態是「核准有效」才能打開寫入權。",
    writerDone: "✍️ {name} 的寫入權：{state}（馬上生效）。",
    aliveLabel: "長工作：",
    alive: { true: "有在印東西就算活著", false: "只看進度事件" },
    aliveOn: "舊程式輸出算活著",
    aliveOff: "只看進度事件",
    aliveOnAsk: "要讓 {name} 的長工作「有在印東西就算還活著」嗎？\n打開之後，它印出任何東西都會讓「多久沒動靜就停」重新計時（不只進度事件）。" +
      "最長能跑多久的上限不變。\n這是暫定的做法，之後可能再調整。隨時可以再關掉。",
    aliveOffAsk: "要讓 {name} 的長工作改回只看進度事件嗎？下一次叫的長工作起生效。",
    aliveNeedOk: "要先重新核准、狀態是「核准有效」才能打開這個設定。",
    aliveDone: "⏳ {name} 的長工作：{state}（下一次叫的長工作起生效）。",
    unlink: "取消連接",
    unlinkAsk: "要取消連接 {name} 嗎？\n服務自己的檔一個都不會動；SYNOX 這邊會拿掉它的核准，重新載入之後就不在了。",
    unlinked: "✂️ 取消連接 {name} 了（服務自己的檔一個都沒動）。",
    show: "看改了什麼",
    hide: "收起來",
    reapprove: "重新核准",
    reapproveAsk: "看過上面改了什麼、確認沒問題，再一字不差輸入發行者的名字：",
    reapproved: "🔒 {name} 重新核准了（寫入權退回關）。",
    sameAsApproved: "跟核准時一樣（只有要跑的程式或檔案的位置變了）",
    filesChanged: "改了的檔：",
    onlyDocs: "（只有說明改了，按一下重新核准就好）",
    program: "要跑的程式：",
    scanOk: "現在這一份：✅ 檢查都過",
    scanBad: "現在這一份：❌ ",
    notInDirs: "⚠️ 不在 config.json 的 packs.dirs 裡：不會載入（重新連接一次，或取消連接）。",
    failed: "❌ "
  };
  // 狀態的顏色（顏色之外一定有字）：核准有效＝綠、改過了／資料夾不見了＝黃、其他＝紅
  var TONE = { ok: "ok", changed: "warn", missing: "warn", invalid: "bad", "blocked-elevated": "bad" };

  function fill(text, vars) {
    return String(text).replace(/\{(\w+)\}/g, function (_m, k) { return vars[k] === undefined ? "" : String(vars[k]); });
  }

  /* 純邏輯（tests/js/test_links.js）──────────────────────────────────── */

  // 一列能按哪些按鈕。here=false（不是這台電腦）＝一個都沒有。
  function rowActions(item, here) {
    if (!here || !item) { return []; }
    var out = [];
    if (item.status === "changed") { out.push("show"); }
    if (item.writer) { out.push("writer-off"); }
    else { out.push("writer-on"); }
    if (item.long) { out.push(item.output_alive ? "alive-off" : "alive-on"); }   // 有長工作的服務才有這個開關（暫定）
    out.push("unlink");
    return out;
  }

  // 寫入權的「打開」可不可以按（伺服器照樣會再查；這裡只是讓按鈕說實話）
  function canWriterOn(item) {
    return !!item && item.status === "ok" && !item.writer;
  }

  // 確認鈕：報告過了、有 token、發行者一字不差（前後空白不算）、每條標記警告都勾了
  function canConfirm(found, typed, checkedCodes) {
    if (!found || !found.ok || !found.token) { return false; }
    if (String(typed || "").trim() !== String(found.publisher || "").trim() || !String(found.publisher || "").trim()) { return false; }
    var need = (found.warnings || []).map(function (w) { return w.code; });
    var have = checkedCodes || [];
    return need.every(function (c) { return have.indexOf(c) >= 0; });
  }

  // 報告的一行要不要標紅（終端機上的 🔴、❌、⚠️ 開頭）
  function isAlertLine(line) {
    return /^\s*(🔴|❌|⛔)/.test(String(line || ""));
  }

  // changed 的細節排成給人看的行：[{text, alert}]，紅字在最上面
  function changedLines(r) {
    if (!r) { return []; }
    if (r.error) { return [{ text: r.error, alert: true }]; }
    var red = [], rest = [];
    (r.manifest || []).forEach(function (c) { (c.alert ? red : rest).push({ text: c.text, alert: !!c.alert }); });
    (r.binding || []).forEach(function (b) { red.push({ text: TEXT.program + b, alert: true }); });
    var out = red.concat(rest);
    if ((r.files || []).length) {
      out.push({ text: TEXT.filesChanged + r.files.slice(0, 20).join("、") + (r.only_docs ? TEXT.onlyDocs : ""), alert: false });
    } else if (!out.length) {
      out.push({ text: TEXT.sameAsApproved, alert: false });
    }
    var scan = r.scan || {};
    out.push(scan.ok ? { text: TEXT.scanOk, alert: false }
      : { text: TEXT.scanBad + (scan.problems || []).slice(0, 8).join("；"), alert: true });
    return out;
  }

  /* 畫面 ─────────────────────────────────────────────────────────── */
  var deps = null;
  var state = { here: false, items: [], open: {}, unlock: {} };

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; }
    if (text !== undefined) { e.textContent = text; }
    return e;
  }
  function clear(node) { while (node && node.firstChild) { node.removeChild(node.firstChild); } }
  function button(cls, text, onClick) {
    var b = el("button", cls, text);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }
  function msg(text) { var m = $("links-msg"); if (m) { m.textContent = text || ""; } }
  function changed() { if (deps && deps.changed) { deps.changed(); } else { load(); } }

  function reportBlock(lines) {
    var pre = el("div", "links-report");
    pre.setAttribute("role", "region");
    (lines || []).forEach(function (line) {
      pre.appendChild(el("span", isAlertLine(line) ? "alert" : "", line));
      if (!isAlertLine(line)) { pre.appendChild(document.createTextNode("\n")); }
    });
    return pre;
  }

  function publisherBox(want, onInput) {
    var wrap = el("label", "links-ask");
    wrap.appendChild(el("span", "", fill(TEXT.publisherAsk, { p: want })));
    var input = el("input");
    input.type = "text";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.maxLength = 200;
    input.setAttribute("aria-label", TEXT.publisherLabel);
    input.addEventListener("input", onInput);
    wrap.appendChild(input);
    return { node: wrap, input: input };
  }

  function showFound(box, found, total) {
    var card = el("div", "links-found");
    card.appendChild(el("h3", "", (found.title ? found.title + "（" : "") + found.name + (found.version ? " " + found.version : "") +
      (found.title ? "）" : "")));
    card.appendChild(reportBlock(found.report || []));
    if (!found.ok || !found.token) {
      card.appendChild(el("p", "alert", found.error ? TEXT.failed + found.error : TEXT.cannot));
      box.appendChild(card);
      return;
    }
    if ((found.danger || []).length && !state.unlock.enrolled) {     // 已經設定驗證器就不用提醒
      card.appendChild(el("p", "note-line", fill(TEXT.dangerNote, { list: found.danger.join("、") })));
    }
    var checks = [];
    (found.warnings || []).forEach(function (w) {
      var lab = el("label", "switch");
      var cb = el("input");
      cb.type = "checkbox";
      cb.value = w.code;
      lab.appendChild(cb);
      lab.appendChild(el("span", "", fill(TEXT.warnAccept, { t: w.text || w.code }) + (w.advice ? "（" + w.advice + "）" : "")));
      checks.push(cb);
      card.appendChild(lab);
    });
    var ok = button("primary", TEXT.confirm, function () {
      var body = { token: found.token, publisher: pub.input.value,
                   accept_warnings: checks.filter(function (c) { return c.checked; }).map(function (c) { return c.value; }) };
      ok.disabled = true;
      ok.textContent = TEXT.linking;
      msg("");
      deps.api("POST", "/api/packs/link/confirm", body).then(function (d) {
        clear(card);
        card.appendChild(el("p", "", fill(TEXT.linked, { name: d.name }) + " " +
          (d.reloaded ? TEXT.reloaded : fill(TEXT.notReloaded, { why: d.reload_error || "?" }))));
        card.appendChild(button("ghost", TEXT.close, function () { card.parentNode && card.parentNode.removeChild(card); }));
        changed();
      }).catch(function (e) {
        ok.textContent = TEXT.confirm;
        refresh();
        msg(TEXT.failed + e.message);                  // 例如發行者打錯：改好再按一次
      });
    });
    var pub = publisherBox(found.publisher || "", function () { refresh(); });
    function refresh() {
      var codes = checks.filter(function (c) { return c.checked; }).map(function (c) { return c.value; });
      ok.disabled = !canConfirm(found, pub.input.value, codes);
    }
    checks.forEach(function (c) { c.addEventListener("change", refresh); });
    card.appendChild(pub.node);
    var row = el("div", "row");
    row.appendChild(ok);
    row.appendChild(button("ghost", TEXT.close, function () { card.parentNode && card.parentNode.removeChild(card); }));
    card.appendChild(row);
    refresh();
    box.appendChild(card);
    if (total === 1) { try { pub.input.focus(); } catch (e) { /* 預覽頁 */ } }
  }

  function check() {
    var path = ($("links-path").value || "").trim();
    var box = $("links-review");
    clear(box);
    if (!path) { msg(TEXT.needPath); return Promise.resolve(); }
    msg(TEXT.checking);
    $("links-check").disabled = true;
    return deps.api("POST", "/api/packs/link/stage", { path: path }).then(function (d) {
      var found = d.found || [];
      msg(found.length > 1 ? fill(TEXT.foundN, { n: found.length }) : "");
      found.forEach(function (f) { showFound(box, f, found.length); });
    }).catch(function (e) { msg(TEXT.failed + e.message); })
      .then(function () { $("links-check").disabled = false; });
  }

  function act(path, body, done) {
    msg("");
    return deps.api("POST", path, body).then(function (d) { msg(done(d)); changed(); })
      .catch(function (e) { msg(TEXT.failed + e.message); });
  }

  function detailRow(item) {
    var tr = el("tr", "links-detail");
    var td = el("td");
    td.colSpan = 4;
    var ul = el("ul");
    changedLines(item.changed).forEach(function (l) { ul.appendChild(el("li", l.alert ? "alert" : "", (l.alert ? "🔴 " : "") + l.text)); });
    td.appendChild(ul);
    var pub = publisherBox((item.publisher || ""), function () { again.disabled = !pub.input.value.trim(); });
    pub.node.firstChild.textContent = TEXT.reapproveAsk + (item.publisher ? "（pack.json 的 publisher：" + item.publisher + "）" : "");
    td.appendChild(pub.node);
    var again = button("primary sm", TEXT.reapprove, function () {
      again.disabled = true;
      act("/api/packs/link/reapprove", { name: item.name, publisher: pub.input.value }, function (d) {
        state.open[item.name] = false;
        return fill(TEXT.reapproved, { name: d.name }) + " " +
          (d.reloaded ? TEXT.reloaded : fill(TEXT.notReloaded, { why: d.reload_error || "?" }));
      }).then(function () { again.disabled = false; });
    });
    again.disabled = true;
    var row = el("div", "row");
    row.appendChild(again);
    td.appendChild(row);
    tr.appendChild(td);
    return tr;
  }

  function draw() {
    var body = $("links-rows");
    if (!body) { return; }
    clear(body);
    var note = $("links-remote");
    note.textContent = state.here ? "" : TEXT.remote;
    note.classList.toggle("hidden", state.here);
    $("links-add").classList.toggle("hidden", !state.here);
    if (!state.here) { clear($("links-review")); }
    $("links-empty").textContent = TEXT.empty;
    $("links-empty").classList.toggle("hidden", state.items.length > 0);
    state.items.forEach(function (item) {
      var tr = el("tr");
      var nm = el("td", "name", item.name);
      if (state.here && item.source) { nm.appendChild(el("span", "detail", item.source)); }
      tr.appendChild(nm);
      var st = el("td");
      st.appendChild(el("span", "badge " + (TONE[item.status] || "bad"), item.status_text || item.status));
      if (state.here && item.detail) { st.appendChild(el("span", "detail", item.detail)); }
      if (state.here && item.in_dirs === false) { st.appendChild(el("span", "detail alert", TEXT.notInDirs)); }
      tr.appendChild(st);
      var wtd = el("td", "", item.writer_text || TEXT.writer[!!item.writer]);
      if (item.long) { wtd.appendChild(el("span", "detail", TEXT.aliveLabel + TEXT.alive[!!item.output_alive])); }
      tr.appendChild(wtd);
      var td = el("td");
      rowActions(item, state.here).forEach(function (a) {
        if (a === "show") {
          td.appendChild(button("ghost sm", state.open[item.name] ? TEXT.hide : TEXT.show, function () {
            state.open[item.name] = !state.open[item.name];
            draw();
          }));
        } else if (a === "writer-on") {
          var on = button("ghost sm", TEXT.writerOn, function () {
            if (!root.confirm(fill(TEXT.writerOnAsk, { name: item.name }))) { return; }
            act("/api/packs/link/writer", { name: item.name, on: true }, function (d) {
              return fill(TEXT.writerDone, { name: d.name, state: d.writer_text });
            });
          });
          on.disabled = !canWriterOn(item);
          if (on.disabled) { on.title = TEXT.writerNeedOk; }
          td.appendChild(on);
        } else if (a === "writer-off") {
          td.appendChild(button("ghost sm", TEXT.writerOff, function () {
            if (!root.confirm(fill(TEXT.writerOffAsk, { name: item.name }))) { return; }
            act("/api/packs/link/writer", { name: item.name, on: false }, function (d) {
              return fill(TEXT.writerDone, { name: d.name, state: d.writer_text });
            });
          }));
        } else if (a === "alive-on" || a === "alive-off") {
          var turnOn = a === "alive-on";
          var ab = button("ghost sm", turnOn ? TEXT.aliveOn : TEXT.aliveOff, function () {
            if (!root.confirm(fill(turnOn ? TEXT.aliveOnAsk : TEXT.aliveOffAsk, { name: item.name }))) { return; }
            act("/api/packs/link/output_alive", { name: item.name, on: turnOn }, function (d) {
              return fill(TEXT.aliveDone, { name: d.name, state: TEXT.alive[!!d.output_alive] });
            });
          });
          if (turnOn) { ab.disabled = item.status !== "ok"; if (ab.disabled) { ab.title = TEXT.aliveNeedOk; } }
          td.appendChild(ab);
        } else if (a === "unlink") {
          td.appendChild(button("danger sm", TEXT.unlink, function () {
            if (!root.confirm(fill(TEXT.unlinkAsk, { name: item.name }))) { return; }
            act("/api/packs/link/unlink", { name: item.name }, function () { return fill(TEXT.unlinked, { name: item.name }); });
          }));
        }
      });
      tr.appendChild(td);
      body.appendChild(tr);
      if (state.here && item.status === "changed" && state.open[item.name]) { body.appendChild(detailRow(item)); }
    });
  }

  function load() {
    if (!deps || !$("set-links")) { return null; }
    return deps.api("GET", "/api/packs/link").then(function (d) {
      state.here = !!d.here;
      state.items = d.items || [];
      state.unlock = d.unlock || {};
      draw();
    }).catch(function (e) { msg(TEXT.failed + e.message); });
  }

  var wired = false;
  function init(d) {
    deps = d;
    if (wired || typeof document === "undefined" || !$("links-check")) { return; }
    wired = true;
    $("links-check").addEventListener("click", check);
    $("links-path").addEventListener("keydown", function (ev) { if (ev.key === "Enter") { check(); } });
  }

  var exported = {
    TEXT: TEXT, fill: fill, rowActions: rowActions, canWriterOn: canWriterOn, canConfirm: canConfirm,
    isAlertLine: isAlertLine, changedLines: changedLines, init: init, load: load
  };
  if (typeof module === "object" && module && module.exports) { module.exports = exported; }
  else { root.SynoxLinks = exported; }
})(typeof window !== "undefined" ? window : this);
