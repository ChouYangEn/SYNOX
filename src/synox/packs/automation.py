"""
pack.json 的 `schedule`（時間觸發）與 `on`（事件觸發）：宣告式的排程與自動化（docs/adr/0061、docs/sdk.md「排程與自動化」）。

這個檔只做**宣告的檢查與整理**（純函式、不碰檔案、不跑程式）：manifest.validate（安裝時 strict、載入時寬鬆）、
`synox-sdk check` 都經 parse()。真的排上 runtime loop、照連動規則觸發、到點時怎麼跑在 synox/runtime/automation.py。

    "schedule": [{"id": "daily-summary", "command": "summary", "at": "08:00", "every": "day",
                  "args": {"days": 1}, "title": "每天早上的摘要", "jitter_min": 5, "mode": "now"}],
    "on": [{"id": "ask-checkin", "when": {"task": "pack.diary", "state": "ok", "tag": "diary-image"},
            "command": "checkin_ask", "mode": "pending", "emits": ["checkin-asked"]}]

規則（每一條都有測試，tests/test_agenda_pack_automation.py）：
- 只給 kind=cli、kind=python（其他種類寫了＝安裝時拒）。各最多 MAX_ENTRIES 條；id 在 schedule 與 on 裡不能重複。
- command 一定是**這個 pack 自己的**指令；effect 只能 READ 或 WRITE（DANGER 拒）。kind=cli 照 cli.commands 對：
  沒有這個指令、DANGER、`callers` 有列這個指令卻不含 schedule、必填（沒有預設值）的欄位 args 沒給、args 給了沒宣告的欄位＝拒。
  kind=python 的指令寫在程式裡：這裡只查名字的格式，載入後（runtime/automation.py）再對（對不到、DANGER＝那一條不排，主控看得到原因）。
- every：day｜weekday｜weekend｜mon…sun（要配 at "HH:MM"）、"N min"（N ≥ 15）、"N h"（1～168；不配 at）。jitter_min 0～30。
- mode：now（預設，照常跑；要確認卡的指令一律變成「等你處理」）｜pending（不跑，直接排進「等你處理」等人按）。
- on.when：task（任務 id，例如 pack.diary、system.heartbeat）、state（預設 ok；字串或清單）、from、tag（選填）。
  emits：這個指令跑完可能回報的標籤（pack.<自己>#標籤）；沒寫＝什麼標籤都可能（聽自己的任務時，靜態找循環一定擋，請寫清楚）。
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from synox.runtime import settings as rs

KINDS_OK = ("cli", "python")
MAX_ENTRIES = 10
ENTRY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")      # pack.<名字 32>.<id 24> ≤ 64（runtime 任務 id 的上限）
COMMAND_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
INTERVAL_RE = re.compile(r"^\s*(\d{1,4})\s*(min|h)\s*$")
TITLE_MAX = 40
ARGS_MAX = 16
ARG_VALUE_MAX = 200
JITTER_MAX_MIN = 30
MIN_INTERVAL_MIN = 15                    # 跟心跳一樣：最短 15 分鐘
MAX_INTERVAL_H = 168                     # 一週
MODES = ("now", "pending")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_TEXT = "一二三四五六日"
PERIODS = {"day": tuple(range(7)), "weekday": (0, 1, 2, 3, 4), "weekend": (5, 6)}
PERIODS.update({d: (i,) for i, d in enumerate(DAYS)})
SCHEDULE_KEYS = {"id", "command", "title", "args", "at", "every", "jitter_min", "mode"}
ON_KEYS = {"id", "when", "command", "title", "args", "mode", "emits", "cooldown_s", "max_per_hour"}
WHEN_KEYS = {"task", "state", "from", "tag"}


def every_text(entry: dict) -> str:
    """給人看的「每天 08:00」「平日 08:00」「每週日 21:00」「每 30 分鐘」。"""
    if entry.get("interval_s"):
        minutes = entry["interval_s"] // 60
        return f"每 {minutes // 60} 小時" if minutes % 60 == 0 else f"每 {minutes} 分鐘"
    days = tuple(entry.get("days") or ())
    at = entry.get("at") or ""
    if days == PERIODS["day"]:
        return f"每天 {at}"
    if days == PERIODS["weekday"]:
        return f"平日（一到五）{at}"
    if days == PERIODS["weekend"]:
        return f"週末 {at}"
    return "每週" + "、".join(DAY_TEXT[d] for d in days) + f" {at}"


def _one_line(value, limit: int) -> bool:
    return isinstance(value, str) and value.strip() != "" and len(value) <= limit and "\n" not in value and "\r" not in value


def _arg_value(value) -> Optional[str]:
    """args 的值：字串／整數／小數／布林 → 字串；其他（物件、清單、None）＝None（不收）。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value
    return None


