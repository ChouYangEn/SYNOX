"""
叫 AI 停（docs/adr/0051 §7）：`/ai_stop`、整句停用詞（「停／停止／算了／不用了／stop」）、〔⏹ 強制停〕按鈕。

- 停走**獨立的取消路徑**（ctx.cancel），不是丟一句「停」讓模型自己理解：kernel 在下一個檢查點走出口 cancelled，
  回覆照實列出已經做了什麼（證據帳本），沒有答案、不再做任何事。
- 停的範圍＝這段對話**正在跑的那一輪＋它的收件匣＋佇列裡排著的**全部（Ctrl+C 語意）；停掉的人話照實列出、記進記憶，不默默丟。
- 已經要求停、還沒停下時再一次＝強制：正在等的 `claude -p` 連整棵程序樹殺掉（只丟這一次模型呼叫）；殺不掉的來源照實說
  「這一步會跑完、結果丟掉」；**正在跑的工具永遠不中途切斷**（可能正在寫入）。
- 只有這一輪的主人停得了；按鈕資料只帶 turn id（沒有權限意義），dispatcher 先 authorize agent.ai_stop，這裡再比對主人。
"""

from __future__ import annotations

import logging
import unicodedata
from typing import List, Optional

from synox.agent import kernel
from synox.agent import lanes as lanes_mod

STOP_PREFIX = "agent_stop:"                       # 按鈕：agent_stop:<turn_id>
DEFAULT_PHRASES = ("停", "停止", "算了", "不用了", "stop")
STOP_ACK = "⏹ 收到，做完正在跑的這一步就停。再按一次〔⏹ 強制停〕（或再打一次 /ai_stop）＝馬上切斷。"
FORCE_KILLED = "⏹ 強制停：已經切斷正在等的那一步 AI 回覆。"
FORCE_WAIT_MODEL = "⏹ 強制停：這個 AI 來源沒辦法中途切斷，這一步會跑完、結果直接丟掉，不會再做任何事。"
FORCE_WAIT_TOOL = "⏹ 強制停：正在跑的工具不會被中途切斷（可能正在寫入），它一跑完就停。"
FORCE_WAIT = "⏹ 強制停：收到，馬上停。"
NOTHING = "現在沒有在跑的 AI 工作。"
ENDED = "⌛ 這一輪已經結束了。"
DONE = "⏹ 停了（{done}）"
LATE_DONE = "⏹ 這一輪剛好已經做完（{done}）"
FORCED_DONE = "⏹ 已強制停（{done}）"
DROPPED = "\n排著還沒做的 {n} 則也一起取消了：{labels}（要做請再說一次）"
QUEUE_DROPPED = "⏹ 好，排著的 {n} 則取消了：{labels}（要做請再說一次）"
QUEUE_DROPPED_QUIET = "⏹ 好，排著的工作取消了。"
FORCE_BUTTON = "⏹ 強制停"
NOTHING_DONE = "還沒做任何動作"
MEMORY_STOPPED = "（使用者叫停了這一輪；{done}）"
MEMORY_FORCED = "（使用者強制停了這一輪；{done}）"
MEMORY_DROPPED = "（排著還沒做，使用者叫停時一起取消了）"
FEATURE_MAX = 16
FEATURE_UNKNOWN = "處理"


def force_markup(turn_id: str) -> dict:
    """「⏹ 收到」那一則的按鈕：一顆一排（字完整；callback_data 只帶 turn id）。"""
    return {"inline_keyboard": [[{"text": FORCE_BUTTON, "callback_data": STOP_PREFIX + str(turn_id)}]]}


# ── 做到哪了（給人看的字，不放工具名與參數）──────────────────────────────────

def _strip_emoji(text: str) -> str:
    out = []
    for ch in str(text or ""):
        cat = unicodedata.category(ch)
        if cat in ("So", "Sk", "Cs", "Co", "Cf", "Mn") and not ch.isalnum():
            continue
        out.append(ch)
    return " ".join("".join(out).split())


def feature_name(app, tool: str) -> str:
    """工具 → 功能名稱：pack 群組的 title 去 emoji、最多 16 字；查不到＝「處理」。"""
    try:
        from synox.agent import tools as tools_mod
        group = str(tool or "").split(tools_mod.SEP, 1)[0]
        node = app.registry.node(group) if group else None
        title = _strip_emoji(getattr(node, "title", "") or "") if node is not None else ""
    except Exception:
        title = ""
    if not title:
        return FEATURE_UNKNOWN
    return title if len(title) <= FEATURE_MAX else title[:FEATURE_MAX]


