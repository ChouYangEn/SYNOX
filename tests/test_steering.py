"""輪中插話與中斷（docs/adr/0051）：每段對話一條佇列、插話接進正在跑的這一輪、/ai_stop／停用詞／按鈕、強制停。

假 adapter（FakeAdapter 劇本＋用 threading.Event 控制「模型什麼時候回」的 Gate）、假通道、假的程序；不連網、不開埠、
不叫真的 AI 或 claude。"""

import json
import threading
from types import SimpleNamespace

import pytest

from isdtelekit.core.registry import SCHEDULE
from isdtelekit.testing import FakeChannel
from isdtelekit.testing.fakes import text_update

from synox.agent import delimit, kernel, lanes, steer, stop
from synox.agent import loop as loop_mod
from synox.agent.kernel import CancelFlag, TurnHook, turns_of
from synox.agent.wake import CardOutcome
from synox.config import parse_agent
from synox.llm import claude_code
from synox.llm.base import ABORT, ABORTED, TOOL, USER, LLMError, Message, Reply, ToolCall

pytestmark = pytest.mark.usefixtures("no_sockets")

SECRET = "ZQX-參數值-9431"


class Gate:
    """劇本的一步：叫到時記下 messages、等測試放行才回 reply。"""

    def __init__(self, reply):
        self.reply = reply
        self.entered = threading.Event()
        self.release = threading.Event()
        self.seen = None

    def __call__(self, messages, tools):
        self.seen = list(messages)
        self.entered.set()
        assert self.release.wait(10), "gate never released"
        return Reply(text=self.reply) if isinstance(self.reply, str) else self.reply


class Ends(TurnHook):
    name = "ends"
    order = 95

    def __init__(self):
        self.starts, self.ends, self.outcomes, self.ledgers, self.ids = [], [], [], [], []

    def on_turn_start(self, ctx, info):
        self.starts.append(ctx.kind)

    def after_tool(self, ctx, info):
        self.outcomes.append(info.outcome)

    def on_turn_end(self, ctx):
        self.ends.append(ctx.exit)
        self.ids.append(ctx.turn_id)
        self.ledgers.append([e.tool for e in ctx.ledger_view()])


def setup(make_bot, script, *, agent=None, llm=None, raw=None):
    raw = dict(raw or {})
    if agent is not None:
        raw["agent"] = agent
    bot = make_bot(script, llm=llm, raw=raw)
    loop = bot.app.extras["synox_agent"]
    ends = Ends()
    loop.add_hook(ends)
    return bot, loop, ends


def mem(loop, key):
    return [(m.role, m.content) for m in loop.history.get(key, [])]


def done(bot):
    assert bot.app.tasks.wait(10), "AI turn did not finish"


def slow_tools(loop):
    """把 call_tool 換成「進來就等放行」的版本：回 (進來了, 放行, 叫過的參數)。"""
    entered, release, seen = threading.Event(), threading.Event(), []
    real = loop.call_tool

    def slow(api, chat_id, user, call, skills):
        seen.append(dict(call.args or {}))
        entered.set()
        assert release.wait(10)
        return real(api, chat_id, user, call, skills)
    loop.call_tool = slow
    return entered, release, seen


def ack_message(bot):
    found = [m for m in bot.api.sent if m.text == stop.STOP_ACK]
    assert len(found) == 1, [m.text for m in bot.api.sent]
    return found[0]


ADD = Reply(tool_calls=[ToolCall("note__add", {"text": "咖啡"}, id="a")])


# ── 開關：關著＝舊的鎖、什麼都不多 ─────────────────────────────────────

def test_off_keeps_the_lock_path(make_bot, owner):
    g = Gate("第一句的答案")
    bot, loop, ends = setup(make_bot, [g, "第二句的答案"], agent={"steering": False})
    assert loop.steering is False and loop._lanes is None
    assert bot.app.registry.node("agent.ai_stop") is None and all(h.name != "steer" for h in loop.hooks)
    assert not getattr(bot.app.telegram.dispatch, "synox_message_id", False)
    bot.say(owner, "第一句")
    assert g.entered.wait(5)
    bot.say(owner, "第二句")                                             # 卡在鎖上，等第一輪做完另開一輪
    g.release.set()
    done(bot)
    assert bot.api.texts(owner) == ["第一句的答案", "第二句的答案"]
    assert mem(loop, owner) == [("user", "第一句"), ("assistant", "第一句的答案"),
                                ("user", "第二句"), ("assistant", "第二句的答案")]
    assert "SYNOX-USER" not in loop.adapter.calls[0][0][0].content           # 系統提示逐字照舊
    assert ends.starts == ["user", "user"]


def test_on_by_default_registers_the_pieces(make_bot, owner):
    bot, loop, ends = setup(make_bot, ["好"])
    assert loop.steering is True and isinstance(loop._lanes, lanes.TurnLane)
    assert bot.app.registry.node("agent.ai_stop") is not None
    assert getattr(bot.app.telegram.dispatch, "synox_message_id", False)          # 物件不換，只包 dispatch
    assert type(bot.app.telegram).__name__ in ("TelegramEntry", "LinkedEntry")
    loop.run_turn(bot.api, owner, bot.app.users.get_or_create(owner), "嗨")
    system = loop.adapter.calls[0][0][0].content
    assert "SYNOX-USER-" in system and system.rstrip().splitlines()[-1].startswith(("- 現在", "現在"))