def _cli_commands(kind, cli: dict) -> Optional[Dict[str, dict]]:
    if kind != "cli" or not isinstance(cli, dict) or not isinstance(cli.get("commands"), list):
        return None
    return {c["name"]: c for c in cli["commands"] if isinstance(c, dict) and isinstance(c.get("name"), str)}


def _effect(cmd: dict) -> str:
    value = cmd.get("effect")
    return value.strip().upper() if isinstance(value, str) and value.strip() else "READ"


def _check_command(where: str, entry: dict, commands: Optional[Dict[str, dict]], callers: dict,
                   problems: List[str]) -> Optional[Tuple[str, Dict[str, str]]]:
    """command＋args：回 (指令名, args 字串化)；不合＝None（問題加進 problems）。"""
    command = entry.get("command")
    if not isinstance(command, str) or not COMMAND_RE.match(command):
        problems.append(f"{where}.command 要是這個工具自己的指令名（小寫英數字、_）")
        return None
    raw_args = entry.get("args", {})
    if raw_args is None:
        raw_args = {}
    if not isinstance(raw_args, dict) or len(raw_args) > ARGS_MAX:
        problems.append(f"{where}.args 要是物件（最多 {ARGS_MAX} 個欄位）")
        return None
    args: Dict[str, str] = {}
    for key, value in raw_args.items():
        text = _arg_value(value)
        if not isinstance(key, str) or not COMMAND_RE.match(key) or text is None:
            problems.append(f"{where}.args 的 {key!r} 要是欄位名對字串、數字或 true／false")
            return None
        if len(text) > ARG_VALUE_MAX or "\n" in text or "\r" in text or text.startswith("-"):
            problems.append(f"{where}.args.{key} 要是一行（{ARG_VALUE_MAX} 字內、不能用 - 開頭）")
            return None
        args[key] = text
    if commands is not None:                    # kind=cli：照 cli.commands 對
        cmd = commands.get(command)
        if cmd is None:
            problems.append(f"{where}.command {command!r} 不是 cli.commands 裡的指令（只能排這個工具自己的指令）")
            return None
        if _effect(cmd) not in ("READ", "WRITE"):
            problems.append(f"{where}.command {command} 是 DANGER：危險的指令不能排程或自動觸發（只收 READ、WRITE）")
            return None
        allowed = callers.get(command) if isinstance(callers, dict) else None
        if isinstance(allowed, list) and "schedule" not in allowed:
            problems.append(f"{where}.command {command} 的 callers 沒有 schedule：自己宣告了不給排程叫，就不能排它")
            return None
        fields = {f.get("name"): f for f in cmd.get("fields") or [] if isinstance(f, dict)}
        unknown = sorted(k for k in args if k not in fields)
        if unknown:
            problems.append(f"{where}.args 有 {command} 沒宣告的欄位：{'、'.join(unknown)}")
            return None
        missing = sorted(n for n, f in fields.items()
                         if f.get("required") and f.get("default") in (None, "") and not str(args.get(n, "")).strip())
        if missing:
            problems.append(f"{where}.args 少了 {command} 的必填欄位：{'、'.join(missing)}（排程時沒有人可以問）")
            return None
    return command, args


