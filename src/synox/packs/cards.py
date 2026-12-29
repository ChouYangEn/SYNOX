"""
摘要卡（ADR 0077）的合約：pack.json 的宣告、結果信封裡的 "card"（`card: 1`）、截斷、按鈕的形狀、畫成通道上的字與按鈕。
純函式，不碰通道、不碰指令樹（送卡、改卡、按鈕的權限在 synox/cards.py）。規格表在 docs/sdk.md「摘要卡（聊天）」。

    pack.json   "cards": {"actions": ["lunch_log", "lunch_skip"]}          卡片上可以按的自己的指令（白名單；沒寫＝卡上沒有按鈕）
                "commands": [{"name": "lunch", "card": true, …}]           這個指令的結果可以帶一張摘要卡（沒寫＝不理）

    結果信封    {"ok": true, "message": "…", "card": {"card": 1, "key": "lunch-2026-12-29", "title": "午餐記了嗎？",
                 "lines": ["今天還沒記午餐"], "buttons": [{"label": "記 100", "command": "lunch_log", "args": {"amount": "100"}}],
                 "done": false}}

- **一事一卡**：同一個人、同一個工具、同一個 key＝同一張卡；之後再回同一個 key 就改那一張（不另發）。
- SYNOX 自己畫（純文字，不用 HTML／Markdown）：作者只給資料；每段字照 LIMITS 截斷、拿掉看不見的字元（packwarn.clean_text）。沒有連結。
- 按鈕只能是這個工具自己的、**列在 pack.json `cards.actions` 的**指令；值是固定的（args），沒有要人填的格子（要填的用網頁的 🔔 摘要卡，ADR 0060）。
- 這裡的東西是資料，不是指令：不給 AI、不進 AI 的記憶、不寫進 log（log 只記工具名與原因代碼）。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from synox.packs.glance import COMMAND_RE, FIELD_RE, arg_problem
from synox.packs.packwarn import clean_text

VERSION = 1                                    # 這版 SYNOX 看得懂的格式版本
ENVELOPE_KEY = "card"                          # 結果信封最上層的鍵（跟 "files"（ADR 0074）同一層）
KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")   # 卡的 key：這張卡是「哪一件事」（作者自己取，例如 lunch-2026-12-29）
KINDS = ("cli",)                               # 這一版只有命令列工具（含連接的本機服務）會帶卡

LIMITS = {"title": 40, "line": 80, "label": 16}
MAX_LINES = 6
MAX_BUTTONS = 4
MAX_DECLARED = 8                               # pack.json cards.actions 最多幾個指令
MAX_ARGS = 4
MAX_ARG_VALUE = 100
BUTTONS_PER_ROW = 2

OK, BAD, TOO_NEW = "ok", "bad", "too_new"

HEAD = "🗂 "
FOOT = "— 「{tool}」的摘要卡"
DONE_MARK = "✔ "


# ── pack.json ─────────────────────────────────────────────────────────

def parse_decl(raw: dict, kind: Optional[str], cli_commands=None) -> Tuple[dict, List[str]]:
    """pack.json 最上層的 cards → ({"actions": [...]}, 問題)。沒寫＝({}, [])。
    cli_commands：kind=cli 的 commands（有給就檢查 actions 每個都是自己的指令）。"""
    value = raw.get("cards") if isinstance(raw, dict) else None
    if value is None:
        return {}, []
    if not isinstance(value, dict):
        return {}, ['cards 要是 {"actions": ["指令名", …]}（ADR 0077）']
    unknown = [k for k in value if k != "actions"]
    if unknown:
        return {}, [f"cards 不認得 {'、'.join(map(str, unknown))}（只有 actions）"]
    if kind not in KINDS:
        return {}, [f"cards 只給 kind=cli 的工具（這個是 {kind}）"]
    actions = value.get("actions", [])
    if not isinstance(actions, list) or len(actions) > MAX_DECLARED or \
            not all(isinstance(a, str) and COMMAND_RE.match(a) for a in actions) or len(set(actions)) != len(actions):
        return {}, [f"cards.actions 要是這個工具自己的指令名清單（小寫英數字、_，不重複，最多 {MAX_DECLARED} 個）"]
    if cli_commands is not None:
        names = {c.get("name") for c in cli_commands if isinstance(c, dict)}
        missing = [a for a in actions if a not in names]
        if missing:
            return {}, [f"cards.actions 的 {'、'.join(missing)} 不是這個工具的 command"]
    return {"actions": list(actions)}, []


def field_problems(command: dict, where: str) -> List[str]:
    """commands[].card：選填的布林。"""
    if "card" in command and not isinstance(command.get("card"), bool):
        return [f"{where} 的 card 要是 true 或 false（這個指令的結果可不可以帶摘要卡，ADR 0077）"]
    return []


def wants_card(command) -> bool:
    return isinstance(command, dict) and command.get("card") is True


# ── 結果信封 ───────────────────────────────────────────────────────────

def pop(envelope: Any) -> Optional[Any]:
    """結果信封（dict）最上層的 "card" 拿出來（從信封裡刪掉：不進給人看的字、不進給 AI 的結果）。沒有＝None。
    只有宣告了 card 的指令才叫這個（沒宣告的照舊，不動工具的輸出）。"""
    if isinstance(envelope, dict) and ENVELOPE_KEY in envelope:
        return envelope.pop(ENVELOPE_KEY)
    return None


def _text(value, key: str) -> str:
    return clean_text(value, LIMITS[key])[0]


def _args(raw) -> Optional[Dict[str, str]]:
    """固定的值 → {鍵: 字串值}；形狀不對 → None（這一顆不要）。值的內容另外過 arg_problem 與欄位自己的檢查。"""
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
        if not isinstance(v, str) or arg_problem(v, list(raw), limit=MAX_ARG_VALUE):
            return None
        out[k] = v
    return out


def _buttons(raw) -> List[dict]:
    out: List[dict] = []
    for b in raw if isinstance(raw, list) else []:
        if len(out) >= MAX_BUTTONS:
            break
        if not isinstance(b, dict):
            continue
        command, label, args = b.get("command"), _text(b.get("label"), "label"), _args(b.get("args"))
        if not isinstance(command, str) or not COMMAND_RE.match(command) or not label or args is None:
            continue
        out.append({"label": label, "command": command, "args": args})
    return out


def normalize(raw: Any) -> dict:
    """工具回的 card → {"state": ok|bad|too_new, "key", "title", "lines", "buttons", "done"}（截斷過、乾淨的字）。
    不合的按鈕丟掉（卡照畫）；key、版本不合＝整張不要（state 不是 ok）。"""
    if not isinstance(raw, dict):
        return {"state": BAD, "why": "not_object"}
    version = raw.get("card")
    if isinstance(version, bool) or not isinstance(version, int):
        return {"state": BAD, "why": "version"}
    if version > VERSION:
        return {"state": TOO_NEW, "why": "too_new"}
    if version < 1:
        return {"state": BAD, "why": "version"}
    key = raw.get("key")
    if not isinstance(key, str) or not KEY_RE.match(key):
        return {"state": BAD, "why": "key"}
    title = _text(raw.get("title"), "title")
    lines = [t for t in (_text(x, "line") for x in (raw.get("lines") if isinstance(raw.get("lines"), list) else []))
             if t][:MAX_LINES]
    if not title and not lines:
        return {"state": BAD, "why": "empty"}
    done = raw.get("done") is True
    return {"state": OK, "key": key, "title": title, "lines": lines,
            "buttons": [] if done else _buttons(raw.get("buttons")), "done": done}


def problems(raw: Any, declared=None, commands=None) -> List[str]:
    """給作者看的（synox-sdk check／run）：照跟 SYNOX 一樣的規則列出哪裡不合。declared＝pack.json cards.actions；
    commands＝這個工具的指令名（有給才檢查按鈕的指令存在）。"""
    out: List[str] = []
    if not isinstance(raw, dict):
        return ['"card" 要是物件：{"card": 1, "key": …, "title": …, "lines": [...], "buttons": [...]}']
    shown = normalize(raw)
    why = shown.get("why")
    if why == "version":
        out.append('"card" 要是整數 1（格式版本）')
    elif why == "too_new":
        out.append(f'"card": {raw.get("card")} 比這版 SYNOX 新（看得懂 {VERSION}）：SYNOX 不會畫')
    elif why == "key":
        out.append('"key" 要是 1–64 字的英數字、. _ : -（同一件事同一個 key，SYNOX 就改那一張卡）')
    elif why == "empty":
        out.append('"title" 與 "lines" 至少要有一個')
    for key in ("title",):
        if key in raw and clean_text(raw.get(key), LIMITS[key])[2]:
            out.append(f'"{key}" 超過 {LIMITS[key]} 字，SYNOX 會截掉')
    lines = raw.get("lines")
    if lines is not None and not isinstance(lines, list):
        out.append('"lines" 要是字串清單')
    elif isinstance(lines, list):
        if len(lines) > MAX_LINES:
            out.append(f'"lines" 最多 {MAX_LINES} 行，多的 SYNOX 不畫')
        if any(not isinstance(x, str) for x in lines):
            out.append('"lines" 每一項要是字串')
        if any(isinstance(x, str) and clean_text(x, LIMITS["line"])[2] for x in lines):
            out.append(f'"lines" 每行最多 {LIMITS["line"]} 字，超過的 SYNOX 會截掉')
    buttons = raw.get("buttons")
    if buttons is not None and not isinstance(buttons, list):
        out.append('"buttons" 要是清單')
    elif isinstance(buttons, list):
        if len(buttons) > MAX_BUTTONS:
            out.append(f'"buttons" 最多 {MAX_BUTTONS} 顆，多的 SYNOX 不畫')
        for i, b in enumerate(buttons[:MAX_BUTTONS], 1):
            if not isinstance(b, dict):
                out.append(f"第 {i} 顆按鈕要是物件")
                continue
            command = b.get("command")
            if not isinstance(command, str) or not COMMAND_RE.match(command):
                out.append(f"第 {i} 顆按鈕的 command 要是這個工具自己的指令名")
            elif declared is not None and command not in declared:
                out.append(f"第 {i} 顆按鈕的 {command} 沒列在 pack.json 的 cards.actions：SYNOX 不會畫這一顆")
            elif commands is not None and command not in commands:
                out.append(f"第 {i} 顆按鈕的 {command} 不是這個工具的指令")
            if not _text(b.get("label"), "label"):
                out.append(f"第 {i} 顆按鈕要有 label")
            if _args(b.get("args")) is None:
                out.append(f"第 {i} 顆按鈕的 args 不合：最多 {MAX_ARGS} 個欄位、值 1–{MAX_ARG_VALUE} 字、"
                           "沒有換行、不能以 / 或 - 開頭、不能寫「欄位=」")
    if raw.get("done") is not None and not isinstance(raw.get("done"), bool):
        out.append('"done" 要是 true 或 false（true＝這件事結束了，卡上的按鈕拿掉）')
    return out


# ── 畫成通道上的字與按鈕 ─────────────────────────────────────────────────

def render_text(card: dict, tool: str) -> str:
    """純文字（不交給 HTML／Markdown）。最上面是作者的標題；最下面一行是 SYNOX 的（工具名稱是 SYNOX 的，作者蓋不掉）。"""
    title = card.get("title") or ""
    head = HEAD + (DONE_MARK if card.get("done") else "") + (title or tool)
    lines = [head] + list(card.get("lines") or [])
    lines.append(FOOT.format(tool=clean_text(tool, 40)[0] or "工具"))
    return "\n".join(lines)


def markup(labels_and_data: List[Tuple[str, str]]) -> Optional[dict]:
    """[(按鈕字, callback_data)] → inline_keyboard（一列最多 BUTTONS_PER_ROW 顆）。沒有按鈕＝空的鍵盤（改卡時把舊按鈕拿掉）。"""
    rows, row = [], []
    for label, data in labels_and_data:
        row.append({"text": label, "callback_data": data})
        if len(row) >= BUTTONS_PER_ROW:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return {"inline_keyboard": rows}


def preview_lines(card: dict, tool: str) -> List[str]:
    """synox-sdk 的文字預覽：卡長怎樣、每顆按鈕會送哪個指令。"""
    out = render_text(card, tool).splitlines()
    for b in card.get("buttons") or []:
        fixed = " ".join(f"{k}={v}" for k, v in b["args"].items())
        out.append(f"〔{b['label']}〕→ {b['command']}" + (f" {fixed}" if fixed else ""))
    return out


__all__ = ["BAD", "ENVELOPE_KEY", "KEY_RE", "LIMITS", "MAX_BUTTONS", "MAX_DECLARED", "MAX_LINES", "OK", "TOO_NEW",
           "VERSION", "field_problems", "markup", "normalize", "parse_decl", "pop", "preview_lines", "problems",
           "render_text", "wants_card"]
