"""
叫 AI 的同一個入口（docs/adr/0053 §2）：每一次叫 AI 都經 `call(app, purpose, fn)`，順便記「AI 現在能不能用」。

    reply = aicall.call(app, aicall.STEP, lambda: adapter.chat(messages, tools))

- 四個叫 AI 的地方：一輪裡的每一步與總結（`AgentLoop._send`，step／summary）、看圖模型（`_describe`，vision）、
  常駐助理的聊天（`MotherSession.chat`，mother_chat）、巡邏（`MotherSession.supervise`，patrol）；延後工作的探測（probe）。
- `agent.deferred` 關（或還沒有對話助理）＝只呼叫 fn()，什麼都不記（跟以前一模一樣）。
- 錯誤**原樣**往外丟（訊息、種類都不改）；只有 LLMError 會記。看圖（vision）是另一個來源，成敗不動 health。
- `AiHealth` 只在記憶體、沒有任何對外的出口；`snapshot()` 的格式保留給之後的 runtime API 與工具（§10）。
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional, Tuple, TypeVar

from synox.llm import kinds
from synox.llm.base import LLMError

T = TypeVar("T")

STEP, SUMMARY, VISION, MOTHER_CHAT, PATROL, PROBE = "step", "summary", "vision", "mother_chat", "patrol", "probe"
PURPOSES = (STEP, SUMMARY, VISION, MOTHER_CHAT, PATROL, PROBE)
HEALTH_KEY = "synox_ai_health"
SNAPSHOT_V = 1


def retryable(error: Exception) -> Tuple[bool, Optional[float]]:
    """(能不能排, 等幾秒)。§4 的表：暫時性的才排；bad_request 只有訊息裡有花費上限的字樣才算額度用完；
    金鑰被停用（key_disabled）不管種類寫什麼都不排；不認得的（含沒有種類）＝不排。"""
    kind = str(getattr(error, "kind", "") or "")
    text = str(error or "")
    if kinds.KEY_DISABLED in text.lower() or kinds.KEY_DISABLED_TEXT in text:
        return False, None
    wait = getattr(error, "retry_after", None)
    if kind == "bad_request" and kinds.quota_words(text):
        return True, wait
    if kind in kinds.RETRYABLE:
        return True, wait
    return False, None


def kind_of(error: Exception) -> str:
    """可排的錯誤的種類（bad_request＋花費上限字樣＝quota_exhausted）；其他照原本的。"""
    kind = str(getattr(error, "kind", "") or "") or "unknown"
    if kind == "bad_request" and kinds.quota_words(str(error or "")):
        return "quota_exhausted"
    return kind


class AiHealth:
    """這個 app 的主要 AI 來源現在能不能用（app.extras["synox_ai_health"]，懶建）。只在記憶體。執行緒安全。"""

    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self.state = "unknown"
        self.kind = ""
        self._until: Optional[float] = None
        self.since: Optional[float] = None

    def ok(self, purpose: str = STEP) -> None:
        with self._lock:
            self.state, self.kind, self._until, self.since = "ok", "", None, self._clock()

    def failed(self, error: Exception, purpose: str = STEP) -> None:
        """可排的種類才把 state 設成 down（記 kind 與 until）；其他（金鑰錯之類）不動——那不是「AI 暫時不能用」。"""
        ok, wait = retryable(error)
        if not ok:
            return
        with self._lock:
            now = self._clock()
            if self.state != "down":
                self.since = now
            self.state, self.kind = "down", kind_of(error)
            self._until = now + float(wait) if wait is not None else None

    def is_down(self) -> bool:
        with self._lock:
            return self.state == "down"

    def until(self) -> Optional[float]:
        with self._lock:
            return self._until

    def snapshot(self) -> dict:
        with self._lock:
            return {"v": SNAPSHOT_V, "state": self.state, "kind": self.kind, "until": self._until, "since": self.since}

    def reset(self) -> None:
        """換了 AI 來源（set_adapter）：之前記的不算了。"""
        with self._lock:
            self.state, self.kind, self._until, self.since = "unknown", "", None, None


def health_of(app) -> AiHealth:
    extras = getattr(app, "extras", None)
    if not isinstance(extras, dict):
        return AiHealth()                         # 沒有 extras 的假 app：一個用完就丟的
    found = extras.get(HEALTH_KEY)
    if found is None:
        found = extras.setdefault(HEALTH_KEY, AiHealth())
    return found


def enabled(app) -> bool:
    """agent.deferred 開著（看對話助理的 agent 設定；沒有對話助理＝關）。"""
    from synox.agent import deferred
    extras = getattr(app, "extras", None)
    loop = extras.get("synox_agent") if isinstance(extras, dict) else None
    return loop is not None and deferred.enabled(getattr(loop, "agent", None))


def call(app, purpose: str, fn: Callable[[], T]) -> T:
    """叫 AI 的唯一入口：fn() 成功＝health.ok；丟 LLMError＝health.failed、原樣往外丟。其他例外照樣往外丟、不記。
    VISION 的成敗不動 health。agent.deferred 關＝只呼叫 fn()。"""
    if not enabled(app):
        return fn()
    try:
        out = fn()
    except LLMError as e:
        if purpose != VISION:
            try:
                health_of(app).failed(e, purpose)
            except Exception:
                pass
        raise
    if purpose != VISION:
        health_of(app).ok(purpose)
    return out


__all__ = ["AiHealth", "MOTHER_CHAT", "PATROL", "PROBE", "STEP", "SUMMARY", "VISION", "call", "enabled", "health_of",
           "retryable"]
