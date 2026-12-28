"""
外部入口的收發資料夾在哪、安不安全、SYNOX 是不是提權在跑（ADR 0071 決定 2、10）。

位置：<這個使用者的資料夾>/SYNOX/hub/<這份 SYNOX 的代號>/
- Windows：%LOCALAPPDATA%（預設只有這個帳號讀寫得到；低完整性程序寫不進去）。跟 synox/instances.py 的 installs.json 同一個上層。
- 其他：$XDG_DATA_HOME 或 ~/.local/share（建立時 0700，檢查擁有者是自己）。
- 代號：data/ 真實路徑的 SHA-256 前 16 碼（同一台電腦兩份 SYNOX 不會互相收到）。
- **不放 SYNOX 的 data/**：SYNOX 資料夾可能在 C:\\ 底下，那裡的預設權限讓別的帳號也能改。
- 測試與進階用法可以用環境變數 SYNOX_HUB_DIR 指定上層（命令列與 SYNOX 要看同一個值）。

這個檔不 import synox 的其他模組（命令列、MCP 伺服器在 SYNOX 沒開時也要用）。
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
from typing import Callable, Dict, Optional

ENV_DIR = "SYNOX_HUB_DIR"
SUBDIRS = ("in", os.path.join("in", "tmp"), os.path.join("in", "new"), "work", "out")
STATE = "state.json"


def base_dir(env: Optional[Dict[str, str]] = None) -> str:
    """所有 SYNOX 的收發資料夾的上層（還不含代號）。"""
    env = os.environ if env is None else env
    if env.get(ENV_DIR):
        return os.path.abspath(env[ENV_DIR])
    if os.name == "nt" and env.get("LOCALAPPDATA"):
        return os.path.join(env["LOCALAPPDATA"], "SYNOX", "hub")
    if os.name == "nt":
        return os.path.join(os.path.expanduser("~"), "AppData", "Local", "SYNOX", "hub")
    base = env.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "synox", "hub")


def instance_id(data_dir: str) -> str:
    real = os.path.normcase(os.path.realpath(os.path.abspath(data_dir)))
    return hashlib.sha256(real.encode("utf-8")).hexdigest()[:16]


def root_for(data_dir: str, env: Optional[Dict[str, str]] = None) -> str:
    return os.path.join(base_dir(env), instance_id(data_dir))


def is_link_like(path: str) -> bool:
    """連結、Windows 的 reparse point（junction 等）＝True。不存在＝False。只 lstat，不跟過去。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0) or 0
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def unsafe_reason(path: str) -> str:
    """這個資料夾能不能當收發資料夾用（""＝可以）：不是連結／reparse point、是資料夾；POSIX 還要是自己的、別人不能寫。"""
    if is_link_like(path):
        return "link"
    try:
        st = os.lstat(path)
    except OSError:
        return "missing"
    if not stat.S_ISDIR(st.st_mode):
        return "not_dir"
    if os.name != "nt":
        if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
            return "owner"
        if st.st_mode & 0o022:
            return "mode"
    return ""


def ensure(root: str) -> str:
    """建好收發資料夾（含子資料夾）；回 ""＝可以用，否則是不能用的原因（不丟例外）。
    每一層都檢查不是連結；POSIX 一律 0700。"""
    try:
        parent = os.path.dirname(root)
        os.makedirs(parent, exist_ok=True)
        for path in [root] + [os.path.join(root, s) for s in SUBDIRS]:
            if is_link_like(path):
                return "link"
            if not os.path.isdir(path):
                os.makedirs(path, exist_ok=True)
            if os.name != "nt":
                try:
                    os.chmod(path, 0o700)
                except OSError:
                    return "mode"
        for path in [root] + [os.path.join(root, s) for s in SUBDIRS]:
            why = unsafe_reason(path)
            if why:
                return why
    except OSError:
        return "missing"
    return ""


# ── 提權（ADR 0071 決定 10；同 0067 決定 5）──────────────────────────────

def _windows_admin() -> bool:
    import ctypes
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())       # type: ignore[attr-defined]
    except Exception:
        return True                                               # 問不到＝當作是（外部入口不收；治安優先）


def is_elevated(probe: Optional[Callable[[], bool]] = None) -> bool:
    """SYNOX 這個程序是不是拿著系統管理員權杖（Windows）／root（其他）。問不到＝當作是（外部入口整個不收）。"""
    if probe is not None:
        return bool(probe())
    if sys.platform == "win32":
        return _windows_admin()
    try:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    except Exception:
        return True
