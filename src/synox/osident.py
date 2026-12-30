r"""
SYNOX 這個程序是用什麼身分在跑、SYNOX 資料夾別人寫不寫得進去（docs/adr/0070）。只讀，不改任何設定。

    probe()                     → Ident(elevated, sid, session, uac)：Windows 的權杖是不是系統管理員（TokenElevation）、
                                  使用者 SID、工作階段號碼、UAC 有沒有開；非 Windows 全部是「不知道／否」。
    blocked(ident)              → 這個身分不准開「登入時常駐」的原因代碼（None＝可以）：
                                  elevated（拿著系統管理員權杖；UAC 關掉的電腦上管理員帳號也是）、
                                  system（LocalSystem／LocalService／NetworkService）、session0（背景工作階段，不是坐在電腦前的人）。
    elevated_reason()           → "" 或 admin｜service｜root｜unknown：SYNOX 是不是提權在跑。連接的本機服務（packs/link.py）、收件夾
                                  （notify/inbox.py）、外部入口（hub/paths.py）共用這一份；查不出來＝unknown（當作提權）。
                                  第 0 個工作階段（服務）一律算 service，**只有一個例外**（docs/adr/0073）：這個程序確實是這個
                                  SYNOX 資料夾的開機服務身分（虛擬帳號 `NT SERVICE\SYNOX-<資料夾雜湊>`），而且不在 Administrators
                                  （連「只拒絕」的也不行）、權杖沒提權、不是 SYSTEM／LocalService／NetworkService——service_identity()。
    virtual_sid(name)           → 虛擬帳號 `NT SERVICE\<name>` 的 SID（S-1-5-80-＋SHA-1(大寫服務名稱 UTF-16LE) 的五個 DWORD）。
    service_identity()          → True＝這個程序就是上面那個設定好的開機服務身分（任何一項看不出來＝False，取最嚴）。
    foreign_writers(path, me)   → 這個資料夾／檔案上「不是我、不是 SYSTEM／Administrators／TrustedInstaller」而且有寫入權的 SID。
    folder_problems(root, data) → 開常駐前要看的那幾個位置（程式、.venv、data/、config.json）誰寫得進去；有別人＝拒絕。

為什麼要看資料夾權限：登入時的工作會以「我」的身分執行 `<SYNOX>\.venv\Scripts\pythonw.exe`；別的帳號如果寫得進 SYNOX 資料夾
（例如解壓到 C:\\ 底下，那裡預設「已驗證的使用者」可以修改），就能換掉程式或在 data/ 自己發登入連結，變成每次登入都以我的身分執行。

測試一律把 Windows API 換成假的（`_api` 參數）；這個檔在非 Windows 上不碰 ctypes 的 Windows 函式。
"""

from __future__ import annotations

import hashlib
import os
import struct
import sys
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

SYSTEM = "S-1-5-18"
LOCAL_SERVICE = "S-1-5-19"
NETWORK_SERVICE = "S-1-5-20"
ADMINISTRATORS = "S-1-5-32-544"
TRUSTED_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
CREATOR_OWNER = "S-1-3-0"
SERVICE_SIDS = (SYSTEM, LOCAL_SERVICE, NETWORK_SERVICE)
TRUSTED = (SYSTEM, ADMINISTRATORS, TRUSTED_INSTALLER)
VIRTUAL_PREFIX = "S-1-5-80-"          # NT SERVICE\<名稱>（虛擬帳號／服務 SID）
SERVICE_PREFIX = "SYNOX-"             # 開機服務的名稱：SYNOX-<資料夾雜湊 8 碼>（synox/service.py）

# 存取遮罩裡算「寫得進去」的位元：寫資料／新增檔案、附加／新增子資料夾、刪子項目、DELETE、WRITE_DAC、WRITE_OWNER、
# GENERIC_ALL、GENERIC_WRITE。延伸屬性與檔案屬性（0x10、0x100）不算：改不到內容。
WRITE_BITS = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000
INHERIT_ONLY = 0x08
ALLOWED_TYPES = (0, 9)            # ACCESS_ALLOWED_ACE、ACCESS_ALLOWED_CALLBACK_ACE（SID 都在第 8 個位元組開始）

