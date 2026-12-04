"""一輪的核心（ADR 0048，agent/kernel.py）：掛點的次數與順序、出口代號、hook 出錯不影響這一輪、進行中的輪的登記表、
子輪的限制切分與取消連動、loop 沒拿到 agent 設定就不寫檔。全部假資料、FakeAdapter 劇本。"""

import logging
import os
import threading

import pytest

from isdtelekit.testing import FakeChannel

from synox.agent import kernel
from synox.agent.kernel import ActiveTurns, CancelFlag, TurnContext, TurnHook, TurnInbox, TurnLimits, turns_of
from synox.agent.loop import AgentLoop
from synox.agent.wake import CardOutcome
from synox.llm.base import LLMError, Reply
from synox.llm.fake import FakeAdapter

pytestmark = pytest.mark.usefixtures("no_sockets")


@pytest.fixture
def logs_on():
    """別的測試（評測腳本）可能留下 logging.disable(…)：這裡先打開、測完還原（跟 test_web_report 一樣）。"""
    before = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    yield
    logging.disable(before)


class Recorder(TurnHook):
    """記下每個掛點（名字＋幾個重點），以及結束時的出口。"""
    name = "recorder"
    order = 50

    def __init__(self, app=None):
        self.app = app
        self.events = []
        self.ends = []
        self.live = []                    # 輪中從登記表看到的自己

    def on_turn_start(self, ctx, info):
        self.events.append("on_turn_start")
        if self.app is not None:
            self.live.append(turns_of(self.app).get(ctx.key) is ctx)

    def before_model(self, ctx, messages, purpose):
        self.events.append(f"before_model:{purpose}")

    def after_model(self, ctx, info):
        self.events.append("after_model")

    def before_tool(self, ctx, call, step):
        self.events.append(f"before_tool:{call.name}")

    def after_tool(self, ctx, info):
        self.events.append(f"after_tool:{info.tool}:{info.outcome}")

    def on_turn_end(self, ctx):
        self.events.append("on_turn_end")
        self.ends.append((ctx.exit, ctx.exit_detail))


class Broken(TurnHook):
    name = "broken"
    order = 5

    def _boom(self, *a, **k):
        raise RuntimeError("hook 壞了")
    on_turn_start = before_model = after_model = before_tool = after_tool = on_turn_end = _boom


def _setup(make_bot, owner, script=None, *, adapter=None, llm=None, raw=None):
    bot = make_bot(script, adapter=adapter, llm=llm, raw=raw)
    loop = bot.app.extras["synox_agent"]
    rec = Recorder(bot.app)
    loop.add_hook(rec)
    return bot, loop, rec, bot.app.users.get_or_create(owner)


def _count(events, name):
    return sum(1 for e in events if e.startswith(name))


# ── 掛點的次數與順序 ─────────────────────────────────────────────────

def test_two_tools_hook_order(make_bot, owner):
    bot, loop, rec, user = _setup(make_bot, owner, [{"tool": "note__add", "args": {"text": "一"}},
                                                    {"tool": "note__add", "args": {"text": "二"}}, "記好了"])
    loop.run_turn(bot.api, owner, user, "記兩筆")
    assert rec.events == ["on_turn_start",
                          "before_model:step", "after_model", "before_tool:note__add", "after_tool:note__add:ok",
                          "before_model:step", "after_model", "before_tool:note__add", "after_tool:note__add:ok",
                          "before_model:step", "after_model", "on_turn_end"]
    assert rec.ends == [(kernel.EXIT_ANSWERED, "")]
    assert rec.live == [True]


def test_gate_retry_calls_before_model_once_more(make_bot, owner):
    bot, loop, rec, user = _setup(make_bot, owner, ["已記下買牛奶", {"tool": "note__add", "args": {"text": "買牛奶"}},
                                                    "記好了"], llm={"kind": "fake", "completion_guard": "on"})
    loop.run_turn(bot.api, owner, user, "記買牛奶")
    assert _count(rec.events, "before_model") == 3 and _count(rec.events, "before_tool") == 1
    assert rec.events.count("on_turn_start") == 1 and rec.events.count("on_turn_end") == 1


