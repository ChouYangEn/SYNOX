r"""
一台電腦只用一份 SYNOX：認出「網頁的埠是哪一份 SYNOX 在聽」、找到別的資料夾裡的 SYNOX、把捷徑指回現在這一份、
清掉舊版留下來的程式檔。

為什麼要有這個檔（真的發生過）：桌面上裝了一份 SYNOX 在跑，又把新的 ZIP 解到「下載」再裝一份。兩份都用 127.0.0.1:8830，
先開的那一份占著埠；新的那一份把登入連結寫進**它自己的** data/web_tokens.json、打開 8830 —— 回答的是舊的那一份，
它當然不認得這個連結，畫面就是「登入連結不能用」。所以：

1. 網頁介面開起來時寫 `data/web_alive.json`（這次開機的代號 boot、埠、pid）。`/alive` 本來就回同一個 boot（不用登入）。
   兩個一樣＝埠上的是這一份；不一樣＝是別的 SYNOX（`port_state`）。Open-SYNOX.bat（`synox web-login`）、精靈的完成頁
   都先問這個，不會再把連結送到別人那裡。
2. 別的 SYNOX 是誰：Windows 用 `netstat -ano` 找到聽這個埠的 pid，再對每一份認得的 SYNOX 資料夾的 data/host.lock
   （`holder`）。找得到就說出資料夾、問一次要不要關掉它（`stop_pid`）。
3. 這台電腦有哪幾份 SYNOX（`find_installs`）：使用者資料夾裡的登記檔（`registry_path`，Setup.bat 的 bootstrap.ps1
   也讀），加上桌面、下載、文件資料夾往下兩層。
4. `install_here`（`synox install-here`；Setup.bat、Update.bat 換好檔之後叫）：登記「這一份是現在用的」；桌面捷徑、
   開機自動啟動、.synoxpack 的點兩下如果指著**別的** SYNOX 資料夾，改指這一份（沒有的不新增：那是使用者在精靈裡選的）；
   `tidy` 清掉舊版留下、新版已經沒有的程式檔。「啟動」資料夾有 SYNOX 自己指著這一份的舊捷徑＝換成登入時常駐
   （`autostart.migrate_legacy`；同一套身分與權限檢查，換不成就留舊的）。
5. `tidy`：新版的檔案清單在 `setup/files.txt`（`scripts/make_manifest.py` 產生，tests/test_install_manifest.py 對 git）。
   上次裝好時的清單記在 `data/install_files.json`。只刪「上次清單有、這次清單沒有」的檔：使用者自己放的檔、
   `config.json`、`data/`、`packs/`… 永遠不在任何清單裡，所以永遠不會被刪。git clone 的不動（git 自己管）。
   沒有上次的清單（這個功能之前裝的）：只清 `src/synox/` 底下、這次清單沒有的檔（那裡不會有使用者的東西）。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, Iterable, List, Optional

ALIVE_FILE = "web_alive.json"
ALIVE_VERSION = 1
MANIFEST = ("setup", "files.txt")
INSTALL_RECORD = "install_files.json"
RECORD_VERSION = 1
REGISTRY_VERSION = 1
# 跟 setup/update.ps1 的 $Keep、update/prepare.py 的 KEEP 一樣：使用者的東西，清檔永遠不碰
KEEP = ("config.json", "data", "packs", ".venv", "runtime", "_previous", "lang.txt", "installer-choices.json", ".git",
        "tools", "wheelhouse")
LEGACY_TIDY = "src/synox/"


def _now() -> float:
    return time.time()


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path))) if path else ""


def same_folder(a: str, b: str) -> bool:
    return bool(a) and bool(b) and _norm(a) == _norm(b)


def _read_json(path: str):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ── 埠上是哪一份 SYNOX ───────────────────────────────────────────────

def write_alive(data_dir: str, boot: str, port: int, pid: Optional[int] = None) -> None:
    """網頁介面開起來時（server.start）：記下這次開機的代號。寫不了只少了「認得自己」，網頁照常。"""
    try:
        _write_json(os.path.join(data_dir, ALIVE_FILE), {"version": ALIVE_VERSION, "boot": str(boot), "port": int(port),
                                                         "pid": int(pid if pid is not None else os.getpid())})
    except (OSError, ValueError, TypeError):
        pass


def read_alive(data_dir: str) -> dict:
    data = _read_json(os.path.join(data_dir, ALIVE_FILE))
    return data if isinstance(data, dict) and data.get("version") == ALIVE_VERSION else {}


def fetch_boot(port: int, timeout: float = 1.5) -> Optional[str]:
    """問 127.0.0.1:<port>/alive。沒有人在聽＝None；有人回答但不是 SYNOX 的 /alive（舊版、別的程式）＝""。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 本機：不走代理
    try:
        with opener.open(f"http://127.0.0.1:{int(port)}/alive", timeout=timeout) as r:
            data = json.loads(r.read(4096).decode("utf-8", "replace"))
        return str(data.get("boot") or "") if isinstance(data, dict) else ""
    except urllib.error.HTTPError:
        return ""
    except (OSError, ValueError):
        return None