REASONS = {
    "elevated": "SYNOX 現在拿著系統管理員權限在跑（用「以系統管理員身分執行」開的，或這台電腦把 UAC 關掉了）。"
                "請用一般方式（不要按右鍵「以系統管理員身分執行」）開命令列或 SYNOX 資料夾再試一次。",
    "system": "SYNOX 現在是以系統帳號（LocalSystem／服務帳號）在跑，不是你本人。請登入 Windows 後在你自己的桌面再試一次。",
    "session0": "SYNOX 現在在背景工作階段（服務或排程的背景）裡跑，不是坐在電腦前的人。請在你自己的桌面再試一次。",
    "unknown": "看不出 SYNOX 現在是用什麼身分在跑（讀不到 Windows 的權杖）。為了安全，先不開。",
}


class Ident(NamedTuple):
    elevated: Optional[bool]      # None＝不知道（非 Windows、讀不到）
    sid: str                      # 使用者的 SID（"" ＝不知道）
    session: Optional[int]        # 0＝背景工作階段
    uac: Optional[bool]           # EnableLUA；None＝不知道


# ── Windows API（ctypes；只讀）──────────────────────────────────────

class _Win:
    """真的 Windows API。每個方法失敗就丟 OSError；呼叫端轉成「不知道」。"""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ctypes, self.wt = ctypes, wintypes
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.adv = ctypes.WinDLL("advapi32", use_last_error=True)
        self.k32.GetCurrentProcess.restype = wintypes.HANDLE
        self.k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k32.LocalFree.argtypes = [ctypes.c_void_p]
        self.k32.LocalFree.restype = ctypes.c_void_p
        self.k32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        self.adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        self.adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                 ctypes.POINTER(wintypes.DWORD)]
        self.adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        self.adv.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
                                                   ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                                   ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                                   ctypes.POINTER(ctypes.c_void_p)]
        self.adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
        self.adv.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]

    def _token_info(self, cls: int):
        c, wt = self.ctypes, self.wt
        h = wt.HANDLE()
        if not self.adv.OpenProcessToken(self.k32.GetCurrentProcess(), 0x0008, c.byref(h)):     # TOKEN_QUERY
            raise OSError(c.get_last_error(), "OpenProcessToken")
        try:
            size = wt.DWORD()
            self.adv.GetTokenInformation(h, cls, None, 0, c.byref(size))
            buf = c.create_string_buffer(max(size.value, 4))
            if not self.adv.GetTokenInformation(h, cls, buf, size, c.byref(size)):
                raise OSError(c.get_last_error(), "GetTokenInformation")
            return buf
        finally:
            self.k32.CloseHandle(h)

    def sid_str(self, psid) -> str:
        c, wt = self.ctypes, self.wt
        out = wt.LPWSTR()
        if not self.adv.ConvertSidToStringSidW(psid, c.byref(out)):
            raise OSError(c.get_last_error(), "ConvertSidToStringSidW")
        try:
            return str(out.value)
        finally:
            self.k32.LocalFree(out)

    def elevated(self) -> bool:
        buf = self._token_info(20)                                              # TokenElevation
        return bool(self.ctypes.cast(buf, self.ctypes.POINTER(self.wt.DWORD))[0])

    def user_sid(self) -> str:
        buf = self._token_info(1)                                               # TokenUser → SID_AND_ATTRIBUTES
        psid = self.ctypes.cast(buf, self.ctypes.POINTER(self.ctypes.c_void_p))[0]
        return self.sid_str(psid)

    def groups(self) -> List[Tuple[str, int]]:
        """權杖裡所有群組 [(SID, 屬性)]（TokenGroups；含「只拒絕」的）。"""
        c, wt = self.ctypes, self.wt

        class _SA(c.Structure):
            _fields_ = [("Sid", c.c_void_p), ("Attributes", wt.DWORD)]
        buf = self._token_info(2)                                               # TokenGroups
        count = c.cast(buf, c.POINTER(wt.DWORD))[0]
        offset = c.sizeof(c.c_void_p)                                           # GroupCount 之後對齊到指標大小
        arr = c.cast(c.addressof(buf) + offset, c.POINTER(_SA * int(count)))[0]
        return [(self.sid_str(g.Sid), int(g.Attributes)) for g in arr]

    def session(self) -> int:
        out = self.wt.DWORD()
        if not self.k32.ProcessIdToSessionId(os.getpid(), self.ctypes.byref(out)):
            raise OSError(self.ctypes.get_last_error(), "ProcessIdToSessionId")
        return int(out.value)

    def is_admin(self) -> bool:
        return bool(self.ctypes.windll.shell32.IsUserAnAdmin())

    def uac(self) -> bool:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System") as key:
            value, _kind = winreg.QueryValueEx(key, "EnableLUA")
        return bool(value)

    def acl(self, path: str) -> Tuple[str, Optional[List[Tuple[int, int, int, str]]]]:
        """(擁有者 SID, [(ACE 種類, 旗標, 遮罩, SID)…])；DACL 是 NULL（＝任何人全部權限）回 (擁有者, None)。"""
        c = self.ctypes
        owner, dacl, sd = c.c_void_p(), c.c_void_p(), c.c_void_p()
        err = self.adv.GetNamedSecurityInfoW(path, 1, 0x1 | 0x4, c.byref(owner), None, c.byref(dacl), None,
                                             c.byref(sd))                       # SE_FILE_OBJECT；OWNER｜DACL
        if err:
            raise OSError(int(err), "GetNamedSecurityInfoW")
        try:
            owner_sid = self.sid_str(owner) if owner.value else ""
            if not dacl.value:
                return owner_sid, None
            count = c.cast(dacl.value + 4, c.POINTER(c.c_ushort))[0]            # ACL.AceCount
            aces = []
            for i in range(count):
                ace = c.c_void_p()
                if not self.adv.GetAce(dacl, i, c.byref(ace)):
                    raise OSError(c.get_last_error(), "GetAce")
                head = c.cast(ace.value, c.POINTER(c.c_ubyte))
                kind, flags = int(head[0]), int(head[1])
                if kind not in ALLOWED_TYPES and kind != 1:
                    aces.append((kind, flags, 0, ""))
                    continue
                mask = int(c.cast(ace.value + 4, c.POINTER(c.c_uint32))[0])
                aces.append((kind, flags, mask, self.sid_str(c.c_void_p(ace.value + 8))))
            return owner_sid, aces
        finally:
            self.k32.LocalFree(sd)