@pytest.mark.parametrize("script", [
    ["好，知道了"],
    [{"tool": "note__add", "args": {"text": "一"}}, "記好了"],
    [{"tool": "note__clear", "args": {}}],
    [{"tool": "system__cannot_do", "args": {"reason": "沒有寄信的工具"}}],
    [{"tool": "nope__x", "args": {}}] * 3,
], ids=["answered", "tool", "carded", "cannot_do", "repeat_fail"])
def test_single_message_is_the_same_on_and_off(make_bot, owner, script):
    """只有一句話的輪：開著跟關著送出的、記憶記的一字不差（新路徑只在第二句來的時候走）。"""
    def run(agent):
        bot = make_bot(list(script), raw={"agent": {**agent, "persist_memory": False}})  # 同一個資料夾 build 兩次：記憶存檔（ADR 0049）關掉，兩次都從空的記憶開始
        loop = bot.app.extras["synox_agent"]
        loop.run_turn(bot.api, owner, bot.app.users.get_or_create(owner), "幫我做一件事")
        return ([(m.chat_id, m.text, bool(m.reply_markup)) for m in bot.api.sent], mem(loop, owner))
    assert run({"steering": False}) == run({"steering": True})


# ── 插話接進同一輪 ───────────────────────────────────────────────────

def test_addition_joins_the_running_turn(make_bot, owner):
    g = Gate(ADD)
    bot, loop, ends = setup(make_bot, [g, "記好了"])
    bot.say(owner, "記一筆咖啡")
    assert g.entered.wait(5)
    bot.say(owner, "要記在公司的帳")
    g.release.set()
    done(bot)
    second = loop.adapter.calls[1][0]
    nonce = turns_nonce = second[0].content.split("⟦SYNOX-USER-")[1].split("⟧")[0]
    assert second[-1].role == USER
    assert second[-1].content == steer.STEER_HEAD + "\n" + f"⟦SYNOX-USER-{nonce}⟧\n要記在公司的帳\n⟦/SYNOX-USER-{turns_nonce}⟧"
    assert delimit.TAG not in second[-1].content                          # 不是工具的分隔符
    # 模型回的呼叫在補充之前就排了、還沒開始：先跳過，給「沒有執行」的結果
    assert second[-2].role == TOOL and second[-2].content == steer.SKIPPED and second[-2].tool_call_id == "a"
    assert bot.api.texts(owner) == [steer.ACK_FIRST, "記好了"]          # 只有一則答案
    assert mem(loop, owner) == [("user", "記一筆咖啡\n（途中補充）\n要記在公司的帳"), ("assistant", "記好了")]
    assert ends.starts == ["user"] and ends.ends == [kernel.EXIT_ANSWERED] and ends.ledgers == [[]]
    assert ends.outcomes == ["skipped"]


def test_several_additions_keep_their_order(make_bot, owner):
    g = Gate("想一下")
    bot, loop, ends = setup(make_bot, [Reply(tool_calls=[ToolCall("note__add", {"text": "一"}, id="a")]), g, "好"])
    entered, release, _seen = slow_tools(loop)
    bot.say(owner, "記東西")
    assert entered.wait(5)
    for word in ("甲", "乙", "丙"):
        bot.say(owner, word)
    release.set()
    g.release.set()
    done(bot)
    last = loop.adapter.calls[1][0][-1].content
    assert last.split("⟧\n", 1)[1].rsplit("\n⟦/", 1)[0] == "甲\n\n乙\n\n丙"
    assert bot.api.text_of(1) == steer.ACK_MORE.format(n=3)               # 同一則短回覆改數字，沒有多送
    assert mem(loop, owner)[0][1] == "記東西\n（途中補充）\n甲\n乙\n丙"


def test_gate_retry_also_takes_the_addition(make_bot, owner):
    g = Gate("已記下咖啡")
    bot, loop, ends = setup(make_bot, [g, {"tool": "note__add", "args": {"text": "咖啡"}}, "記好了"],
                            llm={"kind": "fake", "completion_guard": "on"})
    bot.say(owner, "記一筆咖啡")
    assert g.entered.wait(5)
    bot.say(owner, "金額是 80")
    g.release.set()
    done(bot)
    retry = loop.adapter.calls[1][0]
    assert retry[-1].content.startswith(steer.STEER_HEAD) and "金額是 80" in retry[-1].content
    assert retry[-2].role == USER and retry[-3].content == "已記下咖啡"    # 修正字句之後才接補充
    assert bot.api.texts(owner)[-1] == "記好了"


def test_summary_does_not_take_it_and_the_leftover_becomes_the_next_turn(make_bot, owner):
    bot, loop, ends = setup(make_bot, [{"tool": "note__add", "args": {"text": "一"}}, "做了一筆", "收到補充"],
                            llm={"kind": "fake", "max_steps": 1, "summarize_on_limit": "on"})
    entered, release, _seen = slow_tools(loop)
    bot.say(owner, "記兩筆")
    assert entered.wait(5)
    bot.say(owner, "第二筆是茶")
    release.set()
    done(bot)
    summary = loop.adapter.calls[1][0]
    assert all(steer.STEER_HEAD not in (m.content or "") for m in summary)
    assert loop.adapter.calls[2][0][-1].content == "第二筆是茶"
    assert bot.api.texts(owner) == [steer.ACK_FIRST, "（做了 1 步還沒做完，先停在這裡。）做了一筆", "收到補充"]
    assert mem(loop, owner) == [("user", "記兩筆"), ("assistant", "（步數用完，沒做完）做了一筆"),
                                ("user", "第二筆是茶"), ("assistant", "收到補充")]
    assert ends.ends == [kernel.EXIT_OUT_OF_STEPS, kernel.EXIT_ANSWERED]