def lock_pid(data_dir: str, alive: Optional[Callable] = None) -> Optional[int]:
    """這個資料夾（data/host.lock）正在跑的 SYNOX 的 pid；沒在跑＝None。"""
    held = _read_json(os.path.join(data_dir, "host.lock"))
    pid = held.get("pid") if isinstance(held, dict) else None
    if not pid:
        return None
    if alive is None:
        from isdtelekit.host.lock import _alive as alive
    try:
        return int(pid) if alive(int(pid), held.get("created")) else None
    except (TypeError, ValueError):
        return None


def listener_pid(port: int, run=subprocess.run) -> Optional[int]:
    """Windows：聽 <port> 的程式的 pid（netstat -ano）。狀態那一欄會翻成當地語言（中文是「接聽」），所以不看它，
    改看「遠端位址是 0.0.0.0:0／[::]:0」＝在聽。其他系統回 None。"""
    if os.name != "nt":
        return None
    try:
        out = run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=15,
                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_netstat(out, port)


def parse_netstat(text: str, port: int) -> Optional[int]:
    for line in text.splitlines():
        cols = line.split()
        if len(cols) < 4 or cols[0].upper() != "TCP":
            continue
        local, remote, pid = cols[1], cols[2], cols[-1]
        if local.endswith(f":{int(port)}") and remote in ("0.0.0.0:0", "[::]:0", "*:*") and pid.isdigit():
            return int(pid)
    return None


def port_state(data_dir: str, port: int, *, fetch=None, listener=None, alive: Optional[Callable] = None) -> str:
    """free（沒有人在聽）｜ours（是這個資料夾的 SYNOX）｜other（別的程式／別的資料夾的 SYNOX）。"""
    fetch = fetch or fetch_boot
    listener = listener or listener_pid
    boot = fetch(port)
    if boot is None:
        return "free"
    mine = read_alive(data_dir).get("boot")
    if boot and mine and boot == mine:
        return "ours"
    # 代號對不上：可能是這個資料夾、但還是舊版程式碼開的那一支（沒有寫 web_alive.json）。聽埠的 pid＝我的 host.lock → 是自己
    pid = listener(port)
    if pid is not None and pid == lock_pid(data_dir, alive):
        return "ours"
    return "other"


# ── 這台電腦上的 SYNOX 資料夾 ────────────────────────────────────────

def registry_path(env: Optional[Dict[str, str]] = None) -> str:
    """使用者自己的登記檔（不在任何 SYNOX 資料夾裡，所以換資料夾、刪資料夾都還在）。
    Windows：%LOCALAPPDATA%\\SYNOX\\installs.json（setup/bootstrap.ps1 讀同一個）；其他：~/.local/share/synox/installs.json。"""
    env = os.environ if env is None else env
    if env.get("SYNOX_INSTALLS_FILE"):                      # 測試用
        return env["SYNOX_INSTALLS_FILE"]
    if os.name == "nt" and env.get("LOCALAPPDATA"):
        return os.path.join(env["LOCALAPPDATA"], "SYNOX", "installs.json")
    base = env.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "synox", "installs.json")