def _common(where: str, entry: dict, keys: set, seen: set, problems: List[str]) -> Optional[str]:
    if not isinstance(entry, dict):
        problems.append(f"{where} 要是物件")
        return None
    extra = sorted(str(k) for k in entry if k not in keys)
    if extra:
        problems.append(f"{where} 不認得 {'、'.join(extra)}")
        return None
    sid = entry.get("id")
    if not isinstance(sid, str) or not ENTRY_ID_RE.match(sid):
        problems.append(f"{where}.id 要是小寫英數字、_、-（24 字內）")
        return None
    if sid in seen:
        problems.append(f"{where}.id {sid} 重複了（schedule 與 on 的 id 不能一樣）")
        return None
    if "title" in entry and not _one_line(entry["title"], TITLE_MAX):
        problems.append(f"{where}.title 要是一行（{TITLE_MAX} 字內）")
        return None
    mode = entry.get("mode", "now")
    if mode not in MODES:
        problems.append(f"{where}.mode 只能是 now 或 pending")
        return None
    return sid


def _schedule_entry(i: int, entry, commands, callers, seen: set, problems: List[str]) -> Optional[dict]:
    where = f"schedule[{i}]"
    sid = _common(where, entry, SCHEDULE_KEYS, seen, problems)
    if sid is None:
        return None
    where = f"schedule {sid}"
    found = _check_command(where, entry, commands, callers, problems)
    if found is None:
        return None
    every = entry.get("every")
    at = entry.get("at", "")
    out = {"id": sid, "command": found[0], "args": found[1], "title": str(entry.get("title") or "").strip(),
           "mode": entry.get("mode", "now"), "at": "", "days": [], "interval_s": None, "jitter_s": 0}
    if not isinstance(every, str) or not every.strip():
        problems.append(f"{where}.every 要寫：day、weekday、weekend、mon…sun（配 at）或 \"N min\"、\"N h\"")
        return None
    key = every.strip().lower()
    m = INTERVAL_RE.match(key)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        minutes = n if unit == "min" else n * 60
        if unit == "h" and not 1 <= n <= MAX_INTERVAL_H:
            problems.append(f"{where}.every 的小時要是 1～{MAX_INTERVAL_H}")
            return None
        if unit == "min" and not MIN_INTERVAL_MIN <= n <= MAX_INTERVAL_H * 60:
            problems.append(f"{where}.every 最短 {MIN_INTERVAL_MIN} 分鐘（\"{MIN_INTERVAL_MIN} min\"）")
            return None
        if at:
            problems.append(f"{where}：every 是間隔（{every}）時不要寫 at")
            return None
        out["interval_s"] = minutes * 60
    elif key in PERIODS:
        if not isinstance(at, str) or not HHMM_RE.match(at):
            problems.append(f"{where}.at 要是 HH:MM（24 小時制，例如 08:00）")
            return None
        out["at"], out["days"] = at, list(PERIODS[key])
    else:
        problems.append(f"{where}.every 不認得 {every!r}（day、weekday、weekend、mon…sun、\"N min\"、\"N h\"）")
        return None
    jitter = entry.get("jitter_min", 0)
    if isinstance(jitter, bool) or not isinstance(jitter, int) or not 0 <= jitter <= JITTER_MAX_MIN:
        problems.append(f"{where}.jitter_min 要是 0～{JITTER_MAX_MIN} 的整數（分鐘）")
        return None
    out["jitter_s"] = jitter * 60
    out["every"] = every_text(out)
    return out


def _states(value, default) -> Optional[List[str]]:
    if value is None:
        return list(default)
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not all(isinstance(s, str) and s in rs.RULE_STATES for s in items):
        return None
    return list(items)