_api_cache: List[object] = []


def _api():
    if sys.platform != "win32":
        return None
    if not _api_cache:
        try:
            _api_cache.append(_Win())
        except Exception:                                   # noqa: BLE001 — 讀不到＝不知道
            _api_cache.append(None)
    return _api_cache[0]


# ── 身分 ────────────────────────────────────────────────────────────

def probe(api=None) -> Ident:
    api = api if api is not None else _api()
    if api is None:
        return Ident(None, "", None, None)

    def safe(fn, default):
        try:
            return fn()
        except Exception:                                   # noqa: BLE001
            return default
    return Ident(safe(api.elevated, None), safe(api.user_sid, ""), safe(api.session, None), safe(api.uac, None))


def blocked(ident: Ident) -> Optional[str]:
    """不准開「登入時常駐」的原因代碼；None＝可以。看不出來（Windows 上讀不到權杖）＝unknown，也不准。"""
    if ident.sid in SERVICE_SIDS:
        return "system"
    if ident.elevated is None or not ident.sid:
        return "unknown"
    if ident.elevated:
        return "elevated"
    if ident.session == 0:
        return "session0"
    if ident.session is None:
        return "unknown"
    return None


def elevated_reason(api=None) -> str:
    """SYNOX 這個程序是不是提權在跑——連接的本機服務（packs/link.py，ADR 0067 決定 5）與收件夾（notify/inbox.py，ADR 0068）
    與外部入口（hub/paths.py，ADR 0071）共用這一份判斷。""＝一般權限；否則原因代碼：
        admin   拿著系統管理員權杖（TokenElevation，或 shell32.IsUserAnAdmin；UAC 關掉時管理員帳號也是）
        service 系統帳號（LocalSystem／LocalService／NetworkService）或第 0 個工作階段（服務、沒有人登入的背景）
        root    非 Windows 的 euid 0
        unknown Windows 上讀不到權杖、使用者或工作階段——查不出來一律當作提權（fail closed）
    任何一項看出提權就算提權（取最嚴）；這個函式本身不丟例外。"""
    try:
        if os.name != "nt":
            geteuid = getattr(os, "geteuid", None)
            return "root" if callable(geteuid) and geteuid() == 0 else ""
        api = api if api is not None else _api()
        if api is None:
            return "unknown"
        ident = probe(api)
        admin_check = getattr(api, "is_admin", None)
        try:
            admin = bool(admin_check()) if callable(admin_check) else False
        except Exception:                                   # noqa: BLE001 — IsUserAnAdmin 問不到＝不知道
            return "unknown"
        if ident.sid in SERVICE_SIDS or ident.session == 0:
            # 唯一的例外：這個資料夾設定好的開機服務身分（非管理員的虛擬帳號；ADR 0073）。其他服務、排程背景一律照舊擋
            return "" if service_identity(api, ident=ident, admin=admin) else "service"
        if ident.elevated or admin:
            return "admin"
        if ident.elevated is None or not ident.sid or ident.session is None:
            return "unknown"
        return ""
    except Exception:                                       # noqa: BLE001
        return "unknown"