def done_text(app, ledger) -> str:
    """證據帳本 → 「還沒做任何動作」｜「已經做了：記帳 ✓×2、…；沒做成：筆記 ×1」。"""
    good: dict = {}
    bad: dict = {}
    for e in ledger or ():
        if getattr(e, "carded", False) or getattr(e, "tool", "") == "system__delegate":   # 派工本身不是動作（docs/adr/0052）
            continue
        name = feature_name(app, getattr(e, "tool", ""))
        bucket = good if getattr(e, "ok", False) else bad
        bucket[name] = bucket.get(name, 0) + 1
    if not good and not bad:
        return NOTHING_DONE
    parts = []
    if good:
        parts.append("已經做了：" + "、".join(f"{k} ✓×{n}" for k, n in good.items()))
    else:
        parts.append(NOTHING_DONE)
    if bad:
        parts.append("沒做成：" + "、".join(f"{k} ×{n}" for k, n in bad.items()))
    return "；".join(parts)


def dropped_line(labels: List[str]) -> str:
    if not labels:
        return ""
    return DROPPED.format(n=len(labels), labels="、".join(f"「{x}」" for x in labels))


def spoken(tickets) -> List[lanes_mod.LaneTicket]:
    return [t for t in tickets or () if t.kind in lanes_mod.SPOKEN]


def remember_dropped(loop, chat_id: int, user, tickets, thread=None) -> None:
    """被取消的排隊輪（人話）各記一筆：使用者說過的話不會因為中斷而消失。"""
    for t in spoken(tickets):
        try:
            loop.remember(chat_id, t.text or t.label, MEMORY_DROPPED, user, thread)
        except Exception:
            logging.exception("[AGENT] could not note a cancelled queued turn (ignored)")


# ── 叫停 ────────────────────────────────────────────────────────────

def _send(api, chat_id: int, text: str, markup=None):
    try:
        if markup is not None:
            return api.send_message(chat_id, text, reply_markup=markup)
        return api.send_message(chat_id, text)
    except Exception:
        logging.exception("[AGENT] stop reply could not be sent (ignored)")
        return None


def request(loop, api, chat_id: int, user, *, source: str, turn_id: str = "", cb=None) -> str:
    """source：command｜button｜phrase。回送出去的那句（測試用）。按鈕的回覆走 answer_callback_query（cb）。"""
    uid = int(getattr(user, "tg_id", 0) or 0)
    turns = kernel.turns_of(loop.app)
    thread = getattr(api, "thread", None)

    def tell(text: str, markup=None):
        if cb is not None:
            try:
                api.answer_callback_query(cb.cq_id, text)
            except Exception:
                pass
            return None
        return _send(api, chat_id, text, markup)

    if source == "button":
        ctx = turns.by_id(str(turn_id or ""))
        if ctx is not None and ctx.parent is not None:          # 子輪的 id：停它的根輪
            while ctx is not None and ctx.parent is not None:
                ctx = turns.by_id(ctx.parent)
        if ctx is None or ctx.kind == kernel.TURN_ROOM:         # 頻道 AI 的輪不能停（照舊用鎖）：當作已經結束
            tell(ENDED)
            return ENDED
        if ctx.user_id != uid:
            from synox.agent.approve import NOT_YOURS
            try:
                api.answer_callback_query(cb.cq_id, NOT_YOURS)
            except Exception:
                pass
            return NOT_YOURS
        key = ctx.key
        lane_loop = loop
    else:
        key = loop.memory_key(chat_id, user, thread)
        ctx = turns.get(key)
        lane_loop = loop
    lane = getattr(lane_loop, "_lanes", None)
    if ctx is not None:
        with ctx.closing:                                        # 跟收尾互斥（loop._close_turn）
            if ctx.closed:
                ctx = None                                       # 已經在收尾：只處理排隊的
            elif not ctx.cancel.requested:
                return _first_stop(api, ctx, lane, key, uid, source, chat_id, cb)
    if ctx is None:
        queued = lane.cancel_waiting(key, "stopped") if lane is not None else []
        if not queued:
            tell(NOTHING)
            return NOTHING
        remember_dropped(loop, chat_id, user, queued, thread)
        labels = [t.label for t in spoken(queued)]
        text = (QUEUE_DROPPED.format(n=len(labels), labels="、".join(f"「{x}」" for x in labels))
                if labels else QUEUE_DROPPED_QUIET)
        logging.info("[AGENT] chat %s: cancelled %d queued turn(s) (%s)", chat_id, len(queued), source)
        tell(text)
        return text
    killable = ctx.cancel.killable
    phase = ctx.phase
    first = not ctx.cancel.forced
    ctx.cancel.request("user", force=True, by=uid, background=True)   # 殺程序（taskkill）在背景做，這裡馬上回
    if killable and first:
        text = FORCE_KILLED
    elif phase == "model":
        text = FORCE_WAIT_MODEL
    elif phase == "tool":
        text = FORCE_WAIT_TOOL
    else:
        text = FORCE_WAIT
    logging.info("[AGENT] chat %s: force stop for turn %s (%s, phase=%s, killable=%s)", chat_id, ctx.turn_id,
                 source, phase, killable)
    ctx.trace.event("turn.stop", force=True, source=source, dropped=0)
    if cb is not None:
        try:
            api.answer_callback_query(cb.cq_id)
        except Exception:
            pass
    card = getattr(ctx, "card", None)
    if card is not None and card.visible:                      # 狀態卡（docs/adr/0050）：說明寫在卡上、拿掉按鈕，不另送一則
        card.forcing(text)
        return text
    _send(api, ctx.chat_id, text)
    return text