def test_summary_is_its_own_purpose(make_bot, owner):
    bot, loop, rec, user = _setup(make_bot, owner, [{"tool": "note__add", "args": {"text": "一"}}, "做到一半"],
                                  llm={"kind": "fake", "max_steps": 1, "summarize_on_limit": "on"})
    loop.run_turn(bot.api, owner, user, "記兩筆")
    assert "before_model:summary" in rec.events
    assert rec.ends == [(kernel.EXIT_OUT_OF_STEPS, "summary")]


def test_crash_still_ends_the_turn_and_raises(make_bot, owner):
    bot, loop, rec, user = _setup(make_bot, owner, [{"tool": "note__add", "args": {"text": "一"}}])

    def broken(*_a, **_k):
        raise RuntimeError("不是工具本身的錯")
    loop.call_tool = broken
    with pytest.raises(RuntimeError):
        loop.run_turn(bot.api, owner, user, "記")
    assert rec.events[0] == "on_turn_start" and rec.events[-1] == "on_turn_end"
    assert rec.ends == [(kernel.EXIT_CRASH, "")]
    assert turns_of(bot.app).get(loop.memory_key(owner, user)) is None and loop._turn_ctx() is None


# ── 出口代號 ─────────────────────────────────────────────────────────

def _boom(error):
    def step(messages, tools):
        raise error
    return step


@pytest.mark.parametrize("script, llm, code, detail", [
    (["好"], None, kernel.EXIT_ANSWERED, ""),
    ([{"tool": "note__clear", "args": {}}], None, kernel.EXIT_CARDED, ""),
    ([{"tool": "system__cannot_do", "args": {"reason": "沒有"}}], None, kernel.EXIT_CANNOT_DO, ""),
    ([{"tool": "nope__x", "args": {}}] * 3, None, kernel.EXIT_REPEAT_FAIL, ""),
    ([{"tool": "note__add", "args": {"text": "一"}}], {"kind": "fake", "max_steps": 1}, kernel.EXIT_OUT_OF_STEPS,
     "fallback"),
    (["我來幫你查一下。"] * 3, {"kind": "fake", "completion_guard": "on"}, kernel.EXIT_CLAIM_NUDGED, "progress_only"),
    (["已記下"] * 3, {"kind": "fake", "completion_guard": "on"}, kernel.EXIT_CLAIM_BLOCKED, "claim_without_call"),
    ([_boom(LLMError("斷了"))], None, kernel.EXIT_LLM_ERROR, ""),
    ([_boom(ValueError("壞了"))], None, kernel.EXIT_ADAPTER_CRASH, "ValueError"),
])
def test_exit_codes(make_bot, owner, script, llm, code, detail):
    bot, loop, rec, user = _setup(make_bot, owner, script, llm=llm)
    loop.run_turn(bot.api, owner, user, "嗨")
    assert rec.ends == [(code, detail)]


def test_exit_codes_outside_the_main_loop(make_bot, owner):
    bot, loop, rec, user = _setup(make_bot, owner, ["〔沒事〕"])
    loop.wake_turn(bot.api, owner, user, CardOutcome("/note_clear", True, ok=True, result="清了", tool="note__clear"))
    assert rec.ends == [(kernel.EXIT_WAKE_QUIET, "")]
    from test_vision import part
    loop.run_turn(bot.api, owner, user, "看", images=[part()])           # 這個 AI 看不到圖
    assert rec.ends[-1] == (kernel.EXIT_VISION_NONE, "")

    class Spent:
        def exhausted(self, user):
            return True

        def exempt(self, user):
            return False
    loop.budget = Spent()
    loop.run_turn(bot.api, owner, user, "嗨")
    loop.wake_turn(bot.api, owner, user, CardOutcome("/note_clear", True, ok=True, result="清了", tool="note__clear"))
    assert rec.ends[-2:] == [(kernel.EXIT_BUDGET_BEFORE, "")] * 2
    assert rec.events.count("on_turn_start") == 1                       # 沒進到 _turn_body 的輪不叫 on_turn_start


