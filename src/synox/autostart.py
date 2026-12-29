r"""
登入時自動啟動（常駐）：Windows 工作排程器的「登入時」工作（docs/adr/0070）。

    synox autostart status        看現在的狀態（只讀）
    synox autostart on            建工作：本人登入時、最低權限（不是系統管理員）、不存密碼，執行
                                  `<SYNOX>\.venv\Scripts\pythonw.exe -m synox supervise`（監工；當掉會重開、托盤一起開）
                                  只能在這台電腦前、本人在終端機打字確認；SYNOX 拿著系統管理員權限、或別的帳號寫得進 SYNOX
                                  資料夾 → 拒絕（osident.py）。開好之後收掉舊的「啟動」資料夾 SYNOX.cmd／.lnk（不要兩個都開）
    synox autostart off           刪掉這一份的工作（不需要確認：只會變少）
    enable_from_setup / disable_from_setup   安裝精靈與 Setup.bat 的「開機自動啟動」勾選（同一套檢查；舊的「啟動」資料夾收掉）
    synox autostart resume        （Update.bat 用）清掉更新記號；裝成開機服務就請 Windows 開服務（回 0）；有登記工作就請
                                  排程器開它（回 0），都沒有回 3（照舊 Start.bat）
跟「開機服務」（service.py，ADR 0073）二選一：這一份裝成服務時 `on` 拒絕。

工作的設定（task_xml，純函式；測試逐欄位驗）：LogonTrigger＋UserId＝本人 SID、InteractiveToken、LeastPrivilege、
ExecutionTimeLimit=PT0S（預設 72 小時會被停）、IgnoreNew、電池不擋、RestartOnFailure 3 次、**不隱藏**（使用者在工作排程器
看得到、自己刪得掉）。工作名稱 `SYNOX (<資料夾雜湊 8 碼>)`，放在根資料夾。

跟工作排程器說話一律經過 Scheduler 介面：真的是 SchtasksScheduler（schtasks.exe），測試一律換成假的
（tests/conftest.py 的 _no_real_task_scheduler）。
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
from typing import Callable, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

TASK_PREFIX = "SYNOX ("
NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
DESCRIPTION = ("SYNOX: start at sign-in with normal (not administrator) rights; restarts SYNOX if it crashes. "
               "Created by 'synox autostart on'. Turn off with 'synox autostart off' or delete this task.")


# ── 工作的內容（純函式）─────────────────────────────────────────────

def folder_hash(root: str) -> str:
    key = os.path.normcase(os.path.abspath(root)).rstrip("\\/")
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def task_name(root: str) -> str:
    return f"{TASK_PREFIX}{folder_hash(root)})"


def pythonw(root: str) -> str:
    return os.path.join(os.path.abspath(root), ".venv", "Scripts", "pythonw.exe")


def task_xml(root: str, user_sid: str, *, python: Optional[str] = None) -> str:
    """工作排程器 XML（schtasks /create /xml 吃 UTF-16）。user_sid：本人（觸發與身分都只有這個人）。"""
    if not re.fullmatch(r"S-1-[0-9-]+", user_sid or ""):
        raise ValueError("user_sid must be a SID string")
    root = os.path.abspath(root)
    exe = python or pythonw(root)
    e = escape
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="{NS}">
  <RegistrationInfo>
    <Description>{e(DESCRIPTION)}</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{e(user_sid)}</UserId>
      <Delay>PT15S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{e(user_sid)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>"{e(exe)}"</Command>
      <Arguments>-m synox supervise</Arguments>
      <WorkingDirectory>{e(root)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def parse_task(xml_text: str) -> Dict[str, str]:
    """工作排程器 XML → {"command", "arguments", "workdir", "runlevel", "logon", "hidden"}（看不懂的欄位是 ""）。"""
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", xml_text.lstrip("\ufeff"))
    root = ET.fromstring(text)

    def get(path: str) -> str:
        node = root.find(_ns(path))
        return (node.text or "").strip() if node is not None else ""
    return {"command": get("Actions/Exec/Command").strip('"'), "arguments": get("Actions/Exec/Arguments"),
            "workdir": get("Actions/Exec/WorkingDirectory"), "runlevel": get("Principals/Principal/RunLevel"),
            "logon": get("Principals/Principal/LogonType"), "hidden": get("Settings/Hidden")}


def _ns(path: str) -> str:
    return "/".join("{%s}%s" % (NS, part) for part in path.split("/"))


def points_here(info: Dict[str, str], root: str) -> bool:
    """這個工作是不是指著這一份 SYNOX（工作目錄＝root，或程式在 root 的 .venv 底下）。"""
    here = _norm(root if re.match(r"^[A-Za-z]:", root) else os.path.abspath(root))
    wd = _norm(info.get("workdir", "")) if info.get("workdir") else ""
    cmd = _norm(info.get("command", "")) if info.get("command") else ""
    return bool(wd and wd == here) or bool(cmd and cmd.startswith(here + "\\"))


def _norm(path: str) -> str:
    """Windows 的路徑比較（不分大小寫、斜線一律反斜線）；在別的系統跑測試也一樣。"""
    return path.replace("/", "\\").rstrip("\\").lower()


def folder_of(info: Dict[str, str]) -> str:
    wd = info.get("workdir", "")
    if wd:
        return wd
    cmd = info.get("command", "")
    m = re.match(r"(.+?)[\\/]\.venv[\\/]", cmd, flags=re.I)
    return m.group(1) if m else ""


# ── 工作排程器介面 ───────────────────────────────────────────────────

class SchedulerError(OSError):
    pass


class Scheduler:
    """跟工作排程器說話的介面。真的＝SchtasksScheduler；測試＝FakeScheduler（tests/）。"""

    def create(self, name: str, xml_text: str) -> None: ...
    def delete(self, name: str) -> None: ...
    def query_xml(self, name: str) -> Optional[str]: ...
    def names(self) -> List[str]: ...
    def run(self, name: str) -> None: ...


def _decode(blob: bytes) -> str:
    if blob[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return blob.decode("utf-16")
    for enc in ("utf-8", "mbcs" if sys.platform == "win32" else "latin-1"):
        try:
            return blob.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return blob.decode("utf-8", errors="replace")


class SchtasksScheduler(Scheduler):
    """Windows 內建的 schtasks.exe（不需要系統管理員：替自己登記最低權限的工作）。"""

    def __init__(self, run: Callable[..., subprocess.CompletedProcess] = subprocess.run):
        self._run_proc = run

    def _schtasks(self, *args: str) -> subprocess.CompletedProcess:
        try:
            return self._run_proc(["schtasks", *args], capture_output=True, timeout=60,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as e:
            raise SchedulerError(str(e))

    @staticmethod
    def _err(out) -> str:
        return _decode(out.stderr or out.stdout or b"").strip()[-300:] or f"schtasks exit {out.returncode}"

    def create(self, name: str, xml_text: str) -> None:
        fd, path = tempfile.mkstemp(prefix="synox-task-", suffix=".xml")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(xml_text.encode("utf-16"))               # 帶 BOM 的 UTF-16（跟 XML 宣告一致）
            out = self._schtasks("/Create", "/TN", name, "/XML", path, "/F")
            if out.returncode != 0:
                raise SchedulerError(self._err(out))
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def delete(self, name: str) -> None:
        out = self._schtasks("/Delete", "/TN", name, "/F")
        if out.returncode != 0 and self.query_xml(name) is not None:
            raise SchedulerError(self._err(out))

    def query_xml(self, name: str) -> Optional[str]:
        out = self._schtasks("/Query", "/TN", name, "/XML")
        if out.returncode != 0:
            return None
        return _decode(out.stdout or b"")

    def names(self) -> List[str]:
        out = self._schtasks("/Query", "/FO", "CSV", "/NH")
        if out.returncode != 0:
            raise SchedulerError(self._err(out))
        found = []
        for line in _decode(out.stdout or b"").splitlines():
            m = re.match(r'\s*"\\?(SYNOX \([0-9a-f]{8}\))"', line)
            if m and m.group(1) not in found:
                found.append(m.group(1))
        return found

    def run(self, name: str) -> None:
        out = self._schtasks("/Run", "/TN", name)
        if out.returncode != 0:
            raise SchedulerError(self._err(out))


def default_scheduler() -> Scheduler:
    """真的工作排程器（測試裡被 conftest 換掉）。"""
    return SchtasksScheduler()


# ── 開、關、看 ───────────────────────────────────────────────────────

def _is_windows() -> bool:
    """測試換掉這個（不要改全域的 os.name）。"""
    return os.name == "nt"


def status(root: str, scheduler: Optional[Scheduler] = None) -> Dict[str, object]:
    """{"supported", "registered", "here", "name", "others": [(名稱, 資料夾)], "error"}。"""
    out: Dict[str, object] = {"supported": _is_windows(), "registered": False, "here": False,
                              "name": task_name(root), "others": [], "error": ""}
    if not _is_windows():
        return out
    sch = scheduler or default_scheduler()
    try:
        text = sch.query_xml(task_name(root))
        if text is not None:
            out["registered"] = True
            try:
                out["here"] = points_here(parse_task(text), root)
            except ET.ParseError:
                out["here"] = False
        out["others"] = foreign_tasks(root, sch)
    except SchedulerError as e:
        out["error"] = str(e)
    return out


def foreign_tasks(root: str, scheduler: Scheduler) -> List[Tuple[str, str]]:
    """這台電腦上指著**別的**資料夾的 SYNOX 工作：[(名稱, 資料夾；看不出來＝"")]。"""
    mine = task_name(root)
    out = []
    for name in scheduler.names():
        if name == mine:
            continue
        text = scheduler.query_xml(name)
        folder = ""
        if text:
            try:
                info = parse_task(text)
                if points_here(info, root):
                    continue
                folder = folder_of(info)
            except ET.ParseError:
                pass
        out.append((name, folder))
    return out


def remove_foreign(root: str, scheduler: Optional[Scheduler] = None) -> List[str]:
    """一台一份（ADR 0062）：刪掉指著別的 SYNOX 資料夾的工作（不是改指：這一份要開的話另外 `autostart on`）。
    回給人看的每一行。看不出指著哪裡的也刪：名字是 SYNOX 自己取的，而且這台只該有一份。"""
    if not _is_windows():
        return []
    sch = scheduler or default_scheduler()
    lines = []
    try:
        for name, folder in foreign_tasks(root, sch):
            try:
                sch.delete(name)
                lines.append(f"刪掉別份 SYNOX 的登入時自動啟動（{folder or name}）。")
            except SchedulerError as e:
                lines.append(f"⚠️ 刪不掉別份 SYNOX 的登入時自動啟動 {name}：{e}")
    except SchedulerError:
        pass
    return lines


class Refused(Exception):
    """不開的原因（給人看的一段話）。"""


def check_can_enable(root: str, data_dir: str, *, ident=None, acl_api=None,
                     interactive: Optional[bool] = None) -> None:
    """開之前的全部檢查；不行就丟 Refused（原因是人話）。順序：Windows → 有 pythonw → 身分 → 人在電腦前 → 資料夾權限。"""
    from synox import osident
    if not _is_windows() and ident is None:
        raise Refused("登入時自動啟動目前只支援 Windows。")
    if not os.path.isfile(pythonw(root)):
        raise Refused(f"找不到 {pythonw(root)}（SYNOX 還沒用 Setup.bat 裝好？）。")
    ident = ident if ident is not None else osident.probe()
    why = osident.blocked(ident)
    if why:
        raise Refused(osident.REASONS[why])
    if interactive is None:
        interactive = bool(sys.stdin) and sys.stdin.isatty()
    if not interactive:
        raise Refused("這個開關只能由你本人在這台電腦前、在命令列視窗裡開（要打字確認）。")
    from synox import service
    if service.service_state(root) is not None:          # 二選一（ADR 0073 決定 5）
        raise Refused(f"這一份 SYNOX 已經裝成開機服務（{service.service_name(root)}）了；兩個只能開一個。"
                      "要改回登入時常駐：先 synox service uninstall，再 synox autostart on。")
    bad = osident.folder_problems(root, data_dir, ident.sid, api=acl_api)
    if bad:
        detail = "\n".join(f"  • {p}：{', '.join(osident.who(s) if s != '?' else '讀不到權限' for s in sids)}"
                           for p, sids in bad.items())
        raise Refused(osident.fix_hint(root) + "\n寫得進去的：\n" + detail)


def enable(root: str, data_dir: str, *, scheduler: Optional[Scheduler] = None, ident=None, acl_api=None,
           interactive: Optional[bool] = None, confirm: Optional[Callable[[str], bool]] = None,
           legacy_off: Optional[Callable[[], None]] = None) -> List[str]:
    """`synox autostart on`。檢查不過丟 Refused；使用者沒確認回 []。"""
    from synox import osident
    ident = ident if ident is not None else osident.probe()
    check_can_enable(root, data_dir, ident=ident, acl_api=acl_api, interactive=interactive)
    question = ("要讓這一份 SYNOX 在你登入 Windows 時自動開（一般權限、當掉會自己重開、托盤一起開）嗎？\n"
                f"  SYNOX 資料夾：{os.path.abspath(root)}\n"
                "  之後要關：synox autostart off（或在工作排程器刪掉「SYNOX (…)」）。\n"
                "輸入 yes 再按 Enter＝開；其他＝不要：")
    if not (confirm or _confirm_yes)(question):
        return []
    sch = scheduler or default_scheduler()
    sch.create(task_name(root), task_xml(root, ident.sid))
    lines = [f"✅ 已經設好：你登入 Windows 時會自動開 SYNOX（工作排程器裡的「{task_name(root)}」）。"]
    lines += remove_foreign(root, sch)
    try:
        (legacy_off or _legacy_off)()
        lines.append("舊的「開機自動啟動」（啟動資料夾的 SYNOX.cmd）已經收掉，不會兩個一起開。")
    except OSError:
        pass
    return lines


def disable(root: str, *, scheduler: Optional[Scheduler] = None) -> List[str]:
    if not _is_windows():
        return ["登入時自動啟動目前只支援 Windows（這台沒有設）。"]
    sch = scheduler or default_scheduler()
    name = task_name(root)
    if sch.query_xml(name) is None:
        return ["這一份 SYNOX 沒有設登入時自動啟動。"]
    sch.delete(name)
    return [f"🛑 已經關掉登入時自動啟動（刪掉「{name}」）。現在開著的 SYNOX 不受影響；要停請用 Stop.bat。"]


def resume(root: str, data_dir: str, *, scheduler: Optional[Scheduler] = None) -> int:
    """Update.bat 換完檔：清掉更新記號；有這一份的工作就請排程器開（0），沒有回 3（呼叫端照舊開 Start.bat）。"""
    from synox import supervise
    supervise.clear_mark(data_dir, supervise.UPDATE_MARK)
    if not _is_windows():
        return 3
    from synox import service
    if service.service_state(root) is not None:          # 開機服務模式：請 Windows 把服務開回來（ADR 0073）
        try:
            service.start(root)
        except service.ControlError:
            return 3
        try:                                             # 托盤更新時讓位了：服務模式沒有監工幫忙開，這裡開回來
            if service.read_state(data_dir).get("tray_entry"):
                supervise.start_tray_detached(root, data_dir, "")
        except OSError:
            pass
        return 0
    sch = scheduler or default_scheduler()
    try:
        if sch.query_xml(task_name(root)) is None:
            return 3
        sch.run(task_name(root))
        return 0
    except SchedulerError:
        return 3


ON_COMMAND = r".venv\Scripts\python.exe -m synox autostart on"
OFF_COMMAND = r".venv\Scripts\python.exe -m synox autostart off"
MANUAL_HINT = ("沒有設定登入時自動啟動：先用桌面的 SYNOX 捷徑手動開。照上面的說明修好之後，在 SYNOX 資料夾開一般的命令列視窗"
               f"（不要用系統管理員）執行 {ON_COMMAND} 再開一次。")


def enable_from_setup(root: str, data_dir: str, *, scheduler: Optional[Scheduler] = None, ident=None, acl_api=None,
                      legacy_off: Optional[Callable[[], None]] = None) -> Tuple[bool, List[str]]:
    """安裝精靈完成頁（Tk 視窗）勾了「開機自動啟動」、按下完成：走 `enable` 的同一套檢查與建立。
    使用者在這台電腦的桌面上親手勾、親手按完成＝本人在電腦前的確認（取代命令列的打 yes；精靈沒有網路、AI 進得來的入口）。
    身分（系統管理員、系統帳號、背景工作階段）與資料夾權限檢查**照舊**，不過就不建、說清楚原因與手動開的方法。
    不管開成沒開成，舊的「啟動」資料夾捷徑都收掉（舊做法退休：不要兩個一起開，也不要在檢查不過時留著一條沒檢查過的路）。
    回 (開成了沒有, 給人看的每一行)。"""
    off = legacy_off or _legacy_off
    try:
        lines = enable(root, data_dir, scheduler=scheduler, ident=ident, acl_api=acl_api, interactive=True,
                       confirm=lambda _q: True, legacy_off=off)
        return True, lines
    except Refused as e:
        why = str(e)
    except SchedulerError as e:
        why = f"工作排程器沒有建好（{e}）。"
    try:
        off()
    except OSError:
        pass
    return False, [why, MANUAL_HINT]


def disable_from_setup(root: str, *, scheduler: Optional[Scheduler] = None,
                       legacy_off: Optional[Callable[[], None]] = None) -> List[str]:
    """精靈沒勾「開機自動啟動」：工作排程器的工作與舊的「啟動」資料夾捷徑都拿掉（只會變少）。"""
    lines: List[str] = []
    try:
        (legacy_off or _legacy_off)()
    except OSError:
        pass
    if not _is_windows():
        return lines
    try:
        sch = scheduler or default_scheduler()
        if sch.query_xml(task_name(root)) is not None:
            lines += disable(root, scheduler=sch)
    except SchedulerError as e:
        lines.append(f"⚠️ 關不掉登入時自動啟動（{e}）：可以自己打開「工作排程器」刪掉「{task_name(root)}」。")
    return lines


def legacy_present(folder: Optional[str] = None) -> bool:
    """舊的「開機自動啟動」（「啟動」資料夾的 SYNOX.cmd／.lnk）還在嗎。"""
    from synox.wizard import shortcuts
    folder = folder or shortcuts.startup_dir()
    return any(os.path.exists(os.path.join(folder, shortcuts.STARTUP_NAME + ext)) for ext in (".cmd", ".lnk"))


_HERE_CACHE: Dict[str, Tuple[float, Optional[bool]]] = {}
HERE_TTL = 60.0


def registered_here(root: str, *, scheduler: Optional[Scheduler] = None, ttl: float = HERE_TTL,
                    clock: Optional[Callable[[], float]] = None) -> Optional[bool]:
    """這一份有沒有登記「登入時自動啟動」（給鬧鐘提醒之類常常問的地方用：結果記 ttl 秒，不每次叫 schtasks）。
    不是 Windows＝None；讀不到工作排程器＝None（不知道）。"""
    if not _is_windows():
        return None
    import time as _time
    now = (clock or _time.monotonic)()
    key = os.path.normcase(os.path.abspath(root))
    hit = _HERE_CACHE.get(key)
    if hit is not None and scheduler is None and now - hit[0] < ttl:
        return hit[1]
    st = status(root, scheduler)
    value: Optional[bool] = None if st["error"] else bool(st["registered"] and st["here"])
    _HERE_CACHE[key] = (now, value)
    return value


def _confirm_yes(question: str) -> bool:
    try:
        return input(question).strip().lower() in ("yes", "y", "是", "好")
    except (EOFError, OSError):
        return False


def _legacy_off() -> None:
    from synox.wizard import shortcuts
    shortcuts.disable_autostart()


__all__ = ["MANUAL_HINT", "OFF_COMMAND", "ON_COMMAND", "Refused", "Scheduler", "SchedulerError", "SchtasksScheduler",
           "check_can_enable", "default_scheduler", "disable", "disable_from_setup", "enable", "enable_from_setup",
           "foreign_tasks", "legacy_present", "parse_task", "points_here", "registered_here", "remove_foreign", "resume",
           "status", "task_name", "task_xml"]
