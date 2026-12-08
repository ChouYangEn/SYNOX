"""
一輪的核心（docs/adr/0048）：把「AI 助理的一輪」變成一個有名字的東西，給追蹤、之後的狀態卡、插話、中斷、子 agent 用。

    TurnContext   一輪一個：turn id、對話鍵、父輪、深度、限制、取消旗標、收件匣、追蹤、送出匣。輪結束就丟。
    ActiveTurns   app 層的登記表（app.extras["synox_active_turns"]）：以對話鍵找「現在正在跑的那一輪」、以 turn id 找任何一輪。
    TurnHook      掛點：on_turn_start、before_model、after_model、before_tool、after_tool、on_turn_end（全部選填）。
    EXIT_*        出口代號（ADR 0048 §5）：每個出口在原地送完、寫完記憶之後 ctx.finish(代號)。

插話與中斷（docs/adr/0051，agent/steer.py、agent/stop.py、agent/lanes.py）用 TurnInbox.put、CancelFlag.request；
子 agent（docs/adr/0052，agent/delegate.py）用 TurnContext.child、TurnLimits.slice（SPENT＝已經用完）；主輪的 token／秒數不強制（值是 0）。
hook 的錯不會讓一輪壞掉（loop 的 _hooks 包 try/except）。
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

TURN_USER, TURN_WAKE, TURN_ROOM, TURN_SUB = "user", "wake", "room", "sub"
TURN_KINDS = (TURN_USER, TURN_WAKE, TURN_ROOM, TURN_SUB)

# 出口代號（ADR 0048 §5 的 E01～E18）
EXIT_BUDGET_BEFORE = "budget_before"        # E01、E02：開輪前額度用完
EXIT_VISION_NONE = "vision_none"            # E03：看不到圖、沒有其他附件
EXIT_VISION_NO_PARTS = "vision_no_parts"    # E04：圖都沒收到、也沒打字
EXIT_VISION_FAILED = "vision_failed"        # E05：兩段式的看圖模型叫不動
EXIT_BUDGET_MID = "budget_mid"              # E06：做到一半額度用完
EXIT_FALLBACK_ASK = "fallback_ask"          # E07：備援「先問我」
EXIT_LLM_ERROR = "llm_error"                # E08：叫不動 AI
EXIT_ADAPTER_CRASH = "adapter_crash"        # E09：adapter 丟了別的例外
EXIT_WAKE_QUIET = "wake_quiet"              # E10：叫醒那一輪沒事
EXIT_CLAIM_BLOCKED = "claim_blocked"        # E11：完成宣稱／承諾擋下
EXIT_CLAIM_NUDGED = "claim_nudged"          # E12：只預告、沒做
EXIT_ANSWERED = "answered"                  # E13：放行
EXIT_CANNOT_DO = "cannot_do"                # E14：system__cannot_do
EXIT_CARDED = "carded"                      # E15：出了核准卡（頻道 AI：要到私訊做）
EXIT_REPEAT_FAIL = "repeat_fail"            # E16：同一個呼叫連續失敗 3 次
EXIT_OUT_OF_STEPS = "out_of_steps"          # E17：步數用完（detail：summary｜fallback｜blocked）
EXIT_CRASH = "crash"                        # E18：沒接住的例外（_close_turn 時 exit 還是空的）
EXIT_FORGED_INPUT = "forged_input"          # E21：使用者原話裡有偽造的分隔符，不叫模型（docs/adr/0054）
EXIT_ASKED = "asked"                        # E22：system__ask_user，問題＋按鈕送出、等使用者回答（docs/adr/0059）
# E19／E20：使用者叫停／強制停（docs/adr/0051）；sub_limit：子輪的步數、秒數或 token 到上限（docs/adr/0052，只有子輪會用）
EXIT_CANCELLED, EXIT_FORCED, EXIT_SUB_LIMIT = "cancelled", "forced", "sub_limit"
EXITS = (EXIT_BUDGET_BEFORE, EXIT_VISION_NONE, EXIT_VISION_NO_PARTS, EXIT_VISION_FAILED, EXIT_BUDGET_MID,
         EXIT_FALLBACK_ASK, EXIT_LLM_ERROR, EXIT_ADAPTER_CRASH, EXIT_WAKE_QUIET, EXIT_CLAIM_BLOCKED, EXIT_CLAIM_NUDGED,
         EXIT_ANSWERED, EXIT_CANNOT_DO, EXIT_CARDED, EXIT_REPEAT_FAIL, EXIT_OUT_OF_STEPS, EXIT_CRASH,
         EXIT_CANCELLED, EXIT_FORCED, EXIT_FORGED_INPUT, EXIT_ASKED)

# ctx.sent 的種類（給追蹤看「這一輪送了哪幾種東西」）
SENT_ANSWER, SENT_ERROR, SENT_NOTE, SENT_CARD = "answer", "error", "note", "card"

# ToolInfo.outcome 的值（skipped：同一步因為插話沒執行的呼叫，docs/adr/0051；held：子輪攔下要確認的動作、沒有做，
# docs/adr/0052；repeat：這一輪已經成功過的同一個唯讀呼叫，沒有再執行、把上一次的結果再給 AI，docs/adr/0058）
TOOL_OUTCOMES = ("ok", "carded", "fail", "gate4", "denied", "unlock", "skill", "skipped", "held", "repeat")


def new_turn_id() -> str:
    return secrets.token_hex(4)


SPENT = -1                          # TurnLimits 的某一項「已經用完」（0 是「不限」；docs/adr/0052 接子 agent 時定的）


@dataclass
class TurnLimits:
    steps: int                      # 這一輪最多幾步（＝AgentLoop.max_steps；子輪從父輪切）；SPENT＝已經用完
    tokens: int = 0                 # 0＝不限；SPENT＝已經用完（主輪不強制；子輪由 loop 在叫模型之前檢查）
    seconds: float = 0.0            # 同上

    def slice(self, *, steps: int, tokens: int = 0, seconds: float = 0.0,
              used_steps: int = 0, used_tokens: int = 0, elapsed: float = 0.0) -> "TurnLimits":
        """子輪的限制：每一項取 min(要的, 父輪剩的)；父輪不限（0）的那一項＝要的。父輪那一項已經用完（剩的 ≤ 0，
        或本來就是 SPENT）＝SPENT（子輪一開始就到上限；不能寫 0，0 是「不限」）。要的是 0（不限）而父輪有限＝父輪剩的。"""
        def cut(want, limit, used):
            want = max(0, want)
            if not limit:
                return want
            left = limit - used if limit > 0 else 0
            if left <= 0:
                return SPENT
            return min(want, left) if want else left
        return TurnLimits(steps=int(cut(int(steps), self.steps, used_steps)),
                          tokens=int(cut(int(tokens), self.tokens, used_tokens)),
                          seconds=float(cut(float(seconds), self.seconds, elapsed)))

    @staticmethod
    def over(limit, used) -> bool:
        """這一項到上限了沒：0＝不限（永遠沒到）、SPENT（或任何負數）＝已經用完、其他＝used ≥ limit。"""
        if not limit:
            return False
        return limit < 0 or used >= limit

    def as_dict(self) -> dict:
        return {"steps": self.steps, "tokens": self.tokens, "seconds": self.seconds}


class CancelFlag:
    """中斷用（docs/adr/0051，agent/stop.py 呼叫 request）。執行緒安全。
    on_force 登記「強制停時要做的事」（例如殺掉正在跑的模型程序）；link 把子輪接到父輪：父輪被要求停（含強制）子輪也算，
    父輪強制停時子輪登記的動作也會被叫。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._requested = False
        self._forced = False
        self._fired = False             # 這個 flag 登記的強制動作已經叫過了（自己強制停，或父輪強制停連帶叫的）
        self._reason = ""
        self._by = 0
        self._parent: Optional["CancelFlag"] = None
        self._children: List["CancelFlag"] = []
        self._on_force: List[Callable[[], None]] = []

    def request(self, reason: str = "", *, force: bool = False, by: int = 0, background: bool = False) -> None:
        """by：誰要求的（記追蹤）。force＝True 時依序呼叫 on_force 登記的函式（各自 try/except），子輪的也叫。
        強制動作每個 flag 只叫一次：子輪已經因為父輪強制停叫過了，子輪自己再 request(force=True) 不重跑。
        background＝True：旗標當場設好，強制動作（例如 taskkill，最多幾秒）丟到背景執行緒做，呼叫端馬上回（收訊的執行緒不卡）。"""
        with self._lock:
            self._requested = True
            if reason and not self._reason:
                self._reason = str(reason)
            if by and not self._by:
                self._by = int(by)
            self._forced = self._forced or bool(force)
        if force and background:
            threading.Thread(target=self._fire, daemon=True, name="agent-force-stop").start()
        elif force:
            self._fire()

    def _fire(self) -> None:
        with self._lock:                 # 判斷「叫過了沒」與拿走登記的動作在同一把鎖裡（on_force 也看同一個旗標）
            if self._fired:
                return
            self._fired = True
            fns = list(self._on_force)
            self._on_force.clear()
            children = list(self._children)
        for fn in fns:
            try:
                fn()
            except Exception:
                logging.exception("[AGENT] force-stop action failed (ignored)")
        for child in children:
            child._fire()

    def on_force(self, fn: Callable[[], None]) -> Callable[[], None]:
        """登記強制停時要做的事；回取消登記的函式。已經是強制停了＝當場呼叫 fn（回的函式什麼都不做）。
        判斷與登記在同一把鎖裡：不會「剛好在強制停的那一刻登記」而漏叫或叫兩次。"""
        with self._lock:
            parent = self._parent
            now = self._fired or self._forced or (parent is not None and parent.forced)
            if not now:
                self._on_force.append(fn)
        if now:
            try:
                fn()
            except Exception:
                logging.exception("[AGENT] force-stop action failed (ignored)")
            return lambda: None

        def undo() -> None:
            with self._lock:
                if fn in self._on_force:
                    self._on_force.remove(fn)
        return undo

    @property
    def killable(self) -> bool:
        """現在有沒有登記著的強制動作（自己或子輪的）。"""
        with self._lock:
            mine = bool(self._on_force)
            children = list(self._children)
        return mine or any(c.killable for c in children)

    @property
    def requested(self) -> bool:
        parent = self._parent
        return self._requested or (parent is not None and parent.requested)

    @property
    def forced(self) -> bool:
        parent = self._parent
        return self._forced or (parent is not None and parent.forced)

    @property
    def reason(self) -> str:
        parent = self._parent
        return self._reason or (parent.reason if parent is not None else "")

    @property
    def by(self) -> int:
        parent = self._parent
        return self._by or (parent.by if parent is not None else 0)

    def link(self, parent: "CancelFlag") -> None:
        """子輪：父輪被要求停，子輪也算被要求停；父輪強制停時，子輪登記的強制動作也會被叫。"""
        self._parent = parent
        with parent._lock:
            parent._children.append(self)