def test_unstarted_calls_in_the_same_step_are_skipped(make_bot, owner):
    two = Reply(tool_calls=[ToolCall("note__add", {"text": "一"}, id="a"), ToolCall("note__add", {"text": "二"}, id="b")])
    bot, loop, ends = setup(make_bot, [two, "好"])
    entered, release, seen = slow_tools(loop)
    bot.say(owner, "記兩筆")
    assert entered.wait(5)
    bot.say(owner, "第二筆不要了")
    release.set()
    done(bot)
    assert seen == [{"text": "一"}]                                       # 第二個沒有執行
    msgs = loop.adapter.calls[1][0]
    skipped = [m for m in msgs if m.role == TOOL and m.tool_call_id == "b"]
    assert len(skipped) == 1 and skipped[0].content == steer.SKIPPED
    assert msgs[-1].content.startswith(steer.STEER_HEAD)
    assert ends.outcomes == ["ok", "skipped"] and ends.ledgers == [["note__add"]]


def test_addition_after_the_last_model_call_runs_next(make_bot, owner):
    g = Gate("記好了")
    bot, loop, ends = setup(make_bot, [{"tool": "note__add", "args": {"text": "一"}}, g, "收到補充"])
    bot.say(owner, "記一筆")
    assert g.entered.wait(5)
    bot.say(owner, "順便記茶")
    g.release.set()
    done(bot)
    assert bot.api.texts(owner) == [steer.ACK_FIRST, "記好了", "收到補充"]
    assert mem(loop, owner)[2:] == [("user", "順便記茶"), ("assistant", "收到補充")]
    assert ends.starts == ["user", "user"]


# ── 佇列的順序 ───────────────────────────────────────────────────────

def test_lane_runs_in_arrival_order_whoever_starts_first():
    for _ in range(50):
        lane = lanes.TurnLane()
        order = []

        def run(ticket):
            with lane.slot("k", lanes.LANE_USER, user_id=1, ticket=ticket) as ok:
                if ok:
                    order.append(ticket.label)
        with lane.slot("k", lanes.LANE_USER, user_id=1) as ok:
            assert ok
            tickets = [lane.enqueue("k", lanes.LANE_USER, user_id=1, label=str(i)) for i in range(3)]
            threads = [threading.Thread(target=run, args=(t,)) for t in reversed(tickets)]
            for t in threads:
                t.start()
        for t in threads:
            t.join(5)
        assert order == ["0", "1", "2"]


def test_lane_seq_places_a_late_ticket_back_in_order():
    lane = lanes.TurnLane()
    a = lane.enqueue("k", lanes.LANE_USER, user_id=1, label="a")
    b = lane.enqueue("k", lanes.LANE_USER, user_id=1, label="b")
    early = lane.enqueue("k", lanes.LANE_LEFTOVER, user_id=1, label="early", seq=a.seq - 0)
    assert [t.label for t in lane.waiting("k")][:1] == ["a"] and lane.waiting("k")[-1] is b
    assert lane.cancel_waiting("k", "stopped") == [a, early, b] and not lane.busy("k")
    with lane.slot("k", lanes.LANE_USER, user_id=1, ticket=a) as ok:
        assert ok is False                                               # 排隊時被取消：什麼都不做


# ── 叫醒輪、附件、驗證碼 ─────────────────────────────────────────────

def test_wake_turn_does_not_take_additions(make_bot, owner):
    g = Gate("〔沒事〕")
    bot, loop, ends = setup(make_bot, [g, "人話的答案"])
    user = bot.app.users.get_or_create(owner)
    loop.after_card(bot.api, owner, user, CardOutcome("/note_clear", True, ok=True, result="清了", tool="note__clear"))
    assert g.entered.wait(5)
    bot.say(owner, "再幫我記一筆")
    g.release.set()
    done(bot)
    assert all("再幫我記一筆" not in (m.content or "") for m in g.seen)
    assert loop.adapter.calls[1][0][-1].content == "再幫我記一筆"
    assert bot.api.texts(owner) == ["人話的答案"]
    assert ends.starts == ["wake", "user"]


def test_attachments_wait_for_the_next_turn(make_bot, owner):
    g = Gate("第一輪的答案")
    bot, loop, ends = setup(make_bot, [g, "看了附件"])
    bot.say(owner, "幫我整理")
    assert g.entered.wait(5)
    bot.say(owner, "__MEDIA__:document:fid1:報表.pdf")
    g.release.set()
    done(bot)
    assert all("報表" not in (m.content or "") for m in g.seen)
    assert loop.adapter.calls[1][0][-1].content == "__MEDIA__:document:fid1:報表.pdf"
    assert bot.api.texts(owner) == [steer.ACK_ATTACHED, "第一輪的答案", "看了附件"]


