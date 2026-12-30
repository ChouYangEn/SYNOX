"""
監工：`synox supervise`（登入時的工作排程器開它；docs/adr/0070）。開 `synox run`、當掉就退避重開，正常停止就不重開。

    pythonw -m synox supervise          ← 監工（沒有視窗；data/supervise.lock 只能一份）
      └─ python -m synox run            ← SYNOX 本體（Job Object：監工死了它也一起收，ADR 0064）
    pythonw -m synox tray               ← 托盤（選裝；監工開的，但不在 Job 裡：停了 SYNOX 托盤還在，可以按「啟動」）

跟其他程序說話**只用 data/ 裡的記號檔**（不開埠、不開具名管道；寫得進 data/ 的人本來就是這台的擁有者，跟 web-login 同一個信任根）：

    data/supervise.stop        正常停止（`synox stop`、Stop.bat、托盤「停止」、Update.bat 寫）：監工不重開、自己結束
    data/supervise.restart     請重開（托盤「重新啟動」、網頁「🔄 重新啟動」在監工底下時寫）：監工停掉本體、馬上再開
    data/update.inprogress     更新中（Update.bat 寫，換完檔 `synox autostart resume` 刪）：監工與托盤都結束、不重開，
                               放掉 .venv 的檔案鎖；超過 UPDATE_STALE 秒的當作殘骸（更新中途當掉留下的）

記號比監工晚出生才算（監工開始之前留下的 stop／restart 是殘骸，開始時清掉）。

當掉（沒有記號就結束）：等 BACKOFF 秒再開（連續第幾次就等第幾格）；本體跑超過 HEALTHY 秒才算「好了」、重新計數；
一小時最多 MAX_PER_HOUR 次，超過就放棄、監工結束（托盤顯示黃色、說原因）。每次重開／放棄都寫一行安全紀錄
（guard/audit 同格式的 data/security_audit.jsonl；只有事件、結束碼、次數，不寫任何訊息內容）。

data/supervise.json（ADR 0044：schema_version、讀時升級、太新＝不讀不寫）：最近一小時的重開時間、上次結束的原因、放棄了沒有。

測試把 spawn（開子程序）、clock、sleep、alive 全換成假的；這個檔不會在測試裡開任何真的程序。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from typing import Callable, Dict, List, Optional

from synox.datastore.migrate import FAILED, TOO_NEW, Chain, JsonCodec, upgrade_file
from synox.datastore.versioned import atomic_write_bytes

STOP_MARK = "supervise.stop"
RESTART_MARK = "supervise.restart"
UPDATE_MARK = "update.inprogress"
LOCK_FILE = "supervise.lock"
TRAY_LOCK = "tray.lock"
STATE_FILE = "supervise.json"
RUN_LOG = os.path.join("logs", "supervise-run.log")
RUN_LOG_MAX = 2 * 1024 * 1024

BACKOFF = (5, 30, 120, 300)          # 秒：連續第 1、2、3、4+ 次當掉之後等多久
HEALTHY = 600                        # 秒：跑這麼久才算好了（連續計數歸零）
MAX_PER_HOUR = 6
UPDATE_STALE = 3600                  # 秒：更新記號放這麼久還在＝殘骸
STOP_GRACE = 20                      # 秒：看到停止記號、本體還沒結束，最多等這麼久再自己收
POLL = 1.0
# 使用者按了視窗右上角的 ✕（主控台關掉）：Windows 給的結束碼 STATUS_CONTROL_C_EXIT。跟 Start.bat 一樣＝停止，不是當掉
WINDOW_CLOSED = (0xC000013A, -1073741510)
SELFCHECK_EXIT = 3                   # synox.selfcheck.EXIT_CODE（ADR 0080；這裡寫死，監工不 import 自檢模組也認得）

STATE = Chain("supervise", current=1, title="監工狀態 supervise.json")


@STATE.step(0)
def _state_v0(data):
    """0 → 1：沒有版本號的舊檔（這個檔一開始就是 v1；照 ADR 0044 每個版本都升得上來）。"""
    if not isinstance(data.get("restarts"), list):
        data["restarts"] = []
    return data


# ── 記號檔 ───────────────────────────────────────────────────────────

def mark_path(data_dir: str, name: str) -> str:
    return os.path.join(data_dir, name)


def write_mark(data_dir: str, name: str, by: str, clock: Callable[[], float] = time.time) -> str:
    """寫一個記號（內容只有誰寫的、什麼時候；監工只看它在不在、什麼時候寫的）。"""
    path = mark_path(data_dir, name)
    os.makedirs(data_dir, exist_ok=True)
    atomic_write_bytes(path, json.dumps({"by": str(by)[:20], "at": clock(), "pid": os.getpid()}).encode("utf-8"))
    return path


def mark_time(data_dir: str, name: str) -> Optional[float]:
    """記號寫的時間（內容的 at；讀不懂就用檔案時間）；沒有記號＝None。"""
    path = mark_path(data_dir, name)
    try:
        with open(path, "r", encoding="utf-8") as f:
            at = json.load(f).get("at")
        if isinstance(at, (int, float)) and not isinstance(at, bool):
            return float(at)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError):
        pass
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def clear_mark(data_dir: str, name: str) -> None:
    try:
        os.remove(mark_path(data_dir, name))
    except OSError:
        pass


def updating(data_dir: str, clock: Callable[[], float] = time.time) -> bool:
    """Update.bat 正在換檔（記號還新鮮）。"""
    at = mark_time(data_dir, UPDATE_MARK)
    return at is not None and clock() - at < UPDATE_STALE


# ── 誰在跑 ───────────────────────────────────────────────────────────

def _alive_default(pid: int, created) -> bool:
    from isdtelekit.host.lock import _alive
    return _alive(int(pid), created)


def held_pid(path: str, alive: Optional[Callable] = None) -> Optional[int]:
    """鎖檔（host.lock、supervise.lock、tray.lock）記的那一支還活著就回 pid。"""
    from isdtelekit.core.jsonstore import load_json
    held = load_json(path, {})
    pid = held.get("pid") if isinstance(held, dict) else None
    if not pid:
        return None
    try:
        return int(pid) if (alive or _alive_default)(int(pid), held.get("created")) else None
    except (TypeError, ValueError):
        return None


def supervisor_pid(data_dir: str, alive: Optional[Callable] = None) -> Optional[int]:
    return held_pid(os.path.join(data_dir, LOCK_FILE), alive)


def tray_pid(data_dir: str, alive: Optional[Callable] = None) -> Optional[int]:
    return held_pid(os.path.join(data_dir, TRAY_LOCK), alive)


# ── 狀態檔 ───────────────────────────────────────────────────────────

def read_state(data_dir: str) -> dict:
    """data/supervise.json（讀時升級；太新、壞掉＝空的，而且不寫：見 save_state）。"""
    path = os.path.join(data_dir, STATE_FILE)
    if not os.path.exists(path):
        return {}
    out = upgrade_file(path, STATE, JsonCodec())
    if out.action in (TOO_NEW, FAILED):
        return {"_frozen": True}
    try:
        with open(path, "rb") as f:
            data = JsonCodec().decode(f.read(), STATE_FILE)
        return data if isinstance(data, dict) else {}
    except Exception:                                      # noqa: BLE001 — 看不懂就當沒有（下次寫會蓋掉）
        return {}


def save_state(data_dir: str, state: dict) -> None:
    if state.get("_frozen"):
        return
    data = STATE.upgrade_data({"schema_version": STATE.current,
                               "restarts": [float(t) for t in state.get("restarts", []) if isinstance(t, (int, float))],
                               "last": str(state.get("last", ""))[:40],
                               "last_code": state.get("last_code") if isinstance(state.get("last_code"), int) else None,
                               "gave_up": state.get("gave_up") is True,
                               "at": float(state.get("at") or 0.0)})
    try:
        os.makedirs(data_dir, exist_ok=True)
        atomic_write_bytes(os.path.join(data_dir, STATE_FILE), JsonCodec().encode(data))
    except Exception:                                      # noqa: BLE001
        logging.exception("[SUPERVISE] cannot write %s", STATE_FILE)


def _audit(data_dir: str, event: str, **fields) -> None:
    """安全紀錄一行（跟 guard/audit 同一個檔、同一個格式；不寫任何訊息內容）。"""
    try:
        from synox.guard.audit import FILE, Audit
        nums = {k: v for k, v in fields.items() if k not in ("ok", "code") and isinstance(v, (int, float))}
        Audit(os.path.join(data_dir, FILE)).write(event, origin="supervise", ok=fields.get("ok", True) is True,
                                                  code=str(fields.get("code", "")), **nums)
    except Exception:                                      # noqa: BLE001 — 紀錄失敗不擋監工
        logging.warning("[SUPERVISE] audit write failed", exc_info=True)


# ── 停止（`synox stop`、Stop.bat、托盤「停止」、Update.bat 共用）─────────

def request_stop(data_dir: str, *, by: str = "stop", for_update: bool = False,
                 alive: Optional[Callable] = None, kill: Optional[Callable[[int], None]] = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, wait: float = STOP_GRACE) -> List[str]:
    """停掉 SYNOX：先寫記號（監工看到就不重開）→ 停本體（host.lock 記的那一支，整棵樹）→ 監工還在就等它自己結束。
    for_update：Update.bat 用——多寫更新記號，連托盤也要結束，兩個都等到真的不在（逾時就直接停掉，都是 SYNOX 自己的程序），
    換檔時才不會被 .venv 的檔案鎖住。回傳給人看的每一行。"""
    alive = alive or _alive_default
    kill = kill or _kill_pid
    lines: List[str] = []
    if for_update:
        write_mark(data_dir, UPDATE_MARK, by, wall)
    sup = supervisor_pid(data_dir, alive)
    if sup:
        write_mark(data_dir, STOP_MARK, by, wall)
    host = os.path.join(data_dir, "host.lock")
    pid = held_pid(host, alive)
    if pid:
        kill(pid)
        try:
            os.remove(host)
        except OSError:
            pass
        lines.append(f"🛑 SYNOX 停了（pid {pid}）。")
    waits = [("監工", LOCK_FILE)] + ([("托盤", TRAY_LOCK)] if for_update else [])
    for label, lock in waits:
        other = held_pid(os.path.join(data_dir, lock), alive)
        if not other:
            continue
        end = clock() + wait
        while clock() < end and held_pid(os.path.join(data_dir, lock), alive):
            sleep(0.5)
        if held_pid(os.path.join(data_dir, lock), alive):
            kill(other)
            lines.append(f"{label}等太久沒有自己結束，直接停掉了（pid {other}）。")
        else:
            lines.append(f"{label}也結束了（不會再自己開回來）。")
    if not lines:
        lines.append("SYNOX 沒有在跑。")
    return lines


def _kill_pid(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:  # pragma: no cover
        os.kill(int(pid), 15)


# ── 監工 ─────────────────────────────────────────────────────────────

def run_argv(python: str, config_path: str = "") -> List[str]:
    return [python, "-m", "synox"] + (["--config", config_path] if config_path else []) + ["run"]


def console_python(executable: str = sys.executable) -> str:
    """監工是 pythonw 開的；本體用同一個資料夾的 python.exe（它會寫主控台，重導到記錄檔，不開視窗）。"""
    folder, name = os.path.split(executable)
    if name.lower() == "pythonw.exe":
        cand = os.path.join(folder, "python.exe")
        if os.path.exists(cand):
            return cand
    return executable


class Supervisor:

    def __init__(self, root: str, data_dir: str, *, config_path: str = "",
                 spawn: Optional[Callable[..., object]] = None, start_tray: Optional[Callable[[], None]] = None,
                 envcheck: Optional[Callable[[], None]] = None, kill: Optional[Callable[[object], None]] = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                 alive: Optional[Callable] = None, python: Optional[str] = None,
                 claim: Optional[Callable[[str], Optional[int]]] = None,
                 release: Optional[Callable[[str], None]] = None, out: Callable[[str], None] = print,
                 visible: bool = False):
        self.root = root
        self.data_dir = data_dir
        self.config_path = config_path
        self.spawn = spawn or self._spawn
        self.start_tray = start_tray
        self.envcheck = envcheck
        self.kill = kill or self._kill
        self.clock = clock
        self.sleep = sleep
        self.alive = alive or _alive_default
        self.python = python or console_python()
        self.claim = claim
        self.release = release
        self.out = out
        self.visible = visible           # 沒裝托盤＝SYNOX 開一個最小化的視窗（沒有隱藏的背景程式，AGENT.md invariant 5）
        self.started = 0.0
        self.state: dict = {}

    # 真的開與收（測試換掉）
    def _spawn(self, argv: List[str]):
        from synox import procs
        env = dict(os.environ, SYNOX_LAUNCHER="supervisor", SYNOX_NO_BROWSER="1", SYNOX_NO_BANNER="1",
                   PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        if self.visible:                 # 跟 Start.bat 一樣：最小化、不搶焦點的 SYNOX 視窗，訊息印在視窗裡
            info = None
            if os.name == "nt":
                info = subprocess.STARTUPINFO()
                info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                info.wShowWindow = 7     # SW_SHOWMINNOACTIVE
            return procs.spawn_tree(argv, console=True, cwd=self.root, env=env, startupinfo=info)
        log = os.path.join(self.data_dir, RUN_LOG)
        os.makedirs(os.path.dirname(log), exist_ok=True)
        try:
            if os.path.getsize(log) > RUN_LOG_MAX:
                os.replace(log, log + ".1")
        except OSError:
            pass
        f = open(log, "ab")
        try:
            return procs.spawn_tree(argv, cwd=self.root, env=env, stdin=subprocess.DEVNULL, stdout=f,
                                    stderr=subprocess.STDOUT)
        finally:
            f.close()

    @staticmethod
    def _kill(proc) -> None:
        from synox import procs
        procs.kill_tree(proc)

    # 記號
    def _fresh(self, name: str) -> bool:
        at = mark_time(self.data_dir, name)
        return at is not None and at >= self.started

    def _stopping(self) -> Optional[str]:
        if updating(self.data_dir, self.clock):
            return "update"
        if self._fresh(STOP_MARK):
            return "stop"
        return None

    def _note(self, last: str, code: Optional[int] = None, gave_up: bool = False) -> None:
        self.state.update(last=last, last_code=code, gave_up=gave_up, at=self.clock())
        save_state(self.data_dir, self.state)

    def _recent(self) -> List[float]:
        now = self.clock()
        return [t for t in self.state.get("restarts", []) if isinstance(t, (int, float)) and now - t < 3600]

    def _wait(self, seconds: float) -> Optional[str]:
        """等 seconds 秒；中途有停止／更新記號就回原因。"""
        end = self.clock() + seconds
        while self.clock() < end:
            why = self._stopping()
            if why:
                return why
            self.sleep(POLL)
        return self._stopping()

    def _host_running(self) -> Optional[int]:
        return held_pid(os.path.join(self.data_dir, "host.lock"), self.alive)

    def run(self) -> int:
        from isdtelekit.host.lock import claim_lock, release_lock
        lock = os.path.join(self.data_dir, LOCK_FILE)
        os.makedirs(self.data_dir, exist_ok=True)
        other = (self.claim or claim_lock)(lock)
        if other:
            self.out(f"監工已經在跑了（pid {other}），不再開第二個。")
            return 0
        try:
            return self._run()
        finally:
            (self.release or release_lock)(lock)

    def _run(self) -> int:
        self.started = self.clock()
        self.state = read_state(self.data_dir)
        for name in (STOP_MARK, RESTART_MARK):                     # 監工開始之前留下的＝殘骸
            if mark_time(self.data_dir, name) is not None and not self._fresh(name):
                clear_mark(self.data_dir, name)
        if updating(self.data_dir, self.clock):
            self.out("SYNOX 正在更新（Update.bat），監工先不開；更新完會自己開回來。")
            return 0
        if self.start_tray is not None:
            try:
                self.start_tray()
            except Exception:                                      # noqa: BLE001 — 托盤是選裝的，開不起來不擋
                logging.warning("[SUPERVISE] tray did not start", exc_info=True)
        self.state["gave_up"] = False
        streak = 0
        first = True
        while True:
            why = self._stopping()
            if why:
                self._note(why)
                return 0
            other = self._host_running()
            if other:                                              # 別的地方開的（Start.bat）：不開第二支，等它結束
                why = self._wait(5)
                if why:
                    self._note(why)
                    return 0
                continue
            if first and self.envcheck is not None:
                try:
                    self.envcheck()
                except Exception:                                  # noqa: BLE001 — 跟 Start.bat 一樣：檢查失敗照常開
                    logging.warning("[SUPERVISE] envcheck failed", exc_info=True)
            first = False
            began = self.clock()
            try:
                proc = self.spawn(run_argv(self.python, self.config_path))
            except OSError as e:
                self.out(f"開不起來 SYNOX（{type(e).__name__}）。")
                code, reason = None, "spawn_failed"
            else:
                code, reason = self._watch(proc)
            if reason in ("stop", "update"):
                self._note(reason, code)
                _audit(self.data_dir, "supervise", ok=True, code=reason)
                return 0
            if reason == "selfcheck":
                self._note(reason, code, gave_up=True)
                _audit(self.data_dir, "supervise", ok=False, code=reason, exit=code)
                self.out("SYNOX 的程式檔自檢是紅燈（檔案跟發佈時不一樣），監工不再開它。跑 synox selfcheck 看是哪些檔。")
                return 1
            if reason == "restart":
                _audit(self.data_dir, "supervise", ok=True, code="restart", exit=code)
                self._note("restart", code)
                streak = 0
                continue
            # 當掉（沒有記號就結束了）
            if self.clock() - began >= HEALTHY:
                streak = 0
            recent = self._recent()
            if len(recent) >= MAX_PER_HOUR:
                self._note("gave_up", code, gave_up=True)
                _audit(self.data_dir, "supervise", ok=False, code="gave_up", exit=code, count=len(recent))
                self.out(f"SYNOX 一小時內當掉 {len(recent)} 次，監工先放棄（不再自己重開）。看 data/{RUN_LOG} 的最後幾行。")
                return 1
            delay = BACKOFF[min(streak, len(BACKOFF) - 1)]
            streak += 1
            self.state["restarts"] = recent + [self.clock()]
            self._note("crash", code)
            _audit(self.data_dir, "supervise", ok=False, code="crash", exit=code, wait=delay)
            why = self._wait(delay)
            if why:
                self._note(why, code)
                return 0

    def _watch(self, proc):
        """等本體結束。回 (結束碼, 原因)：stop｜update｜restart｜crash。"""
        asked_at = None
        while True:
            code = proc.poll()
            if code is not None:
                self._release(proc)
                why = self._stopping()
                if why:
                    return code, why
                if self._fresh(RESTART_MARK):
                    clear_mark(self.data_dir, RESTART_MARK)
                    return code, "restart"
                if self.visible and code in WINDOW_CLOSED:   # 使用者關掉了 SYNOX 視窗＝停止
                    return code, "stop"
                if code == SELFCHECK_EXIT:                    # 程式檔自檢紅燈（ADR 0080）：重開也一樣，不重開
                    return code, "selfcheck"
                return code, "crash"
            why = self._stopping()
            if why:                                           # 停止的人（synox stop）會自己停本體；太久沒停就自己收
                asked_at = asked_at if asked_at is not None else self.clock()
                if self.clock() - asked_at >= STOP_GRACE:
                    self.kill(proc)
            elif self._fresh(RESTART_MARK):                   # 托盤「重新啟動」：本體還在跑 → 由監工停掉再開
                self.kill(proc)
            self.sleep(POLL)

    @staticmethod
    def _release(proc) -> None:
        try:
            from synox import procs
            procs.release(proc)
        except Exception:                                     # noqa: BLE001
            pass


# ── 托盤（監工開機時順便開；選裝）─────────────────────────────────────

def tray_available() -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec("pystray") is not None and importlib.util.find_spec("PIL") is not None
    except (ImportError, ValueError):
        return False


def start_tray_detached(root: str, data_dir: str, config_path: str = "", *,
                        available: Callable[[], bool] = tray_available,
                        popen: Optional[Callable[..., object]] = None, alive: Optional[Callable] = None) -> bool:
    """托盤沒在跑、而且裝了 pystray 才開（pythonw、不在監工的 Job 裡）。回有沒有開。"""
    if tray_pid(data_dir, alive) or not available():
        return False
    exe = sys.executable
    folder, name = os.path.split(exe)
    if name.lower() == "python.exe" and os.path.exists(os.path.join(folder, "pythonw.exe")):
        exe = os.path.join(folder, "pythonw.exe")
    argv = [exe, "-m", "synox"] + (["--config", config_path] if config_path else []) + ["tray"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0) \
        | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    (popen or subprocess.Popen)(argv, cwd=root, creationflags=flags, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def start_supervisor_detached(root: str, config_path: str = "", *, popen: Optional[Callable[..., object]] = None) -> None:
    """托盤「啟動」：開一個監工（pythonw；監工自己有 supervise.lock，重複開也只會有一個）。"""
    exe = sys.executable
    folder, name = os.path.split(exe)
    if name.lower() == "python.exe" and os.path.exists(os.path.join(folder, "pythonw.exe")):
        exe = os.path.join(folder, "pythonw.exe")
    argv = [exe, "-m", "synox"] + (["--config", config_path] if config_path else []) + ["supervise"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0) \
        | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    (popen or subprocess.Popen)(argv, cwd=root, creationflags=flags, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def status(data_dir: str, alive: Optional[Callable] = None) -> Dict[str, object]:
    """給 autostart status、托盤、doctor 看的一小段。"""
    st = read_state(data_dir)
    return {"supervisor": supervisor_pid(data_dir, alive), "tray": tray_pid(data_dir, alive),
            "running": held_pid(os.path.join(data_dir, "host.lock"), alive),
            "last": st.get("last", ""), "gave_up": st.get("gave_up") is True,
            "updating": updating(data_dir)}


__all__ = ["BACKOFF", "LOCK_FILE", "MAX_PER_HOUR", "RESTART_MARK", "STATE", "STOP_MARK", "Supervisor", "TRAY_LOCK",
           "UPDATE_MARK", "clear_mark", "mark_time", "read_state", "request_stop", "save_state", "start_tray_detached",
           "status", "supervisor_pid", "tray_pid", "updating", "write_mark"]