class TurnInbox:
    """插話用（docs/adr/0051，agent/steer.py 呼叫 put）。執行緒安全的先進先出；輪收尾時 close。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._items: deque = deque()
        self._closed = False

    def put(self, item) -> bool:
        """放進去；回 False＝已經關了（輪在收尾），呼叫端改排佇列。"""
        with self._lock:
            if self._closed:
                return False
            self._items.append(item)
            return True

    def take_all(self) -> list:
        with self._lock:
            items = list(self._items)
            self._items.clear()
        return items

    def close(self) -> list:
        """關上並一次拿走剩下的（原子；之後 put 一律 False）。"""
        with self._lock:
            self._closed = True
            items = list(self._items)
            self._items.clear()
        return items

    @property
    def closed(self) -> bool:
        return self._closed

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


@dataclass
class TurnContext:
    turn_id: str                    # secrets.token_hex(4)：8 個十六進位字
    key: object                     # 對話鍵＝AgentLoop.memory_key(chat_id, user, thread)
    chat_id: int
    user_id: int                    # 這一輪是誰的（user.tg_id；沒有＝0）
    kind: str                       # TURN_USER｜TURN_WAKE｜TURN_ROOM｜TURN_SUB
    limits: TurnLimits
    api: object                     # 這一輪回覆用的 channel（run_turn 收到的 api）
    trace: object                   # trace.TurnTrace；關掉＝trace.NullTrace（什麼都不寫）
    outbox: Optional[object] = None  # ADR 0050 的送出匣（agent/turnout.TurnOutbox）；agent.status_card 關、通道撐不住＝None
    parent: Optional[str] = None    # 父輪的 turn id
    depth: int = 0                  # 子輪的深度（主輪 0）
    cancel: CancelFlag = field(default_factory=CancelFlag)
    inbox: TurnInbox = field(default_factory=TurnInbox)
    started: float = field(default_factory=time.monotonic)
    exit: str = ""                  # 出口代號；_close_turn 時還是 "" ＝ EXIT_CRASH
    exit_detail: str = ""           # 出口的細分（步數用完：summary｜fallback｜blocked）
    sent: List[str] = field(default_factory=list)   # 這一輪送出了哪幾種東西（SENT_*，給追蹤）
    steps_used: int = 0             # 開始了幾步（不含閘門重試）
    retries: int = 0                # 閘門重試了幾次
    tool_calls: int = 0             # 處理了幾個工具呼叫（含 system__cannot_do）
    usage: dict = field(default_factory=dict)        # 這一輪 adapter 回的 usage 加總
    recovered: bool = False         # 這一步的呼叫是從文字裡救回來的（docs/adr/0009；給 before_tool 的 hook 看）
    # docs/adr/0051（插話、中斷）、0052（子 agent）補的欄位
    phase: str = "idle"             # "model"｜"tool"｜"idle"（kernel 在掛點旁設；給強制停回覆用）
    nonce: str = ""                 # 這一輪的分隔符 nonce（_prepare 設；hook 包插話用。不進追蹤檔）
    ledger_view: Callable[[], list] = list   # 讀這一輪的證據帳本（_prepare 設成 lambda: st.ledger）
    dropped: List[str] = field(default_factory=list)   # 叫停時一起取消的排隊輪（label：記憶那句的前 24 字）
    dropped_said: List[str] = field(default_factory=list)   # 同上的整句（記進記憶用；不寫 log、不進追蹤檔）
    steered: List[str] = field(default_factory=list)   # 已經接進這一輪的補充（照順序；記憶用）
    stop_ack: Optional[int] = None  # 「⏹ 收到」那一則的 message id（沒有＝None）
    said: str = ""                  # 這一輪記進記憶的那一句（_prepare 設；有補充時記憶換成「原句＋途中補充」）
    steer_note: Optional[int] = None  # 「👀 收到」那一則短回覆的 message id（0＝送了但沒有 id；None＝還沒送）
    steer_notes: int = 0            # 這一輪收到幾則補充（短回覆上的數字）
    delegations: int = 0            # 這一輪派過幾次子 agent（0052）
    rerun: str = ""                 # AI 延後工作放出來的重跑（0053）：那一件的 id；又失敗＝「還是失敗」卡，不再排
    closed: bool = False            # 收尾開始了（_close_turn 設；之後的叫停只處理排隊的，見 stop.request）
    closing: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)   # 「叫停」與「收尾」互斥
    restore: Optional["TurnContext"] = field(default=None, repr=False, compare=False)   # 開輪前這個執行緒上的那一輪（收尾時還原）
    up: Optional["TurnContext"] = field(default=None, repr=False, compare=False)   # 子輪的父輪物件（child 設；phase 往上同步）
    sub: Optional[object] = field(default=None, repr=False, compare=False)   # 子輪的結果（agent/delegate.SubRun；主輪＝None）
    # docs/adr/0050（狀態卡、送出匣）補的欄位：沒有卡＝None（子輪一律 None）
    card: Optional[object] = field(default=None, repr=False, compare=False)  # agent/statuscard.StatusCard
    title: str = ""                 # 狀態卡上「這件事」那一行（StatusCardHook 設）

    def finish(self, code: str, detail: str = "") -> None:
        """出口在原地送完、寫完記憶之後呼叫。只記第一次（同一輪呼叫兩次＝程式寫錯，記一行 log、保留第一個）。"""
        if self.exit:
            logging.warning("[AGENT] turn %s finished twice (%s, then %s); keeping the first", self.turn_id,
                            self.exit, code)
            return
        self.exit = str(code)
        self.exit_detail = str(detail or "")

    def child(self, *, limits: TurnLimits, kind: str = TURN_SUB) -> "TurnContext":
        """子輪（子 agent，docs/adr/0052）：新的 turn_id、parent＝self.turn_id、depth＋1、key 跟父輪一樣、
        cancel 連到父輪、同一個 trace 檔（記錄帶 parent）、outbox＝None（子輪不能自己送東西給人）、up＝父輪物件。"""
        turn_id = new_turn_id()
        cancel = CancelFlag()
        cancel.link(self.cancel)
        child_trace = getattr(self.trace, "child", None)
        return TurnContext(turn_id=turn_id, key=self.key, chat_id=self.chat_id, user_id=self.user_id, kind=kind,
                           limits=limits, api=self.api,
                           trace=child_trace(turn_id, self.turn_id) if callable(child_trace) else self.trace,
                           outbox=None, parent=self.turn_id, depth=self.depth + 1, cancel=cancel, up=self)

    @property
    def elapsed(self) -> float:
        return max(0.0, time.monotonic() - self.started)


# ── 掛點 ─────────────────────────────────────────────────────────────

@dataclass
class StartInfo:
    tools: int                      # 這一輪給 AI 看的工具數
    tools_all: int                  # 挑之前的工具數
    history: int                    # 記憶裡幾則
    images: int
    files: int
    quote: bool
    native: bool
    chars: int                      # 這一輪 user 訊息（給 AI 看的那一份）的長度
    model: str = ""                 # adapter.name
    prompt: str = ""                # 記進記憶的那一句（只給 hook；追蹤要不要寫看 agent.trace_text）


@dataclass
class ModelInfo:
    step: int
    retry: int
    ms: int
    calls: int
    chars: int
    finish: str
    usage: dict
    warnings: int
    purpose: str = "step"           # step｜summary


@dataclass
class ToolInfo:
    step: int
    tool: str
    shape: str                      # arg_shape(call.args)：欄位名與長度，沒有值
    outcome: str                    # TOOL_OUTCOMES 之一
    ok: bool
    carded: bool
    ms: int
    chars: int
    receipts: int
    capped: bool
    recovered: bool
    text: str                       # 給 AI 的結果（只給 hook；追蹤要不要寫看 agent.trace_text 與工具的宣告）


class TurnHook:
    """全部方法選填；基底的什麼都不做。hook 只能觀察、或經 ctx 的方法動手，不能改出口、不能送訊息給人
    （之後的狀態卡例外：它自己管那一則）。任何一個方法丟例外＝記一行 log、這一輪照常。
    hook 物件整個 loop 共用（好幾段對話可能同時各跑一輪）：某一輪的狀態一律放在 ctx 上，hook 本身不存。"""
    name: str = ""
    order: int = 100                # 小的先跑：追蹤 10、狀態卡 20、之後的插話 30、中斷 40

    def on_turn_start(self, ctx: TurnContext, info: StartInfo) -> None:
        pass

    def before_model(self, ctx: TurnContext, messages: list, purpose: str) -> None:
        pass

    def after_model(self, ctx: TurnContext, info: ModelInfo) -> None:
        pass

    def before_tool(self, ctx: TurnContext, call, step: int) -> None:
        pass

    def after_tool(self, ctx: TurnContext, info: ToolInfo) -> None:
        pass

    def on_turn_end(self, ctx: TurnContext) -> None:
        pass


HOOK_POINTS = ("on_turn_start", "before_model", "after_model", "before_tool", "after_tool", "on_turn_end")


# ── 登記表 ───────────────────────────────────────────────────────────

SCOPE_CHAT, SCOPE_ROOM = "chat", "room"


def scope_of(kind: str) -> str:
    """登記表的分區：頻道 AI（TURN_ROOM）一區，其他（人話、叫醒、子輪）一區。"""
    return SCOPE_ROOM if kind == TURN_ROOM else SCOPE_CHAT


class ActiveTurns:
    """app 層的登記表：app.extras["synox_active_turns"]（turns_of(app) 懶建）。執行緒安全。
    主輪以 (分區, 對話鍵) 登記（一段對話同時最多一輪：開輪在對話鎖／佇列裡）；子輪只登記 turn id（不佔 key，key 是父輪的）。
    分區：私訊 loop 與頻道 AI（RoomAgent）各一區，兩邊的鍵撞號也不會互相蓋掉、插話不會插錯輪。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._by_key: Dict[tuple, TurnContext] = {}     # (scope, 對話鍵) → 主輪
        self._by_id: Dict[str, TurnContext] = {}

    @staticmethod
    def _slot(ctx: TurnContext) -> tuple:
        return (scope_of(ctx.kind), ctx.key)

    def begin(self, ctx: TurnContext) -> None:
        with self._lock:
            self._by_id[ctx.turn_id] = ctx
            if ctx.parent is not None:
                return
            slot = self._slot(ctx)
            old = self._by_key.get(slot)
            if old is not None and old is not ctx:
                logging.warning("[AGENT] turn %s started while turn %s was still registered for the same chat",
                                ctx.turn_id, old.turn_id)
            self._by_key[slot] = ctx

    def end(self, ctx: TurnContext) -> None:
        """只拿掉「這一個」（key 現在登記的不是它就不動）。"""
        with self._lock:
            if self._by_id.get(ctx.turn_id) is ctx:
                del self._by_id[ctx.turn_id]
            slot = self._slot(ctx)
            if ctx.parent is None and self._by_key.get(slot) is ctx:
                del self._by_key[slot]

    def get(self, key, *, scope: str = None) -> Optional[TurnContext]:
        """這段對話現在正在跑的主輪。scope：SCOPE_CHAT（私訊、網頁、群組裡的這個人；預設）｜SCOPE_ROOM（頻道 AI）——
        兩種 loop 的對話鍵各自一份，使用者 id 與頻道 id 撞號也不會找錯輪（插話、停只找 SCOPE_CHAT）。"""
        with self._lock:
            return self._by_key.get((scope or SCOPE_CHAT, key))

    def by_id(self, turn_id: str) -> Optional[TurnContext]:
        """主輪或子輪。"""
        with self._lock:
            return self._by_id.get(turn_id)

    def for_chat(self, chat_id: int) -> List[TurnContext]:
        """chat_id 相同的主輪（網頁的每一段、私訊）。"""
        with self._lock:
            return [c for c in self._by_key.values() if c.chat_id == chat_id]

    def snapshot(self) -> List[TurnContext]:
        with self._lock:
            return list(self._by_id.values())


EXTRAS_KEY = "synox_active_turns"
_REG_LOCK = threading.Lock()
_DETACHED = ActiveTurns()            # app 沒有 extras（測試用的裸物件）時共用的一份


def turns_of(app) -> ActiveTurns:
    extras = getattr(app, "extras", None)
    if not isinstance(extras, dict):
        return _DETACHED
    with _REG_LOCK:
        found = extras.get(EXTRAS_KEY)
        if not isinstance(found, ActiveTurns):
            found = extras[EXTRAS_KEY] = ActiveTurns()
        return found


__all__ = ["ActiveTurns", "CancelFlag", "EXITS", "ModelInfo", "StartInfo", "ToolInfo", "TurnContext", "TurnHook",
           "TurnInbox", "TurnLimits", "TURN_ROOM", "TURN_SUB", "TURN_USER", "TURN_WAKE", "new_turn_id", "turns_of"]