def test_six_digit_code_is_always_intercepted_first(make_bot, owner):
    caught = []

    def intercept(api, chat_id, user, text):
        if (text or "").strip().isdigit() and len(text.strip()) == 6:
            caught.append(text)
            return True
        return False
    g = Gate("好")
    bot, loop, ends = setup(make_bot, [g])
    bot.app.extras["synox_unlock_intercept"] = intercept
    bot.say(owner, "記一筆")
    assert g.entered.wait(5)
    bot.say(owner, "123456")
    ctx = turns_of(bot.app).get(owner)
    assert len(ctx.inbox) == 0 and loop._lanes.waiting(owner) == []
    g.release.set()
    done(bot)
    assert caught == ["123456"] and len(loop.adapter.calls) == 1
    assert all("123456" not in (m.content or "") for call in loop.adapter.calls for m in call[0])
    assert bot.api.texts(owner) == ["好"] and mem(loop, owner) == [("user", "記一筆"), ("assistant", "好")]


# ── 收到的表示 ───────────────────────────────────────────────────────

class Tg(FakeChannel):
    channel_name = "telegram"

    def __init__(self, react_ok=True):
        super().__init__()
        self.posts = []
        self.react_ok = react_ok

    def post(self, method, data, **kw):
        self.posts.append((method, dict(data)))
        if method == "setMessageReaction":
            return {"ok": self.react_ok}
        if method == "sendMessage":
            return self.send_message(data["chat_id"], data["text"])
        return {"ok": False}


def tg_say(bot, api, owner, text, mid):
    update = text_update(owner, text)
    update["message"]["message_id"] = mid
    return bot.app.telegram.dispatch(api, update)


def test_telegram_reaction_and_no_extra_message(make_bot, owner):
    g = Gate(ADD)
    bot, loop, ends = setup(make_bot, [g, "第二步"])
    api = Tg()
    tg_say(bot, api, owner, "幫我想", 41)
    assert g.entered.wait(5)
    tg_say(bot, api, owner, "簡短一點", 42)
    assert steer.inbound_message_id() is None                            # dispatch 完就清
    g.release.set()
    done(bot)
    assert ("setMessageReaction", {"chat_id": owner, "message_id": 42,
                                   "reaction": json.dumps([{"type": "emoji", "emoji": "👀"}])}) in api.posts
    assert api.texts(owner) == ["第二步"]


def test_reaction_failed_falls_back_to_one_silent_note(make_bot, owner):
    g = Gate(ADD)
    bot, loop, ends = setup(make_bot, [g, "第二步"])
    api = Tg(react_ok=False)
    tg_say(bot, api, owner, "幫我想", 41)
    assert g.entered.wait(5)
    tg_say(bot, api, owner, "簡短一點", 42)
    tg_say(bot, api, owner, "用中文", 43)
    g.release.set()
    done(bot)
    notes = [d for m, d in api.posts if m == "sendMessage"]
    assert notes == [{"chat_id": owner, "text": steer.ACK_FIRST, "disable_notification": True}]
    assert api.texts(owner) == [steer.ACK_MORE.format(n=2), "第二步"]


def test_steer_ack_off_sends_nothing(make_bot, owner):
    g = Gate(ADD)
    bot, loop, ends = setup(make_bot, [g, "第二步"], agent={"steer_ack": "off"})
    api = Tg()
    tg_say(bot, api, owner, "幫我想", 41)
    assert g.entered.wait(5)
    tg_say(bot, api, owner, "簡短一點", 42)
    g.release.set()
    done(bot)
    assert api.posts == [] and api.texts(owner) == ["第二步"]


# ── 停 ──────────────────────────────────────────────────────────────

def test_stop_while_the_model_is_thinking(make_bot, owner):
    g = Gate(ADD)
    bot, loop, ends = setup(make_bot, [g, "新的一輪"])
    bot.say(owner, "記一筆咖啡")
    assert g.entered.wait(5)
    bot.say(owner, "/ai_stop")
    ack = ack_message(bot)
    assert bot.api.buttons_of(ack.message_id) == [stop.STOP_PREFIX + turns_of(bot.app).get(owner).turn_id]
    g.release.set()
    done(bot)
    assert ack.current == "⏹ 停了（還沒做任何動作）" and ack.reply_markup == {"inline_keyboard": []}
    assert len(loop.adapter.calls) == 1 and ends.ledgers == [[]]          # 模型回的呼叫沒有執行
    assert ends.ends == [kernel.EXIT_CANCELLED]
    assert mem(loop, owner) == [("user", "記一筆咖啡"), ("assistant", "（使用者叫停了這一輪；還沒做任何動作）")]
    bot.talk(owner, "嗨")                                                 # 停了之後的下一句是正常的新一輪
    assert bot.api.last(owner) == "新的一輪" and mem(loop, owner)[-2:] == [("user", "嗨"), ("assistant", "新的一輪")]


def test_stop_after_a_tool_lists_what_was_done(make_bot, owner):
    g = Gate("不該送出")
    bot, loop, ends = setup(make_bot, [{"tool": "note__add", "args": {"text": SECRET}}, g])
    bot.say(owner, "記一筆")
    assert g.entered.wait(5)
    bot.say(owner, "/ai_stop")
    g.release.set()
    done(bot)
    name = stop.feature_name(bot.app, "note__add")
    text = ack_message(bot).current
    assert text == f"⏹ 停了（已經做了：{name} ✓×1）" and name != stop.FEATURE_UNKNOWN
    for leak in ("note__add", SECRET, ends.ids[0], "不該送出"):
        assert leak not in "\n".join(bot.api.texts(owner))
    assert ends.ends == [kernel.EXIT_CANCELLED]