def test_tool_outcomes(make_bot, owner):
    bot, loop, rec, user = _setup(make_bot, owner, [[{"tool": "nope__x", "args": {}},
                                                     {"tool": "note__add", "args": {"txt": "錯的欄位"}},
                                                     {"tool": "note__add", "args": {"text": "對的"}}], "好"])
    loop.run_turn(bot.api, owner, user, "記")
    assert [e for e in rec.events if e.startswith("after_tool")] == [
        "after_tool:nope__x:denied", "after_tool:note__add:gate4", "after_tool:note__add:ok"]


# ── hook 出錯不影響這一輪 ────────────────────────────────────────────

def _run_story(make_bot, owner, with_broken):
    bot = make_bot([{"tool": "note__add", "args": {"text": "買牛奶"}}, "記好了"],
                   raw={"agent": {"persist_memory": False}})  # 同一個資料夾 build 兩次：記憶存檔（ADR 0049）關掉，兩次都從空的記憶開始
    loop = bot.app.extras["synox_agent"]
    if with_broken:
        loop.add_hook(Broken())
    user = bot.app.users.get_or_create(owner)
    api = FakeChannel()
    loop.run_turn(api, owner, user, "記買牛奶")
    return [(m.chat_id, m.text, m.reply_markup) for m in api.sent], \
        [(m.role, m.content) for m in loop.history[owner]]


def test_broken_hook_changes_nothing(make_bot, owner, caplog, logs_on):
    plain = _run_story(make_bot, owner, False)
    with caplog.at_level(logging.ERROR):                                 # 別的測試可能調過 root 的層級
        with_broken = _run_story(make_bot, owner, True)
    assert with_broken == plain and plain[0]
    assert "[AGENT] hook broken.before_model failed (ignored)" in caplog.text


def test_add_hook_orders_and_replaces_by_name(make_bot):
    bot = make_bot(["好"])
    loop = bot.app.extras["synox_agent"]
    first, second = Recorder(), Recorder()
    loop.add_hook(first)
    loop.add_hook(Broken())
    loop.add_hook(second)                                                 # 同名換掉
    names = [h.name for h in loop.hooks]
    # steer（order 30）：agent.steering 預設開，插話的 hook（docs/adr/0051）；deferred（order 50）：agent.deferred 預設開（0053）
    assert names == ["broken", "trace", "steer", "deferred", "recorder"] and second in loop.hooks \
        and first not in loop.hooks


# ── 進行中的輪的登記表 ───────────────────────────────────────────────

def test_registered_during_the_turn_and_gone_after(make_bot, owner):
    bot, loop, rec, user = _setup(make_bot, owner, ["好"])
    loop.run_turn(bot.api, owner, user, "嗨")
    assert rec.live == [True]
    assert turns_of(bot.app).get(owner) is None and turns_of(bot.app).snapshot() == []


def test_two_web_threads_run_side_by_side(make_bot, owner):
    seen = []
    bot = make_bot()
    loop = bot.app.extras["synox_agent"]
    user = bot.app.users.get_or_create(owner)
    api_a, api_b = FakeChannel(), FakeChannel()
    api_a.thread, api_b.thread = "a", "b"

    def step_b(messages, tools):
        seen.append(sorted(str(c.key) for c in turns_of(bot.app).for_chat(owner)))
        return Reply(text="B 好")

    def step_a(messages, tools):
        t = threading.Thread(target=loop.run_turn, args=(api_b, owner, user, "B"))
        t.start()
        t.join(10)
        return Reply(text="A 好")
    loop.adapter.script = [step_a, step_b]
    loop.run_turn(api_a, owner, user, "A")
    assert seen == [sorted([str((owner, "thread:a")), str((owner, "thread:b"))])]
    assert api_a.last(owner) == "A 好" and api_b.last(owner) == "B 好"
    assert turns_of(bot.app).snapshot() == []


