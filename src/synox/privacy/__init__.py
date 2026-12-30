"""
隱私瀏覽模式（ADR 0078）：像瀏覽器的無痕視窗——擁有者在**這台電腦的網頁或終端機**的私訊裡打 `/private on`，
之後這一段的對話只放在記憶體：不寫進網頁對話紀錄、AI 對話記憶、追蹤、工作紀錄（job_logs）、延後重跑、備份；
`/private off`、閒置、關掉網頁、登出、SYNOX 停下來都會結束，結束時記憶體裡的內容一起清掉。

    from synox import privacy
    reg = privacy.of(app)                      # Sessions（install 掛在 app.extras）
    tag = privacy.tag_of(api)                  # 這個通道正在用的隱私段（"private:<亂數>"）；不是＝None
    privacy.allowed_here(app, api, chat_id, user)   # 私人指令（commands[].private）能不能在這裡跑

- **段的代號（tag）**：`"private:" + 16 個十六進位`。網頁的 `WebChannel.thread`、終端機的 `ConsoleChannel.thread`
  在隱私段裡就是它；AgentLoop 的記憶鍵是 `(chat_id, tag)`——`memory_store.person_of` 認不得 → 永遠不存檔。
- **誰能開**：擁有者本人、私訊（chat_id 就是他）、來源是人、這台電腦（`guard.origin` 的 `local`：終端機一定是，網頁只有過了
  `guard.web_api.is_local`）。Telegram、Discord、手機入口、外部入口、AI、排程一律不行（那些平台會留訊息）。
- **網頁綁登入**：開的那個瀏覽器登入（origin 的 surface）才看得到、打得了字；別的登入（就算同一個人）看不到這段的訊息。
- **結束**：`/private off`、閒置 IDLE_S、最長 MAX_S、網頁 WEB_GONE_S 沒有來問（關掉分頁、換到別段對話）、登出、SYNOX 停。
  結束時叫每個 on_end（AI 忘掉那段記憶、網頁拿掉那段的訊息、終端機拿掉 thread）。
- **全部只在記憶體**：這個模組不寫任何檔、不登記 runtime 任務（runtime 的 state.json 會留下任務名與時間）。
  清理用一個 daemon 計時器，只在有隱私段的時候跑。
- **log**：`[ROUTE]`（vendor dispatcher 印使用者打的字）與 `[JOBS] … started:`（vendor JobRunner 印 argv）在隱私段裡
  換成不帶內容的一行（`quiet_logs()`／終端機看 Sessions）。

測試：tests/test_privacy_mode.py（假的通道、假的 AI、假的時鐘；不開埠、不開程序）。
"""

from __future__ import annotations

import contextlib
import contextvars
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional

PREFIX = "private:"
COMMAND = "private"                 # /private on|off（agent 群組，bare：指令就是 /private）
EXTRAS_KEY = "synox_privacy"
CHANNELS = ("web", "console")       # 只有這兩種通道能開
IDLE_S = 30 * 60                    # 閒置（沒打字、沒有新訊息）這麼久就結束
MAX_S = 4 * 3600                    # 開著最久這麼久（到了就結束；要再用再開）
WEB_GONE_S = 120                    # 網頁：開的那個登入這麼久沒來問這一段（關掉分頁、換到別段）＝結束
SWEEP_S = 15.0                      # 清理計時器的間隔（只在有隱私段時跑）
PRIVATE_ENV = "SYNOX_CALLER_PRIVATE"     # 子程序工具看得到：這一次是在隱私段裡叫的（"1"／"0"）

# 結束的原因（給文字表與測試）
OFF, IDLE, MAXED, GONE, LOGOUT, STOPPED = "off", "idle", "max", "gone", "logout", "stopped"
REASONS = (OFF, IDLE, MAXED, GONE, LOGOUT, STOPPED)


def is_tag(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX) and len(value) > len(PREFIX)


def new_tag() -> str:
    return PREFIX + secrets.token_hex(8)


@dataclass
class Session:
    tag: str
    channel: str                    # web｜console
    user_id: int
    chat_id: int
    base: str                       # 網頁：段的 id（c3）；終端機：""
    surface: str                    # 開它的那個登入（網頁："web:<登入代號>"；終端機："console"）
    started: float
    last: float                     # 最後一次有動靜（打字、送出、新訊息）
    seen: float                     # 網頁：開的那個登入最後一次來問這一段（events）
    api: object = field(default=None, repr=False, compare=False)    # 終端機：那個 ConsoleChannel（結束時拿掉 thread）

    def public(self, now: float) -> dict:
        """給網頁的狀態（沒有 tag、沒有內容）。"""
        idle_left = max(0, int(self.last + IDLE_S - now))
        max_left = max(0, int(self.started + MAX_S - now))
        return {"on": True, "since": int(self.started), "left_s": min(idle_left, max_left)}


