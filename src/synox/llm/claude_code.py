"""
這台電腦已登入的 Claude Code（走使用者自己的訂閱）：`claude -p --output-format json`。

- 沒有原生 tool-calling 給我們用 → supports_tools=False，agent 走文字協定（textproto.py）。
- 給 claude 的旗標：`--tools ""`（一個內建工具都不給）、`--setting-sources ""`（不吃使用者的 CLAUDE.md、hooks、
  記憶）、`--strict-mcp-config`（不載任何 MCP server）；工作目錄是 data/claude_workspace（空資料夾）。
  它能做的事只有「回一段文字」，要做事一律經 SYNOX 的工具（授權在 agent）。
- 跟 SDK invariant 10（外部程式一律經 JobRunner）的差別：adapter 不拿 app（invariant 2），所以這裡直接開子程序
  （argv 陣列、不開視窗、有逾時），由 synox/procs.py 管整棵樹（docs/adr/0058）。見 docs/AGENT.md「跟 SDK 的差異」。
- 程序的一生（docs/adr/0058，修訂 0051 §8）：每一步一個 `claude -p`，回完就結束，SYNOX 不留常駐的 claude。
  正式執行一律 Popen＋communicate：Windows 放進 KILL_ON_JOB_CLOSE 的 Job Object（npm 裝的是 `claude.cmd` → `node`，
  只殺直接的子程序會留下 node；SYNOX 當掉時 Job 一關整棵樹跟著結束）；逾時與強制停（ABORT 有設時登記，0051 §8）
  都殺整棵樹；同時最多 MAX_PARALLEL 個；帶 `--no-session-persistence`（不在 ~/.claude 一次留一份對話紀錄）。
  測試注入 runner＝照舊 subprocess.run 形狀的呼叫（ABORT 有設而且也注入 popen 才走 Popen）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from typing import Optional, Sequence, Tuple

from synox import procs
from synox.llm.base import (ABORT, ABORTED, ASSISTANT, SYSTEM, TOOL, ChatAdapter, LLMError, Message, Reply, ToolSpec,
                            has_images, no_vision)

NOT_FOUND = "這台電腦找不到 claude（Claude Code）。先安裝並登入 Claude Code，或改選其他 AI 來源。"
RETRIES_ENV = "CLAUDE_CODE_MAX_RETRIES"     # Claude Code 自己的內建重試次數（docs/adr/0053 §3：開關開時調成 2）
NO_SESSION_FLAG = "--no-session-persistence"   # claude -p 不把這次對話存進 ~/.claude/projects（docs/adr/0058 §4）
MAX_PARALLEL = 4                               # 同時在跑的 claude 最多幾個（整個 SYNOX 共用；docs/adr/0058 §3）
_SLOTS = threading.BoundedSemaphore(MAX_PARALLEL)


def _unknown_flag(returncode, stderr, flag: str) -> bool:
    """舊版 claude 不認得某個旗標（commander 的「error: unknown option '--x'」）。"""
    low = str(stderr or "").lower()
    return returncode not in (0, None) and flag in low and ("unknown option" in low or "unknown argument" in low)

# ── 錯誤分類（docs/adr/0053 §1）──────────────────────────────────────
# claude -p 失敗時的實際 JSON 與字樣【待實測：訂閱額度用完、限流、過載、沒登入四種】：這裡照文件與第三方描述寫，
# 對不上的一律 unknown（不排，安全的那一邊）。給人看的字不從這裡來（chat() 的訊息一字不改）。
_STATUS_KEYS = ("api_error_status", "status_code", "status")
_AUTH = ("/login", "not logged in", "invalid api key", "authentication", "oauth token has expired")
_QUOTA_TEXT = ("usage limit", "session limit", "weekly limit", "credit balance", "billing",
               "spend limit", "spending limit")
_LIMIT_REACHED = "limit reached"         # 額度用完的字樣，但「rate limit reached」是限流：排在限流後面看
_RATE = ("rate limit", "rate_limit")
_OVERLOADED = ("overloaded",)
_SERVER = ("internal server error", "api_error")
# 狀態碼只認「有邊界」的（不在別的數字或字裡）：「API Error: 429」「(429)」算，「14290」「id 52901」不算
_RATE_CODE = re.compile(r"(?<![\w.])429(?![\w.])")
_OVERLOADED_CODE = re.compile(r"(?<![\w.])529(?![\w.])")
_SERVER_CODE = re.compile(r"api error:\s*5\d\d(?!\d)")
_RESETS = re.compile(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", re.I)
# 週額度等「別天才重置」的寫法：「resets Dec 22, 9am」「resets Dec 22 at 9:30am」（docs/adr/0059 §1；字樣【待實測】）
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_RESETS_DATE = re.compile(r"resets?\s+(?:on\s+)?(" + "|".join(_MONTHS) + r")[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*"
                          r"(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", re.I)
# 訊息後面括號裡的時區：「resets 3pm (Asia/Taipei)」；讀不到時區資料（Windows 沒裝 tzdata）＝當本機時間
_TZ = re.compile(r"\(\s*([A-Za-z]+(?:/[A-Za-z0-9_+\-]+)+|UTC)\s*\)")
_EPOCH = re.compile(r"limit reached\|(\d{9,11})")
_HIT_LIMIT = re.compile(r"(?:hit|reached) your (?!rate)(?:[a-z0-9-]+ )?limit")   # 「You've hit your session limit · resets 3pm」【待實測】
_MAX_RESET = 7 * 86400 + 3600


def _zone(text: str):
    """訊息裡括號的時區 → tzinfo；沒有、不認得、這台沒有時區資料＝None（當本機時間）。"""
    m = _TZ.search(text or "")
    if not m:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(m.group(1))
    except Exception:
        return None


def _hour(hour: int, half: str) -> Optional[int]:
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half == "pm" else 0)
    return hour if 0 <= hour <= 23 else None


def _reset_seconds(text: str, now: Optional[datetime] = None) -> Optional[float]:
    """「resets 3:45pm」「resets 15:00」→ 到那個時間還有幾秒（已經過了＝明天）；「resets Dec 22, 9am」→ 到那一天那時
    （已經過了＝明年）；「limit reached|<epoch>」→ 到那時。括號裡有時區（「(Asia/Taipei)」）就照那個時區算，
    沒有＝本機時間。解析不了、超過一週多＝None。"""
    low = str(text or "").lower()
    now = now or datetime.now()
    m = _EPOCH.search(low)
    if m:
        try:
            wait = float(m.group(1)) - now.timestamp()
        except (OverflowError, ValueError):
            return None
        return wait if 0 <= wait <= _MAX_RESET else None
    zone = _zone(str(text or ""))
    here = now
    if zone is not None:
        here = (now if now.tzinfo is not None else now.astimezone()).astimezone(zone)
    m = _RESETS_DATE.search(low)
    if m:
        month = _MONTHS.index(m.group(1)[:3]) + 1
        day, hour, minute = int(m.group(2)), _hour(int(m.group(3)), (m.group(5) or "").lower()), int(m.group(4) or 0)
        if hour is None or minute > 59:
            return None
        try:
            at = here.replace(month=month, day=day, hour=hour, minute=minute, second=0, microsecond=0)
            if at <= here:
                at = at.replace(year=at.year + 1)
        except ValueError:
            return None
        wait = at.timestamp() - here.timestamp()          # 時間戳相減：跨日光節約也對
        return wait if 0 <= wait <= _MAX_RESET else None
    m = _RESETS.search(low)
    if not m:
        return None
    hour, minute = _hour(int(m.group(1)), (m.group(3) or "").lower()), int(m.group(2) or 0)
    if hour is None or minute > 59:
        return None
    at = here.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if at <= here:
        at += timedelta(days=1)
    return at.timestamp() - here.timestamp()


def classify(returncode: int, data: dict, stderr: str, *, now: Optional[datetime] = None) -> Tuple[str, Optional[float]]:
    """claude -p 的失敗 → (kind, retry_after)。照順序，第一個對上的算：
    1. data 裡結構化的狀態碼（api_error_status 之類的欄位【待實測】）→ kinds.http_kind(status, result)
    2. 文字（data["result"]、stderr 的最後 400 字，小寫比對）：沒登入 → 額度（有「resets <時間>」算秒數）→ 限流 → 過載 → 伺服器
    3. 其他 → unknown"""
    from synox.llm import kinds
    data = data if isinstance(data, dict) else {}
    result = str(data.get("result") or "")
    raw = result + "\n" + str(stderr or "")[-400:]
    low = raw.lower()
    for key in _STATUS_KEYS:
        status = data.get(key)
        if isinstance(status, int) and not isinstance(status, bool) and 400 <= status < 600:
            kind = kinds.http_kind(status, result)
            wait = _reset_seconds(raw, now) if kind in ("quota_exhausted", "rate_limited") else None
            return kind, wait
    if any(w in low for w in _AUTH):
        return "auth_invalid", None
    if any(w in low for w in _QUOTA_TEXT) or _HIT_LIMIT.search(low):
        return "quota_exhausted", _reset_seconds(raw, now)
    if any(w in low for w in _RATE) or _RATE_CODE.search(low):
        return "rate_limited", _reset_seconds(raw, now)
    if _LIMIT_REACHED in low:
        return "quota_exhausted", _reset_seconds(raw, now)
    if any(w in low for w in _OVERLOADED) or _OVERLOADED_CODE.search(low):
        return "overloaded", None
    if any(w in low for w in _SERVER) or _SERVER_CODE.search(low):
        return "server_error", None
    return "unknown", None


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
    """Popen 的參數（沒有 Job 時）：子程序自成一組。實作在 synox/procs.py（docs/adr/0058）；這個名字留著給舊的呼叫端。"""
    return procs.tree_flags()


def kill_tree(proc) -> None:
    """殺掉 proc 與它底下的整棵程序樹；已經結束的什麼都不做。實作在 synox/procs.py（Job 在＝TerminateJobObject；
    沒有 Job：Windows＝taskkill /T /F、POSIX＝killpg）。"""
    procs.kill_tree(proc)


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
        self._runner_given = runner is not None
        self._which = which or find_claude
        # 可中斷的啟動方式（強制停）：測試注入假的 popen／killer。注入了 runner 而沒注入 popen＝一律走 runner（舊路）。
        self._popen = popen                               # None＝procs.spawn_tree 用真的 Popen（Windows 放進 Job）
        self._killer = killer or kill_tree
        self.name = f"Claude Code（{model or '預設模型'}）"
        # Claude Code 的內建重試（docs/adr/0053 §3）：None＝不傳 env（跟以前一模一樣，claude 照它自己的預設 10 次）；
        # 有值＝env 帶 CLAUDE_CODE_MAX_RETRIES。agent.deferred 開著時由 agent.set_adapter 設成 agent.deferred_claude_retries。
        self.internal_retries: Optional[int] = None
        # 錯誤帶種類（docs/adr/0053 §1）：只有 agent.deferred 開著才帶（agent.set_adapter 設 True）。關著＝跟以前一樣不帶種類
        # （備援 waterfall 照舊當成 unknown；帶了種類，預設 triggers 會因額度、限流、沒登入而換來源或出卡）。
        self.classify_errors = False
        self.no_session = True            # 帶 --no-session-persistence（舊版 claude 不認得＝第一次失敗後關掉，docs/adr/0058 §4）

    def _error(self, message: str, kind: str, retry_after: Optional[float] = None) -> LLMError:
        """給人看的字一個都不改；classify_errors 開著才帶種類與 retry_after。"""
        if not self.classify_errors:
            return LLMError(message)
        return LLMError(message, kind=kind, retry_after=retry_after)

    def _env_kw(self) -> dict:
        """給 subprocess 的 env 參數：internal_retries 沒設＝{}（呼叫的參數跟以前一字不差）。"""
        if self.internal_retries is None:
            return {}
        return {"env": dict(os.environ, **{RETRIES_ENV: str(int(self.internal_retries))})}

    def argv(self, exe: str) -> list:
        argv = [exe, "-p", "--output-format", "json", "--tools", "", "--setting-sources", "", "--strict-mcp-config"]
        if self.no_session:                       # 不在 ~/.claude 留對話紀錄（docs/adr/0058 §4；舊版 claude 不認得就拿掉重來）
            argv.append(NO_SESSION_FLAG)
        if self.model:
            argv += ["--model", self.model]
        return argv

    def chat(self, messages: Sequence[Message], tools: Sequence[ToolSpec] = (), *, stop: Sequence[str] = ()) -> Reply:
        if has_images(messages):                    # 不偷偷丟掉圖（agent 本來就不會送，這是保險）
            raise no_vision(self.name)
        exe = self._which()                         # stop：claude -p 沒有停止詞的旗標，忽略（supports_stop=False）
        if not exe:
            raise self._error(NOT_FOUND, "unknown")
        if self.workdir:
            os.makedirs(self.workdir, exist_ok=True)
        abort = ABORT.get()
        # 正式執行（沒注入 runner）一律走 Popen＋整棵樹收（docs/adr/0058 §2：逾時也殺整棵樹，不再只殺 claude.cmd 那一層）；
        # 測試注入了 runner：照舊走 runner（ABORT 有設而且也注入了 popen 才走 Popen，跟 0051 的測試一樣）。
        use_runner = self._runner_given and (abort is None or self._popen is None)
        while True:
            if use_runner:
                returncode, stdout, stderr = self._via_runner(exe, messages)
            else:
                returncode, stdout, stderr = self._spawned(exe, messages, abort)
            if self.no_session and _unknown_flag(returncode, stderr, NO_SESSION_FLAG):
                self.no_session = False             # 舊版的 claude：這次執行都不再帶，馬上重送一次
                logging.warning("[LLM] this claude does not know %s: sending without it (update Claude Code to "
                                "stop it saving a transcript per call)", NO_SESSION_FLAG)
                continue
            return self._parse(returncode, stdout, stderr)

    def _via_runner(self, exe: str, messages: Sequence[Message]) -> tuple:
        """舊路（只剩測試注入 runner 時走）：subprocess.run 形狀的呼叫。回 (returncode, stdout, stderr)。"""
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            done = self._run(self.argv(exe), input=flatten(messages), capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=self.timeout,
                             cwd=self.workdir or None, creationflags=flags, **self._env_kw())
        except subprocess.TimeoutExpired:
            raise self._error(f"Claude Code 超過 {int(self.timeout)} 秒沒回。", "timeout")
        except OSError as e:
            raise self._error(f"叫不起 claude：{e}", "unknown")
        return done.returncode, done.stdout, done.stderr

    def _take_slot(self, abort) -> None:
        """同時在跑的 claude 最多 MAX_PARALLEL 個（docs/adr/0058 §3；一個 claude 約佔幾百 MB）。
        滿了就等：最多等 timeout 秒（等不到＝逾時錯誤）；等的時候被強制停＝ABORTED。"""
        if _SLOTS.acquire(blocking=False):
            return
        stopped = threading.Event()
        undo = abort.on_force(stopped.set) if abort is not None else (lambda: None)
        deadline = time.monotonic() + self.timeout
        try:
            while not stopped.is_set():
                left = deadline - time.monotonic()
                if left <= 0:
                    raise self._error(f"同時在跑的 Claude Code 已經有 {MAX_PARALLEL} 個，等了 {int(self.timeout)} 秒"
                                      "還沒輪到。", "timeout")
                if _SLOTS.acquire(timeout=min(0.5, left)):
                    if stopped.is_set():           # 剛好同時被強制停：位子還回去
                        _SLOTS.release()
                        break
                    return
        finally:
            undo()
        raise LLMError("（已強制停）", kind=ABORTED)

    def _spawned(self, exe: str, messages: Sequence[Message], abort) -> tuple:
        """正式的那條路：Popen＋communicate，子程序整棵樹由 synox/procs.py 管（Windows＝Job Object）。
        逾時、強制停（abort 有設時登記）都殺整棵樹；結束後放掉 Job、從帳本拿掉。回 (returncode, stdout, stderr)。"""
        self._take_slot(abort)
        try:
            return self._spawned_in_slot(exe, messages, abort)
        finally:
            _SLOTS.release()

    def _spawned_in_slot(self, exe: str, messages: Sequence[Message], abort) -> tuple:
        try:
            proc = procs.spawn_tree(self.argv(exe), popen=self._popen, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                    cwd=self.workdir or None, **self._env_kw())
        except OSError as e:
            raise self._error(f"叫不起 claude：{e}", "unknown")
        killed = []

        def force() -> None:
            killed.append(True)
            try:
                self._killer(proc)
            except Exception:
                logging.exception("[LLM] could not stop the claude process tree")
        token = procs.track("claude_code", self.name, proc, force)
        undo = abort.on_force(force) if abort is not None else (lambda: None)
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
                raise self._error(f"Claude Code 超過 {int(self.timeout)} 秒沒回。", "timeout")
        finally:
            undo()
            procs.untrack(token)
            procs.release(proc)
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
            kind, wait = classify(returncode, data, stderr)
            raise self._error(f"Claude Code 回了錯誤：{detail or '（沒有訊息）'}。是不是還沒登入？", kind, wait)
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
