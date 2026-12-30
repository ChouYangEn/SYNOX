# synox_sdk.py：SYNOX 工具 SDK 的單檔版（只用標準函式庫，可以直接複製進你的 repo）。
# 由 scripts/build_synox_sdk.py 從 src/synox/sdk/author.py 產生；要改請改正本再重產，不要直接改這個檔。
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChouYangEn and the SYNOX Team
"""
synox_sdk：寫一個 Python 函式，就是一個 SYNOX 工具（也是一個 MCP 工具）。只用標準函式庫、零相依。

    from synox_sdk import tool, serve

    @tool("WRITE")
    def add(amount: int, memo: str = ""):
        \"\"\"記一筆花費。\"\"\"
        return f"記了 {amount} 元"

    if __name__ == "__main__":
        serve()

- `@tool(effect, summary="", default=False, ai=True, confirm=False, scenario="")`：effect 一定要寫（READ／WRITE／DANGER）。
  scenario＝給 AI 的「什麼時候用」一句話（pack.json 的 commands[].ai.scenario，120 字內、一行；SDK 0.2.2 起）。
  參數的型別註記就是欄位：int→int、float→number、bool→bool、str→text、Path→path、Literal["a","b"]→choice；
  有預設值或 Optional[...] ＝選填。summary 沒寫就用 docstring 第一段；docstring 的 Args: 段落是欄位說明。
- `serve()`：同一組函式兩種殼。
      python tool.py add --amount=120 --memo=午餐 --json     → 最後一行印 SYNOX 的 JSON 信封（kind=cli pack 用這條）
      python tool.py --mcp                                 → MCP stdio server（JSON-RPC 2.0，給其他 AI 用戶端）
- 函式回什麼：字串＝給人看的那句話；dict／list／數字＝data；`Ok(message, data)` 兩個都給；
  `Ok(message, data, ai=…)`＝另給 AI 一份精簡的結構化結果（信封的 "ai"；人看到的照舊，SDK 0.2.4 起）；
  `raise ToolError(code, message)`＝失敗；`raise Confirm(summary)`（或 return）＝要確認（信封 needs_confirm）。
- `fail(code, reason, retry_after=…, remedy=…, scope=…, diag=…)`＝失敗信封 v1（穩定的類別碼、能不能重試、補救建議；
  SYNOX 用它決定要不要暫時把工具從 AI 的清單拿掉）。丟的是 `ToolFailure`（`ToolError` 的子類別，舊的 except 照樣接得到）。
  沒處理的例外＝`unclassified`。
- --mcp 模式的 Confirm：result 帶 structuredContent.needs_confirm；用戶端讓人確認後帶 _meta["synox/confirm_token"] 重叫。
- 確認來回：`if not confirmed(): raise Confirm("要刪 3 筆")`。SYNOX 出卡給人，按 ✅ 用同一組參數重跑一次，
  這一次 `confirmed()` 是 True（SYNOX 驗過一次性憑證才給 SYNOX_CONFIRMED=1；工具、AI、pack.json 都造不出來）。
  `Confirm(summary, token=…)` 的 token 會在重跑時原樣送回：`confirmed(token=…)` 可以順便核對「資料還是剛剛那份」。
- `secret(name)`：使用者在 SYNOX 工具頁「連接」填的值（pack.json 的 auth.fields；SYNOX 經環境變數給，不經 argv）。
- `context()`：這一次是誰在用：user_data_dir、tg_id、mode、pack_dir、pack_name、confirmed、confirm_token
  （SYNOX 經 SYNOX_* 環境變數給）。
- `report_status(state, message="", tag="")`：回報這個工具的狀態（ok／running／failed／idle），跟著這一次的信封送給 SYNOX
  （信封多一個 "status"；主控面板與常駐助理看得到；tag 讓 SYNOX 的連動規則分得出是哪一件事做完了）。`peer_status()`：別的任務／工具現在的狀態（只有 state 與時間）。
- `schedule(id, command, every=…, at=…)`／`on_event(id, command, task=…, tag=…)`：排程與事件觸發（pack.json 的
  "schedule"／"on" 的一條；SDK 0.2.6 起）。tool.py 裡寫 `SCHEDULE = [schedule(...)]`、`ON = [on_event(...)]`，
  `synox-sdk init --from tool.py` 就寫進 pack.json。這裡只做形狀的檢查；完整的規則在安裝時（`synox-sdk check`）。
- 跨程序的小幫手（ADR 0068、SYNOX 的 docs/tool-protocol.md；SDK 0.2.8 起；不用 @tool 也能用）：
  `progress(n, total=None, message="")`／`heartbeat()`＝印一行進度事件（一定 flush）；`cancelled()`＝SYNOX 要你停了嗎
  （progress／heartbeat 看到就丟 `Cancelled`）；`result(data, message)`／`failure(code, reason)`＝印最後一行結果信封、回結束碼；
  丟紙條到收件夾的 `notify()` 不在這個檔（它會寫檔，放進 pack 會讓第 2 關要求 filesystem 能力）：
  用 SYNOX 的 `synox.sdk.notify`、`synox-sdk notify --to <名字> "…"`，或照 docs/tool-protocol.md 自己寫兩步。
- 回傳檔案與圖片（ADR 0074；SDK 0.2.9 起）：pack.json 那個指令寫 `"files": true`（`@tool(..., files=True)`），
  `out_file("chart.png")` 回 SYNOX 這一次給的輸出資料夾裡可以寫的路徑；結果帶 `files=["chart.png"]`
  （`Ok(..., files=[...])`、`result(..., files=[...])`）。只收那個資料夾正下方、白名單類型（圖、PDF、文字、Office）的檔，
  SYNOX 檢查過才送給叫的人；檔案不交給 AI。
- 聊天裡的摘要卡（ADR 0077；SDK 0.2.10 起）：pack.json 那個指令寫 `"card": true`（`@tool(..., card=True)`），結果帶
  `card=card("lunch-2026-12-29", "午餐記了嗎？", lines=[...], buttons=[card_button("記 100", "lunch_log", amount=100)])`
  （`Ok(..., card=…)`、`result(..., card=…)`）。同一件事用同一個 key，SYNOX 就改那一張卡、不另發；按鈕只能是 pack.json
  `"cards": {"actions": [...]}` 列的你自己的指令；卡的內容不交給 AI。
- 私人輸出（ADR 0078；SDK 0.2.11 起）：pack.json 那個指令寫 `"private": true`（`@tool("READ", ..., private=True)`）＝輸出直接給本人、
  不交給 AI、不留工作紀錄，**只在隱私瀏覽模式**（擁有者在這台電腦的網頁或終端機打 `/private on`）才會被執行。只收 READ，
  不能跟 confirm／files／card 一起。程式裡可以用 `caller().private` 再檢查一次（SYNOX_CALLER_PRIVATE=1；舊版 SYNOX 沒給＝False）。

這個檔有兩份：`src/synox/sdk/author.py`（正本，`from synox.sdk import tool, serve`）與 `sdk/synox_sdk.py`
（`scripts/build_synox_sdk.py` 從正本產生，可以直接複製進你的 repo）。
"""

from __future__ import annotations

import inspect
import json
import math
import os
import re
import sys
import traceback
import types
import typing
import uuid
from contextlib import redirect_stdout
from pathlib import PurePath
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence

__all__ = ["tool", "serve", "secret", "context", "confirmed", "Context", "Caller", "caller", "require_human", "ToolError", "ToolFailure", "fail", "Confirm",
           "Ok", "SpecError", "tool_spec", "commands_for", "run_cli", "run_mcp", "registered", "report_status",
           "peer_status", "glance", "glance_item", "glance_action", "glance_input", "schedule", "on_event",
           "progress", "heartbeat", "cancelled", "Cancelled", "result", "failure", "inbox_root", "out_dir", "out_file", "card",
           "card_button"]

SDK_VERSION = "0.2.11"                 # SYNOX 給工具的介面合約的版本（pack.json 的 requires.sdk 對這個；docs/sdk.md「SDK 版本」）
SYNOX_REQUIRES = ">=0.2"               # 產生的 pack.json 的 requires.synox（SYNOX_* 環境變數、ai／confirm 從這版起）


def sdk_range(version: str = SDK_VERSION) -> str:
    """這一版 SDK 寫出來的工具該宣告的 requires.sdk：0.x 到下一個 MINOR 為止（>=0.2,<0.3），1.x 以後到下一個 MAJOR。"""
    major, minor = (int(x) for x in version.split(".")[:2])
    return f">={major}.{minor},<{major}.{minor + 1}" if major == 0 else f">={major}.{minor},<{major + 1}.0"


SDK_REQUIRES = sdk_range()             # 產生的 pack.json 的 requires.sdk
EFFECTS = ("READ", "WRITE", "DANGER")
RESERVED = ("python", "node", "pack_dir", "data_dir", "user_data_dir", "tg_id", "json", "mcp", "help")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
BOOL_TRUE = ("true", "yes", "y", "on", "1", "是", "對", "要", "開")
BOOL_FALSE = ("false", "no", "n", "off", "0", "否", "不", "不要", "關")
MCP_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MCP_CONFIRM_META = "synox/confirm_token"   # MCP tools/call 的 params._meta：用戶端（不是 AI）確認過才帶
CONFIRM_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,128}$")
STATUS_STATES = ("ok", "running", "failed", "idle")
STATUS_MESSAGE_MAX = 200
STATUS_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
EXIT_OK, EXIT_ERROR = 0, 1
# 失敗信封 v1（docs/tool-health.md）：穩定的類別碼；不在表上的一律 unclassified（SYNOX 那邊也一樣）
FAILURE_V = 1
FAILURE_CODES = ("bad_input", "not_found", "needs_config", "config_invalid", "auth_missing", "auth_expired",
                 "permission_denied", "rate_limited", "network_unreachable", "upstream_unavailable", "upstream_changed",
                 "dependency_missing", "dependency_outdated", "unsupported_platform", "resource_exhausted", "timeout",
                 "internal_bug", "unclassified")