def virtual_sid(name: str) -> str:
    """虛擬帳號 `NT SERVICE\\<name>` 的 SID：S-1-5-80-＋SHA-1(大寫名稱的 UTF-16LE) 切成五個小端 DWORD。
    （跟 Windows 的 `sc showsid <name>` 一樣；TrustedInstaller 的 SID 就是這樣算出來的，測試用它對。）"""
    digest = hashlib.sha1(str(name).upper().encode("utf-16-le")).digest()
    return VIRTUAL_PREFIX + "-".join(str(x) for x in struct.unpack("<5I", digest))


def service_name(root: Optional[str] = None) -> str:
    """這個 SYNOX 資料夾的開機服務名稱：SYNOX-<資料夾路徑雜湊 8 碼>（跟登入時常駐的工作同一個雜湊）。"""
    from synox.autostart import folder_hash
    if root is None:
        from synox.config import ROOT as root
    return SERVICE_PREFIX + folder_hash(root)


def expected_service_sid(root: Optional[str] = None) -> str:
    return virtual_sid(service_name(root))


def service_identity(api=None, *, ident: Optional[Ident] = None, admin: Optional[bool] = None,
                     root: Optional[str] = None) -> bool:
    """這個程序是不是「這個 SYNOX 資料夾設定好的開機服務身分」（docs/adr/0073 決定 2）。全部成立才 True：
      1. 使用者 SID ＝ `NT SERVICE\\SYNOX-<這個資料夾的雜湊>` 的 SID（名稱從資料夾算，不從設定檔或環境變數讀：
         只有系統管理員能建出用這個身分跑的服務）；
      2. 不是 SYSTEM／LocalService／NetworkService；
      3. 權杖沒提權（TokenElevation＝否），IsUserAnAdmin＝否；
      4. 權杖的群組裡**沒有** Administrators（不管是啟用的還是「只拒絕」的）。
    任何一項讀不到＝False（取最嚴）。不丟例外。"""
    try:
        api = api if api is not None else _api()
        if api is None:
            return False
        ident = ident if ident is not None else probe(api)
        if not ident.sid or ident.sid in SERVICE_SIDS or not ident.sid.startswith(VIRTUAL_PREFIX):
            return False
        if ident.sid != expected_service_sid(root):
            return False
        if ident.elevated is not False:
            return False
        if admin is None:
            check = getattr(api, "is_admin", None)
            if not callable(check):
                return False
            admin = bool(check())
        if admin:
            return False
        get_groups = getattr(api, "groups", None)
        if not callable(get_groups):
            return False
        groups = get_groups()
        if not isinstance(groups, list):
            return False
        return not any(sid == ADMINISTRATORS for sid, _attrs in groups)
    except Exception:                                       # noqa: BLE001 — 看不出來＝不是
        return False


def describe(ident: Ident, *, service: bool = False) -> str:
    """doctor 的一行（不含 SID 本身：那是這台電腦的識別碼，不印出來）。service：這個程序是設定好的開機服務身分。"""
    if ident.elevated is None and not ident.sid:
        return "（不是 Windows，或讀不到）"
    parts = ["系統管理員權限" if ident.elevated else "一般權限"]
    if service:
        parts.append("開機服務的專用身分（虛擬帳號，不是系統管理員）")
    if ident.sid in SERVICE_SIDS:
        parts.append("系統帳號")
    if ident.session == 0:
        parts.append("背景工作階段")
    if ident.uac is False:
        parts.append("UAC 被關掉了（管理員帳號登入就是完整權限）")
    return "、".join(parts)


# ── 資料夾權限 ──────────────────────────────────────────────────────

