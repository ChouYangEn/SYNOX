"""
工具摘要卡（`web.glance`，ADR 0060）的合約：pack.json 的宣告、工具回的格式（`glance: 1`）、截斷、動作與輸入欄的形狀。
純函式，不碰網頁、不碰指令樹（對節點與權限的檢查在 web/glance.py）。規格表在 docs/sdk.md「摘要卡」。

    pack.json   "web": {"glance": "today"}                                    只有摘要、沒有按鈕
                "web": {"glance": {"route": "today", "actions": ["checkin", "add"]}}   卡片上可以按的指令（白名單）

    工具回       {"glance": 1, "title", "badge", "items": [{"text", "sub", "badge", "actions": [...]}],
                 "actions": [...], "empty", "more"}      ← 可以直接印，也可以包在 SDK 信封的 "data" 裡
    一個動作     {"label", "command": "<自己的指令名>", "args": {固定的值}, "input": {…}｜[{…}, {…}]}
    一個輸入欄   {"field": "<那個指令的欄位>", "kind": "text|number|choice|date|time", "label", "placeholder",
                 "maxlen"(text) | "min"/"max"/"step"(number) | "options"(choice)}

- SYNOX 自己畫（textContent），作者只給資料；每段字照 LIMITS 截斷、拿掉看不見的字元（packwarn.clean_text）。沒有連結。
- 動作只能是這個工具自己的、**而且列在 pack.json `web.glance.actions` 的**指令；固定的值（args）留在伺服器，網頁只送輸入欄的值。
- 這裡的東西是資料，不是指令：只給網頁畫，不給 AI、不進 AI 的記憶。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from synox.packs.packwarn import clean_text

VERSION = 1                                   # 這版 SYNOX 看得懂的格式版本
ROUTE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")         # 跟 manifest.WEB_ROUTE_RE 的 route 一樣
COMMAND_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")           # 動作的指令名（這個工具自己的；不能有點、斜線）
FIELD_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
KINDS = ("cli", "python")                     # 有 route 的 kind 才能寫 glance

LIMITS = {"title": 40, "text": 80, "sub": 120, "badge": 12, "empty": 80, "more": 80, "label": 12,
          "chip": 8,                          # 最上層的 badge：分頁與側欄小標籤上的字（「3」「今天 420」）
          "placeholder": 40, "option": 20}
MAX_ITEMS = 8
MAX_CARD_ACTIONS = 3                          # 卡片上的（打卡、記一筆、加一行）
MAX_ITEM_ACTIONS = 2                          # 每一項的（完成、刪掉）
MAX_DECLARED = 8                              # pack.json web.glance.actions 最多幾個指令
MAX_ARGS = 4                                  # 每個動作的固定值
MAX_ARG_VALUE = 100
MAX_INPUTS = 2                                # 每個動作的輸入欄
INPUT_KINDS = ("text", "number", "choice", "date", "time")
MAX_TEXT_INPUT = 200
MAX_OPTIONS = 6
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
NUMBER_RE = re.compile(r"^\d{1,12}(\.\d{1,6})?$")            # 不收負號（值以 - 開頭在第 4 關也會擋）、不收科學記號

# 卡片的狀態（網頁照這個畫；字是 SYNOX 的，不是作者的）
OK, UNAVAILABLE, TOO_NEW = "ok", "unavailable", "too_new"


# ── pack.json ─────────────────────────────────────────────────────────

def parse_decl(raw_web: dict, kind: Optional[str], cli_commands=None) -> Tuple[str, List[str], List[str]]:
    """pack.json 的 web.glance → (route 或 "", 可以按的指令, 問題)。沒寫＝("", [], [])。
    cli_commands：kind=cli 的 commands（有給就檢查 actions 每個都是自己的指令）。"""
    value = raw_web.get("glance") if isinstance(raw_web, dict) else None
    if value in (None, "", {}):
        return "", [], []
    actions_raw: Any = []
    if isinstance(value, dict):
        unknown = [k for k in value if k not in ("route", "actions")]
        if unknown:
            return "", [], [f"web.glance 不認得 {'、'.join(map(str, unknown))}（只有 route、actions）"]
        actions_raw = value.get("actions", [])
        value = value.get("route")
    if not isinstance(value, str) or not ROUTE_RE.match(value):
        return "", [], ['web.glance（或 web.glance.route）要是一個 route 名字（小寫英數字、-、_，32 字內），例如 "today"；'
                        'cli 工具由同名、READ、沒有必填欄位的 command 回答（docs/sdk.md「摘要卡」）']
    if kind not in KINDS:
        return "", [], [f"web.glance 只給 kind=cli 或 kind=python 的工具（這個是 {kind}）"]
    if not isinstance(actions_raw, list) or len(actions_raw) > MAX_DECLARED or \
            not all(isinstance(a, str) and COMMAND_RE.match(a) for a in actions_raw) or \
            len(set(actions_raw)) != len(actions_raw):
        return "", [], [f"web.glance.actions 要是這個工具自己的指令名清單（小寫英數字、_，不重複，最多 {MAX_DECLARED} 個）"]
    if cli_commands is not None:
        names = {c.get("name") for c in cli_commands if isinstance(c, dict)}
        missing = [a for a in actions_raw if a not in names]
        if missing:
            return "", [], [f"web.glance.actions 的 {'、'.join(missing)} 不是這個工具的 command"]
    return value, list(actions_raw), []


# ── 工具回的東西 ───────────────────────────────────────────────────────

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
    """固定的值 → {鍵: 字串值}；形狀不對 → None（這個動作不要）。值的內容由 arg_problem／web/glance.py 再驗。"""
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict) or len(raw) > MAX_ARGS:
        return None
    out = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not FIELD_RE.match(k):
            return None
        if isinstance(v, bool):
            v = "true" if v else "false"
        elif isinstance(v, (int, float)):
            v = str(v)
        if not isinstance(v, str) or len(v) > MAX_ARG_VALUE:
            return None
        out[k] = v
    return out


def _num(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def normalize_input(raw) -> Optional[dict]:
    """一個輸入欄的宣告 → 乾淨的形狀；不合 → None（整個動作不要：少一個欄位的表單會送出殘缺的指令）。"""
    if not isinstance(raw, dict):
        return None
    field, kind = raw.get("field"), raw.get("kind", "text")
    if not isinstance(field, str) or not FIELD_RE.match(field) or kind not in INPUT_KINDS:
        return None
    out = {"field": field, "kind": kind, "label": _text(raw.get("label"), "label") or field,
           "placeholder": _text(raw.get("placeholder"), "placeholder")}
    if kind == "text":
        maxlen = raw.get("maxlen", MAX_TEXT_INPUT)
        if isinstance(maxlen, bool) or not isinstance(maxlen, int) or not 1 <= maxlen <= MAX_TEXT_INPUT:
            return None
        out["maxlen"] = maxlen
    elif kind == "number":
        for key in ("min", "max", "step"):
            if key in raw:
                n = _num(raw[key])
                if n is None or n < 0 or (key == "step" and n <= 0):
                    return None
                out[key] = n
        if "min" in out and "max" in out and out["min"] > out["max"]:
            return None
    elif kind == "choice":
        options = raw.get("options")
        if not isinstance(options, list) or not 1 <= len(options) <= MAX_OPTIONS:
            return None
        clean = [_text(o, "option") for o in options]
        if not all(clean) or len(set(clean)) != len(clean) or clean != [o for o in options]:
            return None                        # 選項要原樣就是乾淨的字（送出去的就是這個字）
        out["options"] = clean
    return out


def _inputs(raw) -> Optional[List[dict]]:
    if raw is None:
        return []
    items = raw if isinstance(raw, list) else [raw]
    if len(items) > MAX_INPUTS:
        return None
    out = []
    for r in items:
        spec = normalize_input(r)
        if spec is None or any(s["field"] == spec["field"] for s in out):
            return None
        out.append(spec)
    return out


def _actions(raw, limit: int) -> List[dict]:
    out = []
    for a in raw if isinstance(raw, list) else []:
        if len(out) >= limit:
            break
        if not isinstance(a, dict):
            continue
        label = _text(a.get("label"), "label")
        command = a.get("command")
        args = _args(a.get("args"))
        inputs = _inputs(a.get("input"))
        if not label or not isinstance(command, str) or not COMMAND_RE.match(command) or args is None or inputs is None:
            continue
        if any(s["field"] in args for s in inputs):
            continue                           # 同一個欄位不能又固定又要人填
        out.append({"label": label, "command": command, "args": args, "inputs": inputs})
    return out


def normalize(data: Any) -> dict:
    """工具回的東西 → 可以給網頁畫的內容：{"state": ok, "title", "badge", "items", "actions", "empty", "more"}；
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
                      "actions": _actions(it.get("actions"), MAX_ITEM_ACTIONS)})
    more = _text(g.get("more"), "more")
    if dropped and not more:
        more = f"還有 {dropped} 項"
    return {"state": OK, "title": _text(g.get("title"), "title"), "badge": _text(g.get("badge"), "chip"),
            "items": items, "actions": _actions(g.get("actions"), MAX_CARD_ACTIONS),
            "empty": _text(g.get("empty"), "empty"), "more": more}