@pytest.mark.parametrize("how", ["command", "phrase", "button"])
def test_three_ways_to_stop_are_the_same(make_bot, owner, how):
    g = Gate(ADD)
    bot, loop, ends = setup(make_bot, [g])
    bot.say(owner, "記一筆咖啡")
    assert g.entered.wait(5)
    if how == "command":
        bot.say(owner, "/ai_stop")
    elif how == "phrase":
        bot.say(owner, "算了")
    else:
        bot.press(owner, stop.STOP_PREFIX + turns_of(bot.app).get(owner).turn_id)
    g.release.set()
    done(bot)
    assert ack_message(bot).current == "⏹ 停了（還沒做任何動作）" and ends.ends == [kernel.EXIT_CANCELLED]


def test_phrase_must_be_the_whole_sentence(make_bot, owner):
    assert steer.is_stop(" 算了。", stop.DEFAULT_PHRASES) and steer.is_stop("STOP!", stop.DEFAULT_PHRASES)
    assert not steer.is_stop("算了吧我自己來", stop.DEFAULT_PHRASES) and not steer.is_stop("停一下再說", stop.DEFAULT_PHRASES)
    g = Gate(ADD)
    bot, loop, ends = setup(make_bot, [g, "知道了", "好"])
    bot.say(owner, "幫我查")
    assert g.entered.wait(5)
    bot.say(owner, "算了吧我自己來")                                     # 是補充，不是停
    g.release.set()
    done(bot)
    assert ends.ends == [kernel.EXIT_ANSWERED] and "算了吧我自己來" in mem(loop, owner)[0][1]
    bot.talk(owner, "算了")                                               # 沒有輪在跑：照常交給 AI（可能在回答它的問題）
    assert loop.adapter.calls[-1][0][-1].content == "算了"


def test_stop_also_cancels_what_was_queued(make_bot, owner):
    g = Gate("不該送出")
    bot, loop, ends = setup(make_bot, [g, "不該跑"])
    user = bot.app.users.get_or_create(owner)
    bot.say(owner, "整理一下")
    assert g.entered.wait(5)
    bot.say(owner, "__MEDIA__:document:f:報表.pdf")                       # 有附件：排隊
    loop.after_card(bot.api, owner, user, CardOutcome("/note_clear", True, ok=True, result="清了", tool="note__clear"))
    assert len(loop._lanes.waiting(owner)) == 2
    bot.say(owner, "/ai_stop")
    assert loop._lanes.waiting(owner) == []
    g.release.set()
    done(bot)
    assert len(loop.adapter.calls) == 1 and ends.starts == ["user"]      # 排著的兩個都沒叫 AI
    assert ack_message(bot).current == ("⏹ 停了（還沒做任何動作）"
                                        "\n排著還沒做的 1 則也一起取消了：「（附件：報表.pdf）」（要做請再說一次）")
    assert "不該跑" not in bot.api.texts(owner)
    assert ("user", "（附件：報表.pdf）") in mem(loop, owner)
    pairs = mem(loop, owner)
    assert pairs[pairs.index(("user", "（附件：報表.pdf）")) + 1] == ("assistant", stop.MEMORY_DROPPED)


def test_stop_with_nothing_running(make_bot, owner):
    bot, loop, ends = setup(make_bot, ["好"])
    bot.say(owner, "/ai_stop")
    assert bot.api.last(owner) == stop.NOTHING and loop.adapter.calls == []


def test_buttons_owner_ended_forged_and_not_for_ai_or_schedules(make_bot, owner):
    g = Gate("好")
    bot, loop, ends = setup(make_bot, [g])
    user = bot.app.users.get_or_create(owner)
    bot.say(owner, "幫我想")
    assert g.entered.wait(5)
    ctx = turns_of(bot.app).get(owner)
    other = bot.app.users.get_or_create(424242)
    cb = SimpleNamespace(cq_id="cq", data=stop.STOP_PREFIX + ctx.turn_id, clicker_id=424242, chat_id=owner,
                         message_id=1)
    from synox.agent.approve import NOT_YOURS
    assert stop.request(loop, bot.api, owner, other, source="button", turn_id=ctx.turn_id, cb=cb) == NOT_YOURS
    assert bot.api.answers[-1] == NOT_YOURS and not ctx.cancel.requested and bot.api.sent == []
    g.release.set()
    done(bot)
    bot.press(owner, stop.STOP_PREFIX + ctx.turn_id)                     # 這一輪已經結束了
    assert bot.api.answers[-1] == stop.ENDED
    bot.press(owner, stop.STOP_PREFIX + "deadbeef")                      # 偽造的
    assert bot.api.answers[-1] == stop.ENDED
    node = bot.app.registry.node("agent.ai_stop")
    assert not bot.app.registry.authorize(user, node, SCHEDULE, owner).allowed
    assert loop_mod.ai_decision(bot.app, user, node) is None
    assert all(t.name != "agent__ai_stop" for t in loop.tools_for(user, owner))


# ── 強制停 ───────────────────────────────────────────────────────────