def _ctx(key="k", chat=1, parent=None):
    return TurnContext(turn_id=kernel.new_turn_id(), key=key, chat_id=chat, user_id=1, kind=kernel.TURN_USER,
                       limits=TurnLimits(6), api=None, trace=None, parent=parent)


def test_active_turns_unit(caplog, logs_on):
    reg = ActiveTurns()
    a = _ctx("k", 1)
    reg.begin(a)
    child = a.child(limits=TurnLimits(2))
    child.trace = None
    reg.begin(child)
    assert reg.get("k") is a and reg.by_id(child.turn_id) is child and reg.for_chat(1) == [a]
    b = _ctx("k", 1)
    with caplog.at_level(logging.WARNING):
        reg.begin(b)                                                     # 不該發生：記一行、新的蓋過去
    assert reg.get("k") is b and "still registered" in caplog.text
    reg.end(a)                                                           # 舊的收尾不動新的
    assert reg.get("k") is b and reg.by_id(a.turn_id) is None
    reg.end(child)
    reg.end(b)
    assert reg.snapshot() == [] and reg.get("k") is None


def test_turns_of_is_one_per_app(make_bot):
    bot = make_bot(["好"])
    assert turns_of(bot.app) is turns_of(bot.app) is bot.app.extras["synox_active_turns"]


# ── 限制、子輪、取消、收件匣 ─────────────────────────────────────────

def test_limits_slice():
    parent = TurnLimits(6)
    assert parent.slice(steps=3).steps == 3
    assert parent.slice(steps=10, used_steps=4).steps == 2
    # 剩 0＝子輪一開始就到上限：SPENT（-1），不是 0（0 是「不限」；docs/adr/0052 改的語意）
    assert parent.slice(steps=3, used_steps=6).steps == kernel.SPENT == -1
    assert parent.slice(steps=3, tokens=500, seconds=9.0).tokens == 500   # 父輪不限＝要的
    limited = TurnLimits(6, tokens=100, seconds=10.0)
    s = limited.slice(steps=2, tokens=50, seconds=30.0, used_tokens=30, elapsed=4.0)
    assert (s.steps, s.tokens, s.seconds) == (2, 50, 6.0)
    assert limited.slice(steps=2, tokens=200, used_tokens=30).tokens == 70
    assert limited.slice(steps=2, used_tokens=30).tokens == 70            # 要的不限＝父輪剩的


def test_limits_slice_spent_is_not_unlimited():
    """父輪的 token／秒數用完了：子輪那一項是 SPENT（已經用完），不會變成 0（不限）。"""
    limited = TurnLimits(6, tokens=100, seconds=10.0)
    s = limited.slice(steps=2, tokens=50, seconds=30.0, used_tokens=100, elapsed=12.0)
    assert (s.tokens, s.seconds) == (kernel.SPENT, kernel.SPENT)
    assert limited.slice(steps=2, used_tokens=150).tokens == kernel.SPENT          # 要的不限也一樣
    # 已經用完的再往下切：還是用完（孫輪）
    again = s.slice(steps=1, tokens=10, seconds=5.0)
    assert (again.tokens, again.seconds) == (kernel.SPENT, kernel.SPENT)
    # 不限的照舊不限
    free = TurnLimits(6).slice(steps=2)
    assert (free.tokens, free.seconds) == (0, 0.0)
    # over：0＝不限、SPENT＝到了、其他照用量
    assert not TurnLimits.over(0, 10 ** 9)
    assert TurnLimits.over(kernel.SPENT, 0)
    assert TurnLimits.over(5, 5) and not TurnLimits.over(5, 4)


