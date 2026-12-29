# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChouYangEn and the SYNOX Team
"""
synox.sdk：給 pack 作者（寫工具的人）的小工具。工具是什麼都行（exe、npm、別的語言的程式），跟 SYNOX 的接口只有 CLI：
子指令＋`--json`，**最後一行印一個 JSON 物件**，結束碼 0＝成功。這裡給三樣東西：

1. 三種 JSON 信封（Python 工具直接用；別的語言照下面的形狀印就好）

       reply_ok(data, message="")        → {"ok": true,  "message": "…", "data": {…}}                         結束碼 0
       reply_error(code, message)        → {"ok": false, "error": "…", "code": "not_found"}                   結束碼 1
       reply_confirm(summary, token)     → {"ok": true,  "needs_confirm": true, "summary": "…",
                                            "confirm_token": "…", "message": "…"}                           結束碼 0

   SYNOX 把 message 直接回給使用者；沒有 message 就把 data 的簡單欄位列出來。失敗回「❌ <error>」。
   reply_ok(..., ai=…)：只給 AI 的精簡結構化結果（信封多一個 "ai"；經 AI 呼叫時交回 AI 的是 message＋這份 JSON，
   沒給就用 data；人看到的照舊）。
   reply_confirm：SYNOX 出核准卡（why＝summary）；按 ✅ 用同一組參數重跑，那一次環境變數有 SYNOX_CONFIRMED=1、
   SYNOX_CONFIRM_TOKEN＝這裡給的 token（SYNOX 驗過一次性憑證才給；見 docs/sdk.md「確認來回」）。
   每個函式都印出來並回結束碼：`sys.exit(reply_ok({...}))`。

2. 檢查與打包：`Pack.load(dir)` 跑安全管線第 1、2 關（宣告＋靜態掃描），`zip_pack(dir)` 打成 `.synoxpack`（算好
   `integrity.sha256` 寫進 zip 裡的 pack.json）。

3. 範本：`init_pack(dir, kind, name, title)` 產生 pack.json、SKILL.md、README.md（＋python 的 pack.py、
   cli 的範例工具 tool.py）；`panel=True`（`--panel`）才多一個面板 panel.html（ADR 0028 §5：面板隔開，用相對網址
   `fetch("api/summary")` 讀資料）。

5. 簽章（ADR 0028；synox.packs.signing）：`keygen` 產生你自己的鑰匙（私鑰用密語加密），`sign` 在 .synoxpack 裡加
   pack.sig.json，`verify` 看一個 .synoxpack 會顯示什麼標章。單檔版 sdk/synox_sdk.py 沒有這些。

4. 作者端（synox.sdk.author，單檔版 sdk/synox_sdk.py）：`@tool`、`serve()`、`secret()`、`context()`、`ToolError`、`fail()`／`ToolFailure`（失敗信封 v1）、`Confirm`。
   `init_from(tool.py, …)` 從 @tool 函式產生 pack.json＋SKILL.md；`run_command(資料夾, 指令, 參數)` 本機試跑
   （照 loader 的代換與第 4 關驗參數，不用開 SYNOX）。

命令列：`synox-sdk init <資料夾> --kind cli --name x --title "…" [--panel]`｜`synox-sdk init --from tool.py --name x --title "…"`｜
`synox-sdk check <資料夾>`｜`synox-sdk zip <資料夾>`｜`synox-sdk run <指令> [參數…] [--pack 資料夾]`｜
`synox-sdk keygen --out <repo 以外的路徑>.pem [--no-passphrase]`｜`synox-sdk sign <檔>.synoxpack --key <私鑰> [--out <檔>]`｜
`synox-sdk verify <檔>.synoxpack`（結束碼 0＝有效簽章、1＝沒有簽章、2＝被改過或檔不對）｜
`synox-sdk check --output <錄好的輸出> [--exit-code N]`／`synox-sdk check --exec -- <程式…>`（工具協定 L0–L3，synox.sdk.protocol）｜
`synox-sdk notify --to <名字> "文字"`（丟紙條到收件夾；ADR 0068）
（沒有 synox-sdk 指令時：`python -m synox.sdk …`）。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import zipfile
from dataclasses import dataclass
from typing import Any, List, Optional

from synox.packs import glance as pack_glance
from synox.sdk import author
from synox.sdk.author import (Confirm, Context, Ok, SpecError, ToolError, ToolFailure, confirm_envelope,  # noqa: F401
                              confirmed, context, error_envelope, fail, ok_envelope, peer_status, report_status, secret,
                              serve, tool, schedule, on_event, progress, heartbeat, cancelled, Cancelled, result, failure,
                              inbox_root)
from synox.sdk.notes import notify  # noqa: F401

EXIT_OK, EXIT_ERROR = 0, 1


def _emit(obj: dict, out=None) -> None:
    stream = out or sys.stdout
    stream.write(json.dumps(obj, ensure_ascii=False) + "\n")
    stream.flush()


def reply_ok(data: Any = None, message: str = "", *, ai: Any = None, out=None) -> int:
    _emit(ok_envelope(data, message, ai), out)
    return EXIT_OK


def reply_error(code: str, message: str, *, out=None) -> int:
    _emit(error_envelope(code, message), out)
    return EXIT_ERROR


def reply_confirm(summary: str, token: str, *, out=None) -> int:
    _emit(confirm_envelope(summary, token), out)
    return EXIT_OK


# ── 檢查 ───────────────────────────────────────────────────────────────

@dataclass
class PackCheck:
    manifest: Any
    report: Any
    hashes: dict
    problems: List[str]

    @property
    def ok(self) -> bool:
        """沒有「安裝一定會被擋」的問題（synox-sdk check 的結束碼 0）。"""
        return not self.blockers

    @property
    def tier(self) -> dict:
        """信任層級（packs/tier.py）：{"tier": "T0|T1|T2", "text", "opaque", "external", "packages", "runs", …}。"""
        from synox.packs import tier as pack_tier
        return pack_tier.assess(self.manifest, self.report)

    @property
    def blockers(self) -> List[str]:
        """安裝一定會被擋的問題：第 1、2 關的拒裝理由＋T2 沒寫 publisher（安裝時 confirm_problem 一定拒）。"""
        from synox.packs import tier as pack_tier
        out = list(self.problems)
        if self.tier["tier"] == pack_tier.T2 and not (getattr(self.manifest, "publisher", "") or "").strip():
            out.append("這是 T2 pack，pack.json 沒寫 publisher：安裝時一定會被擋（請補上 \"publisher\": \"你的名字或組織\"）")
        return out

    def pip_status(self) -> dict:
        """requires.pip 釘死了沒：{"items", "unpinned", "auto"}（auto＝runtime.python 是 auto，安裝會照它裝）。"""
        from synox.packs import envs
        items = [str(p) for p in ((getattr(self.manifest, "requires", {}) or {}).get("pip") or [])]
        unpinned = [p for p in items if not envs.PIP_LINE_RE.match(p.strip())]
        runtime = getattr(self.manifest, "runtime", {}) or {}
        auto = any(runtime.get(k) == envs.AUTO for k in ("python", "python_posix"))
        return {"items": items, "unpinned": unpinned, "auto": auto}

    def trust_lines(self) -> List[str]:
        """check 多印的那一段：信任層級、掃不到內容的檔、pack 外的程式、publisher、MCP 工具與 effect、requires.pip。"""
        from synox.packs import admin, tier as pack_tier
        m, info = self.manifest, self.tier
        lines = ["", f"🧩 信任層級：{info['text']}"]
        opaque = info.get("opaque") or []
        if opaque:
            lines.append(f"  掃不到內容的檔案（{len(opaque)} 個；要宣告 exec）：")
            lines += [f"    · {o['path']}  {o['why']}" for o in opaque]
        else:
            lines.append("  掃不到內容的檔案：（沒有）")
        for e in info.get("external") or []:
            if e.get("inline"):
                lines.append(f"  argv 直接執行程式碼：{e['resolved']}（要宣告 exec）")
                continue
            kind = f"直譯器 {e['interpreter']}" if e.get("interpreter") else "pack 外的程式"
            lines.append(f"  {kind}：{e['program']} → {e['resolved']}（未鎖定執行環境，掃描不執行它）")
        for p in info.get("packages") or []:
            mark = "" if p.get("source") != "pip" else ("，有雜湊" if p.get("hashed") else "，沒有雜湊：版本釘選不等於來源可信")
            lines.append(f"  會安裝的套件：{p['name']} {p['version']}（{p['source']}{mark}）")
        publisher = (getattr(m, "publisher", "") or "").strip()
        if info["tier"] == pack_tier.T2:
            if publisher:
                lines.append(f"  publisher：{publisher}（T2：安裝的人要一字不差地輸入它）")
            else:
                lines.append("  ⚠️ T2 沒寫 publisher：安裝時一定會被擋（pack.json 補上 \"publisher\"）")
        else:
            lines.append(f"  publisher：{publisher or '（沒寫）'}")
        mcp = admin.mcp_report(m)
        if mcp:
            tools = mcp.get("tools") or []
            lines.append(f"🔌 MCP 工具（{len(tools)} 個，只有這些會掛上）：" +
                         ("、".join(f"{t['name']}（{t['effect']}）" for t in tools) or "（沒有）"))
        pip = self.pip_status()
        if not pip["items"]:
            lines.append("📦 requires.pip：（沒寫）")
        elif not pip["unpinned"]:
            lines.append(f"📦 requires.pip：都釘死了（{'、'.join(pip['items'])}）")
        else:
            why = ("runtime.python 是 auto：安裝會被擋" if pip["auto"]
                   else "runtime.python 不是 auto：SYNOX 不會裝它，只是給人看")
            lines.append(f"📦 ⚠️ requires.pip 沒釘死（要寫 名字==版本）：{'、'.join(pip['unpinned'])}（{why}）")
        from synox.packs.manifest import doc_warnings
        docs = doc_warnings(m)
        if docs:                                  # 不擋安裝；網頁工具頁與 AI 靠這些說明
            lines.append("📝 ⚠️ 說明不齊（不擋安裝，但工具頁與 AI 會看不懂）：")
            lines += [f"  · {d}" for d in docs]
        else:
            lines.append("📝 說明齊了：SKILL.md 的 name／description、每個 command 的 summary、每個欄位的 ask")
        lines += self.data_lines()
        lines += self.automation_lines()
        blockers = self.blockers
        if blockers:
            lines.append(f"❌ 安裝一定會被擋（{len(blockers)} 個問題）：")
            lines += [f"  · {b}" for b in blockers]
        elif info["tier"] == pack_tier.T2:
            lines.append(f"✅ 可以裝（T2：安裝時要輸入 publisher「{publisher}」）")
        else:
            lines.append("✅ 可以裝")
        return lines

    def automation_lines(self) -> List[str]:
        """排程與自動化（pack.json 的 schedule／on；ADR 0061、docs/sdk.md「排程與自動化」）：排了什麼、聽什麼事件。
        寫壞的在第 1 關就擋（blockers 裡已經有）；沒寫＝不印。"""
        from synox.packs import automation as pack_automation
        spec = getattr(self.manifest, "automation", None) or {}
        if not (spec.get("schedule") or spec.get("on")):
            return []
        lines = ["⏰ 排程與自動化（以擁有者的身分跑；要確認卡的指令一律變成「等你處理」，不會自己跑）："]
        lines += pack_automation.summary_lines(spec)
        if self.manifest.kind == "python":
            lines.append("  （kind=python：指令寫在程式裡，載入後才對得到；對不到或是 DANGER 的那一條不排）")
        return lines

    def data_lines(self) -> List[str]:
        """資料版本（pack.json 的 data_schema；ADR 0044、docs/data-migrations.md）：宣告了幾版、遷移步驟齊不齊。
        步驟有洞在第 1 關就擋（blockers 裡已經有）；這裡多列提醒（最低的步驟不是 0→1、cli 的步驟看不到）。"""
        from synox.datastore import packdata
        m = self.manifest
        spec = getattr(m, "data_schema", None) or {}
        if not spec:
            if getattr(m, "data", "none") == "none":
                return []
            return ["🗂️ 資料版本：沒有宣告 data_schema（這個工具會存資料：建議宣告，之後改資料格式時 SYNOX 才幫使用者升舊資料）"]
        problems, notes = packdata.step_problems(spec, m.folder, m.kind)
        lines = [f"🗂️ 資料版本：{spec['version']}（{'、'.join(spec['files'])}）"
                 + ("" if problems else "；遷移步驟沒有洞")]
        lines += [f"  ❌ {p}" for p in problems] + [f"  ⚠️ {n}" for n in notes]
        return lines

    def format(self) -> str:
        text = self.report.format(self.manifest)
        extra = [p for p in self.problems if p.startswith("integrity")]
        return text + ("".join(f"\n❌ {p}" for p in extra)) + "\n".join([""] + self.trust_lines()
                                                                         + glance_check_lines(self.manifest)
                                                                         + cards_check_lines(self.manifest)
                                                                         + private_check_lines(self.manifest))


class Pack:
    """`Pack.load(dir)`：跑 SYNOX 安裝時的第 1 關（嚴格的宣告檢查）與第 2 關（靜態掃描）。
    pack.json 本身不合丟 ValueError；掃描的問題在回傳的 PackCheck.problems。"""

    @staticmethod
    def load(folder: str) -> PackCheck:
        from synox.packs.admin import PackAdminError, run_gates
        try:
            m, report, hashes, problems = run_gates(os.path.abspath(folder))
        except PackAdminError as e:
            raise ValueError(str(e))
        return PackCheck(m, report, hashes, problems)


def zip_pack(folder: str, out_dir: Optional[str] = None) -> str:
    """pack 資料夾 → <out_dir>/<name>-<version>.synoxpack（zip，pack.json 在最上層）。
    先跑第 1、2 關；沒過丟 ValueError。zip 裡的 pack.json 多一段 integrity.sha256（每個檔的雜湊；原始檔不改）。"""
    check = Pack.load(folder)
    problems = [p for p in check.problems if not p.startswith("integrity")]
    if problems:
        raise ValueError("檢查沒過，不打包：" + "；".join(problems))
    m = check.manifest
    folder = os.path.abspath(folder)
    with open(os.path.join(folder, "pack.json"), "r", encoding="utf-8-sig") as f:
        raw = json.load(f)
    # __pycache__ 不打包（P7：SYNOX 安裝時也不解出來；本機跑過留下的快取不是 pack 的一部分）
    # 舊的 pack.sig.json（從簽過的 .synoxpack 解出來改的）也不打包：檔案改了它一定對不上；打包後再 synox-sdk sign
    hashes = {k: v for k, v in sorted(check.hashes.items())
              if "__pycache__" not in k.split("/")[:-1] and k != "pack.sig.json"}
    raw["integrity"] = {"sha256": {k: v for k, v in hashes.items() if k != "pack.json"}}
    out_dir = out_dir or os.path.join(os.getcwd(), "dist")
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, f"{m.name}-{m.version}.synoxpack")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("pack.json", json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
        for rel in sorted(hashes):
            if rel != "pack.json":
                z.write(os.path.join(folder, *rel.split("/")), rel)
    with open(target, "wb") as f:
        f.write(buf.getvalue())
    return target


# ── 範本 ───────────────────────────────────────────────────────────────

KINDS = ("python", "cli")

PANEL = """<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ --bg: #ffffff; --fg: #1d2330; --muted: #5d6675; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --bg: #171b22; --fg: #e7eaf0; --muted: #9aa3b2; }} }}
  body {{ margin: 0; padding: 12px; background: var(--bg); color: var(--fg);
         font: 15px/1.5 system-ui, "Microsoft JhengHei", "PingFang TC", sans-serif; }}
  .muted {{ color: var(--muted); font-size: 13px; }}