def test_force_stop_kills_the_model_call(make_bot, owner):
    started, killed = threading.Event(), threading.Event()

    def killable(messages, tools):
        flag = ABORT.get()
        assert flag is not None                                          # _send 把這一輪的取消旗標交給 adapter
        flag.on_force(killed.set)
        started.set()
        assert killed.wait(10)
        raise LLMError("（已強制停）", kind=ABORTED)
    bot, loop, ends = setup(make_bot, [killable])
    bot.say(owner, "做一件很久的事")
    assert started.wait(5)
    bot.say(owner, "/ai_stop")
    bot.say(owner, "停")                                                 # 已經要求過：強制
    done(bot)
    assert stop.FORCE_KILLED in bot.api.texts(owner)
    assert ack_message(bot).current == "⏹ 已強制停（還沒做任何動作）" and ends.ends == [kernel.EXIT_FORCED]
    assert mem(loop, owner)[-1] == ("assistant", "（使用者強制停了這一輪；還沒做任何動作）")


def test_force_stop_on_a_source_that_cannot_be_cut(make_bot, owner):
    g = Gate(ADD)
    bot, loop, ends = setup(make_bot, [g, "不該到這裡"])
    bot.say(owner, "記一筆")
    assert g.entered.wait(5)
    bot.say(owner, "/ai_stop")
    bot.say(owner, "/ai_stop")
    assert bot.api.last(owner) == stop.FORCE_WAIT_MODEL
    g.release.set()
    done(bot)
    assert ends.ledgers == [[]] and ends.ends == [kernel.EXIT_FORCED] and len(loop.adapter.calls) == 1


def test_force_stop_never_cuts_a_running_tool(make_bot, owner):
    bot, loop, ends = setup(make_bot, [ADD, "不該到這裡"])
    entered, release, seen = slow_tools(loop)
    bot.say(owner, "記一筆")
    assert entered.wait(5)
    bot.say(owner, "/ai_stop")
    bot.say(owner, "/ai_stop")
    assert bot.api.last(owner) == stop.FORCE_WAIT_TOOL
    release.set()
    done(bot)
    assert ends.ledgers == [["note__add"]] and ends.ends == [kernel.EXIT_FORCED] and len(loop.adapter.calls) == 1
    name = stop.feature_name(bot.app, "note__add")
    assert ack_message(bot).current == f"⏹ 已強制停（已經做了：{name} ✓×1）"


class FakeProc:
    pid = 4321

    def __init__(self):
        self.returncode = None
        self.finished = threading.Event()
        self.inputs = []

    def communicate(self, input=None, timeout=None):
        self.inputs.append(input)
        assert self.finished.wait(10)
        return "", ""

    def poll(self):
        return self.returncode


def test_claude_code_force_kills_the_process_tree(tmp_path):
    proc = FakeProc()
    calls, killed, errors = [], [], []

    def killer(p):
        killed.append(p.pid)
        p.returncode = -9
        p.finished.set()
    adapter = claude_code.ClaudeCodeAdapter(which=lambda: "claude", workdir=str(tmp_path / "w"), killer=killer,
                                            popen=lambda argv, **kw: calls.append((argv, kw)) or proc)
    flag = CancelFlag()

    def run():
        token = ABORT.set(flag)
        try:
            adapter.chat([Message(USER, "嗨")])
        except LLMError as e:
            errors.append(e)
        finally:
            ABORT.reset(token)
    t = threading.Thread(target=run)
    t.start()
    for _ in range(200):
        if proc.inputs:
            break
        t.join(0.02)
    assert flag.killable
    flag.request("user")
    flag.request("user", force=True)
    t.join(5)
    assert killed == [4321] and errors and errors[0].kind == ABORTED
    argv, kw = calls[0]
    assert argv == adapter.argv("claude") and kw["stdin"] is not None and not flag.killable


def test_claude_code_without_abort_uses_the_old_runner(tmp_path):
    seen = []

    def runner(argv, **kw):
        seen.append((argv, kw))
        return SimpleNamespace(returncode=0, stdout=json.dumps({"result": "好", "usage": {}}), stderr="")

    def popen(*a, **k):
        raise AssertionError("沒有強制停的時候不該走 Popen")
    adapter = claude_code.ClaudeCodeAdapter(which=lambda: "claude", runner=runner, popen=popen)
    assert adapter.chat([Message(USER, "嗨")]).text == "好"
    assert seen[0][0] == adapter.argv("claude") and seen[0][1]["input"].endswith("［助理］")


def test_kill_tree_kills_the_whole_tree(monkeypatch):
    import os
    ran = []
    proc = SimpleNamespace(pid=77, poll=lambda: None)
    if os.name == "nt":
        monkeypatch.setattr(claude_code.subprocess, "run", lambda argv, **kw: ran.append(argv))
        claude_code.kill_tree(proc)
        assert ran == [["taskkill", "/PID", "77", "/T", "/F"]]
    else:
        monkeypatch.setattr(claude_code.os, "killpg", lambda pid, sig: ran.append((pid, sig)))
        claude_code.kill_tree(proc)
        assert ran and ran[0][0] == 77
    ran.clear()
    claude_code.kill_tree(SimpleNamespace(pid=78, poll=lambda: 0))      # 已經結束的：什麼都不做
    assert ran == []


# ── 頻道 AI、設定、入口 ──────────────────────────────────────────────

def test_room_agent_never_steers(tmp_path):
    from synox.llm.fake import FakeAdapter
    from test_discord_room_ai import ai_app
    app, http, room = ai_app(tmp_path, FakeAdapter(["大家好"]))
    assert room.agent.steering is False and room.agent._lanes is None
    assert all(h.name != "steer" for h in room.agent.hooks)