# ── 值 ─────────────────────────────────────────────────────────────────

def arg_problem(value: str, field_names, limit: int = MAX_ARG_VALUE) -> str:
    """一個值能不能接進指令文字（`/指令 欄位=值`）：空的、換行、看不見的字元、開頭 / 或 -、含「欄位名=」都不行。沒事回 ""。"""
    if not isinstance(value, str) or len(value) > limit:
        return "too_long"
    if not value:
        return "empty"
    if value != clean_text(value, limit + 1)[0] or value != value.strip():
        return "control"                       # 換行、看不見的字元、前後空白、連續空白
    if value.startswith(("/", "-")):
        return "prefix"
    names = sorted((re.escape(n) for n in field_names), key=len, reverse=True)
    if names and re.search(rf"(?:^|\s)(?:{'|'.join(names)})=", value, re.IGNORECASE):
        return "field"
    return ""


def input_problem(spec: dict, value) -> str:
    """網頁送來的一個輸入值照它的輸入欄宣告檢查（指令自己的欄位檢查在 web/glance.py 另外跑）。回給人看的一句話，沒事回 ""。"""
    label = spec.get("label") or spec["field"]
    if not isinstance(value, str):
        return f"{label} 要填字"
    value = value.strip()
    if not value:
        return f"{label} 要填"
    kind = spec["kind"]
    if kind == "text":
        if len(value) > spec.get("maxlen", MAX_TEXT_INPUT):
            return f"{label} 最多 {spec.get('maxlen', MAX_TEXT_INPUT)} 字"
    elif kind == "number":
        if not NUMBER_RE.match(value):
            return f"{label} 要是數字（不能是負的）"
        n = float(value)
        if "min" in spec and n < spec["min"]:
            return f"{label} 最少 {spec['min']:g}"
        if "max" in spec and n > spec["max"]:
            return f"{label} 最多 {spec['max']:g}"
        if "step" in spec:
            base = spec.get("min", 0.0)
            ratio = (n - base) / spec["step"]
            if abs(ratio - round(ratio)) > 1e-9:
                return f"{label} 要是 {spec['step']:g} 的倍數"
    elif kind == "choice":
        if value not in spec["options"]:
            return f"{label} 只能選 {'、'.join(spec['options'])}"
    elif kind == "date":
        if not DATE_RE.match(value):
            return f"{label} 要寫成 2026-12-08"
    elif kind == "time":
        if not TIME_RE.match(value):
            return f"{label} 要寫成 08:30"
    return ""