def _first_stop(api, ctx, lane, key, uid: int, source: str, chat_id: int, cb) -> str:
    """第一次叫停（呼叫端拿著 ctx.closing）：要求停、取消排隊的、送「⏹ 收到」並記下那一則的 id
    （在鎖裡送，收尾那邊一定看得到 stop_ack）。"""
    ctx.cancel.request("user", by=uid)
    dropped = lane.cancel_waiting(key, "stopped") if lane is not None else []
    for t in spoken(dropped):
        ctx.dropped.append(t.label)
        ctx.dropped_said.append(t.text or t.label)
    logging.info("[AGENT] chat %s: stop requested for turn %s (%s; %d queued cancelled)", chat_id, ctx.turn_id,
                 source, len(dropped))
    ctx.trace.event("turn.stop", force=False, source=source, dropped=len(dropped))
    if cb is not None:
        try:
            api.answer_callback_query(cb.cq_id)
        except Exception:
            pass
    card = getattr(ctx, "card", None)
    if card is not None:
        card.stopping()                                          # 狀態卡（docs/adr/0050）：那一步換成「⏹ 收到…」、按鈕換成〔⏹ 強制停〕
        if card.visible:                                         # 卡在聊天裡：卡就是收到的表示，不另送「⏹ 收到」那一則
            ctx.stop_ack = None
            return STOP_ACK
    out = _send(api, ctx.chat_id, STOP_ACK, force_markup(ctx.turn_id))
    try:
        ctx.stop_ack = int(((out or {}).get("result") or {}).get("message_id") or 0) or None
    except (TypeError, ValueError, AttributeError):
        ctx.stop_ack = None
    return STOP_ACK


def on_button(loop_of, app):
    """agent_stop:<turn_id> 的按鈕 handler（registry.bind_callback 綁在 agent.ai_stop：dispatcher 已經用按的人 authorize 過）。"""
    def handler(api, cb) -> None:
        loop = loop_of()
        turn_id = cb.data[len(STOP_PREFIX):] if cb.data.startswith(STOP_PREFIX) else ""
        if loop is None or not getattr(loop, "steering", False):
            try:
                api.answer_callback_query(cb.cq_id, ENDED)
            except Exception:
                pass
            return
        user = app.users.get_or_create(cb.clicker_id)
        request(loop, api, cb.chat_id, user, source="button", turn_id=turn_id, cb=cb)
    return handler


def reply_text(app, ctx, ledger, *, forced: bool) -> str:
    done = done_text(app, ledger)
    head = (FORCED_DONE if forced else DONE).format(done=done)
    return head + dropped_line(list(ctx.dropped))


def memory_text(app, ledger, *, forced: bool) -> str:
    done = done_text(app, ledger)
    return (MEMORY_FORCED if forced else MEMORY_STOPPED).format(done=done)


def deliver(api, ctx, text: str) -> None:
    """E19／E20 的那一則：有「⏹ 收到」就把那一則改成結果（拿掉按鈕；改不動就另送）；沒有就送一則。
    這一輪有送出匣（docs/adr/0050，狀態卡開著）＝另送的那一則登記成「答案」，狀態卡收掉之後才送（響一次）。"""
    if ctx.stop_ack:
        try:
            out = api.edit_message_text(ctx.chat_id, ctx.stop_ack, text, reply_markup={"inline_keyboard": []})
            if isinstance(out, dict) and out.get("ok"):
                return
        except Exception:
            logging.info("[AGENT] could not edit the stop note (sending a new one)")
    box = getattr(ctx, "outbox", None)
    if box is not None:
        from synox.agent import turnout as outbox_mod
        box.add(outbox_mod.ANSWER, lambda quiet: _send(api, ctx.chat_id, text))
        return
    _send(api, ctx.chat_id, text)


__all__ = ["DEFAULT_PHRASES", "DONE", "ENDED", "FORCE_KILLED", "FORCE_WAIT_MODEL", "FORCE_WAIT_TOOL", "NOTHING",
           "STOP_ACK", "STOP_PREFIX", "done_text", "feature_name", "on_button", "request"]
