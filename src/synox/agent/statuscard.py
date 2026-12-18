"""
一輪一張不響的狀態卡（docs/adr/0050 §2～§4）：AI 跑一輪的時候，聊天最下面有一張**不響**的卡寫它在做什麼（人話），結束就收掉。

    🤖 <這件事>
    <人話的一步>
    〔⏹ 停〕                      ← agent.steering 開著才有（docs/adr/0051：綁 agent.ai_stop）

- 開關 `agent.status_card`（預設關；只有寫了才放進 agent 區塊）。開著、這一輪的通道撐得住（support）、是私訊（聊天就是這個人）、
  不是頻道 AI 才有卡與送出匣（agent/turnout.py）；其他情況整輪跟以前一模一樣。
- 卡上只有人話：「⏳ 準備中」「💭 想一下」「⏳ <功能名稱>…」「📖 看說明」「🧩 交給小幫手…」。**不出現**工具名、參數、第幾步、token、
  花費、turn id、閘門、重試。
- 開卡在這一輪的執行緒上送一次（不響）；之後的改卡全在卡自己的小執行緒：字變了、離上次改至少 MIN_EDIT_GAP 秒才改，
  回應帶 retry_after（429）就那麼久不改、之後補改一次。改卡永遠不擋這一輪。卡上沒有秒數。
- 收卡（on_turn_end，在送出匣 flush 之前）：status_card_end＝delete（預設：Telegram／Discord 刪掉、網頁 retract）｜line（收成一行）；
  刪不掉＝收成一行，改也改不了＝放著（記 log）。收卡前先等路上那一次改卡回來（同一把鎖）。
- 叫醒的一輪等到第一個工具才開卡（常常只回〔沒事〕，開了又刪會閃一下）；E01、E04 這種在 on_turn_start 之前就結束的出口沒有卡。
- 插話（0051）：卡上多一行「📥 收到 N 則補充」，接進去之後拿掉；叫停：卡上那一步換成「⏹ 收到…」、按鈕換成〔⏹ 強制停〕；
  強制停：那一步換成強制停的說明、拿掉按鈕。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

from synox.agent import kernel
from synox.agent import turnout as outbox_mod
from synox.agent.kernel import TurnHook

CARD_CHANNELS = {"telegram": "delete", "discord": "delete", "web": "retract"}
DELETE, RETRACT = "delete", "retract"
END_DELETE, END_LINE = "delete", "line"
END_MODES = (END_DELETE, END_LINE)
DEFAULT_ON = False                 # agent.status_card 的預設（真機驗過不響、刪得掉再改）
MIN_EDIT_GAP = 5.0                 # 兩次改卡至少隔幾秒（同一個聊天的送訊額度要留給按鈕與答案）
JOIN_SECONDS = 5.0                 # 收卡時等改卡的執行緒最多幾秒
TITLE_MAX = 24

HEAD = "🤖 "
TITLE_WAKE = "接著做剛才確認的事"
TITLE_EMPTY = "處理你剛剛說的事"
STEP_READY = "⏳ 準備中"
STEP_THINK = "💭 想一下"
STEP_SKILL = "📖 看說明"
STEP_DELEGATE = "🧩 交給小幫手…"
STEP_TOOL = "⏳ {name}…"
STEP_UNKNOWN = "⏳ 處理中"
STEP_STOPPING = "⏹ 收到，做完正在跑的這一步就停"
STEER_LINE = "📥 收到 {n} 則補充"
STOP_BUTTON = "⏹ 停"

LINE_DONE = "✅ 完成 · {s} 秒"
LINE_CARDED = "⏸ 等你按確認卡"
LINE_STOPPED = "⏹ 停了 · {s} 秒"
LINE_FAILED = "⚠️ 沒做完 · {s} 秒"
DONE_EXITS = (kernel.EXIT_VISION_NONE, kernel.EXIT_CLAIM_BLOCKED, kernel.EXIT_CLAIM_NUDGED, kernel.EXIT_ANSWERED,
              kernel.EXIT_CANNOT_DO, kernel.EXIT_OUT_OF_STEPS, kernel.EXIT_WAKE_QUIET,
              kernel.EXIT_ASKED)                       # 問了使用者（docs/adr/0059）：這一輪做完了，等他回答
STOP_EXITS = (kernel.EXIT_CANCELLED, kernel.EXIT_FORCED)


def enabled(agent) -> bool:
    """loop.agent（config 的 agent 區塊）→ 狀態卡開不開。沒寫、None／{}＝DEFAULT_ON（關）。"""
    if not isinstance(agent, dict) or not agent:
        return False
    return agent.get("status_card", DEFAULT_ON) is True


def end_mode(agent) -> str:
    value = (agent or {}).get("status_card_end", END_DELETE) if isinstance(agent, dict) else END_DELETE
    return value if value in END_MODES else END_DELETE


def support(api) -> Optional[str]:
    """這個 api 能不能放狀態卡：回收卡的方式（"delete"｜"retract"），不能＝None。
    看 channel_name（同一個名字的語意已知），再用 getattr 確認方法在：edit_message_text，以及 delete_message 或 retract_message。
    終端機（改訊息是另印一行）、頻道 AI、multi、log、測試的假通道＝None。"""
    mode = CARD_CHANNELS.get(str(getattr(api, "channel_name", "") or ""))
    if mode is None or not callable(getattr(api, "edit_message_text", None)):
        return None
    if not callable(getattr(api, "retract_message" if mode == RETRACT else "delete_message", None)):
        return None
    return mode


def title_of(text: str) -> str:
    """這一輪記進記憶那一句的第一個非空行，最多 TITLE_MAX 字（多的加「…」）。"""
    for line in str(text or "").splitlines():
        line = " ".join(line.split())
        if line:
            return line if len(line) <= TITLE_MAX else line[:TITLE_MAX] + "…"
    return TITLE_EMPTY


def step_for_tool(app, tool: str) -> Optional[str]:
    """工具 → 卡上那一步的字（None＝不換）。功能名稱跟 0051 停的回報同一個對照（pack 群組的 title 去 emoji、最多 16 字）。"""
    from synox.agent import skills as skills_mod
    from synox.agent import stop as stop_mod
    from synox.agent import tools as tools_mod
    if tool == skills_mod.SKILL_READ:
        return STEP_SKILL
    if tool == tools_mod.CANNOT_DO:
        return None
    if tool == tools_mod.DELEGATE:
        return STEP_DELEGATE
    name = stop_mod.feature_name(app, tool)
    if not name or name == stop_mod.FEATURE_UNKNOWN:
        return STEP_UNKNOWN
    return STEP_TOOL.format(name=name)


def _retry_after(out) -> float:
    """429 的等待秒數：vendor BotAPI 放在頂層；Telegram 原始回應在 parameters；Discord 在 result。沒有＝0。"""
    if not isinstance(out, dict):
        return 0.0
    for holder in (out, out.get("parameters"), out.get("result")):
        if isinstance(holder, dict) and holder.get("retry_after") is not None:
            try:
                return max(0.0, float(holder["retry_after"]))
            except (TypeError, ValueError):
                return 0.0
    return 0.0


def _ok(out) -> bool:
    return isinstance(out, dict) and bool(out.get("ok"))


class StatusCard:
    """一輪一張（ctx.card）。狀態都在這個物件上（hook 物件本身不存某一輪的東西）。
    threaded＝False：不開改卡的執行緒（測試用；自己叫 pump()）。clock：秒（測試給假時鐘）。"""

    def __init__(self, app, ctx, mode: str, *, end: str = END_DELETE, stop_button: bool = False,
                 clock: Callable[[], float] = time.monotonic, threaded: bool = True, gap: Optional[float] = None):
        self.app = app
        self.ctx = ctx
        self.api = ctx.api
        self.chat_id = ctx.chat_id
        self.mode = mode
        self.end = end if end in END_MODES else END_DELETE
        self.stop_button = bool(stop_button)
        self.clock = clock
        self.threaded = threaded
        self.gap = float(MIN_EDIT_GAP if gap is None else gap)
        self.title = TITLE_EMPTY
        self.message_id: Optional[int] = None
        self.tooled = False                 # 叫過工具了（之後再叫模型不換回「想一下」）
        self.stop_shown = False             # 卡上顯示過「⏹ 收到」（沒有另送那一則，叫停太晚時要另補一則）
        self._step = STEP_READY
        self._steer = 0
        self._button = STOP_BUTTON if self.stop_button else ""
        self._shown: Optional[tuple] = None  # 畫面上現在的 (字, 按鈕)
        self._last_edit = 0.0
        self._blocked_until = 0.0
        self._urgent = False                # 叫停／強制停：不等 MIN_EDIT_GAP（retry_after 照守）
        self._opened = False                # 試過開卡了（不管成不成功）
        self._closed = False
        self._cond = threading.Condition()
        self._io = threading.Lock()         # 開卡、改卡、收卡的網路動作同一把鎖：收卡前先等路上那一次回來
        self._thread: Optional[threading.Thread] = None

    # ── 給 hook／停／插話用 ─────────────────────────────────────────────

    @property
    def visible(self) -> bool:
        """卡現在在聊天裡（開成功、還沒收）。"""
        return self.message_id is not None and not self._closed

    def text(self) -> str:
        with self._cond:
            return self._text_locked()

    def _text_locked(self) -> str:
        lines = [HEAD + self.title, self._step]
        if self._steer:
            lines.append(STEER_LINE.format(n=self._steer))
        return "\n".join(lines)

    def _markup_locked(self):
        if not self._button:
            return None
        from synox.agent import stop as stop_mod
        return {"inline_keyboard": [[{"text": self._button,
                                      "callback_data": stop_mod.STOP_PREFIX + str(self.ctx.turn_id)}]]}

    def _desired(self) -> tuple:
        return self._text_locked(), self._markup_locked()

    def open(self) -> bool:
        """在這一輪的執行緒上送一次（不響）。送不出去＝這一輪沒有卡（送出匣照開）。只試一次。"""
        with self._cond:
            if self._opened or self._closed:
                return self.message_id is not None
            self._opened = True
            text, markup = self._desired()
        with self._io:
            try:
                out = outbox_mod.quiet_send(self.app, self.api, self.chat_id, text, markup)
            except Exception:
                logging.exception("[AGENT] status card could not be sent (ignored)")
                out = None
            mid = outbox_mod.message_id_of(out)
            with self._cond:
                if mid is None:
                    logging.info("[AGENT] chat %s: status card not shown (send failed)", self.chat_id)
                    return False
                self.message_id = mid
                self._shown = (text, markup)
                self._last_edit = self.clock()
        if self.threaded:
            self._thread = threading.Thread(target=self._run, daemon=True, name="agent-status-card")
            self._thread.start()
        return True

    def _change(self, *, step: Optional[str] = None, steer: Optional[int] = None, button: Optional[str] = None,
                urgent: bool = False) -> None:
        with self._cond:
            if self._closed:
                return
            if step is not None:
                self._step = step
            if steer is not None:
                self._steer = max(0, int(steer))
            if button is not None:
                self._button = button
            self._urgent = self._urgent or urgent
            self._cond.notify_all()

    def step(self, text: str) -> None:
        self._change(step=text)

    def steer(self, pending: int) -> None:
        """插話（0051）：「📥 收到 N 則補充」那一行（0＝拿掉）。"""
        self._change(steer=pending)

    def stopping(self) -> None:
        """第一次叫停：那一步換成「⏹ 收到…」、按鈕換成〔⏹ 強制停〕（插話關著時本來就沒有按鈕）。馬上改（不等 5 秒）。"""
        from synox.agent import stop as stop_mod
        self.stop_shown = True
        self._change(step=STEP_STOPPING, button=stop_mod.FORCE_BUTTON if self.stop_button else "", urgent=True)

    def forcing(self, text: str) -> None:
        """強制停：那一步換成強制停的說明、拿掉按鈕。馬上改。"""
        self._change(step=str(text or ""), button="", urgent=True)

    # ── 改卡（卡自己的執行緒；測試直接叫 pump）─────────────────────────────

    def _due(self) -> Optional[float]:
        """還要等幾秒才能改（0＝現在）；None＝沒有要改的。呼叫端拿著 _cond。"""
        if self.message_id is None or self._closed:
            return None
        if self._desired() == self._shown:
            self._urgent = False
            return None
        now = self.clock()
        ready = self._blocked_until if self._urgent else max(self._last_edit + self.gap, self._blocked_until)
        return max(0.0, ready - now)

    def pump(self) -> bool:
        """到時間了就改一次；回有沒有改。"""
        with self._cond:
            due = self._due()
            if due is None or due > 0:
                return False
        return self._edit()

    def _edit(self) -> bool:
        with self._io:
            with self._cond:
                if self._closed or self.message_id is None:
                    return False
                text, markup = self._desired()
                if (text, markup) == self._shown:
                    return False
                mid = self.message_id
            try:
                out = self.api.edit_message_text(self.chat_id, mid, text,
                                                 reply_markup=markup if markup is not None else {"inline_keyboard": []})
            except Exception:
                logging.info("[AGENT] status card edit failed (ignored)")
                out = None
            now = self.clock()
            with self._cond:
                wait = _retry_after(out)
                if wait:
                    self._blocked_until = now + wait          # 那麼久之內不改，之後補改一次（_shown 沒換，還算「要改」）
                    return False
                self._last_edit = now
                self._shown = (text, markup)                  # 改不動也當作改過了（不一直打）
                self._urgent = False
                return _ok(out)

    def _run(self) -> None:
        while True:
            with self._cond:
                while True:
                    if self._closed:
                        return
                    due = self._due()
                    if due == 0:
                        break
                    self._cond.wait(timeout=due)
            try:
                self._edit()
            except Exception:
                logging.exception("[AGENT] status card updater failed (ignored)")

    # ── 收卡 ──────────────────────────────────────────────────────────

    def line_for(self, exit_code: str) -> str:
        seconds = int(round(self.ctx.elapsed)) if self.ctx is not None else 0
        if exit_code == kernel.EXIT_CARDED:
            return LINE_CARDED
        if exit_code in STOP_EXITS:
            return LINE_STOPPED.format(s=seconds)
        if exit_code in DONE_EXITS:
            return LINE_DONE.format(s=seconds)
        return LINE_FAILED.format(s=seconds)

    def close(self, exit_code: str = "") -> None:
        """收卡：delete（刪掉／retract）｜line（收成一行）；刪不掉＝收成一行；改也改不了＝放著。只做一次。"""
        with self._cond:
            if self._closed:
                return
            self._closed = True
            self._cond.notify_all()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(JOIN_SECONDS)
        with self._io:                                          # 等路上那一次改卡回來
            mid = self.message_id
            if mid is None:
                return
            if self.end == END_DELETE and self._remove(mid):
                return
            try:
                out = self.api.edit_message_text(self.chat_id, mid, self.line_for(exit_code),
                                                 reply_markup={"inline_keyboard": []})
                if not _ok(out):
                    logging.info("[AGENT] chat %s: status card could not be closed (left as is)", self.chat_id)
            except Exception:
                logging.info("[AGENT] chat %s: status card could not be closed (left as is)", self.chat_id)

    def _remove(self, mid: int) -> bool:
        method = "retract_message" if self.mode == RETRACT else "delete_message"
        fn = getattr(self.api, method, None)
        if not callable(fn):
            return False
        try:
            return _ok(fn(self.chat_id, mid))
        except Exception:
            logging.info("[AGENT] status card %s failed (closing it as one line)", method)
            return False


class StatusCardHook(TurnHook):
    """掛點（order 20，AgentLoop.__init__ 只登記一次）：每個方法先看 ctx.card，是 None 就什麼都不做。"""
    name = "status"
    order = 20

    def on_turn_start(self, ctx, info) -> None:
        card = getattr(ctx, "card", None)
        if card is None:
            return
        if ctx.kind == kernel.TURN_WAKE:                    # 叫醒的一輪：等到第一個工具才開
            card.title = ctx.title = TITLE_WAKE
            return
        card.title = ctx.title = title_of(getattr(ctx, "said", "") or getattr(info, "prompt", ""))
        card.open()

    def before_model(self, ctx, messages, purpose) -> None:
        card = getattr(ctx, "card", None)
        if card is None or purpose != "step" or card.tooled:
            return
        card.step(STEP_THINK)

    def before_tool(self, ctx, call, step) -> None:
        card = getattr(ctx, "card", None)
        if card is None:
            return
        name = getattr(call, "name", "")
        text = step_for_tool(card.app, name)
        card.tooled = True
        if text is not None:
            card.step(text)
        if ctx.kind == kernel.TURN_WAKE and not card._opened:
            card.open()

    def on_turn_end(self, ctx) -> None:
        card = getattr(ctx, "card", None)
        if card is not None:
            card.close(ctx.exit)


__all__ = ["CARD_CHANNELS", "MIN_EDIT_GAP", "StatusCard", "StatusCardHook", "enabled", "end_mode", "step_for_tool",
           "support", "title_of"]