class Sessions:
    """隱私段的登記表（只在記憶體）。所有方法都可以從任何執行緒叫。"""

    def __init__(self, clock: Callable[[], float] = time.time, timer: bool = True):
        self._clock = clock
        self._lock = threading.RLock()
        self._by_tag: Dict[str, Session] = {}
        self.on_end: List[Callable[[Session, str], None]] = []
        self._timer_on = bool(timer)
        self._timer: Optional[threading.Timer] = None

    # ── 查 ──────────────────────────────────────────────────────────

    def find(self, channel: str, user_id: int, base: str = "") -> Optional[Session]:
        with self._lock:
            for s in self._by_tag.values():
                if s.channel == channel and s.user_id == int(user_id) and s.base == str(base or ""):
                    return s
            return None

    def by_tag(self, tag) -> Optional[Session]:
        if not is_tag(tag):
            return None
        with self._lock:
            return self._by_tag.get(tag)

    def alive(self, tag) -> bool:
        return self.by_tag(tag) is not None

    def active(self) -> bool:
        with self._lock:
            return bool(self._by_tag)

    def console_on(self, user_id) -> bool:
        """終端機：這個人有沒有開著的隱私段（[ROUTE] 那一行要不要遮）。"""
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return False
        with self._lock:
            return any(s.channel == "console" and s.user_id == uid for s in self._by_tag.values())

    # ── 開、動、關 ───────────────────────────────────────────────────

    def start(self, channel: str, user_id: int, chat_id: int, base: str, surface: str, api=None) -> Session:
        """開一段（同一個人、同一個通道、同一段已經開著＝回那一段）。"""
        now = self._clock()
        with self._lock:
            got = self.find(channel, user_id, base)
            if got is not None:
                got.last = got.seen = now
                return got
            s = Session(new_tag(), channel, int(user_id), int(chat_id), str(base or ""), str(surface or ""),
                        now, now, now, api)
            self._by_tag[s.tag] = s
        self._arm()
        return s

    def touch(self, tag) -> None:
        with self._lock:
            s = self._by_tag.get(tag) if is_tag(tag) else None
            if s is not None:
                s.last = s.seen = self._clock()

    def seen(self, tag) -> None:
        with self._lock:
            s = self._by_tag.get(tag) if is_tag(tag) else None
            if s is not None:
                s.seen = self._clock()

    def end(self, tag, reason: str = OFF) -> bool:
        with self._lock:
            s = self._by_tag.pop(tag, None) if is_tag(tag) else None
        if s is None:
            return False
        for fn in list(self.on_end):
            try:
                fn(s, reason)
            except Exception:
                logging.exception("[PRIVACY] cleanup after a private session failed (ignored)")
        s.api = None
        logging.info("[PRIVACY] a private session ended (%s)", reason)
        return True

    def end_surface(self, surface: str, reason: str = LOGOUT) -> int:
        """那個網頁登入登出了：它開的隱私段全部結束。"""
        with self._lock:
            tags = [s.tag for s in self._by_tag.values() if surface and s.surface == surface]
        return sum(1 for t in tags if self.end(t, reason))

    def end_all(self, reason: str = STOPPED) -> int:
        with self._lock:
            tags = list(self._by_tag)
        return sum(1 for t in tags if self.end(t, reason))

    def expired(self, s: Session, now: float) -> Optional[str]:
        if now - s.started >= MAX_S:
            return MAXED
        if now - s.last >= IDLE_S:
            return IDLE
        if s.channel == "web" and now - s.seen >= WEB_GONE_S:
            return GONE
        return None

    def sweep(self, now: Optional[float] = None) -> int:
        now = self._clock() if now is None else now
        with self._lock:
            due = [(s.tag, why) for s in self._by_tag.values() for why in [self.expired(s, now)] if why]
        return sum(1 for tag, why in due if self.end(tag, why))

    # ── 清理計時器（只在有隱私段時跑；不寫檔、不登記 runtime 任務）─────────────

    def _arm(self) -> None:
        if not self._timer_on:
            return
        with self._lock:
            if self._timer is not None or not self._by_tag:
                return
            t = threading.Timer(SWEEP_S, self._tick)
            t.daemon = True
            t.name = "synox-private-sweep"
            self._timer = t
        t.start()

    def _tick(self) -> None:
        with self._lock:
            self._timer = None
        try:
            self.sweep()
        except Exception:
            logging.exception("[PRIVACY] sweep failed (ignored)")
        self._arm()

    def stop_timer(self) -> None:
        with self._lock:
            t, self._timer = self._timer, None
        if t is not None:
            t.cancel()


# ── app 層 ─────────────────────────────────────────────────────────────

def of(app) -> Optional[Sessions]:
    extras = getattr(app, "extras", None)
    return extras.get(EXTRAS_KEY) if isinstance(extras, dict) else None