def read_registry(path: Optional[str] = None) -> dict:
    data = _read_json(path or registry_path())
    if not isinstance(data, dict) or data.get("schema_version") != REGISTRY_VERSION:
        return {"schema_version": REGISTRY_VERSION, "current": "", "known": []}
    raw = data.get("known") or []
    raw = [raw] if isinstance(raw, str) else raw                     # PowerShell 5.1 的 ConvertTo-Json 會把一筆的清單寫成字串
    known = [str(p) for p in raw if isinstance(p, str)]
    return {"schema_version": REGISTRY_VERSION, "current": str(data.get("current") or ""), "known": known}


def remember(root: str, path: Optional[str] = None) -> None:
    """登記：root 是現在用的那一份；還在的舊資料夾留在 known（Setup.bat 用來認出「這台已經有 SYNOX」）。"""
    path = path or registry_path()
    data = read_registry(path)
    known = [p for p in data["known"] + [data["current"]] if p and is_synox_root(p) and not same_folder(p, root)]
    seen, out = set(), []
    for p in [root] + known:
        if _norm(p) not in seen:
            seen.add(_norm(p))
            out.append(os.path.abspath(p))
    try:
        _write_json(path, {"schema_version": REGISTRY_VERSION, "current": os.path.abspath(root), "known": out[:20]})
    except OSError:
        pass


def is_synox_root(path: str) -> bool:
    return bool(path) and os.path.isfile(os.path.join(path, "Start.bat")) \
        and os.path.isfile(os.path.join(path, "src", "synox", "__init__.py"))


def is_set_up(path: str) -> bool:
    """裝好、用過的 SYNOX（有 config.json）。_previous\\、更新的暫存都沒有 config.json，不算。"""
    return is_synox_root(path) and os.path.isfile(os.path.join(path, "config.json"))


def common_places(home: Optional[str] = None) -> List[str]:
    home = home or os.path.expanduser("~")
    names = ("Desktop", "Downloads", "Documents", os.path.join("OneDrive", "Desktop"),
             os.path.join("OneDrive", "Documents"), "桌面", "下載", "文件")
    places = [home] + [os.path.join(home, n) for n in names]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        places.append(os.path.join(local, "Programs"))
    return places


