"""工具呼叫之前寫的字不掉、停在核准卡那一輪先送 AI 已經寫的字（docs/adr/0054，agent.keep_text）。
全部假資料、FakeAdapter 劇本，不連網、不叫真的 AI。"""

import pytest

from isdtelekit.core.richtext import plain
from isdtelekit.testing import FakeChannel

from synox.agent import kernel as K
from synox.agent import said as said_mod
from synox.agent import tools as tools_mod
from synox.agent.capture import CaptureApi
from synox.llm.base import Reply, ToolCall

pytestmark = pytest.mark.usefixtures("no_sockets")

LONG = ("這兩題的答案：第一題是三十六，第二題是四十二；算法是先把兩個數加起來再乘二，"
        "第二題多了一步要先減掉六。我順便把兩個結果記進筆記。")
assert len(LONG) >= said_mod.MIN_EARLIER


class Rec(FakeChannel):
    def __init__(self):
        super().__init__()
        self.log = []

    def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.log.append((chat_id, plain(text), bool((reply_markup or {}).get("inline_keyboard"))))
        return super().send_message(chat_id, text, reply_markup=reply_markup, **kw)


def _setup(make_bot, owner, script, *, agent=None, llm=None):
    raw = {"agent": agent} if agent is not None else None
    bot = make_bot(script, raw=raw, llm=llm)
    loop = bot.app.extras["synox_agent"]
    return loop, Rec(), bot.app.users.get_or_create(owner)


def mem(loop, key):
    return [(m.role, m.content) for m in loop.history.get(key, [])]


def _with_text(text, *calls):
    return Reply(text=text, tool_calls=[ToolCall(name, args, id=f"c{i}") for i, (name, args) in enumerate(calls)])


def test_text_written_with_a_tool_call_goes_out_with_the_answer(make_bot, owner):
    loop, rec, user = _setup(make_bot, owner, [_with_text(LONG, ("note__add", {"text": "36、42"})), "記好了"])
    loop.run_turn(rec, owner, user, "算一下再記起來")
    assert rec.log == [(owner, LONG + "\n\n記好了", False)]
    assert mem(loop, owner) == [("user", "算一下再記起來"), ("assistant", LONG + "\n\n記好了")]


def test_short_narration_is_not_added(make_bot, owner):
    loop, rec, user = _setup(make_bot, owner, [_with_text("我查一下。", ("note__add", {"text": "x"})), "記好了"])
    loop.run_turn(rec, owner, user, "記 x")
    assert rec.log == [(owner, "記好了", False)]


def test_text_already_in_the_answer_is_not_repeated(make_bot, owner):
    loop, rec, user = _setup(make_bot, owner, [_with_text(LONG, ("note__add", {"text": "x"})), LONG + "\n記好了"])
    loop.run_turn(rec, owner, user, "記 x")
    assert rec.log == [(owner, LONG + "\n記好了", False)]


def test_text_before_a_card_is_sent_before_the_card(make_bot, owner):
    loop, rec, user = _setup(make_bot, owner, [_with_text("我來清掉", ("note__clear", {}),
                                                          ("note__add", {"text": "不該跑"})), "不該到這裡"])
    loop.run_turn(rec, owner, user, "清空筆記")
    assert [(c, b) for c, _t, b in rec.log] == [(owner, False), (owner, True)]
    assert rec.log[0][1] == "我來清掉" and "AI 想執行：/note_clear" in rec.log[1][1]
    assert mem(loop, owner) == [("user", "清空筆記"), ("assistant", "我來清掉\n" + loop.carded_note("note__clear"))]
    assert [e.tool for e in loop.last_ledger()] == ["note__clear"]


def test_earlier_steps_and_the_card_step_are_one_message(make_bot, owner):
    script = [_with_text(LONG, ("note__add", {"text": "36、42"})), _with_text("接著清掉舊的", ("note__clear", {}))]
    loop, rec, user = _setup(make_bot, owner, script)
    loop.run_turn(rec, owner, user, "記起來再清掉舊的")
    assert rec.log[0] == (owner, LONG + "\n\n接著清掉舊的", False) and rec.log[1][2] is True
    assert len(rec.log) == 2


def test_cannot_do_keeps_the_text_of_that_step(make_bot, owner):
    loop, rec, user = _setup(make_bot, owner, [_with_text("寄信這件事我這裡沒有工具可以做。",
                                                          (tools_mod.CANNOT_DO, {"reason": "沒有寄信的工具"}))])
    loop.run_turn(rec, owner, user, "寄信")
    assert rec.log == [(owner, "寄信這件事我這裡沒有工具可以做。\n\n做不到：沒有寄信的工具", False)]


def test_a_claim_in_earlier_text_still_goes_through_the_gate(make_bot, owner):
    lie = "已經幫你把買牛奶記下來了，" + "另外也幫你看了一下這週其他要買的東西，沒有別的要補。" * 2
    loop, rec, user = _setup(make_bot, owner, [_with_text(lie, ("nope__x", {})), "抱歉，剛剛那個工具不存在。"],
                             llm={"kind": "fake", "completion_guard": "on"})
    loop.run_turn(rec, owner, user, "記買牛奶")
    assert rec.log == [(owner, "抱歉，剛剛那個工具不存在。", False)]                 # 沒有證據的宣稱不送


