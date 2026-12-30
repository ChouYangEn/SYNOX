"""
「卡片上的按鈕＝使用者自己下這個工具的某個指令」的共用規則：網頁的 🔔 摘要卡（ADR 0060，web/glance.py）與
聊天裡的摘要卡（ADR 0077，synox/cards.py）跑同一份，不各寫一套。

    node, problem, status = problem(app, user, pack, command, args, inputs, allowed)

- 畫卡片時與按下去時都跑：指令列在**現在的**白名單（allowed：pack.json 的 web.glance.actions 或 cards.actions）；
  是這個工具群組底下的節點（指不到別的工具或系統指令）；不是群組、不是 interactive、不包別的指令（wraps）、不要 /sudo（elevated）、
  沒有驗證碼欄位；args 的鍵是那個指令的欄位、值過 arg_problem 與欄位自己的檢查；輸入欄合得來；必填都有；policy.decide(via=TYPED) 放行。
- needs_confirm：DANGER 或工具要求確認（commands[].confirm、stepup；agent/validate.wants_confirm）＝先出 SYNOX 自己的確認，人按了才送。
- command_text：送出去的那一行（跟工具頁、打字一樣，經 dispatcher.handle＝同一個 authorize）。
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence, Tuple

from isdtelekit.core.registry import DANGER, TYPED

from synox.packs import glance as pack_glance

# 輸入欄的 kind → 合得來的欄位種類（pack.json fields[].kind；python pack 沒寫＝text）
INPUT_FIELDS = {"text": ("text",), "number": ("int", "number", "text"), "choice": ("choice", "text", "bool"),
                "date": ("text",), "time": ("text",)}

TEXT = {
    "not_own": "這個動作不是這個工具的指令。",
    "elsewhere": "這個動作要到工具頁或對話裡做。",
    "bad_args": "這個動作的參數不對。",
    "denied": "你不能用這個指令。",
}


def decide(app, user, node, chat_id=None):
    from synox import policy
    try:
        return policy.decide(app, user, node, via=TYPED, chat_id=user.tg_id if chat_id is None else chat_id)
    except Exception:
        logging.exception("[ACTIONS] decide failed for %s", getattr(node, "path", "?"))
        return None


def kinds(app, node) -> Dict[str, str]:
    meta = (app.extras.get("synox_tool_meta") or {}).get(node.path) or {}
    return dict(meta.get("kinds") or {})


def field_problem(f, value: str) -> str:
    if f.choices and value.lower() not in {str(c).lower() for c in f.choices}:
        return "choice"
    if f.check is None:
        return ""
    try:
        return f.check(value) or ""
    except Exception:
        return "check"                                   # 檢查出錯＝不收（fail closed）


def problem(app, user, pack, command, args, inputs: Sequence[dict], allowed: Sequence[str], *,
            chat_id=None) -> Tuple[Optional[object], str, int]:
    """(節點, 問題, 狀態碼)。問題是 SYNOX 自己的一句話；沒問題＝(節點, "", 0)。"""
    if not isinstance(command, str) or not pack_glance.COMMAND_RE.match(command) or command not in (allowed or []):
        return None, TEXT["not_own"], 400               # 沒列在現在的白名單
    group = app.registry.node(pack.manifest.group)
    node = group.children.get(command) if group is not None else None
    if node is None or node.is_group:
        return None, TEXT["not_own"], 400
    if node.interactive or node.wraps is not None or node.policy.elevated \
            or any(getattr(f, "fresh_code", False) for f in node.fields):
        return None, TEXT["elsewhere"], 400
    by_name = {f.name: f for f in node.fields}
    if not isinstance(args, dict) or len(args) > pack_glance.MAX_ARGS:
        return None, TEXT["bad_args"], 400
    for k, v in args.items():
        if k not in by_name or pack_glance.arg_problem(v, list(by_name)) or field_problem(by_name[k], v):
            return None, TEXT["bad_args"], 400
    field_kinds = kinds(app, node)
    for spec in inputs:
        f = by_name.get(spec["field"])
        if f is None or spec["field"] in args or field_kinds.get(f.name, "text") not in INPUT_FIELDS[spec["kind"]]:
            return None, TEXT["bad_args"], 400
        if spec["kind"] == "choice" and any(field_problem(f, o) for o in spec["options"]):
            return None, TEXT["bad_args"], 400
    covered = set(args) | {s["field"] for s in inputs}
    if any(f.required and f.name not in covered for f in node.fields):
        return None, TEXT["bad_args"], 400
    d = decide(app, user, node, chat_id)
    if d is None or not d.allowed:
        from synox import policy
        text = d.message if d is not None and d.reason not in policy.HIDDEN_REASONS and d.message else TEXT["denied"]
        return None, text, 403
    return node, "", 0


def needs_confirm(app, node) -> bool:
    if node.effect_of(()) == DANGER:
        return True
    try:
        from synox.agent.validate import wants_confirm
        return wants_confirm(app, node)
    except Exception:
        return True


def gate4_text(message: str) -> str:
    """check_call 給 AI 的那句話 → 給人看的（拿掉「沒有執行 x：」與「改好再呼叫一次」）。"""
    body = message.split("：", 1)[1] if "：" in message else message
    return body.replace("。改好再呼叫一次。", "").rstrip("。") + "。"


def command_text(node, args: Dict[str, str]) -> str:
    """節點＋參數 → 人打的那一行（工具頁也是 key=value；kit.parse_args／SDK Forms 都收）。"""
    return " ".join([node.command] + [f"{k}={v}" for k, v in args.items()])


__all__ = ["INPUT_FIELDS", "TEXT", "command_text", "decide", "field_problem", "gate4_text", "kinds",
           "needs_confirm", "problem"]
