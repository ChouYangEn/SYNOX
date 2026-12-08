"""
工具摘要卡（`web.glance`，ADR 0060）的規則：pack.json 的宣告、工具回的格式（`glance: 1`）與截斷、動作的檢查。純函式，不碰網頁。

    pack.json   "web": {"glance": "today"}          ← 一個 route 名字（＝也宣告了 GET /today）
    工具回       {"glance": 1, "title": "…", "badge": "3", "items": [{"text", "sub", "badge", "actions": [{"label", "command", "args"}]}],
                 "empty": "…", "more": "…"}       ← 可以直接印，也可以包在 SDK 信封的 "data" 裡

- SYNOX 自己畫（textContent），作者只給資料；每段字照 LIMITS 截斷、拿掉看不見的字元（packwarn.clean_text）。
- 沒有連結：任何網址都只是字。
- 動作只能是這個工具自己的指令（`command` 是指令名，沒有點、沒有斜線），檢查在 web/glance.py（要節點與權限）。
- 這裡的東西是資料，不是指令：只給網頁畫，不給 AI、不進對話。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from synox.packs.packwarn import clean_text

VERSION = 1                                   # 這版 SYNOX 看得懂的格式版本
ROUTE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")         # 跟 manifest.WEB_ROUTE_RE 的 route 一樣
COMMAND_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")           # 動作的指令名（這個工具自己的；不能有點、斜線）
ARG_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
KINDS = ("cli", "python")                     # 有 route 的 kind 才能寫 glance

LIMITS = {"title": 40, "text": 80, "sub": 120, "badge": 12, "empty": 80, "more": 80, "label": 12,
          "chip": 8}                  # chip＝最上層的 badge：工具列小標籤上的字（「3」「今天 420」）
MAX_ITEMS = 8
MAX_ACTIONS = 2                               # 每一項
MAX_ARGS = 4                                  # 每個動作
MAX_ARG_VALUE = 100

# 卡片的狀態（網頁照這個畫；字是 SYNOX 的，不是作者的）
OK, UNAVAILABLE, TOO_NEW = "ok", "unavailable", "too_new"


def parse_decl(raw_web: dict, kind: Optional[str]) -> Tuple[str, List[str]]:
    """pack.json 的 web.glance → (route 或 "", 問題)。沒寫＝("", [])。"""
    value = raw_web.get("glance") if isinstance(raw_web, dict) else None
    if value in (None, ""):
        return "", []
    if not isinstance(value, str) or not ROUTE_RE.match(value):
        return "", ['web.glance 要是一個 route 名字（小寫英數字、-、_，32 字內），例如 "today"；'
                    'cli 工具由同名、READ、沒有必填欄位的 command 回答（docs/sdk.md「摘要卡」）']
    if kind not in KINDS:
        return "", [f"web.glance 只給 kind=cli 或 kind=python 的工具（這個是 {kind}）"]
    return value, []


def unwrap(data: Any) -> Optional[dict]:
    """工具回的東西 → 有 "glance" 鍵的物件；直接印的、包在 SDK 信封 "data" 裡的都認。都不是 → None。"""
    if isinstance(data, dict):
        if "glance" in data:
            return data
        inner = data.get("data")
        if isinstance(inner, dict) and "glance" in inner:
            return inner
    return None


def _text(value, key: str) -> str:
    return clean_text(value, LIMITS[key])[0]


def _args(raw) -> Optional[Dict[str, str]]:
    """動作的 args → {鍵: 字串值}；形狀不對 → None（這個動作不要）。值的內容（換行、別的欄位名）由 web/glance.py 對著欄位再驗。"""
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict) or len(raw) > MAX_ARGS:
        return None
    out = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not ARG_KEY_RE.match(k):
            return None
        if isinstance(v, bool):
            v = "true" if v else "false"
        elif isinstance(v, (int, float)):
            v = str(v)
        if not isinstance(v, str) or len(v) > MAX_ARG_VALUE:
            return None
        out[k] = v
    return out


def _actions(raw) -> List[dict]:
    out = []
    for a in raw if isinstance(raw, list) else []:
        if len(out) >= MAX_ACTIONS:
            break
        if not isinstance(a, dict):
            continue
        label = _text(a.get("label"), "label")
        command = a.get("command")
        args = _args(a.get("args"))
        if not label or not isinstance(command, str) or not COMMAND_RE.match(command) or args is None:
            continue
        out.append({"label": label, "command": command, "args": args})
    return out


def normalize(data: Any) -> dict:
    """工具回的東西 → 可以給網頁畫的卡片內容：{"state": ok, "title", "items", "empty", "more"}；
    看不懂 → {"state": unavailable}；版本比這版新 → {"state": too_new}。動作還沒對過節點（web/glance.py 做）。"""
    g = unwrap(data)
    if g is None:
        return {"state": UNAVAILABLE}
    version = g.get("glance")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return {"state": UNAVAILABLE}
    if version > VERSION:
        return {"state": TOO_NEW}
    raw_items = g.get("items") if isinstance(g.get("items"), list) else []
    items, dropped = [], 0
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        text = _text(it.get("text"), "text")
        if not text:
            continue
        if len(items) >= MAX_ITEMS:
            dropped += 1
            continue
        items.append({"text": text, "sub": _text(it.get("sub"), "sub"), "badge": _text(it.get("badge"), "badge"),
                      "actions": _actions(it.get("actions"))})
    more = _text(g.get("more"), "more")
    if dropped and not more:
        more = f"還有 {dropped} 項"
    return {"state": OK, "title": _text(g.get("title"), "title"), "badge": _text(g.get("badge"), "chip"), "items": items,
            "empty": _text(g.get("empty"), "empty"), "more": more}


def arg_problem(value: str, field_names) -> str:
    """一個 args 的值能不能接進指令文字（`/指令 欄位=值`）：換行、開頭 / 或 -、含「別的欄位名=」都不行。沒事回 ""。"""
    if not isinstance(value, str) or len(value) > MAX_ARG_VALUE:
        return "too_long"
    if not value:
        return "empty"
    if value != clean_text(value, MAX_ARG_VALUE + 1)[0] or value != value.strip():
        return "control"                       # 換行、看不見的字元、前後空白、連續空白
    if value.startswith(("/", "-")):
        return "prefix"
    names = sorted((re.escape(n) for n in field_names), key=len, reverse=True)
    if names and re.search(rf"(?:^|\s)(?:{'|'.join(names)})=", value, re.IGNORECASE):
        return "field"
    return ""
