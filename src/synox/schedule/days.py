"""
排程指令（/schedule_*）的「限定星期」與「連續失敗自動暫停」（docs/adr/0076）。

    parse_days("平日")          → [0, 1, 2, 3, 4]       看不懂＝None；「每天」「all」＝[]（不限定）
    days_label([0, 2, 4])       → "週一、三、五"         [0..4]＝"平日"、[5, 6]＝"週末"、[]＝""
    runs_on(item, weekday)      這一筆在這個星期（datetime.weekday()，0＝週一）會不會跑
    next_at(item, now)          這一筆下一次的時刻（暫停中、一次性已經過了＝None）
    when_text(item)             「每天 08:00」「每週一、三、五 08:00」「平日 08:00」「2026-12-31 08:00（一次）」

只有**使用者自己用 /schedule_add 排的指令**有這兩件事；工具在 pack.json 宣告的排程（ADR 0061，最短 15 分鐘）不在這裡，規則不變。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import List, Optional

from synox.schedule.store import clean_days

PAUSE_AFTER = 3                 # 連續失敗幾次自動暫停（跟舊 bot 一樣；docs/schedule.md）
_DAY_CHARS = "一二三四五六日"
_DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_LONG = {"tues": 1, "tuesday": 1, "wednesday": 2, "thur": 3, "thurs": 3, "thursday": 3}
WEEKDAYS = [0, 1, 2, 3, 4]
WEEKEND = [5, 6]
_GROUPS = {
    "all": [], "daily": [], "everyday": [], "每天": [],
    "weekdays": WEEKDAYS, "weekday": WEEKDAYS, "平日": WEEKDAYS, "工作日": WEEKDAYS,
    "weekend": WEEKEND, "weekends": WEEKEND, "假日": WEEKEND, "週末": WEEKEND, "周末": WEEKEND,
}
_PREFIX = re.compile(r"^(?:禮拜|礼拜|星期|週|周)")
DAYS_HELP = "要是 平日、週末、每天，或用逗號分開的星期（例如 mon,wed,fri 或 一,三,五）"


def _one_day(token: str) -> Optional[int]:
    t = token.strip().lower()
    for i, name in enumerate(_DAY_NAMES):
        if t in (name, name + "day"):
            return i
    if t in _LONG:
        return _LONG[t]
    t = _PREFIX.sub("", t)
    if t == "天":
        return 6
    return _DAY_CHARS.index(t) if len(t) == 1 and t in _DAY_CHARS else None


def parse_days(spec: str) -> Optional[List[int]]:
    """'平日'、'週末'、'mon,wed,fri'、'一,三,五'、'週六'、'每天' → 星期的清單（0＝週一；每天＝[]）。看不懂＝None。"""
    s = str(spec or "").strip().lower()
    if not s:
        return None
    if s in _GROUPS:
        return list(_GROUPS[s])
    found = set()
    for part in re.split(r"[,，、/ ]+", s):
        if not part:
            continue
        d = _one_day(part)
        if d is None:
            return None
        found.add(d)
    return sorted(found) if found else None


def check_days(value: str) -> Optional[str]:
    """Field 的檢查：看得懂＝None。"""
    return None if parse_days(value) is not None else DAYS_HELP


def days_label(days) -> str:
    days = clean_days(days)
    if not days or len(days) == 7:
        return ""
    if days == WEEKDAYS:
        return "平日"
    if days == WEEKEND:
        return "週末"
    return "週" + "、".join(_DAY_CHARS[d] for d in days)


def runs_on(item: dict, weekday: int) -> bool:
    days = clean_days(item.get("days"))
    return not days or weekday in days


def is_paused(item: dict) -> bool:
    return bool(item.get("paused"))


def when_text(item: dict) -> str:
    if item.get("date"):
        return f"{item['date']} {item.get('time', '')}（一次）"
    label = days_label(item.get("days"))
    if not label:
        return f"每天 {item.get('time', '')}"
    return f"{'每' if label.startswith('週') and label not in ('週末',) else ''}{label} {item.get('time', '')}"


def next_at(item: dict, now: datetime) -> Optional[datetime]:
    """下一次的時刻（> 現在這一分鐘以前；今天已經跑過＝從明天找；限定星期就找下一個對的那天）。暫停中＝None。"""
    if is_paused(item):
        return None
    try:
        h, m = (int(x) for x in str(item.get("time", "")).split(":"))
    except ValueError:
        return None
    base = now.replace(second=0, microsecond=0)
    if item.get("date"):
        try:
            at = datetime.strptime(item["date"], "%Y-%m-%d").replace(hour=h, minute=m)
        except ValueError:
            return None
        return at if at >= base else None
    at = base.replace(hour=h, minute=m)
    if at < base or item.get("last_run") == now.strftime("%Y-%m-%d"):
        at += timedelta(days=1)
    for _ in range(7):
        if runs_on(item, at.weekday()):
            return at
        at += timedelta(days=1)
    return None


__all__ = ["DAYS_HELP", "PAUSE_AFTER", "WEEKDAYS", "WEEKEND", "check_days", "days_label", "is_paused", "next_at",
           "parse_days", "runs_on", "when_text"]