def test_config_steering_keys():
    out, problems = parse_agent({"steering": False, "stop_phrases": ["夠了"], "steer_ack": "reply"})
    assert out["steering"] is False and out["stop_phrases"] == ["夠了"] and out["steer_ack"] == "reply"
    assert problems == []
    out, problems = parse_agent({"steering": "yes", "stop_phrases": "停", "steer_ack": "loud"})
    assert not {"steering", "stop_phrases", "steer_ack"} & set(out) and len(problems) == 3
    assert "steering" not in parse_agent(None)[0]                       # 沒寫＝用的地方套預設（開）
    assert steer.enabled({"trace": True}) and not steer.enabled({}) and not steer.enabled({"steering": False})


def test_custom_stop_phrases(make_bot, owner):
    g = Gate(ADD)
    bot, loop, ends = setup(make_bot, [g], agent={"stop_phrases": ["夠了"]})
    bot.say(owner, "記一筆")
    assert g.entered.wait(5)
    bot.say(owner, "夠了")
    g.release.set()
    done(bot)
    assert ends.ends == [kernel.EXIT_CANCELLED]


def test_message_id_entry_passes_through():
    seen = []

    class Inner:
        dispatcher = "d"

        def dispatch(self, api, update, via="typed"):
            seen.append((steer.inbound_message_id(), steer.inbound_chat_ref(), via))
            return "route"
    entry = steer.MessageIdEntry(Inner())
    assert entry.dispatch(None, {"message": {"message_id": 5, "chat": {"id": 9}}}, "typed") == "route"
    assert entry.dispatch(None, {"callback_query": {}}) == "route"
    assert seen == [(5, 9, "typed"), (None, None, "typed")] and steer.inbound_message_id() is None
    assert entry.dispatcher == "d"


# ── 審核後的修正（M1、S1、S2、S3、S5、N1）────────────────────────────────

def test_stop_landing_after_the_last_checkpoint_still_reports_and_remembers(make_bot, owner):
    """M1：叫停落在「出口已經是 answered、還沒收尾」之間：排掉的與收件匣剩下的照實列出、記進記憶，「⏹ 收到」改成剛好做完、按鈕拿掉，
    剩下的補充不排成下一輪。"""
    g = Gate("答案")
    bot, loop, ends = setup(make_bot, [g, "不該跑"])
    bot.say(owner, "整理一下")
    assert g.entered.wait(5)
    bot.say(owner, "__MEDIA__:document:f:報表.pdf")                       # 排隊
    bot.say(owner, "順便記茶")                                           # 進收件匣（這一步是最後一步：接不進去）
    real = loop._close_turn
    fired = []

    def close(ctx, user=None):
        if ctx.exit == kernel.EXIT_ANSWERED and not fired:
            fired.append(stop.request(loop, bot.api, owner, bot.app.users.get_or_create(owner), source="command"))
        return real(ctx, user)
    loop._close_turn = close
    g.release.set()
    done(bot)
    assert fired == [stop.STOP_ACK] and ends.ends == [kernel.EXIT_ANSWERED] and ends.starts == ["user"]
    ack = ack_message(bot)
    assert ack.current == ("⏹ 這一輪剛好已經做完（還沒做任何動作）"
                           "\n排著還沒做的 2 則也一起取消了：「（附件：報表.pdf）」、「順便記茶」（要做請再說一次）")
    assert ack.reply_markup == {"inline_keyboard": []} and len(loop.adapter.calls) == 1
    assert "答案" in bot.api.texts(owner) and "不該跑" not in bot.api.texts(owner)
    pairs = mem(loop, owner)
    for said in ("順便記茶", "（附件：報表.pdf）"):
        assert pairs[pairs.index(("user", said)) + 1] == ("assistant", stop.MEMORY_DROPPED)


def test_stop_after_the_turn_started_closing_only_cancels_the_queue(make_bot, owner):
    g = Gate("答案")
    bot, loop, ends = setup(make_bot, [g, "不該跑"])
    user = bot.app.users.get_or_create(owner)
    bot.say(owner, "整理一下")
    assert g.entered.wait(5)
    bot.say(owner, "__MEDIA__:document:f:報表.pdf")
    ctx = turns_of(bot.app).get(owner)
    with ctx.closing:
        ctx.closed = True                                                # 收尾已經開始
    out = stop.request(loop, bot.api, owner, user, source="command")
    assert out.startswith("⏹ 好，排著的 1 則取消了") and not ctx.cancel.requested
    g.release.set()
    done(bot)
    assert "不該跑" not in bot.api.texts(owner) and ends.starts == ["user"]


def test_failed_thread_start_releases_the_reserved_place(make_bot, owner):
    """S1：佔了位卻開不了執行緒：放掉那張票，下一句照常處理（不會整段對話卡死）。"""
    bot, loop, ends = setup(make_bot, ["好"])
    real = bot.app.tasks.run
    calls = []

    def broken(fn, name="task"):
        calls.append(name)
        raise RuntimeError("開不了執行緒")
    bot.app.tasks.run = broken
    with pytest.raises(RuntimeError):
        bot.say(owner, "第一句")
    assert calls and loop._lanes.waiting(owner) == []
    bot.app.tasks.run = real
    bot.talk(owner, "第二句")
    assert bot.api.last(owner) == "好"


