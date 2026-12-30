"""
SYNOX 開的子程序與「要重開才放得掉」的東西：一本帳（docs/adr/0064）。

    spawn_tree(argv, popen=None, **kw)  開一個子程序，連它底下會開的整棵樹一起管：
                                        Windows＝先 suspended 開 → 放進 KILL_ON_JOB_CLOSE 的 Job Object → 放行
                                        （SYNOX 不管怎麼結束——正常、當掉、被 taskkill——Job 的 handle 一關，整棵樹跟著結束）；
                                        Job 建不起來（很舊的 Windows、SYNOX 自己在不准巢狀的 Job 裡）＝退回新的程序群組＋taskkill /T。
                                        POSIX＝新的 session（收的時候整組 killpg）。
    kill_tree(proc)                     殺掉 proc 與它底下的整棵樹；已經結束的什麼都不做（Job 在＝TerminateJobObject）。
    release(proc)                       程序結束之後放掉它的 Job（關 handle＝Job 裡還活著的孫程序一起結束）。
    track(kind, label, proc, kill)      登記一個正在跑的子程序（回一個號碼）；untrack(號碼) 拿掉。
    tracked(...)                        同上的 context manager。
    snapshot()                          現在登記著的子程序（給狀態頁、doctor、測試看）。
    listing()                           同上，多帶帳本的號碼（網頁「外部程式」清單用，docs/adr/0075）。
    stop(號碼, reason)                  停掉帳本上的**那一個**（不是帳本上的號碼＝什麼都不做；只停 SYNOX 自己開的）。
    kill_all(reason)                    全部收掉（app.on_stop 與 atexit 各叫一次；已經結束的跳過）。
    note_restart(key, text)             「這個只有重開 SYNOX 才放得掉」（例如移除、升級過的 Python 工具還留在記憶體裡）；
    restart_reasons()                   網頁的「🔄 重新啟動」那個小點與對話框列出來（web/restart.reasons_of）。

測試一律注入假的 popen／killer；這個檔在 Linux 上永遠不走 Windows 那條。
"""

from __future__ import annotations

import atexit
import itertools
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional

_JOB_ATTR = "_synox_job"           # spawn_tree 把 Job 掛在 Popen 物件上（kill_tree、release 用）


# ── 開與收 ───────────────────────────────────────────────────────────

def _window_flag(console: bool) -> int:
    """不開視窗（預設）；console＝開一個自己的主控台視窗（登入時常駐沒裝托盤時，SYNOX 要看得到，ADR 0070）。"""
    if console:
        return getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def tree_flags(console: bool = False) -> dict:
    """沒有 Job 時 Popen 的參數：子程序自成一組。Windows：不開視窗＋新的程序群組；POSIX：新的 session。"""
    if os.name == "nt":
        return {"creationflags": (_window_flag(console) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))}
    return {"start_new_session": True}


_job_broken = False                 # Job 建不起來過一次＝這次執行都不再試（只記一次 log）


def _make_job():
    """Windows 的 KILL_ON_JOB_CLOSE Job（照 isdtelekit.jobs.runner；只讀它、不改它）。建不起來回 None。"""
    global _job_broken
    if _job_broken or sys.platform != "win32":
        return None, 0
    try:
        from isdtelekit.jobs.runner import _CREATE_SUSPENDED, _WinJob
        return _WinJob(kill_on_close=True), _CREATE_SUSPENDED
    except Exception as e:                                # noqa: BLE001 — 任何原因都退回舊做法
        _job_broken = True
        logging.warning("[PROCS] no job object (%s): falling back to process groups + taskkill /T", e)
        return None, 0


def spawn_tree(argv: List[str], *, popen: Optional[Callable] = None, console: bool = False,
               **kwargs) -> subprocess.Popen:
    """開子程序（不經 shell）。popen：測試注入的假 Popen（注入了就不建 Job，參數照 tree_flags）。
    console：Windows 上給它一個自己的主控台視窗（看得到；預設不開視窗）。叫不起來丟 OSError（呼叫端照舊處理）。"""
    if isinstance(argv, (str, bytes)):
        raise TypeError("argv must be a list, never a shell string")
    if popen is not None:
        return popen(argv, **kwargs, **tree_flags(console))
    job, suspended = _make_job()
    if job is None:
        return subprocess.Popen(argv, **kwargs, **tree_flags(console))
    flags = _window_flag(console) | suspended
    try:
        proc = subprocess.Popen(argv, creationflags=flags, **kwargs)
    except BaseException:
        job.close()
        raise
    try:
        job.adopt(proc)                                   # 失敗時 adopt 自己殺掉程序、關掉 Job
    except OSError as e:
        global _job_broken
        _job_broken = True
        logging.warning("[PROCS] could not put the child in a job object (%s): falling back", e)
        return subprocess.Popen(argv, **kwargs, **tree_flags(console))
    setattr(proc, _JOB_ATTR, job)
    return proc


def kill_tree(proc) -> None:
    """殺掉 proc 與它底下的整棵程序樹；已經結束的什麼都不做（Job 一樣放掉）。
    Job 在＝TerminateJobObject（連已經脫離父子關係的孫程序也收）；沒有 Job：Windows＝taskkill /T /F；POSIX＝killpg(SIGKILL)。"""
    job = getattr(proc, _JOB_ATTR, None)
    if proc.poll() is not None:
        release(proc)
        return
    if job is not None:
        job.terminate()
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        os.killpg(proc.pid, getattr(signal, "SIGKILL", 9))