def test_child_context_links_parent():
    parent = _ctx("k", 7)
    child = parent.child(limits=parent.limits.slice(steps=2))
    assert child.parent == parent.turn_id and child.depth == 1 and child.key == "k" and child.chat_id == 7
    assert child.turn_id != parent.turn_id and child.outbox is None and child.kind == kernel.TURN_SUB
    assert child.limits.steps == 2
    grandchild = child.child(limits=TurnLimits(1))
    assert grandchild.depth == 2 and grandchild.parent == child.turn_id
    assert grandchild.up is child and child.up is parent and parent.up is None
    assert not child.cancel.requested
    parent.cancel.request("使用者說停")
    assert child.cancel.requested and grandchild.cancel.requested and child.cancel.reason == "使用者說停"
    assert not child.cancel.forced
    other = _ctx()
    kid = other.child(limits=TurnLimits(1))
    kid.cancel.request(force=True)
    assert kid.cancel.forced and not other.cancel.requested               # 子輪停不會停父輪


def test_cancel_and_inbox_units():
    flag = CancelFlag()
    flag.request("一", force=False)
    flag.request("二", force=True)
    assert flag.requested and flag.forced and flag.reason == "一"
    box = TurnInbox()
    box.put("a")
    box.put("b")
    assert len(box) == 2 and box.take_all() == ["a", "b"] and len(box) == 0 and box.take_all() == []


def test_inbox_close_and_put_result():
    """ADR 0051 的補充：put 回 bool、close 原子地關上並拿走剩下的。"""
    box = TurnInbox()
    assert box.put("a") is True and box.put("b") is True
    assert box.close() == ["a", "b"] and box.closed
    assert box.put("c") is False and len(box) == 0 and box.close() == []


def test_cancel_force_actions_and_by():
    """ADR 0051 的補充：on_force、killable、by；強制停往子輪傳。"""
    flag = CancelFlag()
    fired = []
    undo = flag.on_force(lambda: fired.append("a"))
    gone = flag.on_force(lambda: fired.append("gone"))
    gone()                                                               # 取消登記的不叫
    assert flag.killable and fired == []
    flag.request("user", by=42)
    assert flag.requested and not flag.forced and fired == [] and flag.by == 42
    flag.request("user", force=True, by=7)
    assert flag.forced and fired == ["a"] and flag.by == 42              # 第一個要求的人
    flag.request("user", force=True)
    assert fired == ["a"]                                                # 只叫一次
    flag.on_force(lambda: fired.append("late"))                          # 已經強制了：當場叫
    assert fired == ["a", "late"]
    undo()
    assert not flag.killable

    parent, child = CancelFlag(), CancelFlag()
    child.link(parent)
    hits = []
    child.on_force(lambda: hits.append("child"))
    child.on_force(lambda: (_ for _ in ()).throw(RuntimeError("壞的動作")))   # 丟例外的不影響別的
    assert parent.killable                                               # 子輪登記的也算
    parent.request("user", force=True, by=3)
    assert hits == ["child"] and child.forced and child.by == 3


def test_context_has_the_later_fields(make_bot, owner):
    """ADR 0051／0052 的欄位：預設值；kernel 在一輪裡設 nonce、ledger_view、phase。"""
    ctx = _ctx()
    assert (ctx.phase, ctx.nonce, ctx.ledger_view(), ctx.dropped, ctx.steered, ctx.stop_ack, ctx.delegations) == \
        ("idle", "", [], [], [], None, 0)
    assert "skipped" in kernel.TOOL_OUTCOMES
    seen = {}

    class Peek(TurnHook):
        name = "peek"

        def before_model(self, ctx, messages, purpose):
            seen.setdefault("nonce", ctx.nonce)

        def after_tool(self, ctx, info):
            seen["ledger"] = [e.tool for e in ctx.ledger_view()]
            seen["phase"] = ctx.phase
    bot = make_bot([{"tool": "note__add", "args": {"text": "一"}}, "好"])
    loop = bot.app.extras["synox_agent"]
    loop.add_hook(Peek())
    loop.run_turn(bot.api, owner, bot.app.users.get_or_create(owner), "記")
    assert len(seen["nonce"]) >= 8 and seen["ledger"] == ["note__add"] and seen["phase"] == "idle"
    assert seen["nonce"] in loop.adapter.calls[0][0][0].content          # 跟這一輪的分隔符同一個


