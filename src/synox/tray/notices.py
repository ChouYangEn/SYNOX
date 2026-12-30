"""
收件夾紙條的「電腦提醒」：托盤跳一則 Windows 桌面通知（擁有者 2026-12-29 決定：紙條不轉手機，只在網頁通知中心＋電腦提醒）。

    put(data_dir, name)        SYNOX（notify/inbox.py）：一張紙條顯示進網頁 🔔 之後叫；托盤開著才寫一個小檔
    take(data_dir)             托盤（tray/app.py，每 POLL_S 秒）：讀走全部、刪掉 → [名字]
    text_for(names)            給托盤跳的那一句

**只說「有一張來自 <名字>（來源未驗證）的通知」**：不帶紙條的內文、沒有按鈕、點了也不做任何事（內文只在網頁 🔔 看）。
跟托盤之間照 ADR 0070 決定 6 只用 data/ 的小檔（不開埠、不開具名管道）：data/tray_notices/<時間>-<亂數>.json＝{"v": 1, "from": 名字}。
名字在寫和讀兩邊都照收件夾的名字規則（sdk.author.INBOX_NAME_RE）再檢查一次；檔案太大、是連結、太舊、版本不認得＝丟掉。
托盤沒開＝不寫（不會堆檔）；資料夾裡最多留 MAX_FILES 個，多的不寫。
"""

from __future__ import annotations

import json
import os
import secrets
import stat
import time
from typing import Callable, List, Optional

FOLDER = "tray_notices"
VERSION = 1
MAX_FILES = 20                  # 資料夾裡最多幾個（托盤沒在讀時不會一直堆）
MAX_BYTES = 512                 # 一個檔最多幾個位元組（裡面只有名字）
MAX_AGE_S = 10 * 60             # 超過 10 分鐘還沒被托盤讀走的不跳（托盤剛開起來不要跳一堆舊的）
TITLE = "SYNOX"
ONE = "有一張來自「{name}」（來源未驗證）的通知"
MANY = "有 {n} 張來自{names}（來源未驗證）的通知"


def _name_ok(name) -> bool:
    from synox.sdk import author
    return isinstance(name, str) and bool(author.INBOX_NAME_RE.fullmatch(name))


def folder(data_dir: str) -> str:
    return os.path.join(data_dir, FOLDER)


def put(data_dir: str, name: str, *, tray_running: Optional[Callable[[str], bool]] = None,
        clock: Callable[[], float] = time.time) -> bool:
    """寫一張給托盤的小檔。托盤沒開、名字不合、資料夾滿了、寫不進去＝不寫（回 False）。"""
    if not _name_ok(name):
        return False
    running = tray_running or _tray_running
    try:
        if not running(data_dir):
            return False
        box = folder(data_dir)
        os.makedirs(box, exist_ok=True)
        if len([n for n in os.listdir(box) if n.endswith(".json")]) >= MAX_FILES:
            return False
        base = f"{int(clock() * 1000)}-{secrets.token_hex(4)}.json"
        tmp = os.path.join(box, "." + base + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"v": VERSION, "from": name}, f)
        os.replace(tmp, os.path.join(box, base))
        return True
    except OSError:
        return False


def take(data_dir: str, *, clock: Callable[[], float] = time.time) -> List[str]:
    """讀走全部（照時間順序）、每個都刪掉。回還新、格式對、名字合規則的那幾個名字。"""
    box = folder(data_dir)
    try:
        names = sorted(n for n in os.listdir(box) if n.endswith(".json") and not n.startswith("."))
    except OSError:
        return []
    out: List[str] = []
    now = clock()
    for fname in names:
        path = os.path.join(box, fname)
        try:
            st = os.lstat(path)
            ok = stat.S_ISREG(st.st_mode) and st.st_size <= MAX_BYTES and now - st.st_mtime <= MAX_AGE_S
            data = None
            if ok:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.loads(f.read(MAX_BYTES + 1))
        except (OSError, ValueError):
            data = None
        try:
            os.remove(path)
        except OSError:
            pass
        if isinstance(data, dict) and data.get("v") == VERSION and _name_ok(data.get("from")):
            out.append(data["from"])
    return out


def text_for(names: List[str]) -> str:
    """托盤跳的那一句（只有寄件的名字，沒有內文）。"""
    if not names:
        return ""
    if len(names) == 1:
        return ONE.format(name=names[0])
    seen: List[str] = []
    for n in names:
        if n not in seen:
            seen.append(n)
    shown = "、".join(f"「{n}」" for n in seen[:3]) + ("等" if len(seen) > 3 else "")
    return MANY.format(n=len(names), names=shown)


def _tray_running(data_dir: str) -> bool:
    from synox import supervise
    return supervise.tray_pid(data_dir) is not None


__all__ = ["FOLDER", "MAX_FILES", "TITLE", "folder", "put", "take", "text_for"]