def tag_of(api) -> Optional[str]:
    """這個通道（或包著它的 CaptureApi）正在用的隱私段代號；不是＝None。"""
    try:
        thread = getattr(api, "thread", None)
    except Exception:
        return None
    return thread if is_tag(thread) else None


def session_of(app, api) -> Optional[Session]:
    reg = of(app)
    tag = tag_of(api)
    return reg.by_tag(tag) if reg is not None and tag else None


def in_session(app, api) -> bool:
    return session_of(app, api) is not None


def allowed_here(app, api, chat_id, user) -> bool:
    """私人指令（commands[].private）能不能在這裡跑：這個通道在一段**還開著**的隱私段裡、那一段是這個人的、這個聊天就是他。"""
    s = session_of(app, api)
    if s is None:
        return False
    uid = getattr(user, "tg_id", None)
    try:
        return uid is not None and int(uid) == s.user_id and int(chat_id) == s.chat_id == int(uid)
    except (TypeError, ValueError):
        return False


def node_private(app, node) -> bool:
    """這個指令節點宣告了私人輸出（pack.json commands[].private；loader 記在 synox_tool_meta）。"""
    path = getattr(node, "path", node)
    meta = ((getattr(app, "extras", None) or {}).get("synox_tool_meta") or {}).get(path) or {}
    return meta.get("private") is True


# 給 AI 看的字（AI 的提示一律 zh-TW，agent/prompt.py）
AI_SHOWN = ("〔已把「{command}」的結果直接給使用者看了（私人內容，ADR 0078）。你看不到內容：不要猜、不要複述、"
            "不要請使用者貼給你；回一句簡短的話就好，例如「已經顯示給你了」。〕")
AI_NEED = ("{command} 會顯示私人內容，只在隱私瀏覽模式下能用；這一段沒有開。請使用者在這台電腦的網頁或終端機"
           "打 /private on，再問一次（你不能替他開）。")
AI_SUB = "{command} 會顯示私人內容，不能交給子工作者做；要用就在主對話裡叫。"
AI_FAILED = "FAIL private_tool retry=no | 私人指令沒有做成（原因只給使用者看）| 下一步：照使用者看到的訊息處理，不要猜內容"


def touch(app, api) -> None:
    reg = of(app)
    tag = tag_of(api)
    if reg is not None and tag:
        reg.touch(tag)


# ── log：隱私段裡不印使用者打的字與工具的 argv ─────────────────────────────

_QUIET: "contextvars.ContextVar[bool]" = contextvars.ContextVar("synox_private_logs", default=False)
QUIET_ROUTE = "[ROUTE] (private session: the text is not logged)"
QUIET_JOB = "[JOBS] a job started in a private session (arguments not logged)"


@contextlib.contextmanager
def quiet_logs(on: bool = True) -> Iterator[None]:
    """這段程式（同一個執行緒／contextvar 範圍）印的 [ROUTE]、[JOBS] started 不帶內容。"""
    token = _QUIET.set(bool(on) or _QUIET.get())
    try:
        yield
    finally:
        _QUIET.reset(token)


def quiet_now() -> bool:
    return _QUIET.get()


class _LogFilter(logging.Filter):
    def __init__(self):
        super().__init__()
        self.registries: List[Sessions] = []

    def _console(self, record) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        if len(args) < 3 or str(args[0]) != "console":
            return False
        return any(r.console_on(args[2]) for r in list(self.registries))

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.msg if isinstance(record.msg, str) else ""
        if msg.startswith("[ROUTE]"):
            if _QUIET.get() or self._console(record):
                record.msg, record.args = QUIET_ROUTE, None
        elif msg.startswith("[JOBS]") and "started" in msg and _QUIET.get():
            record.msg, record.args = QUIET_JOB, None
        return True


_FILTER = _LogFilter()


def install_log_filter(reg: Sessions) -> None:
    """裝在 root logger 與它現有的 handler 上（子 logger 的紀錄只經過 handler）；重複叫沒關係。"""
    if reg not in _FILTER.registries:
        _FILTER.registries.append(reg)
    root = logging.getLogger()
    if _FILTER not in root.filters:
        root.addFilter(_FILTER)
    for handler in root.handlers:
        if _FILTER not in handler.filters:
            handler.addFilter(_FILTER)


def uninstall_log_filter(reg: Sessions) -> None:
    if reg in _FILTER.registries:
        _FILTER.registries.remove(reg)


__all__ = ["CHANNELS", "COMMAND", "IDLE_S", "MAX_S", "PREFIX", "PRIVATE_ENV", "REASONS", "SWEEP_S", "Session",
           "Sessions", "WEB_GONE_S", "allowed_here", "in_session", "install_log_filter", "is_tag", "node_private", "of",
           "quiet_logs",
           "quiet_now", "session_of", "tag_of", "touch"]
