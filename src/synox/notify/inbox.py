"""
收件夾（ADR 0068、docs/tool-protocol.md「紙條」）：別的程式想主動告訴擁有者一件事（「下載好了」），就丟一張紙條到這台電腦的
收件夾；SYNOX 每 15 秒看一次，把它當**純文字通知**放進網頁的 🔔 通知清單。不開任何網路埠、不用具名管道。

    <收件夾>/<名字>/tmp/<檔>.json      寄件的程式先寫這裡（寫完 fsync）
    <收件夾>/<名字>/new/<檔>.json      再改名進來（同一個磁碟裡的改名：SYNOX 看到的一定是寫完的；maildir 的做法）
    <收件夾>/../inbox-work/            SYNOX 自己的處理區（先搬進來才檢查、才讀）

<收件夾>＝synox.sdk.author.inbox_root()（SDK 與 SYNOX 同一個函式）：Windows %LOCALAPPDATA%\\SYNOX\\inbox。
紙條：{"v": 1, "text": "…", "level": "info"|"warn", "at": "<ISO>"}；只認這幾欄，其他忽略。

規則（預設一律較嚴；改這些先改 ADR 0068）：
- **哪些名字收**：只有擁有者在這台電腦開的（`python -m synox inbox allow <名字>`，存在 data/inbox.json）；
  資料夾是 SYNOX 建的（Windows：只給目前的使用者，不繼承上層權限）。關掉（deny）＝停收、清掉沒讀的、拿掉資料夾。
- **SYNOX 以系統管理員身分（或系統服務）在跑時整個不讀、不建**：高權限程序讀低權限可寫的資料夾是典型的提權手法（0067 決定 5）。
  查不出來＝當作提權（fail closed）。伺服器版不裝。
- **先搬、再檢查**：new/ 裡的項目先 rename 進 inbox-work（搬的是連結本身，不會跟到目標）→ lstat：一般檔、不是 reparse point
  （符號連結、junction）、`st_nlink == 1`（不是硬連結）、檔名合白名單、不超過一天 → 最多讀 16 KB＋1（不信 stat 的大小）→ 解析 →
  不管結果都刪掉處理區那一份（unlink 只刪名字，不碰連結的目標）。
- **只當資料**：通知清單一則 kind="inbox"、標「來源未驗證：自稱是「名字」」、純文字（拿掉控制字元、遮像密鑰的字、500 字內）、
  **沒有按鈕、不經 Hub.notify（不轉 Telegram／Discord）、不交給 AI**（通知清單本來就不進 AI 的提示）。
- **電腦提醒**（擁有者 2026-12-29 決定：不轉手機，只在網頁通知中心＋電腦提醒）：托盤開著時跳一則 Windows 桌面通知，
  **只說「有一張來自「名字」（來源未驗證）的通知」**——不帶內文、沒有按鈕（tray/notices.py；「還有 N 張略過」那一則不跳）。
- **上限**：每個名字每次最多處理 50 張、每分鐘最多顯示 3 張、全部每分鐘最多 10 張；多的丟掉並合併成一則「還有 N 張略過了」
  （每個名字每分鐘最多一則）。格式不對、太大、太舊、檔案種類不對＝丟掉並記一行 log（只記名字與原因代碼，不記內容）。
- 掃描是一個 runtime 任務（invariant 18），不是每張紙條一條執行緒。
"""

from __future__ import annotations

import collections
import json
import logging
import os
import re
import stat
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Deque, Dict, List, Optional

from synox.sdk import author

TASK_ID = "system.notify.inbox"
SCAN_INTERVAL = 15                      # 秒（跟通知重送同一個節拍）
SETTINGS_FILE = "inbox.json"            # data/inbox.json（datastore.core.INBOX）
WORK_FOLDER = "inbox-work"              # <收件夾的上一層>/inbox-work
KIND = "inbox"                          # 通知清單的 kind
MAX_SENDERS = 32
PER_SCAN = 50                           # 每個名字每次最多處理幾張
RATE_PER_MIN = 3                        # 每個名字每分鐘最多顯示幾張
GLOBAL_PER_MIN = 10                     # 全部每分鐘最多顯示幾張
MAX_AGE_S = 24 * 3600                   # 放超過一天的不顯示
UNVERIFIED = "📮 來源未驗證：自稱是「{name}」"
SUPPRESSED = "還有 {n} 張紙條太多了，略過沒顯示。"
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400

# 丟掉的原因代碼（log 只記這個）
NOT_FILE, HARDLINK, BAD_NAME, TOO_OLD, TOO_BIG, BAD_JSON, BAD_NOTE, RATE, BUSY = (
    "not_file", "hardlink", "bad_name", "too_old", "too_big", "bad_json", "bad_note", "rate", "busy")


