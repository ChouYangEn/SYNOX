"""agent loop 的清理（docs/adr/0054 §清理）：死碼與舊名轉接拿掉、記憶鍵的三個小漏洞。
全部假資料、FakeAdapter，不連網、不叫真的 AI。"""

import pytest

from synox.agent import loop as loop_mod
from synox.agent.wake import CardOutcome
from synox.llm.base import LLMError

pytestmark = pytest.mark.usefixtures("no_sockets")


def _loop(bot):
    return bot.app.extras["synox_agent"]


def test_dead_code_and_old_names_are_gone():
    for name in ("cannot_do_line", "time_line", "tail_rules", "TAIL_HEAD", "WEEKDAYS", "HIDDEN_GROUPS"):
        assert not hasattr(loop_mod, name), name
    assert not hasattr(loop_mod.AgentLoop, "head_lines")


def test_reset_forgets_the_card_results_of_that_memory(make_bot, owner):
    bot = make_bot(["好"])
    loop = _loop(bot)
    user = bot.app.users.get_or_create(owner)
    loop.note_card(owner, CardOutcome("/note_clear", True, ok=True, result="清掉了 3 筆", tool="note__clear"), user)
    loop.note_card(owner, CardOutcome("/note_clear", True, ok=True, result="另一段的結果", tool="note__clear"), user,
                   thread="t2")
    assert len(loop._card_results) == 2
    loop.reset(owner, user)
    assert list(loop._card_results.values()) == ["另一段的結果"]          # 只拿掉被忘掉的那一份記憶裡的


def test_reset_drops_an_idle_lock_but_keeps_a_held_one(make_bot, owner):
    bot = make_bot(["好", "好"])
    loop = _loop(bot)
    loop.steering = False                         # 這一題看的是 threading.Lock 那條路（插話關著）
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(bot.api, owner, user, "嗨")
    key = loop.memory_key(owner, user)
    assert key in loop._locks
    loop.reset(owner, user)
    assert key not in loop._locks
    with loop._key_lock(key):
        held = loop._locks[key]
        loop.reset(owner, user)
        assert loop._locks.get(key) is held      # 有一輪正拿著：留著
    loop.reset(owner, user)
    assert key not in loop._locks


def test_a_turn_waiting_for_the_lock_keeps_it(make_bot, owner):
    """拿到鎖物件、還在等的那一輪也算在用：reset 不能在這個空檔拿掉鎖（不然同一段對話會同時跑兩輪）。"""
    import threading
    bot = make_bot(["好"])
    loop = _loop(bot)
    user = bot.app.users.get_or_create(owner)
    key = loop.memory_key(owner, user)
    entered = threading.Event()
    with loop._key_lock(key):
        lock = loop._locks[key]

        def waiter():
            with loop._key_lock(key):
                entered.set()
        t = threading.Thread(target=waiter)
        t.start()
        for _ in range(200):
            if loop._lock_users.get(key) == 2:
                break
            threading.Event().wait(0.01)
        assert loop._lock_users.get(key) == 2
        loop.reset(owner, user)
        assert loop._locks.get(key) is lock
    t.join(5)
    assert entered.is_set() and key not in loop._lock_users


def test_an_early_exit_does_not_return_the_previous_ledger(make_bot, owner):
    bot = make_bot([{"tool": "note__add", "args": {"text": "買牛奶"}}, "記好了"])
    loop = _loop(bot)
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(bot.api, owner, user, "記買牛奶")
    assert [e.tool for e in loop.last_ledger()] == ["note__add"]

    class _Out:
        def exhausted(self, _user):
            return True

        def exempt(self, _user):
            return False
    loop.budget = _Out()
    loop.run_turn(bot.api, owner, user, "再記一筆")        # 開輪前額度用完（E01）：沒有走到 _prepare
    assert loop.last_ledger() == []


def test_reading_a_forgotten_thread_does_not_recreate_it(make_bot, owner):
    def boom(messages, tools):
        raise LLMError("連不到")
    bot = make_bot([boom])
    loop = _loop(bot)
    user = bot.app.users.get_or_create(owner)
    loop.run_turn(bot.api, owner, user, "嗨")                # E08：不寫記憶
    assert loop.memory_key(owner, user) not in loop.history