FAILURE_SCOPES = ("input", "user", "tool", "pack", "environment")
REMEDY_KINDS = ("auto_fixable", "needs_update", "needs_config", "needs_owner", "none")
REMEDY_ID_RE = re.compile(r"^[a-z0-9_]{1,32}$")
REASON_MAX = 300
DIAG_VALUE_MAX = 200
DIAG_MAX_BYTES = 1024

_REGISTRY: List[Callable] = []
# @tool 的宣告掛在函式的 synox_tool_spec 屬性（synox.sdk 的 init --from 也從這裡讀，不管 tool.py import 的是哪一份 SDK）。
# 不用 fn.__dict__／vars()：SYNOX 第 2 關把它們算成 exec（放進 pack 的這支檔不用宣告任何能力）。
# 舊版 SDK 掛的是 __dict__["__synox_tool__"]（synox.sdk._legacy_spec 照樣認得）
_MCP_CONFIRM: Optional[str] = None     # MCP tools/call 進行中：_meta 帶的確認 token（"" ＝沒確認）；None＝不在 MCP 呼叫裡
_STATUS: Optional[dict] = None         # 這一次呼叫裡 report_status() 給的（印信封時帶出去）


# ── 結果與錯誤 ──────────────────────────────────────────────────────────

class ToolError(Exception):
    """失敗：`raise ToolError("not_found", "找不到這筆")` → {"ok": false, "error": …, "code": …}，結束碼 1。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = str(code), str(message)


class ToolFailure(ToolError):
    """失敗信封 v1（`fail()` 丟的）：ToolError 多一個 failure 物件。`except ToolError` 照樣接得到。"""

    def __init__(self, code: str, reason: str, *, retry_after: Optional[float] = None, remedy: Any = None,
                 scope: Optional[str] = None, diag: Optional[dict] = None):
        code = str(code or "").strip().lower()
        given = code
        code = code if code in FAILURE_CODES else "unclassified"
        super().__init__(code, _clip(" ".join(str(reason or "").split()), REASON_MAX))
        block: Dict[str, Any] = {"v": FAILURE_V}
        if scope is not None:
            if scope not in FAILURE_SCOPES:
                raise ValueError(f"fail: scope 只能是 {'、'.join(FAILURE_SCOPES)}（收到 {scope!r}）")
            block["scope"] = scope
        if retry_after is not None:
            if isinstance(retry_after, bool) or not isinstance(retry_after, (int, float)) or retry_after <= 0:
                raise ValueError("fail: retry_after 要是正的秒數")
            block["retry"] = {"ok": True, "after_s": int(retry_after)}
        if remedy is not None:
            block["remedy"] = _remedy(remedy)
        extra = dict(diag or {})
        if given and given != code:
            extra.setdefault("code", given)              # 作者寫了表上沒有的碼：留在 diag，類別碼用 unclassified
        if extra:
            block["diag"] = _diag(extra)
        self.failure = block


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _remedy(remedy: Any) -> dict:
    """remedy：種類字串（"needs_update"），或 {"kind", "id", "summary"}。summary 是給人看的一句話，不要放指令（SYNOX 會整段換掉）。"""
    if isinstance(remedy, str):
        remedy = {"kind": remedy}
    if not isinstance(remedy, dict):
        raise ValueError("fail: remedy 要是種類字串或 {kind, id, summary}")
    kind = remedy.get("kind", "none")
    if kind not in REMEDY_KINDS:
        raise ValueError(f"fail: remedy.kind 只能是 {'、'.join(REMEDY_KINDS)}（收到 {kind!r}）")
    out = {"kind": kind}
    rid = remedy.get("id")
    if rid is not None:
        if not isinstance(rid, str) or not REMEDY_ID_RE.match(rid):
            raise ValueError("fail: remedy.id 只能用小寫英數字與 _（32 字內）")
        out["id"] = rid
    if remedy.get("summary"):
        out["summary"] = _clip(" ".join(str(remedy["summary"]).split()), DIAG_VALUE_MAX)
    return out


def _diag(diag: dict) -> dict:
    """diag：只給擁有者與 log 看（SYNOX 不放進 AI 的提示）；每個值最多 200 字、整包最多 1 KB，超過的鍵丟掉。"""
    out: Dict[str, str] = {}
    for key, value in diag.items():
        item = _clip(" ".join(str(value).split()), DIAG_VALUE_MAX)
        trial = dict(out)
        trial[str(key)[:32]] = item
        if len(json.dumps(trial, ensure_ascii=False).encode("utf-8")) > DIAG_MAX_BYTES:
            continue
        out = trial
    return out


def fail(code: str, reason: str, *, retry_after: Optional[float] = None, remedy: Any = None,
         scope: Optional[str] = None, diag: Optional[dict] = None):
    """工具失敗：丟 ToolFailure → 印 v1 信封、結束碼 1（MCP 模式：isError，信封放在 structuredContent）。

        fail("upstream_changed", "資料來源的回傳格式變了，解析不出價格。",
             remedy={"kind": "needs_update", "id": "upgrade", "summary": "要換成 1.3.0 以上的版本。"},
             diag={"tool_version": "1.2.0", "upstream": "KeyError: 'price'"})

    code：穩定的類別碼（FAILURE_CODES；不在表上＝unclassified）。reason：給人看的原因（300 字內，不要放密碼）。
    retry_after：幾秒後可以再試。remedy：補救的種類（REMEDY_KINDS）或 {kind, id, summary}——只是建議，SYNOX 不會照著執行。
    scope：input（參數錯）｜user（只跟這個人有關，例如他的憑證）｜tool｜pack｜environment；沒寫＝SYNOX 依類別碼補。
    diag：給擁有者與 log 的細節（例如 tool_version、upstream），不會給 AI。"""
    raise ToolFailure(code, reason, retry_after=retry_after, remedy=remedy, scope=scope, diag=diag)


class Confirm(Exception):
    """要人確認才做：`if not confirmed(): raise Confirm("要刪 3 筆")`（或 return）→ needs_confirm 信封。
    SYNOX 出核准卡（why＝summary）給下令的人；按 ✅ 用同一組參數重跑，這一次 confirmed() 是 True；按 ❌ 或過期就不跑。
    token：重跑時 SYNOX 原樣送回（SYNOX_CONFIRM_TOKEN），例如放「要刪的那 3 筆」的雜湊，重跑時用 confirmed(token=…) 核對。
    只收英數字與 . _ : -（128 字內）；其他的 SYNOX 當作沒給。沒給＝隨機一個。"""

    def __init__(self, summary: str, token: str = ""):
        super().__init__(summary)
        self.summary, self.token = str(summary), str(token or uuid.uuid4().hex)


class Ok:
    """同時給一句話與資料：`return Ok("共 3 筆", {"count": 3})`。
    ai＝只給 AI 的那一份（SDK 0.2.4 起）：`Ok("共 3 筆", rows, ai={"count": 3, "ids": [...]})`。SYNOX 經 AI 呼叫時
    交回 AI 的是 message＋這份 JSON（沒給就用 data；太長 SYNOX 會結構化地截，結果仍是合法 JSON）；人看到的照舊。"""

    def __init__(self, message: str = "", data: Any = None, ai: Any = None, files: Optional[Sequence[Any]] = None,
                 card: Optional[dict] = None):
        self.message, self.data, self.ai = str(message or ""), data, ai
        self.files = list(files) if files else None      # 要回傳的檔（out_file 寫的；SDK 0.2.9 起）
        self.card = card                                 # 聊天裡的摘要卡（card()；SDK 0.2.10 起）


class SpecError(ValueError):
    """@tool 的宣告不合（沒寫 effect、不支援的型別、名字不對…）。"""


def ok_envelope(data: Any = None, message: str = "", ai: Any = None, files: Optional[Sequence[Any]] = None,
                card: Optional[dict] = None) -> dict:
    out: Dict[str, Any] = {"ok": True}
    if message:
        out["message"] = str(message)
    if data is not None:
        out["data"] = data
    if ai is not None:
        out["ai"] = ai                                  # 只給 AI 的結構化結果（舊版 SYNOX 不認得，直接忽略）
    if files:
        out["files"] = [_file_entry(f) for f in files]  # 要回傳的檔（ADR 0074；舊版 SYNOX 不認得，直接忽略）
    if card is not None:
        out["card"] = card                              # 聊天裡的摘要卡（ADR 0077；舊版 SYNOX 不認得，直接忽略）
    return out


def error_envelope(code: str, message: str, failure: Optional[dict] = None) -> dict:
    out = {"ok": False, "error": str(message), "code": str(code)}
    if failure is not None:
        out["failure"] = dict(failure)                  # 失敗信封 v1（舊版 SYNOX 不認得，直接忽略）
    return out


def confirm_envelope(summary: str, token: str) -> dict:
    return {"ok": True, "needs_confirm": True, "summary": str(summary), "confirm_token": str(token),
            "message": f"{summary}\n（要確認才會做）"}


# ── 摘要卡（pack.json "web": {"glance": {"route": "today", "actions": [...]}}；SYNOX 的 ADR 0060）────
# SYNOX 網頁 🔔 面板裡你的工具那一頁畫你的摘要：你只給資料，SYNOX 自己畫（純文字、沒有連結）、自己再截一次。
# 按鈕＝使用者自己下你這個工具的指令（要列在 pack.json 的 web.glance.actions）；SYNOX 驗過權限、欄位、第 4 關才送。
# 上限跟 SYNOX 的 packs/glance.py 一樣；這裡先截、先擋，免得你以為放得下。規格表在 SYNOX 的 docs/sdk.md「摘要卡」。

GLANCE_V = 1
GLANCE_LIMITS = {"title": 40, "text": 80, "sub": 120, "badge": 12, "empty": 80, "more": 80, "label": 12,
                 "chip": 8, "placeholder": 40, "option": 20}
GLANCE_MAX_ITEMS = 8
GLANCE_MAX_CARD_ACTIONS = 3
GLANCE_MAX_ITEM_ACTIONS = 2
GLANCE_MAX_ACTIONS = GLANCE_MAX_ITEM_ACTIONS      # 舊名字（每一項的按鈕）
GLANCE_MAX_ARGS = 4
GLANCE_MAX_INPUTS = 2
GLANCE_INPUT_KINDS = ("text", "number", "choice", "date", "time")
GLANCE_MAX_TEXT = 200
GLANCE_MAX_OPTIONS = 6


def _glance_text(value: Any, key: str) -> str:
    text = " ".join(str(value or "").split())
    return _clip(text, GLANCE_LIMITS[key])


def glance_input(field: str, kind: str = "text", *, label: str = "", placeholder: str = "", maxlen: int = GLANCE_MAX_TEXT,
                 min: Optional[float] = None, max: Optional[float] = None, step: Optional[float] = None,
                 options: Sequence[str] = ()) -> dict:
    """按鈕旁邊要人填的一格（一顆按鈕最多 2 格）。field＝那個指令的欄位名；kind：
    text（一行字，maxlen ≤ 200）、number（min／max／step，不收負數）、choice（options 1–6 個）、date（2026-12-08）、time（08:30）。
    SYNOX 會照這裡的規則、再照那個欄位自己的檢查驗一次（網頁送來的不信）。"""
    if not NAME_RE.match(str(field)):
        raise ValueError(f"glance_input: field 要是那個指令的欄位名（小寫英數字、_），不是 {field!r}")
    if kind not in GLANCE_INPUT_KINDS:
        raise ValueError(f"glance_input: kind 只能是 {'、'.join(GLANCE_INPUT_KINDS)}")
    out: Dict[str, Any] = {"field": str(field), "kind": kind}
    if label:
        out["label"] = _glance_text(label, "label")
    if placeholder:
        out["placeholder"] = _glance_text(placeholder, "placeholder")
    if kind == "text":
        if isinstance(maxlen, bool) or not isinstance(maxlen, int) or not 1 <= maxlen <= GLANCE_MAX_TEXT:
            raise ValueError(f"glance_input: maxlen 要是 1–{GLANCE_MAX_TEXT} 的整數")
        out["maxlen"] = maxlen
    elif kind == "number":
        for key, value in (("min", min), ("max", max), ("step", step)):
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or (key == "step" and value <= 0):
                raise ValueError(f"glance_input: {key} 要是不是負的數字（step 要大於 0）")
            out[key] = value
        if min is not None and max is not None and min > max:
            raise ValueError("glance_input: min 不能比 max 大")
    elif kind == "choice":
        opts = [str(o) for o in options]
        if not 1 <= len(opts) <= GLANCE_MAX_OPTIONS or len(set(opts)) != len(opts) or \
                any(not o or o != _glance_text(o, "option") for o in opts):
            raise ValueError(f"glance_input: options 要 1–{GLANCE_MAX_OPTIONS} 個不重複的選項，"
                             f"每個 {GLANCE_LIMITS['option']} 字內、前後沒有空白")
        out["options"] = opts
    return out


def glance_action(label: str, command: str, *, input: Any = None, **args: Any) -> dict:
    """卡片上的一顆按鈕：按了＝使用者自己下你這個工具的 command（只能是你自己的、列在 pack.json web.glance.actions 的指令）。
    args 是固定的欄位值（key=value，SYNOX 記在伺服器，網頁改不了）；input 是要人填的格子（glance_input，一格或最多兩格的清單）。
    DANGER 或 confirm 的指令 SYNOX 會先跳確認框；工具自己回 needs_confirm 也照樣出確認卡。"""
    if not NAME_RE.match(str(command)):
        raise ValueError(f"glance_action: command 要是你這個工具自己的指令名（小寫英數字、_），不是 {command!r}")
    if len(args) > GLANCE_MAX_ARGS:
        raise ValueError(f"glance_action: args 最多 {GLANCE_MAX_ARGS} 個")
    out_args = {}
    for k, v in args.items():
        value = ("true" if v else "false") if isinstance(v, bool) else str(v)
        if not value or len(value) > 100 or value != " ".join(value.split()) or value.startswith(("/", "-")):
            raise ValueError(f"glance_action: {k} 的值要 1–100 字、沒有換行、不能以 / 或 - 開頭")
        out_args[k] = value
    out: Dict[str, Any] = {"label": _glance_text(label, "label"), "command": str(command)}
    if not out["label"]:
        raise ValueError("glance_action: label 不能是空的")
    if out_args:
        out["args"] = out_args
    if input is not None:
        inputs = list(input) if isinstance(input, (list, tuple)) else [input]
        if len(inputs) > GLANCE_MAX_INPUTS:
            raise ValueError(f"glance_action: input 最多 {GLANCE_MAX_INPUTS} 格")
        fields = [i.get("field") for i in inputs if isinstance(i, dict)]
        if len(fields) != len(inputs) or len(set(fields)) != len(fields) or set(fields) & set(out_args):
            raise ValueError("glance_action: input 要用 glance_input 做，欄位不重複、也不能跟 args 重複")
        out["input"] = inputs[0] if len(inputs) == 1 else inputs
    return out


def glance_item(text: str, *, sub: str = "", badge: str = "", actions: Sequence[dict] = ()) -> dict:
    """一項（一行字＋小字＋標籤＋最多 2 顆按鈕）。text 不能是空的。"""
    shown = _glance_text(text, "text")
    if not shown:
        raise ValueError("glance_item: text 不能是空的")
    item: Dict[str, Any] = {"text": shown}
    if sub:
        item["sub"] = _glance_text(sub, "sub")
    if badge:
        item["badge"] = _glance_text(badge, "badge")
    if actions:
        if len(actions) > GLANCE_MAX_ITEM_ACTIONS:
            raise ValueError(f"glance_item: actions 最多 {GLANCE_MAX_ITEM_ACTIONS} 顆")
        item["actions"] = list(actions)
    return item


def glance(items: Sequence[dict] = (), *, title: str = "", badge: str = "", actions: Sequence[dict] = (),
           empty: str = "", more: str = "") -> dict:
    """摘要卡的內容（格式 glance: 1）。badge＝分頁與側欄小標籤上的短字（8 字內，例如「3」「今天 420」）；
    actions＝卡片上的按鈕（最多 3 顆，例如打卡、記一筆）。超過 8 項只留前 8 項，more 沒寫就補「還有 N 項」。
    直接 return 它（@tool 會包成信封，SYNOX 兩種都認），或 print(json.dumps(...))。"""
    items = list(items)
    extra = len(items) - GLANCE_MAX_ITEMS
    out: Dict[str, Any] = {"glance": GLANCE_V, "items": items[:GLANCE_MAX_ITEMS]}
    if title:
        out["title"] = _glance_text(title, "title")
    if badge:
        out["badge"] = _glance_text(badge, "chip")
    if actions:
        if len(actions) > GLANCE_MAX_CARD_ACTIONS:
            raise ValueError(f"glance: actions 最多 {GLANCE_MAX_CARD_ACTIONS} 顆")
        out["actions"] = list(actions)
    if empty:
        out["empty"] = _glance_text(empty, "empty")
    if more:
        out["more"] = _glance_text(more, "more")
    elif extra > 0:
        out["more"] = f"還有 {extra} 項"
    return out


# ── @tool ──────────────────────────────────────────────────────────────

def tool(effect: Any = None, summary: str = "", *, default: bool = False, ai: bool = True, confirm: bool = False,
         name: str = "", scenario: str = "", files: bool = False, card: bool = False, private: bool = False):
    """把函式登記成工具。`@tool("READ")`、`@tool("WRITE", "記一筆")`；也可以 `@tool`（但 init 會因為沒寫 effect 拒絕）。
    default＝打 /<群組> 就是它；ai=False＝不給 AI（也不在 MCP 列出）；confirm=True＝AI 要呼叫時先送確認卡給人按。
    scenario＝給 AI 看的使用情境（一句話，例如「使用者說『記一下…』時」）：寫進 pack.json 的 commands[].ai.scenario，
    SYNOX 給 AI 的工具說明就變成「用途。情境：…」（EasyTool 式的精簡說明）；沒寫＝照舊。
    files=True＝這個指令會回傳檔案（pack.json 的 commands[].files；SYNOX 才給輸出資料夾，見 out_file；SDK 0.2.9 起）。
    private=True＝私人輸出（pack.json 的 commands[].private；ADR 0078；SDK 0.2.11 起）：輸出直接給本人、不給 AI，
    只在隱私瀏覽模式能用；只收 READ、不能跟 confirm／files／card 一起。"""
    if callable(effect) and not isinstance(effect, str):
        register = tool()
        return register(effect)

    def wrap(fn: Callable) -> Callable:
        spec = {"name": name or fn.__name__, "effect": effect, "summary": summary, "default": bool(default),
                "ai": bool(ai), "confirm": bool(confirm), "scenario": scenario, "files": bool(files), "card": bool(card),
                "private": bool(private)}
        fn.synox_tool_spec = spec
        if fn not in _REGISTRY:
            _REGISTRY.append(fn)
        return fn
    return wrap


# ── 排程與事件觸發（pack.json 的 "schedule"／"on"；SDK 0.2.6 起，docs/sdk.md「排程與自動化」）────────────

AUTOMATION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
AUTOMATION_MODES = ("now", "pending")


def _automation_common(id: str, command: str, args: Optional[dict], title: str, mode: str) -> dict:
    if not isinstance(id, str) or not AUTOMATION_ID_RE.match(id):
        raise SpecError(f"id {id!r}：小寫英數字、_、-（24 字內）")
    if not isinstance(command, str) or not NAME_RE.match(command):
        raise SpecError(f"{id}：command 要是這個工具自己的指令名")
    if mode not in AUTOMATION_MODES:
        raise SpecError(f"{id}：mode 只能是 now 或 pending")
    out: Dict[str, Any] = {"id": id, "command": command}
    if args:
        if not isinstance(args, dict):
            raise SpecError(f"{id}：args 要是 {{欄位: 值}}")
        out["args"] = dict(args)
    if title:
        out["title"] = str(title)
    if mode != "now":
        out["mode"] = mode
    return out


def schedule(id: str, command: str, *, every: str, at: str = "", args: Optional[dict] = None, title: str = "",
             jitter_min: int = 0, mode: str = "now") -> dict:
    """pack.json "schedule" 的一條（時間觸發）。every：day｜weekday｜weekend｜mon…sun（要配 at="HH:MM"）、
    "N min"（N ≥ 15）、"N h"（1～168；不配 at）。mode="pending"＝到點不跑，排進「等你處理」等人按。
    到點時以擁有者的身分、經 SYNOX 的權限判斷跑；要確認卡的指令一律變成「等你處理」。"""
    out = _automation_common(id, command, args, title, mode)
    if not isinstance(every, str) or not every.strip():
        raise SpecError(f"{id}：every 要寫（day、weekday、weekend、mon…sun、\"30 min\"、\"6 h\"）")
    out["every"] = every.strip()
    if at:
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", at):
            raise SpecError(f"{id}：at 要是 HH:MM（24 小時制）")
        out["at"] = at
    if jitter_min:
        if isinstance(jitter_min, bool) or not isinstance(jitter_min, int) or not 0 <= jitter_min <= 30:
            raise SpecError(f"{id}：jitter_min 要是 0～30 的整數")
        out["jitter_min"] = jitter_min
    return out


def on_event(id: str, command: str, *, task: str, state: Any = "ok", tag: Optional[str] = None,
             from_state: Any = None, args: Optional[dict] = None, title: str = "", mode: str = "now",
             emits: Optional[Sequence[str]] = None, cooldown_s: Optional[int] = None,
             max_per_hour: Optional[int] = None) -> dict:
    """pack.json "on" 的一條（事件觸發，SYNOX 的連動規則）：任務 task（例如 "pack.diary"、"system.heartbeat"）
    變成 state（可加 tag、from_state）→ 跑這個工具自己的 command。emits＝這個指令跑完可能回報的標籤
    （report_status 的 tag）；聽自己的任務時一定要寫，SYNOX 登記時才看得出不會繞回自己。"""
    out = _automation_common(id, command, args, title, mode)
    if not isinstance(task, str) or not task:
        raise SpecError(f"{id}：task 要是任務 id（例如 pack.diary）")
    when: Dict[str, Any] = {"task": task}
    if state != "ok":
        when["state"] = state
    if tag is not None:
        if not STATUS_TAG_RE.match(str(tag)):
            raise SpecError(f"{id}：tag 要是小寫英數字與 . _ -（32 字內）")
        when["tag"] = tag
    if from_state is not None:
        when["from"] = from_state
    out["when"] = when
    if emits is not None:
        bad = [t for t in emits if not isinstance(t, str) or not STATUS_TAG_RE.match(t)]
        if bad:
            raise SpecError(f"{id}：emits 的 {bad[0]!r} 要是標籤（小寫英數字與 . _ -）")
        out["emits"] = list(emits)
    if cooldown_s is not None:
        out["cooldown_s"] = cooldown_s
    if max_per_hour is not None:
        out["max_per_hour"] = max_per_hour
    return out


def registered() -> List[Callable]:
    """這個程序裡用 @tool 登記過的函式（照定義的順序）。"""
    return list(_REGISTRY)


def _raw_spec(fn: Callable) -> Optional[dict]:
    try:
        spec = getattr(fn, "synox_tool_spec", None)
    except Exception:                    # 有些物件的屬性一讀就丟錯
        return None
    return spec if isinstance(spec, dict) and "effect" in spec else None


def _doc_parts(fn: Callable):
    """docstring → (第一段, {參數名: 說明})。認得 `Args:`／`參數：` 段落裡的 `name: 說明`、`name (型別): 說明`。"""
    doc = inspect.getdoc(fn) or ""
    paragraphs = re.split(r"\n\s*\n", doc.strip()) if doc.strip() else []
    first = ""
    if paragraphs and not re.match(r"^(Args|Arguments|Parameters|參數)\s*[:：]", paragraphs[0]):
        first = " ".join(line.strip() for line in paragraphs[0].splitlines())
    asks: Dict[str, str] = {}
    in_args = False
    for line in doc.splitlines():
        if re.match(r"^\s*(Args|Arguments|Parameters|參數)\s*[:：]\s*$", line):
            in_args = True
            continue
        if in_args:
            m = re.match(r"^\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\([^)]*\))?\s*[:：]\s*(.+)$", line)
            if m:
                asks[m.group(1)] = m.group(2).strip()
            elif line.strip() and not line.startswith((" ", "\t")):
                in_args = False
    return first, asks


def _unwrap(annotation):
    """型別註記 → (型別, 是否 Optional, Annotated 的說明)。"""
    ask = ""
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        args = typing.get_args(annotation)
        annotation = args[0]
        ask = next((str(a) for a in args[1:] if isinstance(a, str)), "")
        origin = typing.get_origin(annotation)
    optional = False
    union_type = getattr(types, "UnionType", None)   # Python 3.10+ 的 X | None
    if origin is typing.Union or (union_type is not None and origin is union_type):
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        optional = len(args) < len(typing.get_args(annotation))
        if len(args) != 1:
            raise SpecError(f"不支援 {annotation}（Union 只能是 Optional[某一種]）")
        annotation = args[0]
    return annotation, optional, ask


def _kind_of(annotation, where: str):
    """型別 → (kind, choices)。"""
    if annotation is inspect.Parameter.empty or annotation is str or annotation is Any:
        return "text", None
    if annotation is bool:
        return "bool", None
    if annotation is int:
        return "int", None
    if annotation is float:
        return "number", None
    if isinstance(annotation, type) and issubclass(annotation, PurePath):
        return "path", None
    if typing.get_origin(annotation) is typing.Literal:
        values = typing.get_args(annotation)
        if not values or not all(isinstance(v, (str, int)) and not isinstance(v, bool) for v in values):
            raise SpecError(f"{where}：Literal 只能放字串或整數")
        return "choice", list(values)
    raise SpecError(f"{where}：不支援的型別 {annotation!r}（可以用 str、int、float、bool、Path、Literal[...]、Optional[...]）")


def tool_spec(fn: Callable) -> dict:
    """一個 @tool 函式的完整宣告：{name, effect, summary, default, ai, confirm, fields: [...]}。不合丟 SpecError。"""
    raw = _raw_spec(fn)
    if raw is None:
        raise SpecError(f"{_name_of(fn)} 沒有用 @tool 登記")
    name = raw["name"]
    if not NAME_RE.match(name):
        raise SpecError(f"工具名 {name!r} 只能用小寫英數字、_（英文字母開頭，32 字內）")
    effect = str(raw["effect"] or "").strip().upper()
    if not raw["effect"]:
        raise SpecError(f"{name}：@tool 一定要寫 effect（READ 只看、WRITE 會改東西、DANGER 刪除或花錢），例如 @tool(\"READ\")")
    if effect not in EFFECTS:
        raise SpecError(f"{name}：effect 只能是 READ、WRITE 或 DANGER（寫的是 {raw['effect']!r}）")
    first, asks = _doc_parts(fn)
    summary = (raw["summary"] or first).strip()
    if not summary:
        raise SpecError(f"{name}：要有說明（@tool 的 summary，或函式的 docstring）")
    try:
        hints = typing.get_type_hints(fn, include_extras=True)
    except Exception as e:
        raise SpecError(f"{name}：型別註記看不懂（{e}）")
    fields = []
    for p in inspect.signature(fn).parameters.values():
        where = f"{name} 的參數 {p.name}"
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            raise SpecError(f"{where}：不能用 *args／**kwargs（每個參數都要有名字）")
        if not NAME_RE.match(p.name):
            raise SpecError(f"{where}：參數名只能用小寫英數字、_")
        if p.name in RESERVED:
            raise SpecError(f"{where}：這個名字保留給 SYNOX（{'、'.join(RESERVED)}），換一個")
        annotation, optional, ask = _unwrap(hints.get(p.name, inspect.Parameter.empty))
        kind, choices = _kind_of(annotation, where)
        field = {"name": p.name, "ask": asks.get(p.name) or ask or p.name, "kind": kind,
                 "required": p.default is inspect.Parameter.empty and not optional}
        if choices is not None:
            field["choices"] = choices
        # 參數的預設值（字串、數字、布林）寫進 pack.json 的 default：網頁工具頁的表單看得到，沒填時 SYNOX 也照它送
        if p.default is not inspect.Parameter.empty and p.default is not None and p.default != "" and \
                type(p.default) in (str, int, float, bool):
            field["default"] = p.default
        field["_type"] = annotation
        fields.append(field)
    return {"name": name, "effect": effect, "summary": summary, "default": raw["default"], "ai": raw["ai"],
            "confirm": raw["confirm"], "scenario": _scenario_of(raw, name), "files": bool(raw.get("files")),
            "card": bool(raw.get("card")), "private": _private_of(raw, name, effect),
            "fields": fields, "fn": fn}


SCENARIO_MAX = 120


def _private_of(raw: dict, name: str, effect) -> bool:
    """@tool(private=True)（ADR 0078）：只收 READ、不能跟 confirm／files／card 一起（SYNOX 第 1 關一樣擋）。"""
    if not raw.get("private"):
        return False
    if str(effect or "").upper() != "READ":
        raise SpecError(f"{name}：private=True 只能用在 READ 的工具（私人輸出是「看」）")
    bad = [k for k in ("confirm", "files", "card") if raw.get(k)]
    if bad:
        raise SpecError(f"{name}：private=True 不能再寫 {'、'.join(bad)}")
    return True


def _scenario_of(raw: dict, name: str) -> str:
    """@tool 的 scenario：沒寫＝""；要是一行、120 字內的字串（安裝時 SYNOX 第 1 關還會再查網址與像指令的字）。"""
    value = raw.get("scenario") or ""
    if not isinstance(value, str):
        raise SpecError(f"{name}：scenario 要是字串（一句話說什麼時候用）")
    value = value.strip()
    if len(value) > SCENARIO_MAX or any(ch in value for ch in "\r\n"):
        raise SpecError(f"{name}：scenario 要是一行、{SCENARIO_MAX} 字內")
    return value


def _name_of(fn) -> str:
    try:
        return str(fn.__name__)
    except AttributeError:
        return repr(fn)


def specs_for(tools: Optional[Sequence[Callable]] = None) -> List[dict]:
    """全部工具的宣告；有任何一個不合，把全部問題一起丟 SpecError。"""
    tools = list(_REGISTRY if tools is None else tools)
    out, problems, seen, defaults = [], [], set(), 0
    for fn in tools:
        try:
            spec = tool_spec(fn)
        except SpecError as e:
            problems.append(str(e))
            continue
        if spec["name"] in seen:
            problems.append(f"工具名 {spec['name']} 重複了")
        seen.add(spec["name"])
        defaults += 1 if spec["default"] else 0
        out.append(spec)
    if defaults > 1:
        problems.append("default=True 只能有一個（打 /<群組> 就是它）")
    if not tools:
        problems.append("沒有找到任何 @tool 函式")
    if problems:
        raise SpecError("\n".join(problems))
    return out


def commands_for(tools: Optional[Sequence[Callable]] = None) -> List[dict]:
    """pack.json 的 cli.commands：argv 一律 [指令名, --欄位={欄位}…]（SYNOX 只代換一段、沒填的選填整段拿掉）。"""
    out = []
    for spec in specs_for(tools):
        fields = []
        for f in spec["fields"]:
            item = {"name": f["name"], "ask": f["ask"]}
            if f["kind"] != "text":
                item["kind"] = f["kind"]
            if f.get("choices") is not None:
                item["choices"] = [str(c) for c in f["choices"]]
            if f["required"]:
                item["required"] = True
            if "default" in f:
                item["default"] = f["default"]
            fields.append(item)
        cmd: Dict[str, Any] = {"name": spec["name"], "effect": spec["effect"], "summary": spec["summary"],
                               "argv": [spec["name"]] + [f"--{f['name']}={{{f['name']}}}" for f in spec["fields"]]}
        if spec["default"]:
            cmd["default"] = True
        if not spec["ai"]:
            cmd["ai"] = False
        elif spec.get("scenario"):
            cmd["ai"] = {"scenario": spec["scenario"]}
        if spec["confirm"]:
            cmd["confirm"] = True
        if spec.get("files"):
            cmd["files"] = True
        if spec.get("card"):
            cmd["card"] = True
        if spec.get("private"):
            cmd["private"] = True
        if fields:
            cmd["fields"] = fields
        out.append(cmd)
    return out


# ── 值的轉換 ───────────────────────────────────────────────────────────

def _coerce(field: dict, value: Any) -> Any:
    """字串（命令列）或 JSON 值（MCP）→ 函式要的型別。不合丟 ToolError("bad_value", …)。"""
    kind, ask = field["kind"], field["ask"]

    def bad(text: str):
        return ToolError("bad_value", f"{ask}{text}")

    if kind == "bool":
        if isinstance(value, bool):
            return value
        v = str(value).strip().lower()
        if v in BOOL_TRUE:
            return True
        if v in BOOL_FALSE:
            return False
        raise bad("要是 是／否（true／false）")
    if kind == "int":
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        try:
            return int(str(value).strip().replace(",", ""))
        except ValueError:
            raise bad("要是整數（例如 3）")
    if kind == "number":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        try:
            n = float(str(value).strip().replace(",", ""))
        except ValueError:
            raise bad("要是數字（例如 12.5）")
        if n != n or n in (float("inf"), float("-inf")):
            raise bad("要是數字（例如 12.5）")
        return n
    if kind == "choice":
        for c in field["choices"]:
            if str(c).lower() == str(value).strip().lower():
                return c
        raise bad("只能是 " + "／".join(str(c) for c in field["choices"]))
    if not isinstance(value, str):
        raise bad("要是文字")
    if kind == "path":
        make_path = field["_type"]
        return make_path(value)
    return value


def _call(spec: dict, values: Dict[str, Any]):
    """檢查必填、轉型、呼叫。回 (信封, 結束碼)。這一次有 report_status() 的話，信封多一個 "status"。"""
    global _STATUS
    _STATUS = None
    envelope, code = _call_inner(spec, values)
    if _STATUS is not None:
        envelope["status"] = dict(_STATUS)
        _STATUS = None
    return envelope, code


def _call_inner(spec: dict, values: Dict[str, Any]):
    fields = {f["name"]: f for f in spec["fields"]}
    unknown = [k for k in values if k not in fields]
    try:
        if unknown:
            raise ToolError("usage", f"{spec['name']} 不認得 {'、'.join(unknown)}（只收 {'、'.join(fields) or '（沒有參數）'}）")
        kwargs = {}
        for name, f in fields.items():
            if name in values and values[name] is not None and values[name] != "":
                kwargs[name] = _coerce(f, values[name])
        missing = [f["ask"] for n, f in fields.items() if f["required"] and n not in kwargs]
        if missing:
            raise ToolError("usage", f"{spec['name']} 少了：{'、'.join(missing)}")
        fn = spec["fn"]
        result = fn(**kwargs)
    except ToolError as e:
        return error_envelope(e.code, e.message, getattr(e, "failure", None)), EXIT_ERROR
    except Confirm as c:
        return confirm_envelope(c.summary, c.token), EXIT_OK
    except Exception as e:                                  # 工具自己的錯：沒分類（unclassified），細節印到 stderr
        traceback.print_exc(file=sys.stderr)
        return error_envelope("unclassified", _clip(f"{type(e).__name__}: {e}", REASON_MAX),
                              {"v": FAILURE_V, "diag": {"exception": type(e).__name__}}), EXIT_ERROR
    if isinstance(result, Confirm):
        return confirm_envelope(result.summary, result.token), EXIT_OK
    if isinstance(result, Ok):
        return ok_envelope(result.data, result.message, result.ai, getattr(result, "files", None),
                           getattr(result, "card", None)), EXIT_OK
    if isinstance(result, str):
        return ok_envelope(None, result), EXIT_OK
    return ok_envelope(result), EXIT_OK


def _dumps(obj: Any, **kw) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str, **kw)


# ── 殼 1：子指令＋--json ───────────────────────────────────────────────

def _parse_cli(spec: dict, args: Sequence[str]) -> Dict[str, Any]:
    """--k=v、--k v、--旗標（bool＝true）、照順序的位置參數。"""
    fields = [f["name"] for f in spec["fields"]]
    kinds = {f["name"]: f["kind"] for f in spec["fields"]}
    values: Dict[str, Any] = {}
    rest: List[str] = []
    i = 0
    while i < len(args):
        token = args[i]
        if token.startswith("--") and len(token) > 2:
            key, eq, value = token[2:].partition("=")
            key = key.replace("-", "_")
            if not eq:
                if kinds.get(key) == "bool":
                    value = "true"
                elif i + 1 < len(args):
                    i += 1
                    value = args[i]
                else:
                    raise ToolError("usage", f"--{key} 後面要有值")
            values[key] = value
        else:
            rest.append(token)
        i += 1
    for name in fields:
        if not rest:
            break
        if name not in values:
            values[name] = rest.pop(0)
    if rest:
        raise ToolError("usage", f"多了參數：{' '.join(rest)}")
    return values


def _usage(specs: List[dict]) -> str:
    lines = ["用法：<指令> [--欄位=值 …] [--json]　｜　--mcp（MCP stdio server）", ""]
    for s in specs:
        params = " ".join((f"--{f['name']}=<{f['ask']}>" if f["required"] else f"[--{f['name']}=…]")
                          for f in s["fields"])
        lines.append(f"  {s['name']} {params}".rstrip() + f"\n      {s['summary']}")
    return "\n".join(lines)


def run_cli(argv: Sequence[str], out=None, tools: Optional[Sequence[Callable]] = None) -> int:
    """命令列殼：`<指令> [參數] [--json]`。有 --json 印一行 JSON 信封（SYNOX 讀最後一行）；沒有就印給人看的字。"""
    out = out or sys.stdout
    argv = list(argv)
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    try:
        specs = specs_for(tools)
    except SpecError as e:
        return _print(out, error_envelope("spec", str(e)), as_json, EXIT_ERROR)
    by_name = {s["name"]: s for s in specs}
    if not argv or argv[0] in ("-h", "--help", "help"):
        if as_json:
            return _print(out, ok_envelope({"commands": [s["name"] for s in specs]}, _usage(specs)), True, EXIT_OK)
        out.write(_usage(specs) + "\n")
        return EXIT_OK
    spec = by_name.get(argv[0].replace("-", "_"))
    if spec is None:
        return _print(out, error_envelope("usage", f"沒有 {argv[0]} 這個指令（有：{'、'.join(by_name)}）"),
                      as_json, EXIT_ERROR)
    try:
        values = _parse_cli(spec, argv[1:])
    except ToolError as e:
        return _print(out, error_envelope(e.code, e.message), as_json, EXIT_ERROR)
    envelope, code = _call(spec, values)
    return _print(out, envelope, as_json, code)


def _print(out, envelope: dict, as_json: bool, code: int) -> int:
    if as_json:
        out.write(_dumps(envelope) + "\n")
    elif not envelope.get("ok"):
        out.write(f"❌ {envelope.get('error')}\n")
    else:
        text = envelope.get("message") or ""
        if envelope.get("data") is not None:
            text = (text + "\n" if text else "") + _dumps(envelope["data"], indent=2)
        out.write((text or "完成") + "\n")
    out.flush()
    return code


# ── 殼 2：MCP stdio server ─────────────────────────────────────────────

_JSON_TYPES = {"text": "string", "path": "string", "int": "integer", "number": "number", "bool": "boolean"}


def input_schema(spec: dict) -> dict:
    """型別註記 → MCP 的 inputSchema（JSON Schema）。"""
    props = {}
    for f in spec["fields"]:
        if f["kind"] == "choice":
            values = f["choices"]
            prop: Dict[str, Any] = {"enum": values,
                                    "type": "integer" if all(isinstance(v, int) for v in values) else "string"}
        else:
            prop = {"type": _JSON_TYPES[f["kind"]]}
        if f["ask"] != f["name"]:
            prop["description"] = f["ask"]
        props[f["name"]] = prop
    schema: Dict[str, Any] = {"type": "object", "properties": props, "additionalProperties": False}
    required = [f["name"] for f in spec["fields"] if f["required"]]
    if required:
        schema["required"] = required
    return schema


def _mcp_text(envelope: dict) -> str:
    if not envelope.get("ok"):
        return str(envelope.get("error") or "失敗")
    if envelope.get("needs_confirm"):
        return (f"還沒做：要使用者確認才會做：{envelope.get('summary')}\n"
                "（請把這句話給使用者看；要等用戶端確認後帶 _meta 的 synox/confirm_token 重新呼叫，AI 不能自己確認）")
    parts = [envelope["message"]] if envelope.get("message") else []
    if envelope.get("data") is not None:
        parts.append(_dumps(envelope["data"]))
    return "\n".join(parts) or "完成"


def _mcp_failure(envelope: dict) -> dict:
    """MCP 的 isError 結果的 structuredContent：同一個失敗信封，但不帶 diag（別的 MCP 用戶端可能把它整個給 AI；
    diag 改印到 stderr＝server 自己的 log）。"""
    out = {k: v for k, v in envelope.items() if k in ("ok", "error", "code", "failure")}
    block = out.get("failure")
    if isinstance(block, dict) and "diag" in block:
        sys.stderr.write("diag " + _dumps(block["diag"]) + "\n")
        out["failure"] = {k: v for k, v in block.items() if k != "diag"}
    return out


def _mcp_handle(msg: Any, specs: Dict[str, dict], info: dict) -> Optional[dict]:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    method, params, has_id = msg["method"], msg.get("params") or {}, "id" in msg
    if not has_id:                                        # 通知（notifications/initialized…）不回
        return None

    def result(value: dict) -> dict:
        return {"jsonrpc": "2.0", "id": msg["id"], "result": value}

    def error(code: int, text: str) -> dict:
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": code, "message": text}}

    if not isinstance(params, dict):
        return error(-32602, "params 要是物件")
    if method == "initialize":
        asked = params.get("protocolVersion")
        return result({"protocolVersion": asked if asked in MCP_PROTOCOLS else MCP_PROTOCOLS[0],
                       "capabilities": {"tools": {"listChanged": False}}, "serverInfo": info})
    if method == "ping":
        return result({})
    if method == "tools/list":
        return result({"tools": [{"name": s["name"], "description": s["summary"], "inputSchema": input_schema(s)}
                                 for s in specs.values()]})
    if method == "tools/call":
        spec = specs.get(params.get("name"))
        if spec is None:
            return error(-32602, f"Unknown tool: {params.get('name')}")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return error(-32602, "arguments 要是物件")
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        token = meta.get(MCP_CONFIRM_META)
        global _MCP_CONFIRM
        _MCP_CONFIRM = token if isinstance(token, str) and CONFIRM_TOKEN_RE.fullmatch(token) else ""   # MCP 模式不看環境變數
        try:
            with redirect_stdout(sys.stderr):              # 工具自己 print 的字不能混進 JSON-RPC 的 stdout
                envelope, _code = _call(spec, args)
        finally:
            _MCP_CONFIRM = None
        reply = {"content": [{"type": "text", "text": _mcp_text(envelope)}], "isError": not envelope.get("ok")}
        if not envelope.get("ok"):
            reply["structuredContent"] = _mcp_failure(envelope)
        if envelope.get("needs_confirm"):
            reply["structuredContent"] = {"needs_confirm": True, "summary": envelope.get("summary", ""),
                                          "confirm_token": envelope.get("confirm_token", "")}
        return result(reply)
    return error(-32601, f"Method not found: {method}")


def run_mcp(stdin=None, stdout=None, tools: Optional[Sequence[Callable]] = None, name: str = "",
            version: str = "") -> int:
    """MCP stdio server：一行一個 JSON-RPC 2.0 訊息。只做 initialize、ping、tools/list、tools/call。
    ai=False 的工具不列出、不能呼叫。effect 不由這裡講（SYNOX 的 kind=mcp pack 由 pack.json 的 mcp.effects 決定）。
    工具回 Confirm：result 的 isError=false、content 一句「還沒做：要使用者確認…」、structuredContent=
    {needs_confirm, summary, confirm_token}。用戶端讓人確認後，同一組 arguments 再呼叫一次並帶
    params._meta["synox/confirm_token"]＝那個 token，這一次 confirmed() 才是 True。MCP 模式不看 SYNOX_CONFIRMED
    環境變數（server 是長駐的，環境變數不是「這一次」）；AI 只決定 arguments、碰不到 _meta。"""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    specs = {s["name"]: s for s in specs_for(tools) if s["ai"]}
    info = {"name": name or "synox-tool", "version": version or SDK_VERSION}
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply: Optional[dict] = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = _mcp_handle(msg, specs, info)
        if reply is not None:
            stdout.write(_dumps(reply) + "\n")
            stdout.flush()
    return EXIT_OK


def _reconfigure_utf8() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def serve(argv: Optional[Sequence[str]] = None, *, name: str = "", version: str = "") -> None:
    """`if __name__ == "__main__": serve()`。有 --mcp 跑 MCP stdio server，不然跑命令列殼；結束程式。"""
    _reconfigure_utf8()
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--mcp" in argv:
        server = name or os.path.splitext(os.path.basename(sys.argv[0] or "tool"))[0]
        sys.exit(run_mcp(name=server, version=version))
    sys.exit(run_cli(argv))


# ── secret、context ────────────────────────────────────────────────────

def _env(name: str) -> str:
    return os.environ.get(name, "")


def secret(name: str) -> Optional[str]:
    """pack.json auth.fields 的值（使用者在 SYNOX 工具頁「連接」填的）。name 可以是欄位名（"api_key"）或環境變數名。
    SYNOX 叫工具時把值放進 auth.fields[].env 那個環境變數，並在 SYNOX_SECRET_ENV 給「欄位名=環境變數名」對照。
    沒填回 None。不要印出來、不要放進回覆。"""
    mapping = {}
    for pair in _env("SYNOX_SECRET_ENV").split(","):
        key, eq, env = pair.partition("=")
        if eq and key.strip():
            mapping[key.strip()] = env.strip()
    for candidate in (mapping.get(name), name, name.upper()):
        if candidate:
            value = _env(candidate)
            if value:
                return value
    return None


class Context:
    """這一次是誰在用（SYNOX 經環境變數給；不是從 SYNOX 叫的就都是空的，`synox-sdk run` 會模擬）。

    user_data_dir：這個人的資料夾（伺服器版每人一個；個人版是 SYNOX 的 data/）。自己的檔放 <user_data_dir>/<pack_name>/。
    tg_id：下令的人的 Telegram id（字串）。mode：personal｜server。pack_dir：pack 資料夾。
    confirmed：這一次是人按過 ✅ 的重跑（見 confirmed()）。confirm_token：那時工具自己給的 Confirm token（沒確認＝空）。"""

    def __init__(self, user_data_dir: str, tg_id: str, mode: str, pack_dir: str, pack_name: str,
                 confirmed: bool = False, confirm_token: str = ""):
        self.user_data_dir, self.tg_id, self.mode = user_data_dir, tg_id, mode
        self.pack_dir, self.pack_name = pack_dir, pack_name
        self.confirmed, self.confirm_token = bool(confirmed), confirm_token if confirmed else ""

    @property
    def inside_synox(self) -> bool:
        return bool(self.mode)

    def __repr__(self) -> str:
        return (f"Context(user_data_dir={self.user_data_dir!r}, tg_id={self.tg_id!r}, mode={self.mode!r}, "
                f"pack_dir={self.pack_dir!r}, pack_name={self.pack_name!r}, confirmed={self.confirmed!r})")


def _confirm_state():
    """(是否已確認, 工具的 token)。命令列殼：SYNOX 驗過才給的 SYNOX_CONFIRMED=1＋SYNOX_CONFIRM_TOKEN；
    MCP 殼：這一次 tools/call 的 _meta（環境變數不算）。"""
    if _MCP_CONFIRM is not None:
        return bool(_MCP_CONFIRM), _MCP_CONFIRM
    if _env("SYNOX_CONFIRMED") != "1":
        return False, ""
    return True, _env("SYNOX_CONFIRM_TOKEN")


def confirmed(token: str = "") -> bool:
    """這一次是不是人按過 ✅ 的重跑。token 有給＝還要是當初 Confirm(…, token=…) 給的那個（資料變了就不算）。

        @tool("DANGER")
        def purge(days: int):
            rows = old_rows(days)
            key = digest(rows)
            if not confirmed(key):
                raise Confirm(f"要刪 {len(rows)} 筆", token=key)
            delete(rows)

    「已確認」是 SYNOX 驗過一次性憑證（綁 pack／指令／參數／人、數分鐘過期、用一次）才放進環境變數的，
    重跑的參數跟第一次一樣，沒有 AI 能塞的 --yes。不是從 SYNOX 叫的（自己在終端機跑）一律 False，
    除非你自己設了 SYNOX_CONFIRMED=1（`synox-sdk run … --confirmed` 就是這樣模擬按 ✅）。"""
    ok, given = _confirm_state()
    if not ok:
        return False
    return not token or given == str(token)


def context() -> Context:
    ok, given = _confirm_state()
    return Context(_env("SYNOX_USER_DATA_DIR"), _env("SYNOX_TG_ID"), _env("SYNOX_MODE"), _env("SYNOX_PACK_DIR"),
                   _env("SYNOX_PACK_NAME"), ok, given)


# ── 誰叫的（ADR 0025 §2；SDK 0.2.3 起）──────────────────────────────────

HUMAN_CALLERS = ("telegram", "discord", "web", "console")
NOT_HUMAN = "這個動作要你本人在 Telegram 或 SYNOX 網頁做"
LOCAL_CALLERS = ("web", "console")      # 只有這兩種可能是「這台電腦送來的」


class _CallerTuple(NamedTuple):
    kind: str          # telegram／discord／web／console／remote／ai／schedule／system／unknown
    human: bool


class Caller(_CallerTuple):
    """(kind, human) 這個二元組照舊（`== ("web", True)`、`kind, human = caller()` 都照舊能用）；
    `.local` 是另外掛的屬性：這台電腦送來的（SYNOX_CALLER_LOCAL=1）；舊版 SYNOX 沒給＝False。
    `.private`：這一次是在隱私瀏覽模式裡叫的（SYNOX_CALLER_PRIVATE=1，ADR 0078；SDK 0.2.11 起）；舊版沒給＝False。"""

    def __new__(cls, kind: str, human: bool, local: bool = False, private: bool = False):
        self = super().__new__(cls, kind, human)
        self._local = bool(local)
        self._private = bool(private)
        return self

    @property
    def local(self) -> bool:
        return bool(getattr(self, "_local", False))

    @property
    def private(self) -> bool:
        return bool(getattr(self, "_private", False))

    def __repr__(self) -> str:
        return f"Caller(kind={self.kind!r}, human={self.human!r}, local={self.local!r}, private={self.private!r})"


def caller() -> Caller:
    """這一次是誰叫的（SYNOX 給的環境變數 SYNOX_CALLER；舊版 SYNOX 沒給＝unknown）。看得到、改不了；
    「自己再檢查一次」用，真正的邊界是 SYNOX 的 callers 宣告（pack.json）。
    local：是不是這台電腦送來的（環境變數 SYNOX_CALLER_LOCAL 是 "1"，而且 kind 是 web 或 console）——
    終端機，或這台電腦的瀏覽器；經對外網址、反向代理、中繼、手機入口的網頁都不算。沒給或看不懂＝False。"""
    kind = _env("SYNOX_CALLER") or "unknown"
    local = _env("SYNOX_CALLER_LOCAL") == "1" and kind in LOCAL_CALLERS
    private = _env("SYNOX_CALLER_PRIVATE") == "1"            # 隱私瀏覽模式裡叫的（ADR 0078）
    return Caller(kind, kind in HUMAN_CALLERS, local, private)


def require_human() -> None:
    """不是人（AI、排程、手機入口、背景工作、不明）→ 丟 ToolError("not_human", …)：使用者看到「❌ 這個動作要你本人…」。"""
    if not caller().human:
        raise ToolError("not_human", NOT_HUMAN)


# ── 狀態回報（SYNOX 的 runtime：主控面板、常駐助理、別的工具看得到）──────────────

def report_status(state: str, message: str = "", tag: str = "") -> None:
    """回報這個工具現在的狀態，跟著這一次的回覆（JSON 信封的 "status"）送給 SYNOX：

        @tool("READ")
        def sync():
            try:
                n = pull()
            except IOError as e:
                report_status("failed", f"同步失敗：{e}")
                raise ToolError("sync", "同步失敗")
            report_status("ok", f"同步了 {n} 筆")
            return f"同步了 {n} 筆"

    state：ok｜running｜failed｜idle（其他的丟 ValueError）。message 最多 200 字（SYNOX 會再遮掉像密鑰的片段），
    不要放個人資料或密碼——主控面板會顯示、常駐助理會讀。同一次呼叫裡叫好幾次＝最後一次算。
    舊版 SYNOX 不認得 "status"，直接忽略（不會出錯）。--mcp 模式這一版不送。
    tag：選填的短標籤（小寫英數字與 . _ -，32 字內，例如 "diary-image"），SYNOX 的連動規則可以只聽某個標籤
    （「這件事做完了 → 馬上做下一件」）；格式不對丟 ValueError。"""
    global _STATUS
    if state not in STATUS_STATES:
        raise ValueError(f"report_status: state 只能是 {'、'.join(STATUS_STATES)}（收到 {state!r}）")
    if tag and not STATUS_TAG_RE.match(str(tag)):
        raise ValueError(f"report_status: tag 只能用小寫英數字與 . _ -，32 字內（收到 {tag!r}）")
    _STATUS = {"state": state, "message": str(message or "")[:STATUS_MESSAGE_MAX]}
    if tag:
        _STATUS["tag"] = str(tag)


def peer_status(task_id: str = "") -> Dict[str, Any]:
    """別的任務／工具現在的狀態（SYNOX 叫你時放在 SYNOX_PEER_STATUS）：{"pack.weather": {"state": "failed", "at": "<ISO>"}, …}。
    只有狀態與時間，沒有訊息（別的工具的訊息可能有個人資料）。task_id 有給＝只回那一個（沒有＝{}）。
    不是從 SYNOX 叫的、或 SYNOX 太舊＝{}。"""
    try:
        data = json.loads(_env("SYNOX_PEER_STATUS") or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    peers = {str(k): v for k, v in data.items() if isinstance(v, dict)}
    if task_id:
        found = peers.get(task_id)
        return dict(found) if isinstance(found, dict) else {}
    return peers


# ── 跨程序：進度、心跳、取消、結果、收件夾的紙條（ADR 0068；SYNOX 的 docs/tool-protocol.md；SDK 0.2.8 起）────────
# 一條規則：最後一個不是事件的 JSON 行是結果；跑得久就先印進度行（印完 flush）；想主動找 SYNOX 就丟一張紙條到收件夾。
# 三件都可以不做。進度行與紙條只會被顯示成純文字、只會讓「多久沒動靜」重新計時，永遠不會讓 SYNOX 做任何事。
# 這幾個函式不需要 @tool／serve()：任何 Python 腳本都能 import 來用（或照 docs/tool-protocol.md 的格式自己印）。
# 這個檔會被複製進 pack、過第 2 關的靜態掃描：這裡只放不寫檔的東西（寫紙條的 notify() 在 synox/sdk/notes.py）。

EVENT_KEY = "synox"                     # 事件行的鍵；結果信封不要有這個鍵（保留給事件）
EVENT_PROGRESS, EVENT_HEARTBEAT = "progress", "heartbeat"
EVENT_LINE_MAX = 4096                   # 一行事件最多幾個字元（SYNOX 超過的整行忽略）
EVENT_MESSAGE_MAX = 200                 # message 給人看的長度上限（SYNOX 會再截、拿掉控制字元）
CANCEL_ENV = "SYNOX_CANCEL_FILE"        # SYNOX 給的取消檔路徑：這個檔出現＝請你收尾、結束（沒給＝SYNOX 不會禮貌地叫停，只會整棵收掉）
INBOX_ENV = "SYNOX_INBOX_DIR"           # 收件夾根目錄（沒給＝這台電腦的預設位置，inbox_root()）
INBOX_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
INBOX_FILE_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,79}\.json$")
INBOX_NEW, INBOX_TMP = "new", "tmp"
NOTE_V = 1
NOTE_TEXT_MAX = 500                     # 紙條的字最多幾個（SYNOX 也截）
NOTE_BYTES_MAX = 16 * 1024              # 一張紙條的檔最多幾個位元組（超過 SYNOX 整張丟掉）
NOTE_LEVELS = ("info", "warn")


class Cancelled(ToolError):
    """SYNOX 要你停（取消檔出現了）：progress()／heartbeat() 丟這個。在 @tool 裡沒接＝失敗信封 code "cancelled"。
    要自己收尾就 `except Cancelled:` 清一清再 raise。"""

    def __init__(self, message: str = "SYNOX 要這個工作停下來"):
        super().__init__("cancelled", message)


def cancelled() -> bool:
    """SYNOX 要你停了嗎（環境變數 SYNOX_CANCEL_FILE 指的檔存在）。沒從 SYNOX 叫、或這版 SYNOX 沒給＝永遠 False。"""
    path = _env(CANCEL_ENV)
    return bool(path) and os.path.exists(path)


def _event_number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"progress: {what} 要是 0 以上的數字（收到 {value!r}）")
    return value


def _emit_event(event: dict, out=None) -> None:
    if _MCP_CONFIRM is not None:                    # MCP 模式：stdout 是 JSON-RPC，不印事件行
        return
    out = out or sys.stdout
    out.write(_dumps(event, separators=(",", ":")) + "\n")
    out.flush()                                     # 一定 flush：stdout 導到檔案時是區塊緩衝，不 flush SYNOX 看不到


def progress(n: float, total: Optional[float] = None, message: str = "", *, out=None) -> None:
    """印一行進度事件 {"synox": "progress", "progress": n, "total": total, "message": "…"}（欄位名照 MCP 的 progress）。
    n 要一次比一次大（一樣或倒退的 SYNOX 不算有進度）；total、message 選填；message 只給人看（200 字內、不給 AI）。
    指令要在 pack.json 宣告成長工作（commands[].events: true）SYNOX 才會看。印完檢查取消檔：要停就丟 Cancelled。"""
    event: Dict[str, Any] = {EVENT_KEY: EVENT_PROGRESS, "progress": _event_number(n, "n")}
    if total is not None:
        event["total"] = _event_number(total, "total")
    text = " ".join(str(message or "").split())
    if text:
        event["message"] = _clip(text, EVENT_MESSAGE_MAX)
    _emit_event(event, out)
    if cancelled():
        raise Cancelled()


def heartbeat(*, out=None) -> None:
    """印一行 {"synox": "heartbeat"}＝「還活著」（沒有進度可說時用；SYNOX 自己加的，MCP 沒有這種訊息）。
    印完檢查取消檔：要停就丟 Cancelled。"""
    _emit_event({EVENT_KEY: EVENT_HEARTBEAT}, out)
    if cancelled():
        raise Cancelled()


def result(data: Any = None, message: str = "", *, ai: Any = None, files: Optional[Sequence[Any]] = None,
           card: Optional[dict] = None, out=None) -> int:
    """印最後一行成功的結果信封、回結束碼 0：`sys.exit(result({"n": 3}, "做好了"))`。不用 @tool 的腳本用這個。
    files＝要回傳的檔（out_file 寫好的檔名或路徑；SDK 0.2.9 起）；card＝聊天裡的摘要卡（card()；SDK 0.2.10 起）。"""
    out = out or sys.stdout
    out.write(_dumps(ok_envelope(data, message, ai, files, card)) + "\n")
    out.flush()
    return EXIT_OK


def failure(code: str, reason: str, *, retry_after: Optional[float] = None, remedy: Any = None,
            scope: Optional[str] = None, diag: Optional[dict] = None, out=None) -> int:
    """印最後一行失敗信封 v1、回結束碼 1：`sys.exit(failure("not_found", "找不到這個檔"))`。參數同 fail()。"""
    e = ToolFailure(code, reason, retry_after=retry_after, remedy=remedy, scope=scope, diag=diag)
    out = out or sys.stdout
    out.write(_dumps(error_envelope(e.code, e.message, e.failure)) + "\n")
    out.flush()
    return EXIT_ERROR


def inbox_root() -> str:
    """這台電腦的 SYNOX 收件夾根目錄：環境變數 SYNOX_INBOX_DIR；沒給＝Windows %LOCALAPPDATA%\\SYNOX\\inbox、
    macOS ~/Library/Application Support/SYNOX/inbox、其他 $XDG_STATE_HOME（或 ~/.local/state）/synox/inbox。"""
    given = _env(INBOX_ENV)
    if given:
        return os.path.abspath(given)
    home = os.path.expanduser("~")
    if os.name == "nt":
        base = _env("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        return os.path.join(base, "SYNOX", "inbox")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support", "SYNOX", "inbox")
    base = _env("XDG_STATE_HOME") or os.path.join(home, ".local", "state")
    return os.path.join(base, "synox", "inbox")


# ── 回傳檔案與圖片（ADR 0074；SYNOX 的 docs/sdk.md「回傳檔案」；SDK 0.2.9 起）────────────────────────────

OUT_ENV = "SYNOX_OUT_DIR"               # SYNOX 這一次給的輸出資料夾（指令沒宣告 "files": true＝空）
OUT_NAME_MAX = 100
OUT_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".txt", ".md", ".csv", ".json", ".xlsx", ".docx",
             ".pptx")                   # 跟 SYNOX 的 packs/outfiles.TYPES 同一份（SYNOX 還會看內容對不對得上）
OUT_CAPTION_MAX = 200


def out_dir() -> str:
    """SYNOX 這一次給的輸出資料夾（環境變數 SYNOX_OUT_DIR）；沒給＝""（指令沒宣告 files，或不是從 SYNOX 叫的）。"""
    return _env(OUT_ENV)


def _out_name_problem(name: Any) -> str:
    if not isinstance(name, str) or not name or len(name) > OUT_NAME_MAX:
        return f"檔名要是 1–{OUT_NAME_MAX} 字的字串"
    if name != name.strip() or name.startswith(".") or name.endswith(".") or ".." in name:
        return "檔名不能用 . 開頭或結尾、不能有 ..、前後不能有空白"
    if any(ch in '\\/:*?"<>|' or ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return "檔名不能有路徑或控制字元（給一個檔名就好，不是路徑）"
    if os.path.splitext(name)[1].lower() not in OUT_TYPES:
        return f"只收 {'、'.join(OUT_TYPES)} 的檔"
    return ""


def out_file(name: str) -> str:
    """要回傳的檔該寫在哪：`path = out_file("chart.png")`，寫好之後結果帶 `files=["chart.png"]`。
    名字只能是一段檔名、副檔名在白名單（OUT_TYPES）。沒有輸出資料夾（pack.json 那個指令沒寫 "files": true、
    或不是從 SYNOX 叫的）丟 ToolError("no_out_dir")。這裡只算路徑、不寫檔。"""
    problem = _out_name_problem(name)
    if problem:
        raise ToolError("bad_value", f"out_file({name!r})：{problem}")
    folder = out_dir()
    if not folder:
        raise ToolError("no_out_dir", "SYNOX 沒有給輸出資料夾：pack.json 那個指令要寫 \"files\": true（@tool(..., files=True)），"
                                      "而且要從 SYNOX 叫")
    return os.path.join(folder, name)


def _file_entry(item: Any) -> Any:
    """files 的一項：檔名、out_file 回的路徑，或 {"name": …, "caption": …}。路徑只留檔名（結果裡不放本機路徑）。"""
    if isinstance(item, dict):
        out = dict(item)
        if isinstance(out.get("name"), str):
            out["name"] = os.path.basename(out["name"])
        if "caption" in out:
            out["caption"] = _clip(" ".join(str(out["caption"] or "").split()), OUT_CAPTION_MAX)
        return out
    if isinstance(item, PurePath):
        item = str(item)
    return os.path.basename(item) if isinstance(item, str) else item


# ── 聊天裡的摘要卡（ADR 0077；SYNOX 的 docs/sdk.md「摘要卡（聊天）」；SDK 0.2.10 起）────────────────────────
# 一事一卡：同一件事（你取的 key）SYNOX 只留一張卡，之後回同一個 key 就改那一張。按鈕＝使用者自己下你這個工具的指令
# （要列在 pack.json 的 "cards": {"actions": [...]}；那個指令的必填欄位都要在 args 裡）。上限跟 SYNOX 的 packs/cards.py 一樣。

CARD_V = 1
CARD_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
CARD_LIMITS = {"title": 40, "line": 80, "label": 16}
CARD_MAX_LINES = 6
CARD_MAX_BUTTONS = 4
CARD_MAX_ARGS = 4


def _card_text(value: Any, key: str) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= CARD_LIMITS[key] else text[:CARD_LIMITS[key] - 1].rstrip() + "…"


def card_button(label: str, command: str, **args: Any) -> dict:
    """卡上的一顆按鈕：按了＝使用者自己下你這個工具的 command（列在 pack.json cards.actions 的）；args 是固定的欄位值。"""
    if not isinstance(command, str) or not re.match(r"^[a-z][a-z0-9_]{0,31}$", command):
        raise ValueError(f"card_button: command 要是你這個工具自己的指令名（小寫英數字、_），不是 {command!r}")
    if len(args) > CARD_MAX_ARGS:
        raise ValueError(f"card_button: args 最多 {CARD_MAX_ARGS} 個")
    fixed: Dict[str, str] = {}
    for k, v in args.items():
        v = ("true" if v else "false") if isinstance(v, bool) else str(v)
        if not v or len(v) > 100 or v != v.strip() or "\n" in v or v.startswith(("/", "-")):
            raise ValueError(f"card_button: {k} 的值要 1–100 字、沒有換行、不能以 / 或 - 開頭")
        fixed[k] = v
    shown = _card_text(label, "label")
    if not shown:
        raise ValueError("card_button: label 不能是空的")
    out: Dict[str, Any] = {"label": shown, "command": command}
    if fixed:
        out["args"] = fixed
    return out


def card(key: str, title: str = "", *, lines: Sequence[str] = (), buttons: Sequence[dict] = (), done: bool = False) -> dict:
    """一張摘要卡（格式 card: 1），放進 Ok(..., card=…) 或 result(..., card=…)。key＝這是哪一件事（同一件事同一個 key）；
    done=True＝這件事結束了（SYNOX 把卡上的按鈕拿掉）。"""
    if not isinstance(key, str) or not CARD_KEY_RE.match(key):
        raise ValueError("card: key 要是 1–64 字的英數字、. _ : -（例如 lunch-2026-12-29）")
    shown = [t for t in (_card_text(x, "line") for x in lines) if t]
    if len(shown) > CARD_MAX_LINES:
        raise ValueError(f"card: lines 最多 {CARD_MAX_LINES} 行")
    if len(buttons) > CARD_MAX_BUTTONS:
        raise ValueError(f"card: buttons 最多 {CARD_MAX_BUTTONS} 顆")
    head = _card_text(title, "title")
    if not head and not shown:
        raise ValueError("card: title 與 lines 至少要有一個")
    out: Dict[str, Any] = {"card": CARD_V, "key": key}
    if head:
        out["title"] = head
    if shown:
        out["lines"] = shown
    if buttons and not done:
        out["buttons"] = [dict(b) for b in buttons]
    if done:
        out["done"] = True
    return out