def test_off_is_exactly_the_old_behaviour(make_bot, owner):
    loop, rec, user = _setup(make_bot, owner, [_with_text("我來清掉", ("note__clear", {}))], agent={"keep_text": False})
    loop.run_turn(rec, owner, user, "清空筆記")
    assert len(rec.log) == 1 and rec.log[0][2] is True
    assert mem(loop, owner)[-1] == ("assistant", loop.carded_note("note__clear"))
    loop2, rec2, user2 = _setup(make_bot, owner, [_with_text(LONG, ("note__add", {"text": "x"})), "記好了"],
                                agent={"keep_text": False})
    loop2.run_turn(rec2, owner, user2, "記 x")
    assert rec2.log == [(owner, "記好了", False)]


def test_a_tool_card_through_the_desk_announces_first(make_bot, owner):
    """工具執行中要確認（needs_confirm）走 ApprovalDesk.request(CaptureApi)：卡送出之前叫 before_card。"""
    bot = make_bot(["好"])
    desk = bot.app.extras["synox_approval_desk"]
    user = bot.app.users.get_or_create(owner)
    rec = Rec()
    cap = CaptureApi(rec, owner, waker=None)
    cap.before_card = lambda: rec.send_message(owner, "先說的話")
    desk.request(cap, owner, user, bot.app.registry.node("note.clear"), [])
    assert [t for _c, t, _b in rec.log][0] == "先說的話" and rec.log[1][2] is True
    assert cap.before_card is None                                     # 只叫一次


def test_the_exit_code_is_unchanged(make_bot, owner):
    from synox.agent.kernel import TurnHook

    class Ends(TurnHook):
        name, order = "ends", 90

        def __init__(self):
            self.ends = []

        def on_turn_end(self, ctx):
            self.ends.append((ctx.exit, list(ctx.sent)))
    loop, rec, user = _setup(make_bot, owner, [_with_text("我來清掉", ("note__clear", {}))])
    hook = Ends()
    loop.add_hook(hook)
    loop.run_turn(rec, owner, user, "清空筆記")
    assert hook.ends == [(K.EXIT_CARDED, [K.SENT_ANSWER, K.SENT_CARD])]


# ── 審查修正（docs/adr/0054 實作備註）──────────────────────────────────────

@pytest.mark.parametrize("llm", [None, {"kind": "fake", "completion_guard": "off"}], ids=["default", "guard-off"])
def test_a_done_claim_before_an_unpressed_card_is_not_sent(make_bot, owner, llm):
    """「已經幫你清空了」＋要出卡的工具：卡還沒按，什麼都沒做——那段字不送（不分來源、閘門關著也一樣），卡照出。"""
    loop, rec, user = _setup(make_bot, owner, [_with_text("好，已經幫你把筆記全部清空了。", ("note__clear", {}))], llm=llm)
    loop.run_turn(rec, owner, user, "清空筆記")
    assert len(rec.log) == 1 and rec.log[0][2] is True and "AI 想執行：/note_clear" in rec.log[0][1]
    assert mem(loop, owner)[-1] == ("assistant", loop.carded_note("note__clear"))


def test_only_the_last_earlier_text_is_kept(make_bot, owner):
    first = "第一步的說明：" + "先把清單裡的東西一項一項看過，確認沒有重複，也確認每一項都有寫清楚數量。" * 2
    script = [_with_text(first, ("note__add", {"text": "a"})), _with_text(LONG, ("note__add", {"text": "b"})), "記好了"]
    loop, rec, user = _setup(make_bot, owner, script)
    loop.run_turn(rec, owner, user, "記兩筆")
    assert rec.log == [(owner, LONG + "\n\n記好了", False)]               # 前幾步最多一段：最後那一段


def test_a_long_progress_only_narration_is_not_kept(make_bot, owner):
    narration = "收到，這個問題需要先看一下你現在的筆記裡有哪些東西、有沒有重複的項目，" + "再整理一下順序，" * 3 + "我先幫你查一下"
    assert len(narration) >= said_mod.MIN_EARLIER
    loop, rec, user = _setup(make_bot, owner, [_with_text(narration, ("note__list", {})), "你有三筆筆記。"])
    loop.run_turn(rec, owner, user, "我有幾筆筆記")
    assert rec.log == [(owner, "你有三筆筆記。", False)]


ANSWER = ("第一題：從台北開車到台中大約 1 小時 30 分鐘，假日要多抓半小時；"
          "第二題：明天下午有雨，出門記得帶傘，晚上會轉涼，可以多帶一件外套。")


@pytest.mark.parametrize("promise", ["我幫你記下來。", "接下來我幫你排進行事曆。"])
def test_a_trailing_promise_is_cut_and_the_answer_is_kept(make_bot, owner, promise):
    assert len(ANSWER) >= said_mod.MIN_EARLIER
    loop, rec, user = _setup(make_bot, owner, [_with_text(ANSWER + promise, ("note__add", {"text": "x"})), "記好了"])
    loop.run_turn(rec, owner, user, "兩個問題，答完記下來")
    assert rec.log == [(owner, ANSWER + "\n\n記好了", False)]                 # 答案送出，結尾那句預告不送


def test_drop_trailing_promise():
    assert said_mod.drop_trailing_promise("我先幫你查一下。") == ""
    assert said_mod.drop_trailing_promise(ANSWER + "我幫你記下來。") == ANSWER
    assert said_mod.drop_trailing_promise(ANSWER) == ANSWER


def test_a_bare_promise_is_not_sent(make_bot, owner):
    loop, rec, user = _setup(make_bot, owner, [_with_text("我先幫你查一下。", ("note__list", {})), "你有三筆筆記。"])
    loop.run_turn(rec, owner, user, "我有幾筆筆記")
    assert rec.log == [(owner, "你有三筆筆記。", False)]