def _on_entry(i: int, entry, name: str, commands, callers, seen: set, problems: List[str]) -> Optional[dict]:
    where = f"on[{i}]"
    rid = _common(where, entry, ON_KEYS, seen, problems)
    if rid is None:
        return None
    where = f"on {rid}"
    found = _check_command(where, entry, commands, callers, problems)
    if found is None:
        return None
    when = entry.get("when")
    if not isinstance(when, dict) or set(when) - WHEN_KEYS:
        problems.append(f"{where}.when 要是 {{\"task\", \"state\", \"from\", \"tag\"}}")
        return None
    task = when.get("task")
    if not isinstance(task, str) or not rs.TASK_ID_RE.match(task):
        problems.append(f"{where}.when.task 要是任務 id（例如 pack.{name or '<名字>'}、system.heartbeat）")
        return None
    states = _states(when.get("state"), ("ok",))
    from_states = _states(when.get("from"), ())
    if not states or from_states is None:
        problems.append(f"{where}.when.state／from 只能是 {'、'.join(rs.RULE_STATES)}（字串或清單）")
        return None
    tag = when.get("tag")
    if tag is not None and (not isinstance(tag, str) or not rs.TAG_RE.match(tag)):
        problems.append(f"{where}.when.tag 要是小寫英數字與 . _ -（32 字內）")
        return None
    emits = entry.get("emits")
    if emits is not None and (not isinstance(emits, list) or len(emits) > 10
                              or not all(isinstance(t, str) and rs.TAG_RE.match(t) for t in emits)):
        problems.append(f"{where}.emits 要是標籤的清單（小寫英數字與 . _ -）")
        return None
    out = {"id": rid, "command": found[0], "args": found[1], "title": str(entry.get("title") or "").strip(),
           "mode": entry.get("mode", "now"), "task": task, "states": states, "from": from_states, "tag": tag,
           "emits": list(emits) if emits is not None else None}
    for key, low, high, default in (("cooldown_s", 0, rs.COOLDOWN_MAX, 0),
                                    ("max_per_hour", 1, rs.PER_HOUR_MAX, rs.DEFAULT_PER_HOUR)):
        value = entry.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            problems.append(f"{where}.{key} 要是 {low}～{high} 的整數")
            return None
        out[key] = value
    return out


def emitted(name: str, entry: dict) -> List[Tuple[str, Optional[str]]]:
    """這條 on 規則做完會讓哪個任務有新狀態（靜態找循環用）：自己的 pack.<名字>，標籤照 emits（沒寫＝None＝什麼都可能）。"""
    task = f"pack.{name}"
    if entry.get("emits") is None:
        return [(task, None)]
    return [(task, t) for t in entry["emits"]]


def rule_id(name: str, entry: dict) -> str:
    return f"pack.{name}.{entry['id']}"


def parse(raw: dict, kind, cli: dict, *, name: str = "") -> Tuple[dict, List[str]]:
    """pack.json 的 schedule 與 on → ({"schedule": [...], "on": [...]}, 問題)。沒寫＝({"schedule": [], "on": []}, [])。
    壞掉的那一條不收（問題寫清楚是哪一條）；安裝時（manifest strict）有問題＝拒裝，載入時＝那一條不排、記 log。"""
    out: dict = {"schedule": [], "on": []}
    problems: List[str] = []
    has = [k for k in ("schedule", "on") if k in raw]
    if not has:
        return out, problems
    if kind not in KINDS_OK:
        return out, [f"{'、'.join(has)} 只給 kind=cli、kind=python 的工具（排的是這個工具自己的指令）"]
    commands = _cli_commands(kind, cli)
    callers = raw.get("callers") if isinstance(raw.get("callers"), dict) else {}
    seen: set = set()
    for key, maker in (("schedule", _schedule_entry), ("on", _on_entry)):
        items = raw.get(key)
        if key not in raw:
            continue
        if not isinstance(items, list):
            problems.append(f"{key} 要是清單")
            continue
        if len(items) > MAX_ENTRIES:
            problems.append(f"{key} 最多 {MAX_ENTRIES} 條")
            items = items[:MAX_ENTRIES]
        for i, entry in enumerate(items):
            if key == "schedule":
                got = maker(i, entry, commands, callers, seen, problems)
            else:
                got = maker(i, entry, name, commands, callers, seen, problems)
            if got is not None:
                seen.add(got["id"])
                out[key].append(got)
    if out["on"] and name:                     # 自己的規則之間有沒有繞回自己（跟 activator 登記時同一個檢查）
        cycle = rs.find_cycle([(rule_id(name, e), e["task"], e["tag"], emitted(name, e)) for e in out["on"]])
        if cycle:
            problems.append("on 的規則會繞回自己（無限連動）：" + " → ".join(cycle)
                            + "。聽自己的任務時，emits 要寫這個指令會回報的標籤，而且跟 when.tag 不一樣")
            bad = set(cycle)
            out["on"] = [e for e in out["on"] if rule_id(name, e) not in bad]
    return out, problems