</style>
</head>
<body>
<div class="muted">{title}</div>
<div id="out">讀取中…</div>
<script>
(function () {{
  // 面板是隔開的（ADR 0028 §5）：碰不到 SYNOX 的登入，只能用相對網址讀自己在 pack.json web.api 宣告的那幾個
  // （"api/<route>"，前面不要加 /；不用帶登入資料）；字一律 textContent
  fetch("api/summary")
    .then(function (r) {{ if (!r.ok) {{ throw new Error(r.status); }} return r.json(); }})
    .then(function (d) {{ document.getElementById("out").textContent = d.message || JSON.stringify(d.data || d); }})
    .catch(function (e) {{ document.getElementById("out").textContent = "讀不到（" + e.message + "）"; }});
}})();
</script>
</body>
</html>
"""

PACK_PY = '''"""{title}：SYNOX python pack。install(app, pack) 在 pack.group 底下掛指令。"""

from isdtelekit.core.registry import WRITE, Field
from synox.packs import kit


def install(app, pack):
    def add(api, chat_id, user, values):
        n = pack.store.of(user).update(lambda d: (d.setdefault("items", []).append(values["text"]),
                                                  len(d["items"]))[1], {{"items": []}})
        api.send_message(chat_id, f"記下了（第 {{n}} 筆）")

    def summary(user):
        items = pack.store.of(user).load({{"items": []}})["items"]
        return {{"message": f"共 {{len(items)}} 筆", "data": {{"count": len(items)}}}}

    kit.command(pack.group, "add", add, "記一筆", default=True, effect=WRITE,
                fields=[Field("text", "要記的內容", required=True)])
    pack.web_route("summary", summary)
'''

GLANCE_PY = '''
    # ── 摘要卡（pack.json "web": {"glance": {"route": "today", "actions": ["add"]}}；docs/sdk.md「摘要卡」）──
    # 🔔 面板裡這個工具的那一頁（釘了才有分頁）：SYNOX 自己畫；按鈕＝使用者自己下 add（要列在 web.glance.actions）
    def today(user):
        items = pack.store.of(user).load({"items": []})["items"]
        return {"glance": 1, "title": "最近記的", "badge": str(len(items)),
                "actions": [{"label": "記一筆", "command": "add",
                             "input": {"field": "text", "kind": "text", "label": "內容",
                                       "placeholder": "例如：買牛奶", "maxlen": 200}}],
                "items": [{"text": t} for t in items[-8:]], "empty": "還沒有記任何東西"}

    pack.web_route("today", today)
'''

PACK_APP_PY = '''"""__TITLE__：SYNOX python pack，附完整的網頁畫面（工具服務，docs/tool-apps.md）。
指令與畫面共用同一組核心函式：一個動作＝一個指令（同名、同樣的危險程度、同一份欄位檢查）。"""

from isdtelekit.core.registry import WRITE, Field
from synox.packs import kit


def install(app, pack):
    # ── 核心函式（指令與畫面都叫它們）──
    def items(user):
        return pack.store.of(user).load({"items": []})["items"]

    def add_core(user, text):
        return pack.store.of(user).update(lambda d: (d.setdefault("items", []).append(text), len(d["items"]))[1],
                                          {"items": []})

    # ── 指令 ──
    def add(api, chat_id, user, values):
        api.send_message(chat_id, f"記下了（第 {add_core(user, values['text'])} 筆）")

    def summary(user):
        return {"message": f"共 {len(items(user))} 筆", "data": {"count": len(items(user))}}

    kit.command(pack.group, "add", add, "記一筆", default=True, effect=WRITE,
                fields=[Field("text", "要記的內容", required=True, check=kit.checks.max_len(200))])
    pack.web_route("summary", summary)

    # ── 畫面（舊版 SYNOX 沒有這些方法：照樣能用指令）──
    if hasattr(pack, "app_read"):
        pack.app_read("items", lambda user, params: {"items": items(user)})
        pack.app_action("add", lambda user, values: {"count": add_core(user, values["text"])})
'''

APP_HTML = """<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<link rel="stylesheet" href="/_synox/kit.css">
<link rel="stylesheet" href="app.css">
</head>
<body>
<main id="app"></main>
<script src="/_synox/kit.js"></script>
<script src="app.js"></script>
</body>
</html>
"""

APP_JS = """/* 畫面程式：只用 SynoxApp.*（SYNOX 的共用元件）。不要自己連線、不要內嵌程式、不要碰瀏覽器存的登入資料。 */
SynoxApp.ready(function () {
  "use strict";
  var main = document.getElementById("app");
  var table = SynoxApp.el("table", "table");
  var card = SynoxApp.el("div", "card");
  card.appendChild(table);
  main.appendChild(card);
  function load() {
    SynoxApp.read("items").then(function (d) {
      SynoxApp.clear(table);
      (d.items || []).forEach(function (text, i) {
        var tr = SynoxApp.el("tr");
        tr.appendChild(SynoxApp.el("td", "num", String(i + 1)));
        tr.appendChild(SynoxApp.el("td", "", text));
        table.appendChild(tr);
      });
    });
  }
  main.appendChild(SynoxApp.form("add", { onDone: load }));
  load();
});
"""

MIGRATIONS_PY = '''"""資料升級步驟（docs/data-migrations.md、ADR 0044）。