class UnsafeFolder(Exception):
    """收件夾或處理區的某一層是 reparse point（符號連結、junction）或不是資料夾：不讀、不建。"""


# ── 提權（ADR 0067 決定 5；判斷只有一份：osident.elevated_reason，跟 packs/link.py 共用）────────────────

def _probe_elevated() -> str:
    """""＝一般權限；否則原因代碼（admin｜service｜root｜unknown）。只問作業系統。"""
    from synox import osident
    return osident.elevated_reason()


def elevated(probe: Optional[Callable[[], str]] = None) -> str:
    """""＝一般權限；否則原因代碼。查不出來當作提權（fail closed）。"""
    try:
        return str((probe or _probe_elevated)() or "")
    except Exception:
        return "unknown"


# ── 資料夾：建、只給目前的使用者、不是 reparse point ─────────────────────────────

def _is_reparse(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _plain_dir(path: str) -> bool:
    """存在而且是真的資料夾（不是連結）＝True；不存在＝False；是連結或檔案＝UnsafeFolder。"""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    if _is_reparse(st) or not stat.S_ISDIR(st.st_mode):
        raise UnsafeFolder(path)
    return True


def _win_private_sd(path: str, create: bool) -> None:
    """Windows：只給目前的使用者完整權限、不繼承上層（D:P(A;OICI;FA;;;<SID>)）。create＝用這個權限建資料夾；
    否則把現有的資料夾改成這個權限。"""
    import ctypes
    from ctypes import wintypes
    advapi32, kernel32 = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    advapi32.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
        raise OSError("OpenProcessToken failed")
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))                          # TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise OSError("GetTokenInformation failed")
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]                                   # TOKEN_USER.User.Sid
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise OSError("ConvertSidToStringSidW failed")
        try:
            sid_text = text.value
        finally:
            kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        kernel32.CloseHandle(token)
    sd = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            f"D:P(A;OICI;FA;;;{sid_text})", 1, ctypes.byref(sd), None):
        raise OSError("ConvertStringSecurityDescriptorToSecurityDescriptorW failed")
    try:
        if create:
            class SA(ctypes.Structure):
                _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                            ("bInheritHandle", wintypes.BOOL)]
            sa = SA(ctypes.sizeof(SA), sd, False)
            if not kernel32.CreateDirectoryW(path, ctypes.byref(sa)):
                raise ctypes.WinError(ctypes.get_last_error())
        elif not advapi32.SetFileSecurityW(path, 0x80000004, sd):   # PROTECTED_DACL | DACL
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.LocalFree(sd)


def private_dir(path: str) -> None:
    """建（或收緊）一個只給目前使用者的資料夾。上一層（%LOCALAPPDATA%\\SYNOX）照一般方式建；這一層與上一層都不能是連結。"""
    parent = os.path.dirname(path)
    if not _plain_dir(parent):
        os.makedirs(parent, exist_ok=True)
        _plain_dir(parent)
    exists = _plain_dir(path)
    if os.name == "nt":
        _win_private_sd(path, create=not exists)
    else:
        if not exists:
            os.mkdir(path, 0o700)
        os.chmod(path, 0o700)
    _plain_dir(path)


def _sub_dir(path: str) -> None:
    """收件夾底下的一層（<名字>、new、tmp）：繼承收件夾的權限；已經有的不能是連結。"""
    if not _plain_dir(path):
        os.mkdir(path)
        _plain_dir(path)


def _drop(path: str) -> bool:
    """刪處理區的一項，不跟連結：檔案（含符號連結、硬連結）unlink；資料夾（含 junction）rmdir（只刪空的或連結本身）。"""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True
    first, second = (os.rmdir, os.unlink) if stat.S_ISDIR(st.st_mode) else (os.unlink, os.rmdir)
    for fn in (first, second):               # junction／資料夾符號連結：rmdir 只拿掉連結本身
        try:
            fn(path)
            return True
        except OSError:
            continue
    return False


# ── 設定：開給哪些名字（data/inbox.json）──────────────────────────────────────

def settings_path(data_dir: str) -> str:
    return os.path.join(data_dir, SETTINGS_FILE)