def release(proc) -> None:
    """程序結束之後放掉它的 Job：關 handle（KILL_ON_JOB_CLOSE＝Job 裡如果還有孫程序，一起結束）。沒有 Job＝什麼都不做。"""
    job = getattr(proc, _JOB_ATTR, None)
    if job is None:
        return
    try:
        setattr(proc, _JOB_ATTR, None)
    except Exception:
        pass
    try:
        job.close()
    except Exception:
        logging.exception("[PROCS] could not close a job object")


# ── 帳本 ─────────────────────────────────────────────────────────────

@dataclass
class Child:
    kind: str                       # claude_code、mcp、tunnel…
    label: str                      # 給人看的（不放參數、不放金鑰）
    pid: Optional[int]
    started: float                  # time.monotonic()
    kill: Callable[[], None] = field(repr=False, default=lambda: None)
    alive: Callable[[], bool] = field(repr=False, default=lambda: True)


_LOCK = threading.Lock()
_LIVE: Dict[int, Child] = {}
_IDS = itertools.count(1)


def track(kind: str, label: str, proc=None, kill: Optional[Callable[[], None]] = None) -> int:
    """登記一個正在跑的子程序。kill 沒給＝kill_tree(proc)。回號碼（untrack 用）。"""
    def default_kill() -> None:
        if proc is not None:
            kill_tree(proc)

    def alive() -> bool:
        try:
            return proc is None or proc.poll() is None
        except Exception:
            return False
    child = Child(kind, label, getattr(proc, "pid", None), time.monotonic(), kill or default_kill, alive)
    with _LOCK:
        token = next(_IDS)
        _LIVE[token] = child
    return token


def untrack(token: Optional[int]) -> None:
    if token is None:
        return
    with _LOCK:
        _LIVE.pop(token, None)


@contextmanager
def tracked(kind: str, label: str, proc=None, kill: Optional[Callable[[], None]] = None) -> Iterator[int]:
    token = track(kind, label, proc, kill)
    try:
        yield token
    finally:
        untrack(token)


def snapshot() -> List[dict]:
    """現在登記著、還活著的子程序：[{kind, label, pid, age_s}]（最舊的在前）。"""
    now = time.monotonic()
    with _LOCK:
        items = list(_LIVE.values())
    out = []
    for c in items:
        if c.alive():
            out.append({"kind": c.kind, "label": c.label, "pid": c.pid, "age_s": int(now - c.started)})
    return sorted(out, key=lambda d: -d["age_s"])


def listing() -> List[dict]:
    """現在登記著、還活著的子程序，帶帳本的號碼：[{id, kind, label, pid, age_s}]（最舊的在前）。
    只有 SYNOX 自己用 track() 登記的；不看系統的程序清單。"""
    now = time.monotonic()
    with _LOCK:
        items = list(_LIVE.items())
    out = []
    for token, c in items:
        if c.alive():
            out.append({"id": int(token), "kind": c.kind, "label": c.label, "pid": c.pid, "age_s": int(now - c.started)})
    return sorted(out, key=lambda d: -d["age_s"])


def stop(token: int, reason: str = "owner") -> Optional[dict]:
    """停掉帳本上號碼 token 的那一個（叫它登記時給的 kill：整棵樹）。回停掉的那一筆 {kind, label, pid}；
    帳本上沒有（不是 SYNOX 開的、已經結束、號碼不對）＝None，什麼都不做。kill 出錯照樣從帳本拿掉並往外丟。"""
    with _LOCK:
        child = _LIVE.get(token) if isinstance(token, int) and not isinstance(token, bool) else None
    if child is None:
        return None
    if not child.alive():
        untrack(token)
        return None
    try:
        child.kill()
    finally:
        untrack(token)
    logging.info("[PROCS] stopped %s (%s): %s", child.kind, child.label, reason)
    return {"kind": child.kind, "label": child.label, "pid": child.pid}


def counts() -> Dict[str, int]:
    """每一種現在有幾個（給狀態頁一行字用）。"""
    out: Dict[str, int] = {}
    for c in snapshot():
        out[c["kind"]] = out.get(c["kind"], 0) + 1
    return out


def kill_all(reason: str = "shutdown") -> int:
    """全部收掉、清空帳本。回收了幾個（已經結束的不算）。每一個各自 try（一個收不掉不影響別的）。"""
    with _LOCK:
        items = list(_LIVE.values())
        _LIVE.clear()
    n = 0
    for c in items:
        try:
            if not c.alive():
                continue
            c.kill()
            n += 1
        except Exception:
            logging.exception("[PROCS] could not stop %s (%s)", c.kind, c.label)
    if n:
        logging.info("[PROCS] stopped %d child process(es): %s", n, reason)
    return n


atexit.register(kill_all, "exit")      # 第二層保險（第一層是 app.on_stop；Windows 的 Job 是第三層：連當掉也收）


# ── 要重開才放得掉的 ─────────────────────────────────────────────────

_RESTART: Dict[str, str] = {}


def note_restart(key: str, text: str) -> None:
    """記一件「只有重新啟動 SYNOX 才放得掉」的事（同一個 key 只記一次，後來的字蓋掉前面的）。"""
    with _LOCK:
        _RESTART[str(key)] = str(text)


def restart_reasons() -> List[str]:
    with _LOCK:
        return [_RESTART[k] for k in sorted(_RESTART)]


def clear_restart() -> None:
    """測試用：清掉記的事（正式執行時重開本來就清掉了）。"""
    with _LOCK:
        _RESTART.clear()


__all__ = ["Child", "clear_restart", "counts", "kill_all", "kill_tree", "listing", "note_restart", "release",
           "restart_reasons", "snapshot", "spawn_tree", "stop", "track", "tracked", "tree_flags", "untrack"]