def test_finish_keeps_the_first(caplog, logs_on):
    ctx = _ctx()
    ctx.finish(kernel.EXIT_ANSWERED)
    with caplog.at_level(logging.WARNING):
        ctx.finish(kernel.EXIT_CARDED)
    assert ctx.exit == kernel.EXIT_ANSWERED and "finished twice" in caplog.text


# ── 沒拿到 agent 設定的 loop 不寫檔 ───────────────────────────────────

def test_loop_without_agent_settings_writes_no_trace(make_bot, owner):
    bot = make_bot()
    loop = AgentLoop(bot.app, FakeAdapter(["好"]))
    assert loop.agent == {}
    loop.run_turn(bot.api, owner, bot.app.users.get_or_create(owner), "嗨")
    assert bot.api.last(owner) == "好"
    assert not os.path.exists(bot.app.config.path("agent_trace"))


# ── 審查後的修正（插話／中斷那一批之前）─────────────────────────────────

def test_trace_end_failure_does_not_break_the_turn(make_bot, owner, caplog, logs_on):
    bot, loop, rec, user = _setup(make_bot, owner, ["好", "第二輪"])

    class BadTrace:
        enabled = False
        text = False

        def event(self, *a, **k):
            pass

        def note_reply(self, *a):
            pass

        def end(self, ctx):
            raise ValueError("寫不出來")
    import synox.agent.trace as trace_mod
    real = trace_mod.for_turn
    trace_mod.for_turn = lambda *a, **k: BadTrace()
    try:
        with caplog.at_level(logging.ERROR):
            loop.run_turn(bot.api, owner, user, "嗨")
    finally:
        trace_mod.for_turn = real
    assert bot.api.last(owner) == "好" and "[AGENT] trace turn.end failed (ignored)" in caplog.text
    assert turns_of(bot.app).snapshot() == [] and loop._turn_ctx() is None
    loop.run_turn(bot.api, owner, user, "再一次")
    assert bot.api.last(owner) == "第二輪"


def test_odd_model_and_tool_info_do_not_crash(make_bot, owner, monkeypatch):
    """組 ModelInfo／ToolInfo 出錯（怪的 usage、結果）只記 log：送出與記憶跟沒事時一樣。"""
    from synox.agent import loop as loop_mod

    def story(broken):
        bot, loop, rec, user = _setup(make_bot, owner, [{"tool": "note__add", "args": {"text": "一"}}, "記好了"],
                                      raw={"agent": {"persist_memory": False}})  # 同一個資料夾 build 兩次：記憶存檔（ADR 0049）關掉，兩次都從空的記憶開始
        if broken:
            def boom(*a, **k):
                raise TypeError("怪的值")
            monkeypatch.setattr(loop_mod, "ModelInfo", boom)
            monkeypatch.setattr(loop_mod, "ToolInfo", boom)
        loop.run_turn(bot.api, owner, user, "記")
        return bot.api.texts(owner), [(m.role, m.content) for m in loop.history[owner]], rec.ends
    plain = story(False)
    odd = story(True)
    assert odd == plain and plain[0] == ["記好了"] and plain[2] == [(kernel.EXIT_ANSWERED, "")]