def analyze(owner: str, aces: Optional[Iterable[Tuple[int, int, int, str]]], me: str,
            extra: Iterable[str] = ()) -> List[str]:
    """純函式：誰（SID）寫得進去、又不是我／SYSTEM／Administrators／TrustedInstaller（／extra）。aces＝None＝NULL DACL＝任何人。
    拒絕的 ACE 不扣掉（保守：有任何一條允許別人寫就算）；只作用在子項目的（INHERIT_ONLY）不算這一層。
    extra：只給「這個資料夾自己的開機服務身分」用（虛擬帳號；只有系統管理員能建出用它跑的服務，ADR 0073）。"""
    ok = set(TRUSTED) | ({me} if me else set()) | {s for s in extra if s}
    out: List[str] = []
    if owner and owner not in ok:
        out.append(owner)                                    # 擁有者隨時可以改權限
    if aces is None:
        out.append("S-1-1-0")
        return out
    for kind, flags, mask, sid in aces:
        if kind not in ALLOWED_TYPES or flags & INHERIT_ONLY or not sid or sid == CREATOR_OWNER:
            continue
        if mask & WRITE_BITS and sid not in ok and sid not in out:
            out.append(sid)
    return out


def foreign_writers(path: str, me: str, api=None, extra: Iterable[str] = ()) -> List[str]:
    api = api if api is not None else _api()
    if api is None:
        return []
    owner, aces = api.acl(path)
    return analyze(owner, aces, me, extra)


WELL_KNOWN = {
    "S-1-1-0": "Everyone（所有人）",
    "S-1-5-11": "Authenticated Users（所有登入的帳號）",
    "S-1-5-32-545": "Users（這台電腦的所有使用者）",
    "S-1-5-4": "INTERACTIVE（所有在電腦前登入的人）",
    "S-1-5-32-546": "Guests（訪客）",
}


def who(sid: str) -> str:
    return WELL_KNOWN.get(sid, "另一個帳號或群組")


def places(root: str, data_dir: str) -> List[str]:
    """開常駐前要看的位置（存在的才看）：工作會執行的程式、會載入的程式碼、登入連結放的地方。"""
    cands = [root, os.path.join(root, ".venv"), os.path.join(root, ".venv", "Scripts"),
             os.path.join(root, ".venv", "Lib", "site-packages"), os.path.join(root, "src", "synox"),
             os.path.join(root, "vendor"), os.path.join(root, "config.json"), data_dir,
             os.path.join(data_dir, "web_tokens.json")]
    seen, out = set(), []
    for p in cands:
        key = os.path.normcase(os.path.abspath(p))
        if key not in seen and os.path.exists(p):
            seen.add(key)
            out.append(p)
    return out


def folder_problems(root: str, data_dir: str, me: str, *, api=None,
                    exists: Callable[[str], bool] = os.path.exists) -> Dict[str, List[str]]:
    """{位置: [別人的 SID…]}；空的＝沒問題。讀不到權限的位置記成 ["?"]（保守：看不出來就當有問題）。
    這個資料夾自己的開機服務身分（`NT SERVICE\\SYNOX-<雜湊>`，開機服務模式會給它修改權）不算別人。"""
    api = api if api is not None else _api()
    out: Dict[str, List[str]] = {}
    if api is None:
        return out
    extra = (expected_service_sid(root),)
    for p in places(root, data_dir):
        try:
            bad = foreign_writers(p, me, api, extra)
        except OSError:
            bad = ["?"]
        if bad:
            out[p] = bad
    return out


def fix_hint(root: str) -> str:
    return ("別的帳號也寫得進 SYNOX 的資料夾（常見原因：放在 C:\\ 底下，例如 C:\\SYNOX）。登入時自動啟動會以你的身分執行這裡的程式，"
            "所以先不開。修法（擇一）：\n"
            "  1. 把整個 SYNOX 資料夾搬到你自己的使用者資料夾底下（例如「文件」裡），在那裡雙擊 Setup.bat；\n"
            "  2. 或在檔案總管對 SYNOX 資料夾按右鍵 →「內容」→「安全性」→「進階」：停用繼承（轉換成明確的權限），"
            "只留下你自己、SYSTEM、Administrators，再試一次。")


__all__ = ["ADMINISTRATORS", "Ident", "REASONS", "SERVICE_PREFIX", "SYSTEM", "VIRTUAL_PREFIX", "analyze", "blocked",
           "describe", "expected_service_sid", "fix_hint", "folder_problems", "foreign_writers", "places", "probe",
           "service_identity", "service_name", "virtual_sid", "who"]