def load_senders(data_dir: str) -> Dict[str, dict]:
    from synox.datastore import core
    try:
        with open(settings_path(data_dir), "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logging.warning("[INBOX] data/inbox.json cannot be read; nothing is received")
        return {}
    if not isinstance(data, dict):
        return {}
    try:
        data = core.INBOX.upgrade_data(data)
    except Exception as e:                   # 比較新的版本寫的：不讀（也不寫）
        logging.warning("[INBOX] data/inbox.json: %s", type(e).__name__)
        return {}
    senders = data.get("senders") or {}
    return {k: v for k, v in senders.items() if isinstance(k, str) and author.INBOX_NAME_RE.match(k)
            and isinstance(v, dict)}


def _save_senders(data_dir: str, senders: Dict[str, dict]) -> None:
    from synox.datastore import core
    from synox.datastore.versioned import atomic_write_bytes
    data = core.INBOX.upgrade_data({"schema_version": core.INBOX.current, "senders": senders})
    os.makedirs(data_dir, exist_ok=True)
    atomic_write_bytes(settings_path(data_dir), (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


# ── 收件夾 ──────────────────────────────────────────────────────────────

@dataclass
class ScanResult:
    shown: int = 0
    dropped: Dict[str, int] = field(default_factory=dict)     # 原因代碼 → 張數
    skipped: str = ""                                          # 整次沒看的原因（elevated:admin…）

    def drop(self, reason: str) -> None:
        self.dropped[reason] = self.dropped.get(reason, 0) + 1

    def summary(self) -> str:
        """主控面板那一行（只有張數與原因代碼，沒有內容）。"""
        if self.skipped:
            return f"沒讀（{self.skipped}）"
        if not self.shown and not self.dropped:
            return ""
        out = f"顯示 {self.shown} 則"
        if self.dropped:
            out += "；丟掉 " + "、".join(f"{k} {v}" for k, v in sorted(self.dropped.items()))
        return out


class Inbox:
    """post(text, level, data)：放進通知清單的那個函式（install 給的是 hub.store.add 給擁有者；測試給假的）。"""

    def __init__(self, data_dir: str, post: Callable[[str, str, dict], None], *, root: Optional[str] = None,
                 clock: Callable[[], float] = time.time, probe: Optional[Callable[[], str]] = None,
                 desktop: Optional[Callable[[str], object]] = None):
        self.data_dir = data_dir
        self.desktop = desktop            # 電腦提醒：只收寄件的名字（tray/notices.put）；None＝不跳
        self.root = os.path.abspath(root or author.inbox_root())
        self.work = os.path.join(os.path.dirname(self.root), WORK_FOLDER)
        self.post = post
        self.clock = clock
        self.probe = probe
        self._shown: Dict[str, Deque[float]] = collections.defaultdict(collections.deque)
        self._all: Deque[float] = collections.deque()
        self._summary_at: Dict[str, float] = {}
        self._warned: set = set()
        self._secured = False

    # 開、關

    def allow(self, name: str) -> None:
        if not author.INBOX_NAME_RE.match(name or ""):
            raise ValueError("名字只能用小寫英數字與 _ -，40 字內")
        reason = elevated(self.probe)
        if reason:
            raise PermissionError(f"SYNOX 現在以系統管理員身分在跑（{reason}），收件夾不開")
        senders = load_senders(self.data_dir)
        if name not in senders and len(senders) >= MAX_SENDERS:
            raise ValueError(f"最多開 {MAX_SENDERS} 個名字")
        self.ensure(name)
        senders[name] = senders.get(name) or {"since": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.clock()))}
        _save_senders(self.data_dir, senders)

    def deny(self, name: str) -> int:
        """停收：從設定拿掉、清掉 new／tmp 裡沒讀的（不跟連結）、拿掉空的資料夾。回清掉幾項。"""
        senders = load_senders(self.data_dir)
        senders.pop(name, None)
        _save_senders(self.data_dir, senders)
        if not author.INBOX_NAME_RE.match(name or ""):
            return 0
        box = os.path.join(self.root, name)
        removed = 0
        try:
            _plain_dir(self.root)
            if not _plain_dir(box):
                return 0
            for sub in (author.INBOX_NEW, author.INBOX_TMP):
                folder = os.path.join(box, sub)
                if not _plain_dir(folder):
                    continue
                with os.scandir(folder) as it:
                    names = [e.name for e in it]
                for entry in names:
                    removed += 1 if _drop(os.path.join(folder, entry)) else 0
                _drop(folder)
            _drop(box)
        except UnsafeFolder:
            logging.warning("[INBOX] %s: a folder is a link; not touched", name)
        return removed

    def ensure(self, name: str) -> None:
        self._secure()
        self._box(name)

    def _secure(self) -> None:
        """收件夾根目錄與處理區：只給目前的使用者（每個程序做一次；之後只檢查不是連結）。"""
        if self._secured:
            _plain_dir(os.path.dirname(self.root))
            if _plain_dir(self.root) and _plain_dir(self.work):
                return
        private_dir(self.root)
        private_dir(self.work)
        self._secured = True

    def _box(self, name: str) -> None:
        box = os.path.join(self.root, name)
        for path in (box, os.path.join(box, author.INBOX_NEW), os.path.join(box, author.INBOX_TMP)):
            _sub_dir(path)

    # 掃

    def scan(self) -> ScanResult:
        res = ScanResult()
        senders = load_senders(self.data_dir)
        if not senders:                      # 沒開給任何名字：什麼都不做（不建資料夾）
            return res
        reason = elevated(self.probe)
        if reason:
            res.skipped = f"elevated:{reason}"
            self._warn_once("elevated", "[INBOX] SYNOX is running elevated (%s); the inbox is not read", reason)
            return res
        try:
            self._secure()
        except (UnsafeFolder, OSError) as e:
            res.skipped = "unsafe_root"
            self._warn_once("root", "[INBOX] the inbox folder is not usable (%s); nothing is read", type(e).__name__)
            return res
        for name in sorted(senders):
            try:
                self._scan_one(name, res)
            except (UnsafeFolder, OSError) as e:
                self._warn_once(f"box:{name}", "[INBOX] %s: folder not usable (%s); skipped", name, type(e).__name__)
        return res

    def _scan_one(self, name: str, res: ScanResult) -> None:
        self._box(name)
        new_dir = os.path.join(self.root, name, author.INBOX_NEW)
        names: List[str] = []
        with os.scandir(new_dir) as it:
            for entry in it:
                names.append(entry.name)
                if len(names) >= PER_SCAN:
                    break
        suppressed = 0
        for fname in sorted(names):
            moved = os.path.join(self.work, f"{name}--{uuid.uuid4().hex}")
            try:
                os.rename(os.path.join(new_dir, fname), moved)      # 搬的是連結本身；寄件的程式還開著＝下一輪再來
            except OSError:
                res.drop(BUSY)
                continue
            try:
                outcome = self._read(name, fname, moved)
            finally:
                if not _drop(moved):
                    self._warn_once(f"left:{name}", "[INBOX] %s: an item could not be removed from the work folder", name)
            if isinstance(outcome, str):
                res.drop(outcome)
                logging.info("[INBOX] dropped a note for %s: %s", name, outcome)
                continue
            text, level = outcome
            if not self._room(name):
                suppressed += 1
                res.drop(RATE)
                continue
            self._post(name, text, level)
            res.shown += 1
        if suppressed:
            now = self.clock()
            if now - self._summary_at.get(name, -1e18) >= 60:
                self._summary_at[name] = now
                self._post(name, SUPPRESSED.format(n=suppressed), "info", summary=True)

    def _read(self, name: str, fname: str, path: str):
        """處理區的一項 → (text, level)，或丟掉的原因代碼。"""
        try:
            st = os.lstat(path)
        except OSError:
            return NOT_FILE
        if _is_reparse(st) or not stat.S_ISREG(st.st_mode):
            return NOT_FILE
        if st.st_nlink != 1:
            return HARDLINK
        if not author.INBOX_FILE_RE.match(fname):
            return BAD_NAME
        if self.clock() - st.st_mtime > MAX_AGE_S:
            return TOO_OLD
        try:
            with open(path, "rb") as f:
                blob = f.read(author.NOTE_BYTES_MAX + 1)          # 不信 stat 的大小
        except OSError:
            return NOT_FILE
        if len(blob) > author.NOTE_BYTES_MAX:
            return TOO_BIG
        try:
            note = json.loads(blob.decode("utf-8"))
        except (ValueError, RecursionError):
            return BAD_JSON
        if not isinstance(note, dict) or note.get("v") != author.NOTE_V or not isinstance(note.get("text"), str):
            return BAD_NOTE
        text = clean_text(note["text"])
        if not text:
            return BAD_NOTE
        level = note.get("level") if note.get("level") in author.NOTE_LEVELS else "info"
        return text, level

    def _room(self, name: str) -> bool:
        now = self.clock()
        mine = self._shown[name]
        for q in (mine, self._all):
            while q and now - q[0] >= 60:
                q.popleft()
        if len(mine) >= RATE_PER_MIN or len(self._all) >= GLOBAL_PER_MIN:
            return False
        mine.append(now)
        self._all.append(now)
        return True

    def _post(self, name: str, text: str, level: str, *, summary: bool = False) -> None:
        body = UNVERIFIED.format(name=name) + "\n" + text
        data = {"inbox": name, "unverified": True}
        if summary:
            data["suppressed"] = True
        try:
            self.post(body, level, data)
        except Exception as e:
            logging.warning("[INBOX] cannot add a notification for %s: %s", name, type(e).__name__)
            return
        if self.desktop is not None and not summary:
            try:
                self.desktop(name)                     # 只給名字：內文永遠不進電腦提醒
            except Exception as e:
                logging.warning("[INBOX] desktop notice for %s failed: %s", name, type(e).__name__)

    def _warn_once(self, key: str, fmt: str, *args) -> None:
        if key not in self._warned:
            self._warned.add(key)
            logging.warning(fmt, *args)


def clean_text(text: str) -> str:
    """紙條的字 → 給人看的純文字：拿掉控制字元與方向字元、遮像密鑰的字、最多 3 個連續換行、500 字內。"""
    from synox.packs.kit import mask_tokens
    text = _CONTROL.sub(" ", str(text or "").replace("\r\n", "\n").replace("\r", "\n"))
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    text = mask_tokens(text).strip()
    return text if len(text) <= author.NOTE_TEXT_MAX else text[:author.NOTE_TEXT_MAX - 1] + "…"


# ── 接上主程式 ──────────────────────────────────────────────────────────

EXTRA = "synox_inbox"


def install(app, config) -> Optional[Inbox]:
    """app.build（通知中心與 runtime 都裝好之後）：個人版才裝；登記 runtime 任務 system.notify.inbox（每 15 秒）。
    沒有任何名字開著＝掃描什麼都不做（不建資料夾）。"""
    from synox import notify
    if getattr(config, "mode", "personal") == "server":
        return None
    hub = notify.of(app)
    if hub is None:
        return None

    def post(text: str, level: str, data: dict) -> None:
        hub.store.add(app.owner_id, text, kind=KIND, level=level, actions=[], data=data)   # 不經 hub.notify：不轉手機

    from synox.tray import notices
    box = Inbox(config.data_dir, post, desktop=lambda name: notices.put(config.data_dir, name))
    app.extras[EXTRA] = box
    try:
        from synox import runtime
        rt = runtime.of(app)
        if rt is not None:
            rt.loop.register(TASK_ID, "📮 收件夾", fn=lambda _ctx=None: box.scan().summary(), interval=float(SCAN_INTERVAL),
                             timeout=60.0)
    except Exception:
        logging.exception("[INBOX] cannot register the inbox task")
    return box


def cli(action: str, name: Optional[str], data_dir: str, out=None) -> int:
    """python -m synox inbox [list|allow <名字>|deny <名字>]：只在這台電腦的終端機。"""
    out = out or sys.stdout
    box = Inbox(data_dir, post=lambda *_a: None)
    if action in ("allow", "deny") and not name:
        out.write(f"❌ 要給名字：python -m synox inbox {action} <名字>\n")
        return 2
    try:
        if action == "allow":
            box.allow(name)
            out.write(f"✅ 收件夾「{name}」開了：別的程式可以丟紙條到 {os.path.join(box.root, name, 'new')}\n"
                      f"   （SDK：notify(\"…\", to=\"{name}\")；命令列：synox-sdk notify --to {name} \"…\"）\n"
                      "   紙條只會變成網頁 🔔 裡一則標「來源未驗證」的純文字，不給 AI、沒有按鈕、不轉手機；\n"
                      "   有開托盤的話，電腦會跳一則「有一張來自這個名字（來源未驗證）的通知」（只有名字，沒有內文）。\n")
            return 0
        if action == "deny":
            n = box.deny(name)
            out.write(f"✅ 收件夾「{name}」關了（清掉 {n} 張沒讀的）\n")
            return 0
    except (ValueError, PermissionError, UnsafeFolder, OSError) as e:
        out.write(f"❌ {e}\n")
        return 2
    senders = load_senders(data_dir)
    reason = elevated()
    if reason:
        out.write(f"⛔ SYNOX 以系統管理員身分在跑（{reason}）：收件夾不讀\n")
    if not senders:
        out.write("收件夾沒有開給任何名字（python -m synox inbox allow <名字>）\n")
        return 0
    out.write(f"收件夾（{box.root}）開給：\n")
    for key in sorted(senders):
        out.write(f"  📮 {key}（{senders[key].get('since', '')} 起）\n")
    return 0


__all__ = ["EXTRA", "Inbox", "KIND", "ScanResult", "TASK_ID", "UnsafeFolder", "clean_text", "cli", "elevated", "install",
           "load_senders", "private_dir"]