def test_active_turns_keep_rooms_and_chats_apart():
    """私訊 loop 與頻道 AI 的鍵撞號也不會互相蓋掉（插話、停只找私訊那一區）。"""
    reg = ActiveTurns()
    dm = _ctx(key=-5, chat=-5)
    room = TurnContext(turn_id=kernel.new_turn_id(), key=-5, chat_id=-5, user_id=9, kind=kernel.TURN_ROOM,
                       limits=TurnLimits(6), api=None, trace=None)
    reg.begin(dm)
    reg.begin(room)
    assert reg.get(-5) is dm and reg.get(-5, scope=kernel.SCOPE_ROOM) is room
    reg.end(dm)
    assert reg.get(-5) is None and reg.get(-5, scope=kernel.SCOPE_ROOM) is room
    reg.end(room)
    assert reg.snapshot() == []


def test_open_and_close_turn_are_reentrant(make_bot, owner):
    bot = make_bot(["好"])
    loop = bot.app.extras["synox_agent"]
    user = bot.app.users.get_or_create(owner)
    outer = loop._open_turn(bot.api, owner, user, kernel.TURN_USER)
    api_b = FakeChannel()
    api_b.thread = "b"
    loop._ctx.thread = "b"
    inner = loop._open_turn(api_b, owner, user, kernel.TURN_WAKE)
    loop._ctx.thread = None
    assert loop._turn_ctx() is inner
    loop._close_turn(inner)
    assert loop._turn_ctx() is outer                                      # 還原開輪前的那一輪
    loop._close_turn(outer)
    assert loop._turn_ctx() is None and turns_of(bot.app).snapshot() == []


def test_child_force_actions_fire_once():
    parent, child = CancelFlag(), CancelFlag()
    child.link(parent)
    hits = []
    child.on_force(lambda: hits.append("kill"))
    parent.request("user", force=True)
    assert hits == ["kill"]
    child.request("user", force=True)                                     # 子輪自己再強制：不重跑
    assert hits == ["kill"]
    child.on_force(lambda: hits.append("late"))                           # 之後才登記的：當場叫一次
    assert hits == ["kill", "late"] and not child.killable


def test_force_registration_is_atomic():
    """強制停跟登記同時發生：每個動作剛好叫一次（不漏、不重複）。"""
    for _ in range(200):
        flag = CancelFlag()
        hits = []
        go = threading.Event()

        def register():
            go.wait()
            flag.on_force(lambda: hits.append(1))
        t = threading.Thread(target=register)
        t.start()
        go.set()
        flag.request("user", force=True)
        t.join(5)
        assert hits == [1]


def test_tracer_write_survives_unserializable_values(tmp_path, caplog, logs_on):
    from synox.agent import trace as trace_mod
    tracer = trace_mod.Tracer(str(tmp_path / "t"))
    loop_ref = []
    loop_ref.append(loop_ref)                                             # 循環參照：json.dumps 丟 ValueError
    with caplog.at_level(logging.WARNING):
        tracer.write({"turn": "t", "stage": "turn.error", "where": "body", "type": "X", "bad": loop_ref})
        tracer.write({"turn": "t", "stage": "turn.error", "where": "body", "type": "X", "bad": loop_ref})
    assert caplog.text.count("[AGENT] trace: could not write") == 1


def test_wake_prompt_is_never_written(make_bot, owner):
    import json as _json
    bot = make_bot(["〔沒事〕"], raw={"agent": {"trace_text": True}})
    loop = bot.app.extras["synox_agent"]
    loop.wake_turn(bot.api, owner, bot.app.users.get_or_create(owner),
                   CardOutcome("/note_clear", True, ok=True, result="清了祕密結果", tool="note__clear"))
    folder = bot.app.config.path("agent_trace")
    lines = [_json.loads(x) for n in os.listdir(folder) for x in open(os.path.join(folder, n), encoding="utf-8")]
    start = next(r for r in lines if r["stage"] == "turn.start")
    assert start["kind"] == "wake" and start["prompt"].startswith("〔不寫：") and "祕密結果" not in str(lines)