def _scan(base: str, depth: int) -> Iterable[str]:
    try:
        entries = [e for e in os.scandir(base) if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
    except OSError:
        return
    for e in entries:
        if is_set_up(e.path):
            yield e.path
        elif depth > 1 and e.name.lower() not in ("node_modules", "appdata", "library"):
            yield from _scan(e.path, depth - 1)


def find_installs(here: str = "", *, registry: Optional[str] = None, places: Optional[List[str]] = None) -> List[str]:
    """這台電腦上**別的**裝好的 SYNOX 資料夾（不含 here）。登記檔裡的排前面。"""
    reg = read_registry(registry)
    found: List[str] = []
    for p in [reg["current"]] + reg["known"]:
        if p and is_set_up(p):
            found.append(p)
    for base in places if places is not None else common_places():
        found.extend(_scan(base, 2))
    seen, out = set(), []
    for p in found:
        n = _norm(p)
        if n in seen or same_folder(p, here):
            continue
        seen.add(n)
        out.append(os.path.abspath(p))
    return out


def _data_dir_of(root: str) -> str:
    cfg = _read_json(os.path.join(root, "config.json"))
    rel = cfg.get("data_dir") if isinstance(cfg, dict) else None
    if isinstance(rel, str) and rel.strip():
        return rel if os.path.isabs(rel) else os.path.join(root, rel)
    return os.path.join(root, "data")


def holder(port: int, here: str, *, installs: Optional[List[str]] = None, listener=None,
           fetch=None, alive: Optional[Callable] = None) -> dict:
    """占著 <port> 的是誰：{"pid": 聽埠的 pid 或 None, "root": 那一份 SYNOX 的資料夾或 ""}。"""
    fetch = fetch or fetch_boot
    listener = listener or listener_pid
    pid = listener(port)
    boot = fetch(port) or ""
    for root in installs if installs is not None else find_installs(here):
        data = _data_dir_of(root)
        if (pid is not None and lock_pid(data, alive) == pid) or (boot and read_alive(data).get("boot") == boot):
            return {"pid": pid if pid is not None else lock_pid(data, alive), "root": root}
    return {"pid": pid, "root": ""}


def stop_pid(pid: int) -> None:
    """跟 `synox stop` 一樣的停法（Windows：taskkill /T /F，連它開的子行程一起）。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        try:
            os.kill(int(pid), 15)
        except OSError:
            pass


def wait_port_free(port: int, timeout: float = 15.0, *, fetch=None, sleep=time.sleep) -> bool:
    fetch = fetch or fetch_boot
    for _ in range(int(timeout * 2)):
        if fetch(port) is None:
            return True
        sleep(0.5)
    return fetch(port) is None


# ── 清掉舊版留下的檔 ─────────────────────────────────────────────────

def read_manifest(root: str) -> List[str]:
    try:
        with open(os.path.join(root, *MANIFEST), "r", encoding="utf-8") as f:
            return [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    except OSError:
        return []


def _protected(rel: str) -> bool:
    parts = rel.split("/")
    return (not rel or rel.startswith("/") or ":" in parts[0] or ".." in parts or parts[0] in KEEP
            or "__pycache__" in parts or any(p.endswith(".egg-info") for p in parts))


def _remove_empty_dirs(root: str, rel: str) -> None:
    parts = rel.split("/")[:-1]
    while parts:
        d = os.path.join(root, *parts)
        try:
            names = [n for n in os.listdir(d) if n != "__pycache__"]
            if names:
                return
            pyc = os.path.join(d, "__pycache__")
            if os.path.isdir(pyc):
                for n in os.listdir(pyc):
                    os.remove(os.path.join(pyc, n))
                os.rmdir(pyc)
            os.rmdir(d)
        except OSError:
            return
        parts.pop()


def tidy(root: str, data_dir: Optional[str] = None) -> List[str]:
    """刪舊版留下、新版已經沒有的程式檔；回傳刪掉的（相對路徑）。說明在檔頭第 5 點。"""
    if os.path.exists(os.path.join(root, ".git")):
        return []
    new = read_manifest(root)
    if not new:
        return []
    data_dir = data_dir or os.path.join(root, "data")
    record_path = os.path.join(data_dir, INSTALL_RECORD)
    record = _read_json(record_path)
    new_set = set(new)
    if isinstance(record, dict) and record.get("schema_version") == RECORD_VERSION:
        candidates = [str(p) for p in record.get("files") or [] if isinstance(p, str)]
    elif isinstance(record, dict) and isinstance(record.get("schema_version"), int) \
            and record["schema_version"] > RECORD_VERSION:
        return []                                             # 比較新的版本寫的：不讀、不覆蓋
    else:
        candidates = []
        base = os.path.join(root, *LEGACY_TIDY.strip("/").split("/"))
        for here, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if d != "__pycache__" and not d.endswith(".egg-info")]
            for n in names:
                rel = os.path.relpath(os.path.join(here, n), root).replace(os.sep, "/")
                candidates.append(rel)
    removed = []
    for rel in sorted(set(candidates) - new_set):
        if _protected(rel):
            continue
        path = os.path.join(root, *rel.split("/"))
        if os.path.isfile(path) or os.path.islink(path):
            try:
                os.remove(path)
                removed.append(rel)
                _remove_empty_dirs(root, rel)
            except OSError:
                pass
    try:
        _write_json(record_path, {"schema_version": RECORD_VERSION, "files": sorted(new_set)})
    except OSError:
        pass
    return removed


# ── 捷徑指回這一份 ───────────────────────────────────────────────────

def _lnk_folder(lnk: str) -> str:
    from synox.wizard import shortcuts
    if not os.path.isfile(lnk):
        return ""
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut(" + shortcuts._ps_quote(lnk) + "); "
              "Write-Output $s.TargetPath")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                             timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    return os.path.dirname(out) if out else ""


def startup_cmd_folder(path: str) -> str:
    """啟動資料夾的 SYNOX.cmd 指著哪個資料夾（`cd /d "<資料夾>"` 那一行）。"""
    try:
        text = open(path, "r", encoding="ascii", errors="replace").read()
    except OSError:
        return ""
    m = re.search(r'cd /d "([^"]+)"', text)
    return m.group(1) if m else ""


def relink(root: str) -> List[str]:
    """Windows：桌面捷徑、開機自動啟動、.synoxpack 的點兩下，指著別的 SYNOX 資料夾的改指 root。回傳改了什麼。"""
    if os.name != "nt":
        return []
    from synox.wizard import shortcuts
    done = []
    lnk = os.path.join(shortcuts.desktop_dir(), "SYNOX.lnk")
    folder = _lnk_folder(lnk)
    if folder and not same_folder(folder, root) and shortcuts.create_desktop_shortcut(root) is None:
        done.append(f"桌面捷徑 SYNOX：{folder} → {root}")
    start = shortcuts.startup_dir()
    cmd = os.path.join(start, shortcuts.STARTUP_NAME + ".cmd")
    folder = startup_cmd_folder(cmd) or _lnk_folder(os.path.join(start, shortcuts.STARTUP_NAME + ".lnk"))
    if folder and not same_folder(folder, root):
        try:
            shortcuts.disable_autostart(start)
            shortcuts.enable_autostart(root, start)
            done.append(f"開機自動啟動：{folder} → {root}")
        except OSError:
            pass
    try:                       # 登入時自動啟動（ADR 0070）：指著別份的工作刪掉（不是改指；這一份要的話自己 autostart on）
        from synox import autostart
        done.extend(autostart.remove_foreign(root))
    except Exception:          # noqa: BLE001 — 工作排程器讀不到不擋 install-here
        pass
    try:
        status = shortcuts.synoxpack_status(root)
        registered = any(now is not None for *_k, now in status)
        if registered and any(now != want for _k, _n, want, now in status):     # 登記過、但指著別的資料夾
            shortcuts.register_synoxpack(root)
            done.append(f".synoxpack 點兩下安裝 → {root}")
    except OSError:
        pass
    return done


def install_here(root: str, data_dir: Optional[str] = None) -> List[str]:
    """`synox install-here`：這一份是這台電腦現在用的 SYNOX。回傳給人看的每一行。"""
    lines = []
    removed = tidy(root, data_dir)
    if removed:
        lines.append(f"清掉舊版留下的 {len(removed)} 個檔（新版已經沒有它們）。")
    for line in relink(root):
        lines.append("改指這一份：" + line)
    if data_dir and os.name == "nt":
        try:                   # 舊的「啟動」資料夾捷徑 → 登入時常駐（擁有者 2026-12-29 決定；換不成就留舊的，ADR 0070）
            from synox import autostart
            lines.extend(autostart.migrate_legacy(root, data_dir))
        except Exception:      # noqa: BLE001 — 換不成不擋 install-here（舊捷徑照舊在）
            pass
    remember(root)
    others = [p for p in find_installs(root) if is_set_up(p)]
    for p in others:
        lines.append(f"這台電腦還有另一份 SYNOX：{p}（用不到的話可以刪掉那個資料夾；兩份同時開會互搶）。")
    return lines


def main(argv: Optional[List[str]] = None) -> int:          # pragma: no cover - 給 python -m synox.instances 除錯用
    root = (argv or sys.argv[1:] or [os.getcwd()])[0]
    for line in install_here(root):
        print(line)
    return 0
