"""
命令列與 MCP 伺服器這一端：找到這份 SYNOX 的收發資料夾、確認它在跑而且外部入口開著、送請求（ADR 0071 決定 2）。

    hub = connect(config_path)              # → Connection；ok 為 False 時 error 是信封（not_running／hub_off）
    out = hub.request("call", {...}, client="cli", timeout=300)

- 先看 state.json（外部入口開著、SYNOX 在跑才有；pid 對不上＝SYNOX 已經關了）。
- 沒有 state.json：看 data/host.lock 分「SYNOX 沒在跑」（not_running）與「外部入口沒開」（hub_off）。
- start=True（`--start`）：SYNOX 沒在跑就照 `synox open` 的做法開（Windows＝Start.bat、縮小的視窗），等外部入口準備好。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

from synox.hub import paths, protocol as P
from synox.hub.spool import Client

START_WAIT_S = 60.0


def load_config(config_path: str = ""):
    """config.json（不要 token）；沒有或讀不懂＝None（用預設的 data/）。"""
    from isdtelekit.host.config import ConfigError
    from synox.config import CONFIG_PATH, SynoxConfig
    path = config_path or CONFIG_PATH
    try:
        return SynoxConfig.load(path, require_token=False) if os.path.exists(path) else None
    except ConfigError:
        return None


def data_dir_of(config) -> str:
    from synox.config import ROOT
    return config.data_dir if config is not None else os.path.join(ROOT, "data")


def synox_running(data_dir: str) -> bool:
    """這個 SYNOX 資料夾（data/host.lock）有沒有一支在跑。"""
    try:
        from isdtelekit.core.jsonstore import load_json
        from isdtelekit.host.lock import _alive
        held = load_json(os.path.join(data_dir, "host.lock"), {})
        pid = held.get("pid") if isinstance(held, dict) else None
        return bool(pid) and bool(_alive(int(pid), held.get("created")))
    except Exception:
        return False


def pid_alive(pid: Any) -> bool:
    try:
        from isdtelekit.host.lock import _alive
        return bool(pid) and bool(_alive(int(pid), None))
    except Exception:
        return False


def start_synox(root: str) -> None:
    """跟 `synox open` 一樣：Windows 用 Start.bat（它自己開一個縮小的 SYNOX 視窗）；其他平台背景跑 `synox run`。"""
    env = dict(os.environ, SYNOX_NO_BROWSER="1")
    if os.name == "nt":
        subprocess.Popen(["cmd", "/c", os.path.join(root, "Start.bat")], cwd=root, env=env,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return
    subprocess.Popen([sys.executable, "-m", "synox", "run", "--no-browser"], cwd=root, env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


@dataclass
class Connection:
    ok: bool
    client: Optional[Client] = None
    error: Dict[str, Any] = field(default_factory=dict)
    state: Dict[str, Any] = field(default_factory=dict)

    def request(self, op: str, args: Optional[Dict[str, Any]] = None, *, client: str = "cli",
                timeout: float = 30.0) -> Dict[str, Any]:
        if not self.ok or self.client is None:
            return self.error or P.error("not_running")
        return self.client.request(op, args or {}, client=client, timeout=timeout)


def connect(config_path: str = "", *, start: bool = False, data_dir: Optional[str] = None,
            starter: Optional[Callable[[str], None]] = None, running: Optional[Callable[[str], bool]] = None,
            alive: Optional[Callable[[Any], bool]] = None, sleep: Callable[[float], None] = time.sleep,
            clock: Callable[[], float] = time.time, wait: float = START_WAIT_S) -> Connection:
    config = load_config(config_path) if data_dir is None else None
    data_dir = data_dir or data_dir_of(config)
    running = running or synox_running
    alive = alive or pid_alive
    root = paths.root_for(data_dir)
    client = Client(root)

    def look() -> Optional[Connection]:
        state = client.state()
        if state is not None and state.get("enabled") and alive(state.get("pid")):
            return Connection(True, client, state=state)
        return None

    found = look()
    if found is not None:
        return found
    if not running(data_dir):
        if not start:
            return Connection(False, error=P.error("not_running"))
        from synox.config import ROOT
        root_dir = os.path.abspath(getattr(config, "root", "") or ROOT)
        (starter or start_synox)(root_dir)
        deadline = clock() + wait
        while clock() < deadline:
            found = look()
            if found is not None:
                return found
            if running(data_dir) and clock() > deadline - wait + 15:
                break                                     # SYNOX 開起來了、15 秒還沒有 state.json＝外部入口沒開
            sleep(0.5)
        found = look()
        if found is not None:
            return found
        if not running(data_dir):
            return Connection(False, error=P.error("not_running", "SYNOX 開不起來（看一下 SYNOX 視窗裡的訊息）。"))
    return Connection(False, error=P.error("hub_off"))