def test_error_before_the_slot_releases_the_ticket(make_bot, owner, monkeypatch):
    bot, loop, ends = setup(make_bot, ["好"])
    user = bot.app.users.get_or_create(owner)
    ticket = loop.reserve(bot.api, owner, user, "第一句")

    def boom(*a, **k):
        raise ValueError("壞了")
    monkeypatch.setattr(loop, "_lane_said", boom)
    with pytest.raises(ValueError):
        loop.run_turn(bot.api, owner, user, "第一句", ticket=ticket)
    assert loop._lanes.waiting(owner) == [] and ticket.cancelled
    monkeypatch.undo()
    loop.run_turn(bot.api, owner, user, "第二句")
    assert bot.api.last(owner) == "好"


def test_unclaimed_head_ticket_is_dropped_after_a_while():
    lane = lanes.TurnLane()
    ghost = lane.enqueue("k", lanes.LANE_USER, user_id=1, label="ghost")
    ghost.created -= lanes.UNCLAIMED_MAX + 1                             # 很久以前佔的位、一直沒有執行緒來拿
    ran = []

    def run():
        with lane.slot("k", lanes.LANE_USER, user_id=1) as ok:
            ran.append(ok)
    t = threading.Thread(target=run)
    t.start()
    t.join(3)
    assert ran == [True] and ghost.cancelled == "unclaimed" and not lane.busy("k")


def test_scheduled_ai_command_is_never_an_addition_or_a_stop(make_bot, owner):
    """S2：排程到點跑的 /ai 不能當使用者的途中補充、也不能用停用詞停掉人的輪：照順序排隊。"""
    from synox.guard import origin
    g = Gate("人的答案")
    bot, loop, ends = setup(make_bot, [g, "排程那一輪", "第二個排程"])
    bot.say(owner, "幫我想")
    assert g.entered.wait(5)
    with origin.using(origin.Origin("schedule", owner)):
        bot.say(owner, "/ai 每天的提醒")
        bot.say(owner, "/ai 停")
    ctx = turns_of(bot.app).get(owner)
    assert len(ctx.inbox) == 0 and not ctx.cancel.requested and len(loop._lanes.waiting(owner)) == 2
    g.release.set()
    done(bot)
    assert ends.ends == [kernel.EXIT_ANSWERED] * 3
    assert bot.api.texts(owner) == ["人的答案", "排程那一輪", "第二個排程"]


def test_ai_command_with_six_digits_goes_to_the_code_intercept(make_bot, owner):
    """S5：/ai <6 位數> 跟私訊打字一樣先給驗證碼攔截（輪在跑、沒在跑都一樣），不經 AI。"""
    caught = []

    def intercept(api, chat_id, user, text):
        if (text or "").strip().isdigit() and len(text.strip()) == 6:
            caught.append(text)
            return True
        return False
    g = Gate("好")
    bot, loop, ends = setup(make_bot, [g])
    bot.app.extras["synox_unlock_intercept"] = intercept
    bot.say(owner, "/ai 123456")
    assert caught == ["123456"] and loop.adapter.calls == []
    bot.say(owner, "幫我想")
    assert g.entered.wait(5)
    bot.say(owner, "/ai 654321")
    g.release.set()
    done(bot)
    assert caught == ["123456", "654321"]
    assert all(c not in (m.content or "") for c in caught for call in loop.adapter.calls for m in call[0])


def test_force_stop_does_not_block_the_receiving_thread(make_bot, owner):
    """S3：強制停的殺程序（taskkill 最多幾秒）在背景做：叫停的那一句馬上回。"""
    started, killed, slow = threading.Event(), threading.Event(), threading.Event()

    def killable(messages, tools):
        def kill():
            assert slow.wait(10)                                         # 很慢的殺程序
            killed.set()
        ABORT.get().on_force(kill)
        started.set()
        assert killed.wait(10)
        raise LLMError("（已強制停）", kind=ABORTED)
    bot, loop, ends = setup(make_bot, [killable])
    bot.say(owner, "做一件很久的事")
    assert started.wait(5)
    bot.say(owner, "/ai_stop")
    bot.say(owner, "/ai_stop")                                           # 殺程序還卡著，這一句照樣馬上回
    assert stop.FORCE_KILLED in bot.api.texts(owner) and not killed.is_set()
    slow.set()
    done(bot)
    assert ends.ends == [kernel.EXIT_FORCED]


def test_button_for_a_room_turn_says_ended(make_bot, owner):
    """N1：按鈕的 turn id 對到頻道 AI 的輪：當作已經結束（頻道 AI 不能停）。"""
    bot, loop, ends = setup(make_bot, ["好"])
    user = bot.app.users.get_or_create(owner)
    room = kernel.TurnContext(turn_id=kernel.new_turn_id(), key=-77, chat_id=-77, user_id=owner,
                              kind=kernel.TURN_ROOM, limits=kernel.TurnLimits(6), api=bot.api, trace=None)
    turns_of(bot.app).begin(room)
    try:
        cb = SimpleNamespace(cq_id="cq", data=stop.STOP_PREFIX + room.turn_id, clicker_id=owner, chat_id=owner,
                             message_id=1)
        assert stop.request(loop, bot.api, owner, user, source="button", turn_id=room.turn_id, cb=cb) == stop.ENDED
        assert not room.cancel.requested and bot.api.answers[-1] == stop.ENDED
    finally:
        turns_of(bot.app).end(room)
