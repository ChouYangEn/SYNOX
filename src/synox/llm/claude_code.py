"""
這台電腦已登入的 Claude Code（走使用者自己的訂閱）：`claude -p --output-format json`。

- 沒有原生 tool-calling 給我們用 → supports_tools=False，agent 走文字協定（textproto.py）。
- 給 claude 的旗標：`--tools ""`（一個內建工具都不給）、`--setting-sources ""`（不吃使用者的 CLAUDE.md、hooks、
  記憶）、`--strict-mcp-config`（不載任何 MCP server）；工作目錄是 data/claude_workspace（空資料夾）。
  它能做的事只有「回一段文字」，要做事一律經 SYNOX 的工具（授權在 agent）。
- 跟 SDK invariant 10（外部程式一律經 JobRunner）的差別：adapter 不拿 app（invariant 2），所以這裡直接用
  subprocess.run（argv 陣列、不開視窗、有逾時）。見 docs/AGENT.md「跟 SDK 的差異」。
- 強制停（docs/adr/0051 §8）：agent 把這一輪的取消旗標放進 `base.ABORT` 時改用可中斷的啟動方式（Popen＋communicate），
  登記「強制停＝殺掉整棵程序樹」（Windows `taskkill /PID <pid> /T /F`；POSIX 新的 session＋killpg）——npm 裝的是
  `claude.cmd` → `node`，只殺直接的子程序會留下 node。ABORT 沒設（插話關著、測試、精靈的「測一下」）＝原本的 subprocess.run 一字不改。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
from typing import Optional, Sequence

from synox.llm.base import (ABORT, ABORTED, ASSISTANT, SYSTEM, TOOL, ChatAdapter, LLMError, Message, Reply, ToolSpec,
                            has_images, no_vision)

NOT_FOUND = "這台電腦找不到 claude（Claude Code）。先安裝並登入 Claude Code，或改選其他 AI 來源。"


def find_claude() -> Optional[str]:
    """PATH 上的 claude；沒有就看官方安裝程式的固定位置（~/.local/bin）和 npm 全域安裝的位置（%APPDATA%\\npm）。

    原生安裝程式把 claude 放在 ~/.local/bin，但不一定替使用者加進 PATH（或 SYNOX 是在安裝前啟動的、PATH 還是舊的），
    只靠 PATH 會誤報「找不到」。VS Code 擴充功能自帶的 claude.exe 不算（它不在這些位置、也不是給別的程式叫的）。
    """
    found = shutil.which("claude")
    if found:
        return found
    places = [(os.path.join(os.path.expanduser("~"), ".local", "bin"), ("claude.exe", "claude"))]
    appdata = os.environ.get("APPDATA")
    if appdata:                                       # 用 npm 裝的（npm install -g @anthropic-ai/claude-code）
        places.append((os.path.join(appdata, "npm"), ("claude.cmd",)))
    for base, names in places:
        for name in names:
            path = os.path.join(base, name)
            if os.path.isfile(path):
                return path
    return None


def tree_flags() -> dict:
    """Popen 的參數：子程序自成一組，強制停時整組收掉。Windows：不開視窗＋新的程序群組；POSIX：新的 session。"""
    if os.name == "nt":
        return {"creationflags": (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                  | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))}
    return {"start_new_session": True}


def kill_tree(proc) -> None:
    """殺掉 proc 與它底下的整棵程序樹；已經結束的什麼都不做。Windows＝taskkill /T /F；POSIX＝killpg(SIGKILL)。"""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        os.killpg(proc.pid, getattr(signal, "SIGKILL", 9))


def flatten(messages: Sequence[Message]) -> str:
    """多輪訊息 → 一段文字（claude -p 一次只吃一個 prompt）。"""
    parts = []
    for m in messages:
        if m.role == SYSTEM:
            parts.append(f"［系統說明］\n{m.content}")
        elif m.role == ASSISTANT:
            parts.append(f"［助理］\n{m.content}")
        elif m.role == TOOL:
            parts.append(f"［工具 {m.name} 的結果］\n{m.content}")
        else:
            parts.append(f"［使用者］\n{m.content}")
    parts.append("［助理］")
    return "\n\n".join(parts)


class ClaudeCodeAdapter(ChatAdapter):
    kind = "claude_code"
    supports_tools = False
    supports_vision = False           # claude -p 只吃一段文字、--tools ""；要看圖得開 Read 工具，會破壞「只回文字」（docs/adr/0021）

    def check_vision(self) -> bool:
        return False                  # llm.vision＝on 也一樣：不支援就是不支援

    def __init__(self, model: str = "", *, workdir: str = "", timeout: float = 180.0, runner=None, which=None,
                 popen=None, killer=None):
        self.model = model
        self.workdir = workdir
        self.timeout = timeout
        self._run = runner or subprocess.run
        self._which = which or find_claude
        # 可中斷的啟動方式（強制停）：測試注入假的 popen／killer。注入了 runner 而沒注入 popen＝一律走 runner（舊路）。
        self._popen = popen                               # None＝叫的時候才拿 subprocess.Popen
        self._abortable_ok = popen is not None or runner is None
        self._killer = killer or kill_tree
        self.name = f"Claude Code（{model or '預設模型'}）"

    def argv(self, exe: str) -> list:
        argv = [exe, "-p", "--output-format", "json", "--tools", "", "--setting-sources", "", "--strict-mcp-config"]
        if self.model:
            argv += ["--model", self.model]
        return argv

    def chat(self, messages: Sequence[Message], tools: Sequence[ToolSpec] = (), *, stop: Sequence[str] = ()) -> Reply:
        if has_images(messages):                    # 不偷偷丟掉圖（agent 本來就不會送，這是保險）
            raise no_vision(self.name)
        exe = self._which()                         # stop：claude -p 沒有停止詞的旗標，忽略（supports_stop=False）
        if not exe:
            raise LLMError(NOT_FOUND)
        if self.workdir:
            os.makedirs(self.workdir, exist_ok=True)
        abort = ABORT.get()
        if abort is not None and self._abortable_ok:
            returncode, stdout, stderr = self._abortable(exe, messages, abort)
        else:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                done = self._run(self.argv(exe), input=flatten(messages), capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=self.timeout,
                                 cwd=self.workdir or None, creationflags=flags)
            except subprocess.TimeoutExpired:
                raise LLMError(f"Claude Code 超過 {int(self.timeout)} 秒沒回。")
            except OSError as e:
                raise LLMError(f"叫不起 claude：{e}")
            returncode, stdout, stderr = done.returncode, done.stdout, done.stderr
        return self._parse(returncode, stdout, stderr)

    def _abortable(self, exe: str, messages: Sequence[Message], abort) -> tuple:
        """強制停殺得到的那條路：Popen＋communicate；登記「強制停＝殺整棵程序樹」，做完取消登記。
        回 (returncode, stdout, stderr)。"""
        popen = self._popen or subprocess.Popen
        try:
            proc = popen(self.argv(exe), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace", cwd=self.workdir or None, **tree_flags())
        except OSError as e:
            raise LLMError(f"叫不起 claude：{e}")
        killed = []

        def force() -> None:
            killed.append(True)
            try:
                self._killer(proc)
            except Exception:
                logging.exception("[LLM] could not stop the claude process tree")
        undo = abort.on_force(force)
        try:
            try:
                stdout, stderr = proc.communicate(flatten(messages), timeout=self.timeout)
            except subprocess.TimeoutExpired:
                try:
                    self._killer(proc)
                except Exception:
                    logging.exception("[LLM] could not stop the claude process tree")
                try:
                    proc.communicate(timeout=10)
                except Exception:
                    pass
                raise LLMError(f"Claude Code 超過 {int(self.timeout)} 秒沒回。")
        finally:
            undo()
        if killed:
            logging.warning("[LLM] claude was force-stopped: this step's cost was not reported (usage not recorded)")
            raise LLMError("（已強制停）", kind=ABORTED)
        return proc.returncode, stdout, stderr

    def _parse(self, returncode, stdout, stderr) -> Reply:
        out = (stdout or "").strip()
        try:
            data = json.loads(out.splitlines()[-1]) if out else {}
        except ValueError:
            data = {}
        if returncode != 0 or data.get("is_error") or "result" not in data:
            detail = data.get("result") or (stderr or out or "").strip()[-200:]
            raise LLMError(f"Claude Code 回了錯誤：{detail or '（沒有訊息）'}。是不是還沒登入？")
        usage = data.get("usage") or {}
        counted = {"input": int(usage.get("input_tokens") or 0), "output": int(usage.get("output_tokens") or 0)}
        try:                                      # claude 自己算的這次花費（含快取等；訂閱制下是約當 API 價）
            if data.get("total_cost_usd") is not None:
                counted["usd"] = max(0.0, float(data["total_cost_usd"]))
        except (TypeError, ValueError):
            pass
        return Reply(text=str(data.get("result") or ""), usage=counted)

    def probe(self) -> Optional[str]:
        if not self._which():
            return NOT_FOUND
        return super().probe()