# ── 給作者看的（synox-sdk check／run）─────────────────────────────────

TOP_KEYS = ("glance", "title", "badge", "items", "actions", "empty", "more")


def problems(data: Any, commands=None, declared=None) -> List[str]:
    """工具回的東西照 `glance: 1` 檢查，回給作者看的問題（空＝沒問題）。
    commands：這個工具的指令名；declared：pack.json web.glance.actions（有給就檢查動作是不是列在裡面）。
    會被 SYNOX 截斷的也列出來（不算錯，但要知道）。"""
    out: List[str] = []
    g = unwrap(data)
    if g is None:
        return ['沒有 "glance" 鍵：要回 {"glance": 1, ...}（直接印，或包在信封的 "data" 裡）']
    version = g.get("glance")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return [f'"glance" 要是整數 1（現在是 {version!r}）']
    if version > VERSION:
        return [f"glance: {version} 比這版 SYNOX 看得懂的（{VERSION}）新：卡片會寫「要較新的 SYNOX」"]

    def long(where: str, value, key: str):
        if value is None:
            return
        if not isinstance(value, str):
            out.append(f"{where} 要是字串（會當作沒寫）")
        elif len(" ".join(value.split())) > LIMITS[key]:
            out.append(f"{where}{'' if where.endswith('）') else ' '}超過 {LIMITS[key]} 字，會被截斷")

    def check_actions(where: str, acts, limit: int):
        if acts is None:
            return
        if not isinstance(acts, list):
            out.append(f"{where} 要是清單")
            return
        if len(acts) > limit:
            out.append(f"{where} 有 {len(acts)} 個，只會顯示前 {limit} 個")
        for j, a in enumerate(acts[:limit]):
            aw = f"{where}[{j}]"
            if not isinstance(a, dict):
                out.append(f"{aw} 要是物件")
                continue
            if not _text(a.get("label"), "label"):
                out.append(f"{aw} 沒有 label（按鈕不會出現）")
            long(f"{aw}.label", a.get("label"), "label")
            cmd = a.get("command")
            if not isinstance(cmd, str) or not COMMAND_RE.match(cmd):
                out.append(f"{aw}.command 要是你這個工具自己的指令名（小寫英數字、_，沒有點和斜線），不是 {cmd!r}")
            else:
                if commands is not None and cmd not in commands:
                    out.append(f"{aw}.command {cmd!r} 不是這個工具的指令（有：{'、'.join(commands)}）")
                if declared is not None and cmd not in declared:
                    out.append(f"{aw}.command {cmd!r} 沒有列在 pack.json 的 web.glance.actions（沒列的按鈕不會出現）")
            args = _args(a.get("args"))
            if args is None:
                out.append(f"{aw}.args 要是最多 {MAX_ARGS} 個「欄位名: 值」，值 {MAX_ARG_VALUE} 字內")
            else:
                for k, v in args.items():
                    if arg_problem(v, [k]):
                        out.append(f"{aw}.args.{k} 的值不能有換行、不能以 / 或 - 開頭、不能是空的")
            raw_inputs = a.get("input")
            items = raw_inputs if isinstance(raw_inputs, list) else ([] if raw_inputs is None else [raw_inputs])
            if len(items) > MAX_INPUTS:
                out.append(f"{aw}.input 最多 {MAX_INPUTS} 個輸入欄")
            for k, r in enumerate(items[:MAX_INPUTS]):
                if normalize_input(r) is None:
                    out.append(f"{aw}.input[{k}] 不對：要有 field（那個指令的欄位名）、kind（{'／'.join(INPUT_KINDS)}）；"
                               f"text 的 maxlen 1–{MAX_TEXT_INPUT}、number 的 min／max／step 不能是負的、"
                               f"choice 的 options 1–{MAX_OPTIONS} 個、每個 {LIMITS['option']} 字內")
            if _inputs(raw_inputs) is not None and args is not None and \
                    any(s["field"] in args for s in _inputs(raw_inputs) or []):
                out.append(f"{aw}：同一個欄位不能又寫在 args、又要人填")

    for k in g:
        if k not in TOP_KEYS and k not in ("ok", "message", "data"):
            out.append(f"不認得的鍵 {k!r}（SYNOX 不看）")
    long("title", g.get("title"), "title")
    long("badge（分頁上的字）", g.get("badge"), "chip")
    long("empty", g.get("empty"), "empty")
    long("more", g.get("more"), "more")
    check_actions("actions", g.get("actions"), MAX_CARD_ACTIONS)
    items = g.get("items")
    if items is not None and not isinstance(items, list):
        out.append("items 要是清單")
        items = []
    items = items or []
    if len(items) > MAX_ITEMS:
        out.append(f"items 有 {len(items)} 項，只會顯示前 {MAX_ITEMS} 項（more 沒寫的話 SYNOX 補「還有 N 項」）")
    for i, it in enumerate(items):
        where = f"items[{i}]"
        if not isinstance(it, dict):
            out.append(f"{where} 要是物件（會被丟掉）")
            continue
        if not _text(it.get("text"), "text"):
            out.append(f"{where} 沒有 text（會被丟掉）")
        long(f"{where}.text", it.get("text"), "text")
        long(f"{where}.sub", it.get("sub"), "sub")
        long(f"{where}.badge", it.get("badge"), "badge")
        check_actions(f"{where}.actions", it.get("actions"), MAX_ITEM_ACTIONS)
    return out