def summary_lines(spec: dict) -> List[str]:
    """synox-sdk check 多印的那一段：排了什麼、什麼時候、聽什麼事件。"""
    lines: List[str] = []
    for e in spec.get("schedule") or []:
        mode = "（等你按）" if e["mode"] == "pending" else ""
        lines.append(f"  ⏰ {e['id']}：{e['every']} 跑 {e['command']}{mode}")
    for e in spec.get("on") or []:
        cond = e["task"] + (f"#{e['tag']}" if e.get("tag") else "") + " 變成 " + "／".join(e["states"])
        mode = "（等你按）" if e["mode"] == "pending" else ""
        lines.append(f"  🔗 {e['id']}：{cond} → {e['command']}{mode}")
    return lines


def _args_text(args) -> str:
    return "，".join(f"{k}={v}" for k, v in sorted((args or {}).items()))


def _trigger_text(e: dict) -> str:
    text = e["task"] + (f"#{e['tag']}" if e.get("tag") else "") + " 變成 " + "／".join(e["states"])
    return ("從 " + "／".join(e["from"]) + " " if e.get("from") else "") + text


def owner_lines(spec: dict) -> List[str]:
    """安裝報告給擁有者看的（ADR 0061）：每一條排程／連動一行——什麼時候、跑哪個指令、帶什麼參數、要不要等你按。
    到點是**以你的身分**跑（via=ROUTINE），所以裝之前一定要看得到。"""
    lines: List[str] = []
    for e in spec.get("schedule") or []:
        args = _args_text(e.get("args"))
        mode = "（不自動跑，排進「等你處理」）" if e.get("mode") == "pending" else ""
        lines.append(f"⏰ {e['id']}：{e['every']} 跑指令 {e['command']}" + (f"（{args}）" if args else "") + mode)
    for e in spec.get("on") or []:
        args = _args_text(e.get("args"))
        mode = "（不自動跑，排進「等你處理」）" if e.get("mode") == "pending" else ""
        lines.append(f"🔗 {e['id']}：{_trigger_text(e)} 時跑指令 {e['command']}" + (f"（{args}）" if args else "") + mode)
    return lines


def changes(old: dict, new: dict) -> List[dict]:
    """升級時排程／連動的變化（ADR 0061）：新增一條，或改了指令、參數、時間（every）、觸發條件（on.when）、
    「等你按」改成自動跑＝紅字（alert）；拿掉、其他的改動＝一般字。回 [{"kind", "text", "alert"}…]。"""
    out: List[dict] = []
    for kind, label in (("schedule", "排程"), ("on", "連動")):
        before = {e["id"]: e for e in (old or {}).get(kind) or []}
        after = {e["id"]: e for e in (new or {}).get(kind) or []}
        for rid in sorted(set(after) - set(before)):
            line = owner_lines({kind: [after[rid]]})[0]
            out.append({"kind": f"automation_{kind}", "alert": True, "text": f"新增{label}（會以你的身分自動跑）：{line}"})
        for rid in sorted(set(before) - set(after)):
            out.append({"kind": f"automation_{kind}", "alert": False, "text": f"拿掉{label} {rid}"})
        for rid in sorted(set(before) & set(after)):
            a, b = before[rid], after[rid]
            what = []
            if a["command"] != b["command"]:
                what.append(f"指令 {a['command']} → {b['command']}")
            if (a.get("args") or {}) != (b.get("args") or {}):
                what.append(f"參數 {_args_text(a.get('args')) or '（沒有）'} → {_args_text(b.get('args')) or '（沒有）'}")
            if kind == "schedule" and a.get("every") != b.get("every"):
                what.append(f"時間 {a.get('every')} → {b.get('every')}")
            if kind == "on" and _trigger_text(a) != _trigger_text(b):
                what.append(f"觸發 {_trigger_text(a)} → {_trigger_text(b)}")
            if a.get("mode") == "pending" and b.get("mode") != "pending":
                what.append("原本要等你按，新版到點自動跑")
            if what:
                out.append({"kind": f"automation_{kind}", "alert": True, "text": f"{label} {rid} 改了：" + "；".join(what)})
            elif a != b:
                out.append({"kind": f"automation_{kind}", "alert": False, "text": f"{label} {rid} 的其他設定改了"})
    return out


__all__ = ["KINDS_OK", "MAX_ENTRIES", "MIN_INTERVAL_MIN", "changes", "every_text", "emitted", "owner_lines", "parse",
           "rule_id", "summary_lines"]
