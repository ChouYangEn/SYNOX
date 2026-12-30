r"""
開機服務（NSSM）：開機就跑、不用登入 Windows，而且**以低權限的專用身分**跑（docs/adr/0073、docs/service.md）。

    synox service status          看現在的狀態（只讀）
    synox service install         裝成 Windows 服務（本人在這台電腦前打 yes ＋ 按一次 UAC 的「是」）
    synox service uninstall       移除（按一次 UAC）
    synox service start | stop    啟動／停止（裝的時候給了本人「啟動／停止」權，不用每次跳 UAC）
    synox service repair          （更新後服務開不起來時）重新給服務帳號 SYNOX 資料夾與 Python 的權限（按一次 UAC）

身分：**虛擬帳號** `NT SERVICE\SYNOX-<資料夾雜湊 8 碼>`——Windows 自己管、沒有密碼、不在 Administrators、只有這個服務用。
不准用 LocalSystem、LocalService／NetworkService（很多服務共用）、使用者本人的帳號（本人是系統管理員時服務登入拿到完整
系統管理員權杖，UAC 不管服務登入）。osident.service_identity() 只對「這個資料夾的這個虛擬帳號、不在 Administrators、
權杖沒提權」放行 session 0；其他服務身分一律照舊擋。

跟「🔁 登入時常駐」（autostart.py，ADR 0070）**同時只能開一個**：裝服務時先關掉登入時的工作；服務裝著時 `autostart on` 拒絕。

NSSM 本身：**不自動下載**。使用者把官方的 `nssm-2.24-101-g897c7ad.zip`（或裡面的 win64\nssm.exe）放到 SYNOX 資料夾的
tools\nssm\ 底下（或用 --nssm 指定路徑）；SYNOX 比對釘死的 SHA-256（zip 的值取自 winget 官方清單；exe 的值是那個 zip 裡的
檔案），對不上就不裝。安裝（要系統管理員的那一步）由 setup/service.ps1 做：先把 nssm.exe 複製到只有系統管理員能改的
`%ProgramFiles%\SYNOX Service\`、**複製之後再驗一次雜湊**，才執行它（不在使用者寫得到的位置執行提權的程式）。

保管箱的主金鑰（DPAPI 綁 Windows 帳號）：服務的帳號解不開本人的 .synox.key，所以安裝時把金鑰交棒——本人這邊解開後寫一份
data/service-handoff.key，服務第一次啟動時用**它自己的** DPAPI 包成 data/.synox.key.svc，然後刪掉交棒檔（vault/keyring.py）。
兩份包的是同一把金鑰：本人的命令列與服務都讀得到同一個保管箱。

托盤（在本人的桌面）：狀態看 SCM（本人有查詢權）與 `/alive`；啟動／停止＝SCM；「打開網頁介面」照舊（一次性連結，寫進
data/web_tokens.json——本人與服務都寫得進 data/，信任根不變）。服務模式在「啟動」資料夾放 SYNOX-tray.cmd，只開托盤。

測試：跟 Windows 說話一律經過 ServiceControl（真的＝ScControl，`sc.exe`）與 elevate（真的＝ShellExecuteEx "runas"）；
tests/conftest.py 把它們換成假的，測試不會真的建服務、跳 UAC 或呼叫 nssm／sc。
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import subprocess
import sys
import time
import zipfile
from typing import Callable, Dict, List, Optional, Sequence

from synox.datastore.migrate import FAILED, TOO_NEW, Chain, JsonCodec, upgrade_file
from synox.datastore.versioned import atomic_write_bytes

NSSM_VERSION = "2.24-101-g897c7ad"
NSSM_ZIP_NAME = f"nssm-{NSSM_VERSION}.zip"
NSSM_ZIP_URL = f"https://nssm.cc/ci/{NSSM_ZIP_NAME}"
# winget-pkgs manifests/n/NSSM/NSSM/2.24-101-g897c7ad/NSSM.NSSM.installer.yaml 的 InstallerSha256（官方 zip）
NSSM_ZIP_SHA256 = "99f5045fffbffb745d67fe3a065a953c4a3d9c253b868892d9b685b0ee7d07b8"
NSSM_ZIP_MEMBER = f"nssm-{NSSM_VERSION}/win64/nssm.exe"
# 上面那個 zip 裡的 nssm.exe（win64；32 位元 Windows 才用 win32）
NSSM_EXE_SHA256 = {
    "eee9c44c29c2be011f1f1e43bb8c3fca888cb81053022ec5a0060035de16d848": "win64",
    "682f1025b4c410ae78b1c5bdc4de7ad315f2eff292c66947c13969930028c98d": "win32",
}
LOCAL_NSSM = os.path.join("tools", "nssm", "nssm.exe")      # 相對 SYNOX 資料夾

STATE_FILE = "service.json"
HANDOFF_FILE = "service-handoff.key"
LAUNCHER = "service"                                        # SYNOX_LAUNCHER（web/restart.py 的開法）
PS_SCRIPT = os.path.join("setup", "service.ps1")
TRAY_ENTRY = "SYNOX-tray.cmd"
INSTALL_LOG = os.path.join("logs", "service-install.log")
RUNNING_STATES = ("running", "start_pending", "stop_pending", "continue_pending", "pause_pending", "paused")
WAIT_POLL = 10.0                                            # 秒：服務等別人放掉 host.lock 時多久看一次

STATE = Chain("service", current=1, title="開機服務 service.json")


@STATE.step(0)
def _state_v0(data):
    """0 → 1：沒有版本號的舊檔（這個檔一開始就是 v1；照 ADR 0044 每個版本都升得上來）。"""
    data.setdefault("name", "")
    data.setdefault("account", "virtual")
    data.setdefault("installed_at", 0.0)
    data.setdefault("tray_entry", False)
    return data


TEXT = {
    "not_windows": "開機服務目前只支援 Windows。",
    "no_python": "找不到 {p}（SYNOX 還沒用 Setup.bat 裝好？）。",
    "not_here": "這個開關只能由你本人在這台電腦前、在命令列視窗裡開（要打字確認，還要按一次 Windows 的「是」）。",
    "already": "這一份 SYNOX 已經裝成開機服務了（{name}）。要重裝先 synox service uninstall。",
    "exists_other": "Windows 裡已經有一個叫 {name} 的服務，但不是這裡記錄的那一個。請先確認它是什麼，不要覆蓋。",
    "no_nssm": ("找不到 NSSM（把程式包成 Windows 服務的小工具）。SYNOX 不會自己下載它，請你自己準備：\n"
                "  1. 從官方 {url} 下載 {zip}；\n"
                "  2. 把整個 zip（或裡面的 win64\\nssm.exe）放到 SYNOX 資料夾的 tools\\nssm\\ 底下，或用 --nssm <路徑> 指定；\n"
                "  3. 再執行一次 synox service install。SYNOX 會比對官方的 SHA-256，對不上就不裝。"),
    "bad_nssm": ("{p} 的 SHA-256 跟官方 NSSM {ver} 對不上，不裝（可能是別的版本、壞掉、或被換過）。\n"
                 "  期望：zip {zip_sha} 或 nssm.exe（win64）{exe_sha}\n  實際：{got}"),
    "bad_zip": "{p} 看起來是 zip，但裡面沒有 {member}。",
    "no_python_home": "找不到 .venv 用的 Python（.venv\\pyvenv.cfg 的 home）：{p}。",
    "autostart_on": "這一份 SYNOX 開了「🔁 登入時常駐」（工作排程器）。兩個只能開一個：裝服務時會先把它關掉。",
    "service_running": ("SYNOX 正以開機服務（{name}）在背景跑，不開第二支。要用網頁：雙擊 Open-SYNOX.bat 或托盤；"
                        "要停：synox service stop。"),
    "other_account": "SYNOX 已經由另一個 Windows 帳號（例如開機服務）在跑了（pid {pid}），不開第二支。",
    "elevate_cancel": "沒有取得系統管理員權限（UAC 按了「否」，或這個帳號不能提權）。什麼都沒裝。",
    "elevate_failed": "安裝的那一步失敗（結束碼 {code}）。原因寫在 data\\logs\\service-install.log。",
    "not_installed": "這一份 SYNOX 沒有裝成開機服務。",
    "uninstall_failed": "移除的那一步失敗（結束碼 {code}）。原因寫在 data\\logs\\service-install.log。",
    "repair_failed": "重新給權限的那一步失敗（結束碼 {code}）。原因寫在 data\\logs\\service-install.log。",
    "foreign": ("這台電腦還有別份 SYNOX 的開機服務：{names}。一台只該有一份（兩份會同時收 Telegram）："
                "到那一份的資料夾執行 synox service uninstall，或在「服務」（services.msc）停掉並刪除它。"),
}


class Refused(Exception):
    """不做的原因（給人看的一段話）。"""


class ControlError(OSError):
    pass


# ── 名稱與身分 ───────────────────────────────────────────────────────

def service_name(root: str) -> str:
    from synox import osident
    return osident.service_name(root)


def account(name: str) -> str:
    return "NT SERVICE\\" + name


def account_sid(root: str) -> str:
    from synox import osident
    return osident.virtual_sid(service_name(root))


def venv_python(root: str) -> str:
    return os.path.join(os.path.abspath(root), ".venv", "Scripts", "python.exe")


def python_home(root: str) -> str:
    """.venv\\pyvenv.cfg 的 home＝真正的 Python 在哪（服務的帳號要讀得到它，裝的時候給讀取＋執行權）。"""
    cfg = os.path.join(os.path.abspath(root), ".venv", "pyvenv.cfg")
    try:
        with open(cfg, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                key, _, value = line.partition("=")
                if key.strip().lower() == "home":
                    return value.strip()
    except OSError:
        pass
    return ""


def is_service_process(environ=None) -> bool:
    """這個程序是不是開機服務開的（環境變數 SYNOX_LAUNCHER=service，而且身分真的是這個資料夾的虛擬帳號）。"""
    env = os.environ if environ is None else environ
    if str(env.get("SYNOX_LAUNCHER", "")).lower() != LAUNCHER:
        return False
    from synox import osident
    return osident.service_identity()


# ── 狀態檔 data/service.json ─────────────────────────────────────────

def read_state(data_dir: str) -> dict:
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
    except Exception:                                      # noqa: BLE001
        return {}


def save_state(data_dir: str, state: dict) -> None:
    if state.get("_frozen"):
        return
    data = STATE.upgrade_data({"schema_version": STATE.current, "name": str(state.get("name", ""))[:40],
                               "account": "virtual", "installed_at": float(state.get("installed_at") or 0.0),
                               "tray_entry": state.get("tray_entry") is True})
    os.makedirs(data_dir, exist_ok=True)
    atomic_write_bytes(os.path.join(data_dir, STATE_FILE), JsonCodec().encode(data))


def clear_state(data_dir: str) -> None:
    try:
        os.remove(os.path.join(data_dir, STATE_FILE))
    except OSError:
        pass


# ── 跟 Windows 的服務管理員（SCM）說話 ─────────────────────────────────

class ServiceControl:
    """真的＝ScControl（sc.exe）；測試＝tests/conftest.py 的 FakeServiceControl。"""

    def query(self, name: str) -> Optional[str]: ...      # None＝沒有這個服務；否則 running｜stopped｜…
    def start(self, name: str) -> None: ...
    def stop(self, name: str) -> None: ...
    def names(self) -> List[str]: ...                     # 這台所有 SYNOX-<8 碼> 服務的名稱


_SC_STATES = {1: "stopped", 2: "start_pending", 3: "stop_pending", 4: "running", 5: "continue_pending",
              6: "pause_pending", 7: "paused"}


def parse_sc_query(text: str) -> str:
    """`sc query <名稱>` 的 STATE 那一行 → running｜stopped｜…（數字不分語系；看不懂＝unknown）。"""
    m = re.search(r"STATE\s*:\s*(\d+)", text or "")
    return _SC_STATES.get(int(m.group(1)), "unknown") if m else "unknown"


class ScControl(ServiceControl):
    """Windows 內建的 sc.exe。查詢不需要系統管理員；啟動／停止靠安裝時給本人的權限（sc sdset）。"""

    def __init__(self, run: Callable[..., subprocess.CompletedProcess] = subprocess.run):
        self._run = run

    def _sc(self, *args: str) -> subprocess.CompletedProcess:
        exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "sc.exe")
        try:
            return self._run([exe, *args], capture_output=True, timeout=60,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as e:
            raise ControlError(str(e))

    @staticmethod
    def _text(out) -> str:
        blob = (out.stdout or b"") + (out.stderr or b"")
        if isinstance(blob, str):
            return blob
        for enc in ("utf-8", "mbcs" if sys.platform == "win32" else "latin-1"):
            try:
                return blob.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return blob.decode("utf-8", errors="replace")

    def query(self, name: str) -> Optional[str]:
        out = self._sc("query", name)
        text = self._text(out)
        if out.returncode == 1060 or " 1060" in text or ":1060" in text.replace(" ", ""):
            return None
        if out.returncode != 0:
            raise ControlError(text.strip()[-300:] or f"sc exit {out.returncode}")
        return parse_sc_query(text)

    def start(self, name: str) -> None:
        out = self._sc("start", name)
        if out.returncode not in (0, 1056):                  # 1056＝已經在跑
            raise ControlError(self._text(out).strip()[-300:] or f"sc exit {out.returncode}")

    def names(self) -> List[str]:
        out = self._sc("query", "type=", "service", "state=", "all")
        if out.returncode != 0:
            raise ControlError(self._text(out).strip()[-300:] or f"sc exit {out.returncode}")
        found = []
        for m in re.finditer(r"SERVICE_NAME:\s*(SYNOX-[0-9a-f]{8})\b", self._text(out), flags=re.I):
            if m.group(1) not in found:
                found.append(m.group(1))
        return found

    def stop(self, name: str) -> None:
        out = self._sc("stop", name)
        if out.returncode not in (0, 1062):                  # 1062＝本來就沒在跑
            raise ControlError(self._text(out).strip()[-300:] or f"sc exit {out.returncode}")


def default_control() -> ServiceControl:
    """真的 SCM（測試裡被 conftest 換掉）。"""
    return ScControl()


def _is_windows() -> bool:
    """測試換掉這個（不要改全域的 os.name）。"""
    return os.name == "nt"


# ── 提權（UAC）──────────────────────────────────────────────────────

def _runas(exe: str, params: str, cwd: str) -> int:
    """ShellExecuteEx "runas"：跳 UAC、等它做完、回結束碼。使用者按「否」＝-1。只在 Windows 上被呼叫（測試換掉 elevate）。"""
    import ctypes
    from ctypes import wintypes

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]
    sei = SEI()
    sei.cbSize = ctypes.sizeof(SEI)
    sei.fMask = 0x00000040 | 0x00000400                     # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NO_CONSOLE
    sei.lpVerb, sei.lpFile, sei.lpParameters, sei.lpDirectory, sei.nShow = "runas", exe, params, cwd, 1
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        return -1
    try:
        k32.WaitForSingleObject(sei.hProcess, 0xFFFFFFFF)
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
        return int(code.value)
    finally:
        k32.CloseHandle(sei.hProcess)


def _powershell() -> str:
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                        "powershell.exe")


def default_elevate(args: Sequence[str], cwd: str) -> int:
    """用系統管理員身分跑 setup/service.ps1（跳一次 UAC）。"""
    params = subprocess.list2cmdline(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", *args])
    return _runas(_powershell(), params, cwd)


def ps_args(action: str, root: str, data_dir: str, *, owner_sid: str = "", nssm: str = "", nssm_sha256: str = "",
            home: str = "") -> List[str]:
    """setup/service.ps1 的參數（純函式；測試逐項驗）。"""
    root = os.path.abspath(root)
    name = service_name(root)
    out = [os.path.join(root, PS_SCRIPT), "-Action", action, "-Root", root, "-Name", name,
           "-Sid", account_sid(root), "-Log", os.path.join(os.path.abspath(data_dir), INSTALL_LOG)]
    if action == "install":
        out += ["-OwnerSid", owner_sid, "-Nssm", nssm, "-NssmSha256", nssm_sha256, "-Python", venv_python(root),
                "-PythonHome", home]
    elif home:
        out += ["-PythonHome", home]
    return out


# ── NSSM：找、驗 ─────────────────────────────────────────────────────

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def prepare_nssm(root: str, explicit: str = "") -> tuple:
    """回 (nssm.exe 的路徑, SHA-256)；找不到／對不上丟 Refused。只讀檔案、只解 zip（當資料），**不執行任何東西**。
    explicit 可以是 nssm.exe 或官方 zip；沒給就看 tools\\nssm\\nssm.exe，再看 tools\\nssm\\<官方 zip>。
    zip 驗過整包的雜湊後，把 win64\\nssm.exe 解到 tools\\nssm\\nssm.exe（再驗一次那個檔的雜湊）。"""
    root = os.path.abspath(root)
    local_exe = os.path.join(root, LOCAL_NSSM)
    cands = [explicit] if explicit else [local_exe, os.path.join(os.path.dirname(local_exe), NSSM_ZIP_NAME)]
    found = next((p for p in cands if p and os.path.isfile(p)), "")
    if not found:
        raise Refused(TEXT["no_nssm"].format(url=NSSM_ZIP_URL, zip=NSSM_ZIP_NAME))
    got = sha256_file(found)
    if got in NSSM_EXE_SHA256:
        return os.path.abspath(found), got
    if got != NSSM_ZIP_SHA256:
        raise Refused(TEXT["bad_nssm"].format(p=found, ver=NSSM_VERSION, zip_sha=NSSM_ZIP_SHA256,
                                              exe_sha=next(iter(NSSM_EXE_SHA256)), got=got))
    try:
        with zipfile.ZipFile(found) as z:
            data = z.read(NSSM_ZIP_MEMBER)
    except (KeyError, zipfile.BadZipFile):
        raise Refused(TEXT["bad_zip"].format(p=found, member=NSSM_ZIP_MEMBER))
    exe_sha = hashlib.sha256(data).hexdigest()
    if NSSM_EXE_SHA256.get(exe_sha) != "win64":
        raise Refused(TEXT["bad_nssm"].format(p=found + "!" + NSSM_ZIP_MEMBER, ver=NSSM_VERSION,
                                              zip_sha=NSSM_ZIP_SHA256, exe_sha=next(iter(NSSM_EXE_SHA256)),
                                              got=exe_sha))
    os.makedirs(os.path.dirname(local_exe), exist_ok=True)
    atomic_write_bytes(local_exe, data)
    if sha256_file(local_exe) != exe_sha:                   # 寫完再看一次（被半路換掉就不用）
        raise Refused(TEXT["bad_nssm"].format(p=local_exe, ver=NSSM_VERSION, zip_sha=NSSM_ZIP_SHA256,
                                              exe_sha=exe_sha, got=sha256_file(local_exe)))
    return local_exe, exe_sha


# ── 程序還在不在（跨帳號：別的帳號的程序開不起來＝「拒絕存取」＝還在）────────

def pid_state(pid: int) -> str:
    """alive｜gone｜denied（denied＝程序在，但屬於別的帳號，例如開機服務；isdtelekit 的 _alive 會把它當成不在）。"""
    if not pid:
        return "gone"
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
            return "alive"
        except PermissionError:
            return "denied"
        except OSError:
            return "gone"
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x1000, False, int(pid))         # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return "denied" if ctypes.get_last_error() == 5 else "gone"
    try:
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        return "alive" if code.value == 259 else "gone"      # STILL_ACTIVE
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))


def lock_holder(data_dir: str, *, state_of: Callable[[int], str] = None, me: Optional[int] = None) -> tuple:
    """host.lock 記的那一支：(pid, alive｜denied)；沒有人（或是自己、或已經不在）＝(None, "")。"""
    from isdtelekit.core.jsonstore import load_json
    held = load_json(os.path.join(data_dir, "host.lock"), {})
    pid = held.get("pid") if isinstance(held, dict) else None
    try:
        pid = int(pid) if pid else None
    except (TypeError, ValueError):
        pid = None
    if not pid or pid == (me if me is not None else os.getpid()):
        return None, ""
    st = (state_of or pid_state)(pid)
    return (pid, st) if st in ("alive", "denied") else (None, "")


def service_state(root: str, control: Optional[ServiceControl] = None) -> Optional[str]:
    """這一份的開機服務在 SCM 的狀態；沒有裝（或不是 Windows、讀不到）＝None。"""
    if not _is_windows():
        return None
    try:
        return (control or default_control()).query(service_name(root))
    except ControlError:
        return None


def run_guard(root: str, data_dir: str, *, control: Optional[ServiceControl] = None, environ=None,
              state_of: Callable[[int], str] = None, sleep: Callable[[float], None] = time.sleep,
              is_service: Optional[bool] = None, max_wait: Optional[float] = None,
              clock: Callable[[], float] = time.monotonic) -> Optional[str]:
    """`synox run` 開始之前（docs/adr/0073 決定 6）。回 None＝可以開；否則是不開的原因。
    - 開機服務自己（SYNOX_LAUNCHER=service）：host.lock 有別人在跑（包含別的帳號、看不到的）→ **等**它結束再開
      （不結束、不重開：NSSM 會一直重開；等的時候每 WAIT_POLL 秒看一次）。
    - 其他開法（Start.bat、監工、終端機）：這一份的開機服務在跑 → 不開；host.lock 是別的帳號的程序 → 不開
      （isdtelekit 的鎖只看得到自己帳號的程序，不擋就會兩支一起收 Telegram）。"""
    if not _is_windows():
        return None
    env = os.environ if environ is None else environ
    as_service = is_service if is_service is not None else str(env.get("SYNOX_LAUNCHER", "")).lower() == LAUNCHER
    if as_service:
        start = clock()
        told = False
        while True:
            pid, _st = lock_holder(data_dir, state_of=state_of)
            if not pid:
                return None
            if not told:
                logging.warning("[SERVICE] another SYNOX (pid %s) holds host.lock; the service waits for it to stop", pid)
                told = True
            if max_wait is not None and clock() - start >= max_wait:
                return TEXT["other_account"].format(pid=pid)
            sleep(WAIT_POLL)
    st = service_state(root, control)
    if st in RUNNING_STATES:
        return TEXT["service_running"].format(name=service_name(root))
    pid, holder = lock_holder(data_dir, state_of=state_of)
    if pid and holder == "denied":
        return TEXT["other_account"].format(pid=pid)
    return None


def running(root: str, data_dir: str, *, control: Optional[ServiceControl] = None,
            state_of: Callable[[int], str] = None) -> bool:
    """這一份 SYNOX 有沒有以「別的帳號」在跑（開機服務在跑，或 host.lock 是別的帳號的程序）。"""
    if not _is_windows():
        return False
    if service_state(root, control) in RUNNING_STATES:
        return True
    pid, holder = lock_holder(data_dir, state_of=state_of)
    return bool(pid) and holder == "denied"


# ── 保管箱主金鑰交棒（本人這邊寫；服務那邊在 vault/keyring.py 收）──────────────

def write_handoff(data_dir: str, vault_mode: str = "dpapi") -> bool:
    """本人（一般權限）解開自己的 .synox.key，寫一份交棒檔給服務收。回 True＝寫了；金鑰本來就是明文檔（file 模式）＝不用交棒。"""
    from synox.vault import keyring
    path = keyring.key_path(data_dir)
    if not os.path.exists(path):
        keyring.load_or_create(data_dir, vault_mode)
    if keyring.key_mode(path) == "file":
        return False
    key = keyring.read_key(path)
    atomic_write_bytes(os.path.join(data_dir, HANDOFF_FILE),
                       f"{keyring.MAGIC} handoff {base64.b64encode(key).decode('ascii')}\n".encode("ascii"))
    return True


def remove_handoff(data_dir: str) -> None:
    path = os.path.join(data_dir, HANDOFF_FILE)
    try:
        size = os.path.getsize(path)
        with open(path, "r+b") as f:                       # 先蓋掉內容再刪
            f.write(b"\0" * size)
        os.remove(path)
    except OSError:
        pass


# ── 托盤（服務模式：登入時只開托盤）──────────────────────────────────

def tray_entry_path(folder: Optional[str] = None) -> str:
    from synox.wizard import shortcuts
    return os.path.join(folder or shortcuts.startup_dir(), TRAY_ENTRY)


def tray_entry_text(root: str) -> str:
    """「啟動」資料夾的 SYNOX-tray.cmd：只開托盤（pythonw），不開 SYNOX 本體（本體是服務自己開）。ASCII＋CRLF。"""
    pyw = os.path.join(os.path.abspath(root), ".venv", "Scripts", "pythonw.exe")
    return ("@echo off\r\n"
            "rem SYNOX tray icon only (the SYNOX service starts by itself). Put here by 'synox service install';\r\n"
            "rem removed by 'synox service uninstall'.\r\n"
            f'start "" "{pyw}" -m synox tray\r\n')


def set_tray_entry(root: str, folder: Optional[str] = None) -> str:
    path = tray_entry_path(folder)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        tray_entry_text(root).encode("ascii")
    except UnicodeEncodeError:
        raise OSError("SYNOX 資料夾的路徑有非英文字元，.cmd 放不進去；請自己雙擊開托盤（python -m synox tray）。")
    with open(path, "w", encoding="ascii", newline="") as f:
        f.write(tray_entry_text(root))
    return path


def remove_tray_entry(folder: Optional[str] = None) -> bool:
    try:
        os.remove(tray_entry_path(folder))
        return True
    except OSError:
        return False


# ── 看、裝、移除、啟動、停止 ───────────────────────────────────────────

def status(root: str, data_dir: str, control: Optional[ServiceControl] = None) -> Dict[str, object]:
    """{"supported", "name", "account", "state"（None＝沒裝）, "installed", "configured", "error", "nssm_ready",
        "handoff_pending", "tray_entry"}。"""
    name = service_name(root)
    out: Dict[str, object] = {"supported": _is_windows(), "name": name, "account": account(name), "state": None,
                              "installed": False, "configured": bool(read_state(data_dir).get("name") == name),
                              "error": "", "nssm_ready": os.path.isfile(os.path.join(os.path.abspath(root), LOCAL_NSSM)),
                              "handoff_pending": os.path.exists(os.path.join(data_dir, HANDOFF_FILE)),
                              "tray_entry": os.path.exists(tray_entry_path())}
    if not _is_windows():
        return out
    try:
        out["state"] = (control or default_control()).query(name)
        out["installed"] = out["state"] is not None
    except ControlError as e:
        out["error"] = str(e)
    return out


def check_can_install(root: str, data_dir: str, *, ident=None, acl_api=None, interactive: Optional[bool] = None,
                      control: Optional[ServiceControl] = None, nssm: str = "") -> tuple:
    """裝之前的全部檢查；不行就丟 Refused。回 (nssm 路徑, nssm SHA-256, Python home)。
    順序：Windows → .venv 有 python → 身分（照 autostart 的規則：不是系統管理員權杖、不是系統帳號、不在 session 0）→
    人在電腦前 → 資料夾權限（別的帳號寫得進去＝拒絕）→ 程式檔自檢不是紅燈（ADR 0080；在下面會寫檔的 NSSM 準備之前）→
    還沒裝 → NSSM 驗過雜湊 → 找得到 Python。"""
    from synox import osident
    if not _is_windows() and ident is None:
        raise Refused(TEXT["not_windows"])
    if not os.path.isfile(venv_python(root)):
        raise Refused(TEXT["no_python"].format(p=venv_python(root)))
    ident = ident if ident is not None else osident.probe()
    why = osident.blocked(ident)
    if why:
        raise Refused(osident.REASONS[why])
    if interactive is None:
        interactive = bool(sys.stdin) and sys.stdin.isatty()
    if not interactive:
        raise Refused(TEXT["not_here"])
    bad = osident.folder_problems(root, data_dir, ident.sid, api=acl_api)
    if bad:
        detail = "\n".join(f"  • {p}：{', '.join(osident.who(s) if s != '?' else '讀不到權限' for s in sids)}"
                           for p, sids in bad.items())
        raise Refused(osident.fix_hint(root) + "\n寫得進去的：\n" + detail)
    from synox import selfcheck
    why = selfcheck.refuse_reason(data_dir)                # 程式檔自檢紅燈（ADR 0080）：不准裝
    if why:
        raise Refused(why)
    name = service_name(root)
    try:
        state = (control or default_control()).query(name)
    except ControlError as e:
        raise Refused(f"讀不到 Windows 的服務清單（{e}）。")
    if state is not None:
        raise Refused(TEXT["already"].format(name=name) if read_state(data_dir).get("name") == name
                      else TEXT["exists_other"].format(name=name))
    exe, sha = prepare_nssm(root, nssm)
    home = python_home(root)
    if not home or not os.path.isdir(home):
        raise Refused(TEXT["no_python_home"].format(p=home or "（沒寫）"))
    return exe, sha, home


def install(root: str, data_dir: str, *, control: Optional[ServiceControl] = None,
            elevate: Optional[Callable[[Sequence[str], str], int]] = None, ident=None, acl_api=None,
            interactive: Optional[bool] = None, confirm: Optional[Callable[[str], bool]] = None, nssm: str = "",
            vault_mode: str = "dpapi", stop_running: Optional[Callable[[], List[str]]] = None,
            autostart_off: Optional[Callable[[], List[str]]] = None, tray: Optional[Callable[[], str]] = None,
            clock: Callable[[], float] = time.time) -> List[str]:
    """`synox service install`。檢查不過丟 Refused；使用者沒確認回 []；提權那一步失敗丟 ControlError。"""
    from synox import osident
    ident = ident if ident is not None else osident.probe()
    ctl = control or default_control()
    exe, sha, home = check_can_install(root, data_dir, ident=ident, acl_api=acl_api, interactive=interactive,
                                       control=ctl, nssm=nssm)
    name = service_name(root)
    question = ("要把這一份 SYNOX 裝成 Windows 開機服務嗎？（開機就跑、不用登入；當掉會自己重開）\n"
                f"  SYNOX 資料夾：{os.path.abspath(root)}\n"
                f"  服務名稱：{name}；身分：{account(name)}（Windows 自己管的專用帳號，不是系統管理員、沒有密碼）\n"
                "  會做的事：停掉現在開著的 SYNOX、關掉「登入時常駐」（兩個只能開一個）、給這個專用帳號 SYNOX 資料夾的修改權與\n"
                "  Python 的讀取權、給你自己「啟動／停止」這個服務的權限。接著 Windows 會問一次「是否允許」，請按「是」。\n"
                "  限制：服務沒有桌面（提醒視窗、需要在電腦上跳出來的確認做不到）；AI 若用 Claude 訂閱登入，服務的帳號讀不到你的登入。\n"
                "輸入 yes 再按 Enter＝裝；其他＝不要：")
    if not (confirm or _confirm_yes)(question):
        return []
    lines: List[str] = []
    lines += (stop_running or (lambda: _stop_owner_synox(data_dir)))()
    lines += (autostart_off or (lambda: _autostart_off(root)))()
    handoff = write_handoff(data_dir, vault_mode)
    save_state(data_dir, {"name": name, "installed_at": clock(), "tray_entry": False})
    code = (elevate or default_elevate)(ps_args("install", root, data_dir, owner_sid=ident.sid, nssm=exe,
                                                nssm_sha256=sha, home=home), os.path.abspath(root))
    if code != 0:
        if ctl.query(name) is None:                          # 沒裝成：什麼都不留
            remove_handoff(data_dir)
            clear_state(data_dir)
        raise ControlError(TEXT["elevate_cancel"] if code == -1 else TEXT["elevate_failed"].format(code=code))
    lines.append(f"✅ 裝好了：開機服務「{name}」（{account(name)}，一般權限）。開機就會自己跑，不用登入；當掉會自己重開。")
    if handoff:
        lines.append("保管箱的金鑰交給服務了（服務第一次啟動時用它自己的帳號重新包好，交棒檔會自己刪掉）。")
    try:
        where = (tray or (lambda: set_tray_entry(root)))()
        save_state(data_dir, {"name": name, "installed_at": clock(), "tray_entry": True})
        lines.append(f"登入 Windows 時會自己出現托盤小圖示（{os.path.basename(where)}）。")
    except OSError as e:
        lines.append(f"⚠️ 托盤沒有設成登入時自己開（{e}）。")
    lines.append("要停：synox service stop；要移除：synox service uninstall（會再問一次「是否允許」）。")
    return lines


def uninstall(root: str, data_dir: str, *, control: Optional[ServiceControl] = None,
              elevate: Optional[Callable[[Sequence[str], str], int]] = None, tray_folder: Optional[str] = None,
              confirm: Optional[Callable[[str], bool]] = None) -> List[str]:
    """`synox service uninstall`：移除服務（提權一次）、拿掉給專用帳號的權限、拿掉托盤的登入項目、清掉服務的金鑰與狀態檔。"""
    ctl = control or default_control()
    name = service_name(root)
    if not _is_windows():
        return [TEXT["not_windows"]]
    state = ctl.query(name)
    if state is None:
        remove_tray_entry(tray_folder)
        clear_state(data_dir)
        remove_handoff(data_dir)
        return [TEXT["not_installed"]]
    if confirm is not None and not confirm(f"要移除開機服務「{name}」嗎？（設定與資料都不會動）輸入 yes＝移除："):
        return []
    code = (elevate or default_elevate)(ps_args("uninstall", root, data_dir, home=python_home(root)),
                                        os.path.abspath(root))
    if code != 0:
        raise ControlError(TEXT["elevate_cancel"] if code == -1 else TEXT["uninstall_failed"].format(code=code))
    remove_tray_entry(tray_folder)
    clear_state(data_dir)
    remove_handoff(data_dir)
    try:
        from synox.vault import keyring
        os.remove(os.path.join(data_dir, keyring.SVC_KEY_FILE))
    except OSError:
        pass
    return [f"🛑 已經移除開機服務「{name}」。以後開機不會自己跑；要「登入時常駐」：synox autostart on。",
            "現在要用 SYNOX：雙擊桌面的 SYNOX 捷徑。"]


def repair(root: str, data_dir: str, *, control: Optional[ServiceControl] = None,
           elevate: Optional[Callable[[Sequence[str], str], int]] = None) -> List[str]:
    """更新換了檔（或換了 Python）之後服務開不起來：重新給服務帳號權限（setup/service.ps1 -Action repair，一次 UAC）、再啟動。"""
    ctl = control or default_control()
    name = service_name(root)
    if ctl.query(name) is None:
        return [TEXT["not_installed"]]
    code = (elevate or default_elevate)(ps_args("repair", root, data_dir, home=python_home(root)), os.path.abspath(root))
    if code != 0:
        raise ControlError(TEXT["elevate_cancel"] if code == -1 else TEXT["repair_failed"].format(code=code))
    ctl.start(name)
    return [f"🔧 重新給了「{name}」需要的權限，並請 Windows 啟動它。"]


def foreign_services(root: str, control: Optional[ServiceControl] = None) -> List[str]:
    """這台上**別份** SYNOX 資料夾的開機服務（ADR 0062：一台一份）。讀不到＝[]。"""
    if not _is_windows():
        return []
    ctl = control or default_control()
    try:
        names = ctl.names() if callable(getattr(ctl, "names", None)) else []
    except ControlError:
        return []
    mine = service_name(root)
    return [n for n in (names or []) if n != mine]


def start(root: str, control: Optional[ServiceControl] = None) -> List[str]:
    ctl = control or default_control()
    name = service_name(root)
    if ctl.query(name) is None:
        return [TEXT["not_installed"]]
    ctl.start(name)
    return [f"▶️ 已經請 Windows 啟動「{name}」（幾秒後就好）。"]


def stop(root: str, control: Optional[ServiceControl] = None) -> List[str]:
    ctl = control or default_control()
    name = service_name(root)
    if ctl.query(name) is None:
        return [TEXT["not_installed"]]
    ctl.stop(name)
    return [f"🛑 已經請 Windows 停止「{name}」（不會自己再開；開機時還是會自己跑，要永久關掉請 uninstall）。"]


def wait_stopped(root: str, control: Optional[ServiceControl] = None, *, timeout: float = 30.0,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> bool:
    ctl = control or default_control()
    end = clock() + timeout
    while True:
        st = ctl.query(service_name(root))
        if st in (None, "stopped"):
            return True
        if clock() >= end:
            return False
        sleep(0.5)


def _stop_owner_synox(data_dir: str) -> List[str]:
    from synox import supervise
    out = supervise.request_stop(data_dir, by="service")
    return [] if out == ["SYNOX 沒有在跑。"] else out


def _autostart_off(root: str) -> List[str]:
    from synox import autostart
    try:
        st = autostart.status(root)
        if st["registered"] and st["here"]:
            return autostart.disable(root)
    except autostart.SchedulerError as e:
        raise Refused(f"關不掉「登入時常駐」（{e}）。先 synox autostart off 再裝。")
    return []


def _confirm_yes(question: str) -> bool:
    try:
        return input(question).strip().lower() in ("yes", "y", "是", "好")
    except (EOFError, OSError):
        return False


__all__ = ["ControlError", "HANDOFF_FILE", "LAUNCHER", "NSSM_EXE_SHA256", "NSSM_VERSION", "NSSM_ZIP_SHA256",
           "Refused", "STATE", "ScControl", "ServiceControl", "account", "account_sid", "check_can_install",
           "default_control", "install", "is_service_process", "lock_holder", "parse_sc_query", "pid_state",
           "prepare_nssm", "ps_args", "python_home", "read_state", "run_guard", "running", "service_name",
           "service_state", "start", "status", "stop", "uninstall", "write_handoff"]