def _preview_action(a: dict) -> str:
    fields = " ".join(f"[{s['label']}：{s['kind']}{'（' + s['placeholder'] + '）' if s['placeholder'] else ''}]"
                      for s in a["inputs"])
    fixed = "".join(f" {k}={v}" for k, v in a["args"].items())
    return (fields + " " if fields else "") + f"〔{a['label']}〕→ {a['command']}{fixed}"


def preview_lines(card: dict, tool: str, icon: str) -> List[str]:
    """normalize 之後的卡片 → 文字預覽（synox-sdk run）：分頁與側欄小標籤的字＋那一頁長怎樣。"""
    lines = []
    badge = card.get("badge") if card.get("state") == OK else ""
    tail = " " + badge if badge else ""
    lines.append(f"分頁：〔{tool}{tail}〕　側欄小標籤：〔{icon}{tail}〕")
    lines.append(f"┌ {tool}")
    if card.get("state") == TOO_NEW:
        lines.append("│ 這個工具的摘要要較新的 SYNOX 才看得懂。")
    elif card.get("state") != OK:
        lines.append("│ 暫時讀不到（格式不對：看上面的問題）")
    else:
        if card.get("title"):
            lines.append(f"│ {card['title']}")
        for a in card.get("actions") or []:
            lines.append(f"│ {_preview_action(a)}")
        if not card["items"]:
            lines.append(f"│ {card.get('empty') or '目前沒有東西。'}")
        for it in card["items"]:
            lines.append(f"│ • {it['text']}" + (f"  [{it['badge']}]" if it.get("badge") else ""))
            if it.get("sub"):
                lines.append(f"│   {it['sub']}")
            for a in it.get("actions") or []:
                lines.append(f"│   {_preview_action(a)}")
        if card.get("more"):
            lines.append(f"│ {card['more']}")
    lines.append("└ 〔打開工具〕")
    return lines
