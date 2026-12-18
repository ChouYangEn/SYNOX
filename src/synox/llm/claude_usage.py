"""
選用：問 ClaudeTimerResetter 的用量工具「Claude 訂閱的額度現在用完了沒、幾點重置」（docs/adr/0059 §2）。

    usage = UsageTool(folder)            folder＝ClaudeTimerResetter 的資料夾（config agent.deferred_usage_tool）；"" ＝關
    usage.check() -> Usage｜None         None＝問不到（沒裝、逾時、輸出看不懂、沒登入）：呼叫端照原本的探測走

- 那個工具讀 Claude Code 自己 `/usage` 用的端點，**不經過模型、不花額度**；SYNOX 不讀任何憑證，只執行那個工具、讀它印的 JSON。
- 只是「多一個消息來源」：問不到＝跟沒設一樣（照退避探測）；問到「還沒用完」＝照樣做真的探測才放（不只信它）。
- 這一層不認識 agent（invariant 2）；執行用 argv 陣列、不開 shell、不開視窗、有逾時。測試用假的 run，不真的執行。
- 子程序照 docs/adr/0058（docs/AGENT.md invariant 34）：經 `synox/procs.py` 開整棵樹、登記在帳本、逾時殺整棵樹。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, Optional

MODULE = "claude_timer.core.usage"
TIMEOUT = 20.0
MAX_WAIT = 8 * 86400.0
WINDOWS = ("five_hour", "seven_day")


@dataclass
class Usage:
    limited: bool                       # 有一個視窗用到 100%
    wait: Optional[float]               # limited 時：到最晚重置的那個視窗還有幾秒；不知道＝None
    percent: Optional[float]            # 用最多的那個視窗用了幾 %（給畫面看）


def python_in(folder: str) -> str:
    """那個工具自己的 Python（它的 .venv）：Windows `.venv\\Scripts\\python.exe`，其他 `.venv/bin/python`。"""
    if os.name == "nt":
        return os.path.join(folder, ".venv", "Scripts", "python.exe")
    return os.path.join(folder, ".venv", "bin", "python")


def parse(stdout: str) -> Optional[Usage]:
    """`usage --json` 的最後一行 → Usage；不是 ok、看不懂＝None。"""
    lines = [ln for ln in str(stdout or "").splitlines() if ln.strip()]
    if not lines:
        return None
    try:
        data = json.loads(lines[-1])
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("ok") is not True or not isinstance(data.get("windows"), dict):
        return None
    limited, waits, top = False, [], None
    for key in WINDOWS:
        w = data["windows"].get(key)
        if not isinstance(w, dict):
            continue
        pct = w.get("percent")
        if isinstance(pct, (int, float)) and not isinstance(pct, bool):
            top = pct if top is None else max(top, pct)
            if pct >= 100:
                limited = True
                left = w.get("seconds_left")
                if isinstance(left, (int, float)) and not isinstance(left, bool) and 0 <= left <= MAX_WAIT:
                    waits.append(float(left))
    return Usage(limited=limited, wait=(max(waits) if limited and waits else None), percent=top)


def _run_tree(argv, *, timeout: float, input=None, capture_output: bool = True, **kwargs) -> subprocess.CompletedProcess:
    """subprocess.run 形狀，但經 synox/procs.py（docs/adr/0058）：整棵樹開（Windows＝Job Object）、登記在帳本
    （關 SYNOX 時一起收）、逾時殺整棵樹、結束後放掉 Job。逾時丟 subprocess.TimeoutExpired。"""
    from synox import procs
    kwargs.pop("creationflags", None)                       # spawn_tree 自己決定（不開視窗）
    if capture_output:
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.PIPE)
    proc = procs.spawn_tree(list(argv), **kwargs)
    token = procs.track("claude_usage", "ClaudeTimerResetter", proc)
    try:
        try:
            stdout, stderr = proc.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                procs.kill_tree(proc)
            except Exception:                               # noqa: BLE001 — 收不掉也照逾時處理
                logging.exception("[LLM] could not stop the usage tool")
            try:
                proc.communicate(timeout=5)
            except Exception:                               # noqa: BLE001
                pass
            raise
    finally:
        procs.untrack(token)
        procs.release(proc)
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)


class UsageTool:

    def __init__(self, folder: str, *, run: Optional[Callable] = None, exists: Callable[[str], bool] = os.path.isfile,
                 clock: Callable[[], float] = time.time):
        self.folder = str(folder or "").strip()
        self._run = run or _run_tree
        self._exists = exists
        self._clock = clock
        self.last: Optional[Usage] = None
        self.last_at: Optional[float] = None
        self.problem = ""               # 上一次問不到的原因（給畫面、log；不含輸出原文）

    @property
    def enabled(self) -> bool:
        return bool(self.folder)

    def check(self) -> Optional[Usage]:
        if not self.enabled:
            return None
        python = python_in(self.folder)
        if not self._exists(python):
            self.problem = "找不到那個工具的 .venv（要先在那個資料夾跑過 setup）"
            return None
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}   # 注入的 run 用；_run_tree 自己管
        try:
            done = self._run([python, "-m", MODULE, "--json"], cwd=self.folder, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=TIMEOUT, **kw)
        except subprocess.TimeoutExpired:
            self.problem = "逾時"
            return None
        except OSError as e:
            self.problem = f"叫不起來（{type(e).__name__}）"
            return None
        usage = parse(getattr(done, "stdout", ""))
        if usage is None:
            self.problem = f"讀不到用量（結束碼 {getattr(done, 'returncode', '?')}）"
            logging.info("[LLM] Claude usage tool: no usable answer (exit %s)", getattr(done, "returncode", "?"))
            return None
        self.problem = ""
        self.last, self.last_at = usage, self._clock()
        return usage


__all__ = ["Usage", "UsageTool", "parse", "python_in"]
