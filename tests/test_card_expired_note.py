"""AI 發的核准卡過期了沒人按（docs/adr/0054，agent.note_expired）：記一筆進 AI 記憶，下一輪 AI 就知道那件事沒做。
全部假資料、FakeAdapter、假時鐘，不連網、不叫真的 AI。"""

from types import SimpleNamespace

import pytest

from isdtelekit.testing import FakeChannel

from synox.agent import approve
from synox.agent.loop import EXPIRED_NOTE
from synox.agent.wake import NOTE_SAID
from synox.llm.base import Reply, ToolCall

pytestmark = pytest.mark.usefixtures("no_sockets")

T0 = 1_800_000_000.0
EXPECTED = EXPIRED_NOTE.format(shown="/note_clear")


def _setup(make_bot, script, raw=None):
    bot = make_bot(script, raw=raw)
    loop = bot.app.extras["synox_agent"]
    desk = bot.app.extras["synox_approval_desk"]
    now = [T0]
    desk.pending._clock = lambda: now[0]
    return bot, loop, desk, now


def _card():
    return Reply(text="", tool_calls=[ToolCall("note__clear", {}, id="c1")])


def mem(loop, key):
    return [(m.role, m.content) for m in loop.history.get(key, [])]


def _token(api):
    for sent in reversed(api.sent):
        for row in (getattr(sent, "reply_markup", None) or {}).get("inline_keyboard", []):
            for b in row:
                if b["callback_data"].startswith(approve.PREFIX):
                    return b["callback_data"].rsplit(":", 1)[1]
    raise AssertionError("沒有卡")


def test_an_expired_card_is_noted_at_the_next_turn(make_bot, owner):
    bot, loop, desk, now = _setup(make_bot, [_card(), "好，剛剛那個沒做"])
    api = FakeChannel()
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(api, owner, user, "清空筆記")
    now[0] += bot.app.timing.confirm_ttl + 1
    loop.run_turn(api, owner, user, "剛剛那個呢")
    history = mem(loop, owner)
    assert history[2:4] == [("user", NOTE_SAID), ("assistant", EXPECTED)]
    assert history[4] == ("user", "剛剛那個呢")
    sent = [m.content for m in loop.adapter.calls[1][0]]
    assert EXPECTED in sent                                              # AI 這一輪看得到
    loop.run_turn(api, owner, user, "嗨")                                 # 只記一次
    assert sum(1 for _r, c in mem(loop, owner) if c == EXPECTED) == 1


def test_a_card_cleared_by_a_later_card_is_still_noted(make_bot, owner):
    bot, loop, desk, now = _setup(make_bot, [_card(), "好"])
    api = FakeChannel()
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(api, owner, user, "清空筆記")
    now[0] += bot.app.timing.confirm_ttl + 1
    desk.pending.put({"path": "x"}, 999, 60)                             # 別人的卡：SDK 的 put 順手清掉過期的
    assert not desk.pending._items or all(v[1] == 999 for v in desk.pending._items.values())
    loop.run_turn(api, owner, user, "嗨")
    assert ("assistant", EXPECTED) in mem(loop, owner)


def test_pressing_an_expired_card_notes_it_right_away(make_bot, owner):
    bot, loop, desk, now = _setup(make_bot, [_card()])
    api = FakeChannel()
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(api, owner, user, "清空筆記")
    token = _token(api)
    now[0] += bot.app.timing.confirm_ttl + 1
    desk.on_button(api, SimpleNamespace(data=f"{approve.PREFIX}go:{token}", clicker_id=owner, cq_id="q",
                                        chat_id=owner, message_id=1))
    assert api.texts(owner)[-1] == approve.EXPIRED                        # 給人看的字照舊
    assert mem(loop, owner)[-1] == ("assistant", EXPECTED)


def test_someone_else_pressing_it_does_not_note(make_bot, owner):
    bot, loop, desk, now = _setup(make_bot, [_card()])
    api = FakeChannel()
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(api, owner, user, "清空筆記")
    token = _token(api)
    now[0] += bot.app.timing.confirm_ttl + 1
    desk.on_button(api, SimpleNamespace(data=f"{approve.PREFIX}go:{token}", clicker_id=424242, cq_id="q",
                                        chat_id=424242, message_id=1))
    assert not any(c == EXPECTED for _r, c in mem(loop, owner))


def test_off_notes_nothing(make_bot, owner):
    bot, loop, desk, now = _setup(make_bot, [_card(), "好"], raw={"agent": {"note_expired": False}})
    api = FakeChannel()
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(api, owner, user, "清空筆記")
    now[0] += bot.app.timing.confirm_ttl + 1
    loop.run_turn(api, owner, user, "嗨")
    assert not any(c == EXPECTED for _r, c in mem(loop, owner))


def test_web_thread_gets_the_note(make_bot, owner):
    class Web(FakeChannel):
        thread = "t9"
    bot, loop, desk, now = _setup(make_bot, [_card(), "好"])
    api = Web()
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(api, owner, user, "清空筆記")
    now[0] += bot.app.timing.confirm_ttl + 1
    loop.run_turn(api, owner, user, "嗨")
    assert ("assistant", EXPECTED) in mem(loop, loop.memory_key(owner, user, "t9"))
    assert loop.history.get(owner) is None


def test_a_telegram_card_noted_during_a_web_turn_goes_to_the_telegram_memory(make_bot, owner):
    """卡沒有 thread（Telegram 發的）：在網頁那一段開輪時補記，記進私訊那一份，不是網頁那一段。"""
    class Web(FakeChannel):
        thread = "t9"
    bot, loop, desk, now = _setup(make_bot, [_card(), "好"])
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(FakeChannel(), owner, user, "清空筆記")
    now[0] += bot.app.timing.confirm_ttl + 1
    loop.run_turn(Web(), owner, user, "嗨")
    assert ("assistant", EXPECTED) in mem(loop, owner)
    assert ("assistant", EXPECTED) not in mem(loop, loop.memory_key(owner, user, "t9"))


def test_put_collects_an_expired_ai_card_exactly_once(make_bot, owner):
    bot, loop, desk, now = _setup(make_bot, [_card()])
    loop.run_turn(FakeChannel(), owner, bot.app.users.get_or_create(owner), "清空筆記")
    now[0] += bot.app.timing.confirm_ttl + 1
    desk.pending.put({"path": "x"}, 999, 60)
    desk.pending.put({"path": "y"}, 999, 60)
    assert len(desk.pending.expired) == 1
    assert len(desk.take_expired(loop, owner)) == 1 and desk.take_expired(loop, owner) == []