pack.json 的 data_schema.version 是這一版工具寫出的資料版本（現在是 1，還不用任何步驟）。
要改資料格式時：version 改成 2，在這裡加一個 v → v+1 的步驟，並用舊格式的假資料寫測試。

    def migrate_1_to_2(data):            # data_schema.files 有 "store"：拿到 pack.store 存的內容，回新的內容
        for item in data.get("items", []):
            ...
        return data

    def migrate_1_to_2_dir(path):        # data_schema.files 有 "dir"：就地改工具自己的資料夾
        ...

規則：一步只升一版；不要跳號（synox-sdk check 會擋有洞的）；重跑同一步結果要一樣（冪等）；
只用標準函式庫、不要 import 工具自己的模組；不要碰網路。SYNOX 會先備份、失敗就整份還原、工具先停用。
"""
'''

TOOL_PY = '''"""範例工具：任何語言都可以，只要最後一行印一個 JSON 物件。這支用 synox.sdk 的信封（沒裝 SYNOX 也能照形狀自己印）。"""

import json
import sys

try:
    from synox.sdk import reply_error, reply_ok
except ImportError:                                   # 工具獨立執行時
    def reply_ok(data=None, message=""):
        print(json.dumps({{"ok": True, "message": message, "data": data}}, ensure_ascii=False)); return 0

    def reply_error(code, message):
        print(json.dumps({{"ok": False, "error": message, "code": code}}, ensure_ascii=False)); return 1


def main(argv):
    args = [a for a in argv if a != "--json"]
    if args[:1] == ["summary"]:
        return reply_ok({{"count": 0}}, "{title}：目前沒有東西")
    if args[:1] == ["echo"] and len(args) > 1:
        return reply_ok({{"text": args[1]}}, f"你說：{{args[1]}}")
    if args[:1] == ["today"]:                         # 摘要卡（pack.json web.glance；synox-sdk init --glance 才會用到）
        return reply_ok({{"glance": 1, "title": "今天", "badge": "0",
                         "actions": [{{"label": "說一句", "command": "echo",
                                      "input": {{"field": "text", "kind": "text", "label": "要說什麼",
                                                "placeholder": "例如：早安", "maxlen": 100}}}}],
                         "items": [], "empty": "{title}：今天沒有東西"}})
    return reply_error("usage", "用法：summary｜echo <字>")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def agent_skeleton(title: str) -> dict:
    """新工具骨架的 agent 區塊（給 AI 的登記；docs/pack-format.md「agent 區塊」、ADR 0030）：index 與 triggers 改成你的。"""
    return {"index": f"{title[:40]}：改成「什麼時候找我」（一行、60 字內）"[:60],
            "triggers": [], "load": "on_trigger"}


def init_pack(folder: str, kind: str, name: str, title: str, app: bool = False, panel: bool = False,
              glance: bool = False, schedule: bool = False) -> List[str]:
    """產生一個新的 pack 資料夾（已存在的檔不蓋）。回寫了哪些檔。
    app=True（只給 kind=python）：多一個完整的網頁畫面（app/index.html、app.js、app.css、pack.json 的 web.app）。
    panel=True：多一個工具頁的小面板 panel.html（web.panel；隔開的，用相對網址 api/summary 讀資料）。預設不產生。
    glance=True（--glance）：多一個摘要卡（web.glance＝{"route": "today", "actions": [...]}；🔔 面板的工具分頁、
    卡片上一顆帶輸入格的按鈕；ADR 0060、docs/sdk.md「摘要卡」）。
    schedule=True（--schedule）：pack.json 多一條排程範例（"schedule"；docs/sdk.md「排程與自動化」）。"""
    if kind not in KINDS:
        raise ValueError(f"kind 只能是 {'、'.join(KINDS)}")
    if app and kind != "python":
        raise ValueError("--app 只給 kind=python")
    from synox.packs.manifest import NAME_RE
    if not NAME_RE.match(name or ""):
        raise ValueError("name 只能用小寫英數字、-、_（32 字內，英文字母開頭）")
    os.makedirs(folder, exist_ok=True)
    # summary 不寫「SYNOX」：安裝報告會把工具自己寫的「SYNOX」「官方」標紅（ADR 0028 §4.3）
    manifest = {"name": name, "title": title, "summary": f"{title}（用範本產生，改成你的說明）",
                "version": "0.1.0", "kind": kind, "access": "owner", "surfaces": ["dm"],
                "data": "user" if kind == "python" else "none", "skill": "SKILL.md",
                "requires": {"synox": author.SYNOX_REQUIRES, "sdk": author.SDK_REQUIRES},
                "publisher": "", "capabilities": [],
                "agent": agent_skeleton(title),
                "web": {"panel": "panel.html", "api": ["GET /summary"]} if panel else {"api": ["GET /summary"]}}
    if glance:                                       # 卡片上的按鈕只能按這裡列的自己的指令（python：add；cli：echo）
        manifest["web"]["glance"] = {"route": "today", "actions": ["add" if kind == "python" else "echo"]}
    files = {}
    if kind == "python":
        # data_schema（ADR 0044）：這一版寫出的資料版本；改資料格式＝version +1、migrations.py 加一個步驟
        manifest.update({"python": {"module": "pack"}, "storage": "vault",
                         "data_schema": {"version": 1, "files": ["store"]}})
        files["pack.py"] = PACK_PY.format(title=title)
        files["migrations.py"] = MIGRATIONS_PY
        if app:
            manifest["web"]["app"] = {"entry": "app/index.html", "root": "app", "title": title[:24], "kit": 1,
                                      "reads": ["items"], "actions": {"add": "WRITE"}}
            files["pack.py"] = PACK_APP_PY.replace("__TITLE__", title)
            files["app/index.html"] = APP_HTML.replace("__TITLE__", title)
            files["app/app.js"] = APP_JS
            files["app/app.css"] = "/* 這個畫面自己的樣式（共用的在 /_synox/kit.css）。只用這個資料夾裡的檔，不連外面的網址。 */\n"
        if glance:
            files["pack.py"] += GLANCE_PY
    else:
        manifest["cli"] = {"argv": ["{python}", "./tool.py"], "cwd": ".", "json_flag": "--json", "timeout": 60,
                           "commands": [
                               {"name": "summary", "effect": "READ", "default": True, "argv": ["summary"],
                                "summary": "看現在的狀態"},
                               {"name": "echo", "effect": "READ", "argv": ["echo", "{text}"], "summary": "回聲",
                                "fields": [{"name": "text", "ask": "要說什麼", "required": True}]}]}
        if glance:
            manifest["cli"]["commands"].append(
                {"name": "today", "effect": "READ", "argv": ["today"], "ai": False,
                 "summary": "今天的摘要（🔔 面板的工具分頁）"})
        files["tool.py"] = TOOL_PY.format(title=title)
    if schedule:                      # 排程範例（ADR 0061）：排這個工具自己的 READ／WRITE 指令；必填欄位要在 args 給
        manifest["schedule"] = [author.schedule("morning", "summary", every="weekday", at="08:00",
                                                title="平日早上看一次狀態")] if kind == "cli" else \
            [author.schedule("daily-note", "add", every="day", at="08:00", args={"text": "早安，記一筆"},
                             title="每天早上記一筆", jitter_min=5)]
    group = name.replace("-", "").replace("_", "")[:16]
    files["pack.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    files["SKILL.md"] = (f"---\nname: {name}\ndescription: 使用者想要……的時候使用（改成什麼時候該用這個 pack）。\n---\n\n"
                         f"# {title}\n\n## 什麼時候用\n- 「……」→ `{group}__summary`\n\n## 注意\n- 參數名就是欄位名。\n")
    files["README.md"] = (f"# {title}\n\nSYNOX pack（kind: {kind}）。\n\n- 檢查：`synox-sdk check .`\n"
                          f"- 打包：`synox-sdk zip .` → `dist/{name}-0.1.0.synoxpack`\n"
                          "- 安裝：在 SYNOX 的網頁設定頁上傳，或點兩下 .synoxpack\n")
    if panel:
        files["panel.html"] = PANEL.format(title=title, name=name)
    written = []
    for rel, text in files.items():
        path = os.path.join(folder, rel)
        if os.path.exists(path):
            continue
        os.makedirs(os.path.dirname(path) or folder, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        written.append(rel)
    return written


# ── 單檔版 synox_sdk.py ────────────────────────────────────────────────

SINGLE_FILE_NAME = "synox_sdk.py"
SINGLE_FILE_HEADER = ("# synox_sdk.py：SYNOX 工具 SDK 的單檔版（只用標準函式庫，可以直接複製進你的 repo）。\n"
                      "# 由 scripts/build_synox_sdk.py 從 src/synox/sdk/author.py 產生；要改請改正本再重產，不要直接改這個檔。\n")


def single_file_source() -> str:
    """單檔版的內容＝說明兩行＋author.py 原文（換行一律 \\n）。"""
    with open(author.__file__, "r", encoding="utf-8") as f:
        text = f.read()
    return SINGLE_FILE_HEADER + text.replace("\r\n", "\n")


def write_single_file(path: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(single_file_source())


# ── init --from tool.py ────────────────────────────────────────────────

@dataclass
class InitResult:
    folder: str
    written: List[str]
    notes: List[str]
    check: Optional[PackCheck] = None


def load_tools(tool_path: str):
    """在這個程序裡 import 作者的 tool.py（不跑 `if __name__ == "__main__"` 那段），回 (模組, [@tool 函式…])。
    tool.py 旁邊沒有 synox_sdk.py 時，`import synox_sdk` 暫時指到 synox.sdk.author。"""
    import importlib.util
    tool_path = os.path.abspath(tool_path)
    if not os.path.isfile(tool_path):
        raise ValueError(f"找不到 {tool_path}")
    tool_dir = os.path.dirname(tool_path)
    saved_sdk = sys.modules.get("synox_sdk")
    if saved_sdk is None and not os.path.isfile(os.path.join(tool_dir, SINGLE_FILE_NAME)):
        sys.modules["synox_sdk"] = author
    mod_name = "_synox_author_tool_" + os.path.splitext(os.path.basename(tool_path))[0]
    sys.path.insert(0, tool_dir)
    try:
        spec = importlib.util.spec_from_file_location(mod_name, tool_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except SystemExit as e:
        raise ValueError(f"載入 {os.path.basename(tool_path)} 時程式結束了（{e}）：serve() 要放在 if __name__ == \"__main__\": 底下")
    except Exception as e:
        raise ValueError(f"載入 {os.path.basename(tool_path)} 失敗：{type(e).__name__}: {e}")
    finally:
        sys.path.remove(tool_dir)
        if saved_sdk is None:
            sys.modules.pop("synox_sdk", None)
        else:
            sys.modules["synox_sdk"] = saved_sdk
    tools = []
    for value in vars(module).values():
        if callable(value) and author._raw_spec(value) is None:
            _legacy_spec(value)
        if callable(value) and author._raw_spec(value) is not None and value not in tools:
            tools.append(value)
    return module, tools


def _legacy_spec(fn) -> None:
    """舊版單檔 SDK 把 @tool 的宣告放在 fn.__dict__["__synox_tool__"]：搬到新的 synox_tool_spec 屬性（只在作者電腦上的
    synox-sdk 裡做；放進 pack 的 synox_sdk.py 不碰 __dict__）。"""
    try:
        old = vars(fn).get("__synox_tool__")
        if isinstance(old, dict):
            fn.synox_tool_spec = old
    except (TypeError, AttributeError):
        pass


def _skill_md(name: str, title: str, group: str, commands: List[dict]) -> str:
    lines = [f"---\nname: {name}\ndescription: 使用者想要……的時候使用（改成什麼時候該用 {title}）。\n---\n",
             f"# {title}\n", "## 什麼時候用"]
    for c in commands:
        if c.get("ai") is False:
            continue
        params = "、".join(f"{f['name']}（{f['ask']}{'，必填' if f.get('required') else ''}）" for f in c.get("fields", []))
        lines.append(f"- 「……」→ `{group}__{c['name']}`：{c['summary'].rstrip('。.')}" + (f"。參數：{params}" if params else ""))
    lines += ["", "## 注意", "- 參數名就是欄位名；值一律是字串（SYNOX 會先檢查格式）。", "- （寫下 AI 該注意的事：什麼時候要先問使用者、哪些不要做。）", ""]
    return "\n".join(lines)


def _merge_commands(old: List[dict], new: List[dict]) -> List[dict]:
    """重跑 init --from：指令照函式重產，作者手動加的鍵（stdin、background、positional、timeout…）留著。"""
    generated = ("name", "effect", "summary", "argv", "fields", "default", "ai", "confirm")
    old_by = {c.get("name"): c for c in old if isinstance(c, dict)}
    out = []
    for c in new:
        extra = {k: v for k, v in old_by.get(c["name"], {}).items() if k not in generated}
        out.append({**c, **extra})
    return out


def init_from(tool_path: str, name: str, title: str = "", folder: Optional[str] = None) -> InitResult:
    """從 tool.py 的 @tool 函式產生 kind=cli 的 pack：pack.json（cli.commands、fields、requires.synox；capabilities 空著）
    ＋SKILL.md 骨架（已經有就不蓋）。pack.json 已經有＝只重產 cli.commands（其他照舊）。
    宣告不合（沒寫 effect…）丟 ValueError，什麼都不寫。"""
    from synox.packs.manifest import NAME_RE
    if not NAME_RE.match(name or ""):
        raise ValueError("name 只能用小寫英數字、-、_（32 字內，英文字母開頭）")
    tool_path = os.path.abspath(tool_path)
    module, tools = load_tools(tool_path)
    try:
        commands = author.commands_for(tools)
    except SpecError as e:
        raise ValueError(f"{os.path.basename(tool_path)} 的 @tool 宣告不合，沒有產生 pack：\n{e}")
    folder = os.path.abspath(folder or os.path.dirname(tool_path))
    os.makedirs(folder, exist_ok=True)
    title = title or name
    group = name.replace("-", "").replace("_", "")[:16]
    rel = os.path.relpath(tool_path, folder).replace(os.sep, "/")
    notes: List[str] = []
    if rel.startswith("../"):
        notes.append(f"⚠️ {os.path.basename(tool_path)} 不在 pack 資料夾裡：可以在這台跑，但 synox-sdk zip 不會把它打包進去")
    written: List[str] = []
    manifest_path = os.path.join(folder, "pack.json")
    doc = (module.__doc__ or "").strip().splitlines()
    if os.path.exists(manifest_path):
        with open(manifest_path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
        cli = raw.setdefault("cli", {})
        cli["commands"] = _merge_commands(cli.get("commands") or [], commands)
        notes.append("pack.json 已經有了：只重產 cli.commands（其他欄位沒動）")
    else:
        raw = {"name": name, "title": title, "summary": (doc[0] if doc else f"{title}（改成你的說明）"),
               "version": "0.1.0", "kind": "cli", "skill": "SKILL.md", "publisher": "", "capabilities": [],
               "requires": {"synox": author.SYNOX_REQUIRES, "sdk": author.SDK_REQUIRES},
               "agent": agent_skeleton(title),
               "cli": {"argv": ["{python}", "./" + rel], "cwd": ".", "json_flag": "--json", "timeout": 60,
                       "commands": commands}}
    for key, attr in (("schedule", "SCHEDULE"), ("on", "ON")):     # tool.py 的 SCHEDULE／ON（author.schedule／on_event）
        value = getattr(module, attr, None)
        if isinstance(value, (list, tuple)):
            raw[key] = [dict(e) for e in value]
            notes.append(f"{attr}：{len(value)} 條寫進 pack.json 的 \"{key}\"")
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
    written.append("pack.json")
    skill_path = os.path.join(folder, "SKILL.md")
    if not os.path.exists(skill_path):
        with open(skill_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(_skill_md(name, title, group, commands))
        written.append("SKILL.md")
    with open(tool_path, "r", encoding="utf-8-sig") as f:
        uses_single = "synox_sdk" in f.read()
    sdk_copy = os.path.join(os.path.dirname(tool_path), SINGLE_FILE_NAME)
    if uses_single and not os.path.exists(sdk_copy):
        write_single_file(sdk_copy)
        written.append(os.path.relpath(sdk_copy, folder).replace(os.sep, "/"))
    check = None
    try:
        check = Pack.load(folder)
    except ValueError as e:
        notes.append(f"❌ pack.json 檢查沒過：{e}")
    if check is not None:
        needed = sorted({f.capability for f in check.report.undeclared(check.manifest)})
        if needed:
            notes.append(f"🔍 掃描看到程式用了：{'、'.join(needed)}——確認是你要的，再寫進 pack.json 的 capabilities（不然拒裝）")
        else:
            notes.append("capabilities 先空著：程式要連網、開別的程式、讀寫檔案時要寫進去（synox-sdk check 會說缺什麼）")
        if not raw.get("publisher"):
            notes.append("publisher 空著：填上你的名字（給安裝的人看）")
    return InitResult(folder, written, notes, check)


# ── run：本機試跑一個指令 ───────────────────────────────────────────────

class _LocalSecrets:
    """synox-sdk run 用：「保管箱裡的 secret」＝作者自己在這個終端機設好的那幾個環境變數。"""

    def __init__(self, values: List[str]):
        self._values = values

    def secret_values(self, user=None) -> List[str]:
        return list(self._values)


def run_command(folder: str, command: str, args: List[str], *, data_dir: Optional[str] = None,
                as_ai: bool = True, confirmed: bool = False, out=None) -> int:
    """照 SYNOX 的 loader 跑一次 kind=cli 的指令：照位置填／key=value → 欄位格式（typed_check）→ 第 4 關（check_call）
    → 代換 argv／env／cwd → 子程序 → 讀最後一行 JSON，印出 SYNOX 會怎麼顯示。
    工具回 needs_confirm：印出 SYNOX 會出的確認卡；confirmed=True（--confirmed）＝當作按了 ✅，用同一組參數帶
    SYNOX_CONFIRMED=1／SYNOX_CONFIRM_TOKEN 再跑一次。
    回 0＝工具回 ok、1＝工具回失敗、2＝SYNOX 不會讓它執行（參數不合、少必填、secret 沒設）。"""
    import subprocess
    import tempfile
    from types import SimpleNamespace

    from isdtelekit.core.registry import Field
    from isdtelekit.jobs.cli import clean_env, last_json
    from isdtelekit.packs import service

    from synox.agent import validate as gate4
    from synox.packs import kit, loader, render
    from synox.packs import secrets as pack_secrets
    from synox.packs.manifest import ManifestError, default_text, read, secret_env_names

    def say(text: str) -> None:
        (out or sys.stdout).write(text + "\n")

    try:
        m = read(os.path.abspath(folder), strict=True)
    except ManifestError as e:
        raise ValueError(str(e))
    if m.kind != "cli":
        raise ValueError(f"{m.name} 是 kind={m.kind}；run 只跑 kind=cli 的 pack")
    by_name = {c["name"]: c for c in m.commands}
    c = by_name.get(command)
    if c is None:
        raise ValueError(f"{m.name} 沒有 {command} 這個指令（有：{'、'.join(by_name)}）")
    specs = c.get("fields") or []
    kinds = {f["name"]: f.get("kind", "text") for f in specs}
    choices = {f["name"]: tuple(f.get("choices") or ()) for f in specs}
    fields = tuple(Field(f["name"], f.get("ask", f["name"]), required=bool(f.get("required")),
                         default=default_text(f.get("default")), choices=choices[f["name"]],
                         check=gate4.typed_check(kinds[f["name"]], choices[f["name"]])) for f in specs)
    fields = tuple(service._no_dash(f) for f in fields)           # 跟 loader 一樣：值以 - 開頭一律拒
    n_required = sum(1 for f in fields if f.required)
    try:
        n_pos = int(c.get("positional", n_required))
    except (TypeError, ValueError):
        n_pos = n_required
    values, missing, errors = kit.parse_args(fields, args, max(0, min(n_pos, len(fields))))
    if errors:
        say("❌ " + "；".join(errors))
        return 2
    if missing:
        say(f"❌ 少了：{'、'.join(f.ask for f in missing)}（用法：{kit.usage_of(fields, n_pos)}）")
        return 2
    data_dir = os.path.abspath(data_dir or os.path.join(tempfile.gettempdir(), "synox-sdk-run", m.name))
    os.makedirs(data_dir, exist_ok=True)
    config = SimpleNamespace(data_dir=data_dir, mode="personal", owner_id=0)
    auth_fields = pack_secrets.fields_of(m)
    env_secrets = {f["env"]: os.environ.get(f["env"], "") for f in auth_fields if f["env"]}
    absent = [f["label"] for f in auth_fields if f["required"] and f["env"] and not env_secrets.get(f["env"])]
    if absent:
        say(f"🔌 要先連接：缺 {'、'.join(absent)}。本機試跑請先設環境變數 "
            f"{'、'.join(f['env'] for f in auth_fields if f['env'] and not env_secrets.get(f['env']))}")
        return 2
    if as_ai:                                                   # 第 4 關：AI 呼叫時 SYNOX 在執行前做的檢查
        group = m.group or m.name.replace("-", "").replace("_", "")[:16]
        node = SimpleNamespace(fields=fields, path=f"{group}.{command}")
        stored = [v for f in auth_fields if f["secret"] for v in [env_secrets.get(f["env"], "")] if v]
        app = SimpleNamespace(config=config, extras={
            "synox_config": config, "synox_pack_secrets": _LocalSecrets(stored),
            "synox_tool_meta": {node.path: {"argv": True, "kinds": kinds,
                                            "positional": [n for n in kinds if f"{{{n}}}" in c.get("argv", [])]}}})
        problem = gate4.check_call(app, node, dict(values), SimpleNamespace(tg_id=0), f"{group}__{command}")
        if problem:
            say(f"❌ 第 4 關：{problem}")
            return 2
    values = {k: gate4.normalize(kinds.get(k, "text"), v, choices.get(k, ())) for k, v in values.items()}
    ph = loader.placeholders(m, config)
    for k, v in values.items():                                 # 跟 loader 的 submit 一樣：kind: path 要在資料夾裡
        if kinds.get(k) == "path" and str(v or "").strip():
            _full, problem = gate4.inside(ph["user_data_dir"], str(v).strip())
            if problem:
                say(f"❌ {k} 的路徑{problem}")
                return 2
    if not os.path.isfile(ph["python"]):
        ph["python"] = sys.executable                          # runtime auto 的環境還沒建：用這個 Python
    argv = loader.cli_prefix(m, ph) + loader.build_argv(c["argv"], {**values, **ph})
    json_flag = m.cli.get("json_flag", "--json")
    if json_flag:
        argv.append(json_flag)
    env = loader.cli_env(m, ph)
    env.update(loader.context_env(m, config, ph, auth_fields))
    env.update({k: v for k, v in env_secrets.items() if v})
    cwd = os.path.normpath(os.path.join(m.folder, loader.substitute(m.cli.get("cwd") or ".", ph)))
    stdin = loader.substitute(c["stdin"], {**values, **ph}) if isinstance(c.get("stdin"), str) else None
    from synox.packs import confirm as tool_confirm
    keep = list(secret_env_names(m)) + list(tool_confirm.ENV_NAMES)

    def run_once(confirm_token: Optional[str]):
        """回 (結束碼, reply)；叫不起來或沒有 JSON 回 (1, None)。"""
        say("▶ " + " ".join(json.dumps(a, ensure_ascii=False) if (" " in a or not a) else a for a in argv)
            + ("　（SYNOX_CONFIRMED=1：當作按了 ✅ 的重跑）" if confirm_token is not None else ""))
        try:
            proc = subprocess.run(argv, cwd=cwd, env=clean_env({**env, **tool_confirm.env_for(confirm_token)}, keep=keep),
                                  input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=float(c.get("timeout") or m.cli.get("timeout", 120)))
        except (OSError, subprocess.TimeoutExpired) as e:
            say(f"❌ 叫不起來：{e}")
            return 1, None
        if proc.stderr.strip():
            say("（stderr）" + proc.stderr.strip()[-1500:])
        reply = last_json(proc.stdout)
        if reply is None:
            say(f"❌ 沒有回 JSON（結束碼 {proc.returncode}）：{' '.join(proc.stdout.split())[-300:] or '沒有輸出'}")
            return 1, None
        say("◀ " + json.dumps(reply, ensure_ascii=False))
        return proc.returncode, reply

    code, reply = run_once(None)
    if reply is None:
        return 1
    if code == 0 and reply.get("ok", True) is not False and tool_confirm.is_needs_confirm(reply):
        say(f"SYNOX 會出確認卡：{tool_confirm.summary_of(reply)}　[✅ 執行] [❌ 取消]")
        if not confirmed:
            say("（按 ✅ 之後 SYNOX 用同一組參數重跑，這一次 confirmed() 是 True；本機模擬：加 --confirmed）")
            return 0
        code, reply = run_once(tool_confirm.tool_token(reply))
        if reply is None:
            return 1
        if code == 0 and tool_confirm.is_needs_confirm(reply):
            say("SYNOX 會回：" + tool_confirm.AGAIN.format(name=command))
            return 1
    if code != 0 or reply.get("ok", True) is False:
        say(f"SYNOX 會回：❌ {command}：{reply.get('reason') or reply.get('error') or reply.get('message') or f'結束碼 {code}'}")
        return 1
    glance_route = (m.web or {}).get("glance") or ""
    if (glance_route and (m.web.get("routes") or {}).get(glance_route) == command) or pack_glance.unwrap(reply):
        return glance_report(m, reply, say)          # 摘要卡（ADR 0060）：照 glance: 1 檢查，印分頁與卡片長怎樣
    bad_card = 0
    if isinstance(reply, dict) and "card" in reply:  # 聊天裡的摘要卡（ADR 0077）：照 card: 1 檢查，印卡長怎樣
        bad_card = card_report(m, command, reply, say)
    from synox.agent import structured
    say("SYNOX 會回：" + (render.render(structured.for_people(reply)) or "（沒有輸出）"))
    has, payload = structured.payload_of(reply)
    if has:                                         # 經 AI 呼叫時 AI 拿到的那一份（規劃 11.6；上限用預設值）
        say("AI 會拿到：" + structured.compose(structured.message_of(reply), payload, structured.DEFAULT_CHARS))
    return bad_card


def card_report(m, command: str, reply: dict, say) -> int:
    """結果帶 "card"（ADR 0077）：拿出來（跟 SYNOX 一樣不進給人看的字、不給 AI），列問題、印卡的文字預覽。
    回 0＝SYNOX 畫得出來、1＝畫不出來或指令沒宣告 card。"""
    from synox.packs import cards as pack_cards
    raw = pack_cards.pop(reply)
    spec = next((c for c in m.commands if c.get("name") == command), None) if m.kind == "cli" else None
    declared = (getattr(m, "cards", None) or {}).get("actions") or []
    bad = 0
    if not pack_cards.wants_card(spec):
        say(f"⚠️ 摘要卡：pack.json 的 {command} 沒寫 \"card\": true，SYNOX 不會畫這張卡（card 會當成一般的資料）")
        bad = 1
    found = pack_cards.problems(raw, declared, [c["name"] for c in m.commands] if m.kind == "cli" else None)
    for line in found:
        say(f"⚠️ 摘要卡：{line}")
    card = pack_cards.normalize(raw)
    if card["state"] != pack_cards.OK:
        return 1
    if not found and not bad:
        say("✅ 摘要卡的格式沒問題（card: 1）")
    card["buttons"] = [b for b in card["buttons"] if b["command"] in declared]
    say("SYNOX 會畫成（同一個 key 之後再回＝改這一張；按鈕還要過權限與欄位的檢查才會出現）：")
    for line in pack_cards.preview_lines(card, m.title or m.name):
        say("  " + line)
    return bad


def cards_check_lines(m) -> List[str]:
    """synox-sdk check 的聊天摘要卡那幾行（只看宣告；不執行工具）。"""
    if m.kind != "cli":
        return []
    from synox.packs import cards as pack_cards
    with_card = [c["name"] for c in m.commands if pack_cards.wants_card(c)]
    actions = (getattr(m, "cards", None) or {}).get("actions") or []
    if not with_card and not actions:
        return []
    lines = ["🗂 摘要卡（聊天）：" + (f"結果可以帶卡的指令：{'、'.join(with_card)}" if with_card
                                    else "沒有指令寫 \"card\": true（cards.actions 用不到）")]
    lines.append(f"   卡上可以按的指令：{'、'.join(actions)}" if actions else
                 "   卡上沒有按鈕（要按鈕：pack.json 寫 \"cards\": {\"actions\": [\"指令名\"]}）")
    if with_card:
        lines.append(f"   看卡的格式與長相：synox-sdk run {with_card[0]} --pack <資料夾>")
    return lines


def private_check_lines(m) -> List[str]:
    """synox-sdk check 的私人輸出那幾行（ADR 0078；只看宣告，組合的規則在第 1 關，壞的已經在 blockers 裡）。"""
    if m.kind != "cli":
        return []
    from synox.packs import private_out
    names = [c["name"] for c in m.commands if private_out.is_private(c)]
    if not names:
        return []
    return ["🕶 私人輸出的指令：" + "、".join(names),
            "   輸出直接給本人、不給 AI、不留工作紀錄；只在隱私瀏覽模式（/private on，這台電腦的網頁或終端機）能用，"
            "其他時候 SYNOX 回「先開隱私瀏覽」、不執行。程式裡可以再用 synox_sdk.caller().private 自己檢查一次。"]


def glance_report(m, reply, say) -> int:
    """摘要卡的試跑結果：格式的問題（會被截斷的也列）＋🔔 面板那個分頁、側欄小標籤的文字預覽。
    回 0＝SYNOX 畫得出來、1＝畫不出來（卡片會寫「暫時讀不到」）。"""
    from synox.web.toolbar import icon_of
    found = pack_glance.problems(reply, [c["name"] for c in m.commands] if m.kind == "cli" else None,
                                 (m.web or {}).get("glance_actions") or [])
    card = pack_glance.normalize(reply)
    for line in found:
        say(f"⚠️ 摘要卡：{line}")
    if not found:
        say("✅ 摘要卡的格式沒問題（glance: 1）")
    say("SYNOX 會畫成（網頁上是一般的字，不是這種框；按鈕要列在 web.glance.actions、對到這個工具自己的指令、"
        "欄位對得上才會出現）：")
    for line in pack_glance.preview_lines(card, m.title or m.name, icon_of(m.title or m.name)):
        say("  " + line)
    return 0 if card["state"] == pack_glance.OK else 1


def check_glance_output(folder: str, m) -> int:
    """synox-sdk check --run-glance：跑一次摘要卡的指令（kind=cli），照 glance: 1 檢查。0＝沒問題、1＝有問題或跑不起來。"""
    route = (m.web or {}).get("glance") or ""
    target = (m.web.get("routes") or {}).get(route) if route else None
    if not target:
        print("❌ 這個工具沒有 kind=cli 的摘要卡（web.glance）可以跑。")
        return 1
    lines: List[str] = []

    class _Out:
        def write(self, text):
            lines.append(text)
            sys.stdout.write(text)
    code = run_command(folder, target, [], as_ai=False, out=_Out())
    bad = any(line.startswith("⚠️ 摘要卡") for line in "".join(lines).splitlines())
    return 1 if code != 0 or bad else 0


def glance_check_lines(m) -> List[str]:
    """synox-sdk check 的摘要卡那幾行（只看宣告；不執行工具）。"""
    route = (m.web or {}).get("glance") or ""
    if not route:
        return []
    target = (m.web.get("routes") or {}).get(route)
    how = f"由指令 {target} 回答（READ、沒有必填欄位）" if target else f'由 install 裡 pack.web_route("{route}", fn) 回答'
    lines = [f"🔔 摘要卡：web.glance = {route}，{how}。"]
    actions = (m.web or {}).get("glance_actions") or []
    lines.append(f"   卡片上可以按的指令：{'、'.join(actions)}" if actions else
                 "   卡片上沒有按鈕（要按鈕：web.glance 寫成 {\"route\": ..., \"actions\": [\"指令名\"]}）")
    if m.kind == "cli":
        lines.append(f"   看輸出的格式與長相：synox-sdk run {target or route} --pack <資料夾>"
                     "（或 synox-sdk check <資料夾> --run-glance）")
    else:
        lines.append("   kind=python 的摘要在 SYNOX 裡跑：裝起來之後〔放到面板〕、看 🔔 面板的那一頁；"
                     "格式可以先用 synox.packs.glance.problems(...) 檢查。")
    return lines


# ── 簽章：keygen、sign、verify（ADR 0028 §8） ─────────────────────────

def _stdin_tty() -> bool:
    from synox.packs import signing
    return signing.stdin_is_terminal()


def _new_passphrase(no_passphrase: bool) -> str:
    """keygen 的密語：環境變數 SYNOX_PACK_KEY_PASSWORD 有設就用它；沒設、在終端機上＝問兩次。空的要 --no-passphrase。"""
    from synox.packs import signing
    if no_passphrase:
        return ""
    if os.environ.get(signing.KEY_PASSWORD_ENV):
        return os.environ[signing.KEY_PASSWORD_ENV]
    if _stdin_tty():
        import getpass
        first = getpass.getpass("替私鑰設一個密語（打字時不會顯示）：")
        if first and getpass.getpass("再輸入一次密語：") != first:
            raise ValueError("兩次輸入的密語不一樣，沒有產生鑰匙。請再跑一次")
    else:
        first = os.environ.get(signing.KEY_PASSWORD_ENV, "")
    if not first:
        raise ValueError(f"私鑰一定要有密語（終端機上會問；腳本裡設環境變數 {signing.KEY_PASSWORD_ENV}）。"
                         "真的不要密語才加 --no-passphrase")
    return first


def _key_passphrase(path: str) -> Optional[str]:
    """sign 讀私鑰的密語：環境變數 SYNOX_PACK_KEY_PASSWORD（或 SYNOX_RELEASE_KEY_PASSWORD）；沒設又在終端機上＝問一次。"""
    from synox.packs import signing
    problem = signing.key_path_problem(path)            # 位置不對：先說，不要先問密語
    if problem:
        raise ValueError(problem)
    if not signing.key_needs_passphrase(path):
        return None
    for env in (signing.KEY_PASSWORD_ENV, signing.RELEASE_KEY_PASSWORD_ENV):
        if os.environ.get(env):
            return os.environ[env]
    if _stdin_tty():
        import getpass
        return getpass.getpass("私鑰的密語（打字時不會顯示）：") or None
    return None


def keygen(out_path: str, passphrase: str) -> dict:
    """產生新的 Ed25519 鑰匙：私鑰（PEM，有密語就加密）寫到 out_path（不能已經有檔、不能在 SYNOX／git 資料夾裡；
    權限 0600），回 {"public_key", "key_id", "path"}。"""
    import base64
    from cryptography.hazmat.primitives import serialization
    from synox.packs import signing
    out_path = os.path.abspath(out_path)
    problem = signing.key_path_problem(out_path)
    if problem:
        raise ValueError(problem)
    if os.path.exists(out_path):
        raise ValueError(f"{out_path} 已經有檔案了，不會蓋掉（換一個檔名，或先把舊的移走）")
    pem = signing.generate_private_key_pem(passphrase)
    key = serialization.load_pem_private_key(pem, password=passphrase.encode("utf-8") if passphrase else None)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    pub = signing.public_key_b64(key)
    return {"public_key": pub, "key_id": signing.key_id(base64.b64decode(pub)), "path": out_path}


def sign_pack(path: str, key_path: str, out: Optional[str] = None, passphrase: Optional[str] = None) -> dict:
    """.synoxpack 加上 pack.sig.json（原檔覆寫；out 另存）。回 {"path", "key_id", "status"}。"""
    from synox.packs import signing
    key = signing.load_private_key(key_path, passphrase)
    target = os.path.abspath(out or path)
    kid = signing.sign_zip(path, key, out=target)
    return {"path": target, "key_id": kid, "status": signing.verify_zip(target).status}


EXIT_VERIFY = {"official": 0, "author": 0, "none": 1, "invalid": 2}


def verify_lines(result) -> List[str]:
    """synox-sdk verify 印的字：標章（狀態）、原因、說明、key_id。"""
    lines = [f"{result.label}（{result.status}）", f"  {result.reason}"]
    if result.status != "invalid":
        lines.append(f"  {result.text}")
    else:
        lines.append("  SYNOX 不會裝這個檔：請重新打包、重新簽一次（synox-sdk zip → synox-sdk sign）")
    if result.key_id:
        lines.append(f"  key_id: {result.key_id}")
    if result.status == "none":
        lines.append("  要簽：synox-sdk sign <檔>.synoxpack --key <你的私鑰>.pem（還沒有鑰匙：synox-sdk keygen --out <路徑>）")
    return lines


# ── 命令列 ─────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(prog="synox-sdk", description="SYNOX pack 作者的工具：產生、檢查、試跑、打包")
    sub = parser.add_subparsers(dest="cmd")
    p = sub.add_parser("init", help="產生一個新的 pack 資料夾；--from tool.py＝從 @tool 函式產生 pack.json")
    p.add_argument("folder", nargs="?", default="", help="pack 資料夾（--from 時預設＝tool.py 所在的資料夾）")
    p.add_argument("--from", dest="source", default="", help="用 synox_sdk 的 @tool 寫的 Python 檔")
    p.add_argument("--kind", choices=KINDS, default="cli")
    p.add_argument("--name", required=True)
    p.add_argument("--title", default="")
    p.add_argument("--app", action="store_true", help="多一個完整的網頁畫面（工具服務；只給 --kind python）")
    p.add_argument("--panel", action="store_true", help="多一個工具頁的小面板 panel.html（預設不產生）")
    p.add_argument("--glance", action="store_true", help="多一個摘要卡（🔔 面板的工具分頁＋一顆帶輸入格的按鈕；web.glance）")
    p.add_argument("--schedule", action="store_true", help="pack.json 多一條排程範例（schedule；docs/sdk.md「排程與自動化」）")
    p = sub.add_parser("run", help="本機試跑一個指令（照 SYNOX 的代換與參數檢查，不用開 SYNOX）")
    p.add_argument("command")
    p.add_argument("args", nargs="*", help="跟在 Telegram 打的一樣：照位置填，或 key=value")
    p.add_argument("--pack", default=".", help="pack 資料夾（預設：現在的資料夾）")
    p.add_argument("--data", default="", help="當作 SYNOX data/ 的資料夾（預設：暫存資料夾）")
    p.add_argument("--typed", action="store_true", help="當作人自己打字（不跑 AI 呼叫才有的第 4 關檢查）")
    p.add_argument("--confirmed", action="store_true", help="工具要確認時當作按了 ✅（同一組參數帶 SYNOX_CONFIRMED=1 重跑）")
    p = sub.add_parser("check", help="跑 SYNOX 安裝時的宣告檢查與靜態掃描，印信任層級 T0／T1／T2；安裝一定會被擋時結束碼 2。"
                                     "--output／--exec：改成檢查一支程式的輸出合不合工具協定（L0–L3；docs/tool-protocol.md）")
    p.add_argument("folder", nargs="?", default="")
    p.add_argument("--run-glance", action="store_true",
                   help="另外執行一次摘要卡的指令（只給 kind=cli；會跑你的程式）並檢查輸出格式；格式不對結束碼 1")
    p.add_argument("--output", default="", metavar="檔", help="錄好的輸出（stdout＋stderr）：檢查合不合工具協定")
    p.add_argument("--exit-code", type=int, default=None, help="--output 那一次的結束碼")
    p.add_argument("--timeout", type=float, default=60.0, help="--exec 最多跑幾秒（預設 60）")
    p.add_argument("--exec", dest="exec_flag", action="store_true",
                   help="跑一次這支程式並檢查輸出；放最後，後面全部是要跑的程式：--exec -- python tool.py note --json")
    p = sub.add_parser("notify", help="丟一張紙條到這台電腦的 SYNOX 收件夾（純文字通知；SYNOX 那邊要先 inbox allow 這個名字）")
    p.add_argument("text")
    p.add_argument("--to", required=True, help="收件夾的名字（小寫英數字與 _ -）")
    p.add_argument("--level", choices=list(author.NOTE_LEVELS), default="info")
    p = sub.add_parser("zip", help="打成 dist/<name>-<version>.synoxpack")
    p.add_argument("folder")
    p.add_argument("--out", default="", help="輸出資料夾（預設 ./dist）")
    p = sub.add_parser("keygen", help="產生你自己的簽章鑰匙（私鑰用密語保護，放在專案資料夾以外）")
    p.add_argument("--out", required=True, help="私鑰檔要寫到哪（例如 D:\\keys\\my-pack-key.pem）")
    p.add_argument("--no-passphrase", action="store_true", help="不設密語（不建議）")
    p = sub.add_parser("sign", help="在 .synoxpack 裡加上簽章（先 zip 再 sign）")
    p.add_argument("file", help="synox-sdk zip 打好的 .synoxpack")
    p.add_argument("--key", required=True, help="synox-sdk keygen 產生的私鑰檔")
    p.add_argument("--out", default="", help="另存成這個檔（預設：覆寫原檔）")
    p = sub.add_parser("verify", help="看一個 .synoxpack 安裝時會顯示什麼標章（0＝有簽章、1＝沒有、2＝被改過）")
    p.add_argument("file")
    argv = list(sys.argv[1:] if argv is None else argv)
    exec_argv = None
    if argv[:1] == ["check"] and "--exec" in argv:        # --exec 後面整串是別的程式的參數，不給 argparse 看
        cut = argv.index("--exec")
        exec_argv, argv = argv[cut + 1:], argv[:cut + 1]
    args = parser.parse_args(argv)
    if args.cmd == "check":
        args.exec_argv = exec_argv
    try:
        if args.cmd == "init" and args.source:
            result = init_from(args.source, args.name, args.title, args.folder or None)
            print(f"✅ {result.folder}：寫了 {'、'.join(result.written)}")
            for note in result.notes:
                print(f"  {note}")
            return 0
        if args.cmd == "init":
            if not args.folder:
                print("❌ 要給資料夾（或用 --from tool.py）")
                return 2
            written = init_pack(args.folder, args.kind, args.name, args.title or args.name, app=args.app,
                                panel=args.panel, glance=args.glance, schedule=args.schedule)
            print(f"✅ 寫了 {len(written)} 個檔：{'、'.join(written) or '（都已經存在，沒動）'}")
            return 0
        if args.cmd == "check" and (args.output or args.exec_argv is not None):
            from synox.sdk import protocol
            return protocol.main_check(args)
        if args.cmd == "check" and not args.folder:
            print("❌ 要給 pack 資料夾，或 --output 檔／--exec -- <程式…>")
            return 2
        if args.cmd == "notify":
            if notify(args.text, to=args.to, level=args.level):
                print(f"📮 放進 {args.to} 的收件夾了（SYNOX 每 15 秒看一次；沒開著就等它開）")
                return 0
            print(f"❌ {args.to} 的收件夾還沒開：在 SYNOX 那台電腦跑 python -m synox inbox allow {args.to}")
            return 1
        if args.cmd == "check":
            check = Pack.load(args.folder)
            print(check.format())
            if not check.ok:
                return 2
            if args.run_glance:                      # 只有明講才執行（check 平常只看、不跑任何程式）
                return check_glance_output(args.folder, check.manifest)
            return 0
        if args.cmd == "run":
            return run_command(args.pack, args.command, args.args, data_dir=args.data or None, as_ai=not args.typed,
                               confirmed=args.confirmed)
        if args.cmd == "zip":
            path = zip_pack(args.folder, args.out or None)
            print(f"📦 {path}")
            print("  要簽章：synox-sdk sign " + path + " --key <你的私鑰>.pem")
            return 0
        if args.cmd == "keygen":
            info = keygen(args.out, _new_passphrase(args.no_passphrase))
            print(f"public_key: {info['public_key']}")
            print(f"key_id: {info['key_id']}")
            print(f"✅ 私鑰寫在 {info['path']}（離線保存；不要放進 git、雲端硬碟或聊天，也不要給別人）。")
            print(f"  下一步：synox-sdk sign <檔>.synoxpack --key {info['path']}")
            print("  （SYNOX 擁有者產生官方鑰匙時：把 public_key 那一行貼進 src/synox/packs/signing.py 的 "
                  "OFFICIAL_PACK_PUBLIC_KEYS）")
            return 0
        if args.cmd == "sign":
            from synox.packs import signing
            done = sign_pack(args.file, args.key, args.out or None, _key_passphrase(args.key))
            print(f"✅ 簽好了：{done['path']}（{signing.LABELS[done['status']]}）")
            print(f"key_id: {done['key_id']}")
            return 0
        if args.cmd == "verify":
            from synox.packs import signing
            try:
                result = signing.verify_zip(args.file)
            except ValueError as e:
                print(f"{signing.LABELS['invalid']}（檔案不對）")
                print(f"  {e}")
                return 2
            print("\n".join(verify_lines(result)))
            return EXIT_VERIFY.get(result.status, 2)
    except ValueError as e:
        print(f"❌ {e}")
        return 2
    parser.print_help()
    return 1
