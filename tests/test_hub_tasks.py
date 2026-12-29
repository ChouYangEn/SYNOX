# -*- coding: utf-8 -*-
"""外部入口的 A（交辦給 SYNOX 的 AI；ADR 0071 決定 11）：一件任務＝擁有者網頁的一段新對話、狀態照那一段每一輪的出口改、
寫入與危險出核准卡（按了之後叫醒的那一輪也照外部入口的規則）、紀錄有版本、取消、排隊。假 AI（劇本）、不連網。"""
import json
import os

import pytest

from isdtelekit.testing import OWNER_ID

from synox import hub
from synox.guard import origin as guard_origin
from synox.hub import protocol as P, tasks as tasks_mod
from synox.hub.tasks import HUB_TASKS, TaskStore


@pytest.fixture
def task_bot(make_bot):
    def factory(script, *, write=False, raw=None, llm=None):
        bot = make_bot(script, raw=raw, llm=llm)
        service = hub.of(bot.app)
        service._elevated = (lambda: False)
        service.settings.enable(days=30, write=write, by=OWNER_ID, via="test")
        service.on_change()
        return bot, service
    return factory


def _start(bot, service, text="幫我看一下筆記有什麼", client="claude-code"):
    out = service.handle(P.TASK_START, {"text": text}, client)
    bot.app.tasks.wait(10)
    return out


def _get(service, tid):
    return service.handle(P.TASK_GET, {"id": tid}, "cli")


def _chat(bot, chat_id):
    return bot.app.extras["synox_web"].chats.get(OWNER_ID, chat_id)


def _press(bot, chat_id, label="✅"):
    ui = bot.app.extras["synox_web"]
    chat = _chat(bot, chat_id)
    msg = next(m for m in reversed(chat["messages"]) if m.get("buttons"))
    data = next(b["data"] for row in msg["buttons"] for b in row if b["text"].startswith(label))
    owner = bot.app.users.get_or_create(OWNER_ID)
    with guard_origin.using(guard_origin.Origin("web", OWNER_ID, surface="web")):
        ui.press(owner, chat_id, {"message_id": msg["id"], "data": data})
    bot.app.tasks.wait(10)
    bot.app.tasks.wait(10)


def test_task_runs_in_its_own_web_chat_and_completes(task_bot):
    bot, service = task_bot([{"tool": "note__list", "args": {}}, "筆記是空的，什麼都沒有。"])
    out = _start(bot, service)
    assert out["ok"] is True and out["status"] == "working" and P.TASK_ID_RE.match(out["task"])
    got = _get(service, out["task"])
    assert got["status"] == "completed" and "筆記是空的" in got["answer"], got
    assert got["tools"] == [{"tool": "note__list", "ok": True, "effect": "read"}]
    chat = _chat(bot, got["chat"])
    assert chat["title"].startswith("📨 ")
    assert chat["messages"][0]["from"] == "note" and out["task"] in chat["messages"][0]["text"]
    assert "claude-code" in chat["messages"][0]["text"]
    assert any(m["from"] == "bot" and "筆記是空的" in m["text"] for m in chat["messages"])


def test_write_in_a_hub_task_needs_a_card_then_the_wake_turn_completes_it(task_bot):
    bot, service = task_bot([{"tool": "note__add", "args": {"text": "買牛奶"}}, "記好了：買牛奶。"])
    out = _start(bot, service, "記一筆買牛奶")
    got = _get(service, out["task"])
    assert got["status"] == "input_required" and P.exit_code(got) == 5, got
    notes = bot.app.extras["synox_web"].chats
    assert any(m.get("buttons") for m in _chat(bot, got["chat"])["messages"])     # 卡在那一段
    _press(bot, got["chat"])
    got = _get(service, out["task"])
    assert got["status"] == "completed" and "記好了" in got["answer"], got
    listed = service.handle(P.CALL, {"tool": "note", "action": "list"}, "cli")
    assert "買牛奶" in listed["text"]
    assert notes is not None


def test_write_switch_lets_the_ai_write_directly(task_bot):
    bot, service = task_bot([{"tool": "note__add", "args": {"text": "直接記"}}, "記好了。"], write=True)
    out = _start(bot, service, "記一筆")
    got = _get(service, out["task"])
    assert got["status"] == "completed" and got["tools"][0]["effect"] == "write" and got["tools"][0]["ok"], got


def test_danger_in_a_hub_task_is_always_a_card(task_bot):
    bot, service = task_bot([{"tool": "note__clear", "args": {}}, "要你確認。"], write=True)
    out = _start(bot, service, "全部刪掉")
    assert _get(service, out["task"])["status"] == "input_required"


def test_owner_typing_in_a_normal_chat_still_writes_without_a_card(task_bot):
    bot, service = task_bot([{"tool": "note__add", "args": {"text": "我自己打的"}}, "記好了。"])
    bot.talk(OWNER_ID, "記一筆我自己打的")
    listed = service.handle(P.CALL, {"tool": "note", "action": "list"}, "cli")
    assert "我自己打的" in listed["text"]                     # 外部入口的規則只管外部入口發起的


def test_no_ai_and_no_web(task_bot):
    bot, service = task_bot(None, llm={"kind": "none"})
    assert service.handle(P.TASK_START, {"text": "做事"}, "c")["error"]["code"] == "no_ai"
    bot2, service2 = task_bot(["好"], raw={"web": {"enabled": False}})
    out = service2.handle(P.TASK_START, {"text": "做事"}, "c")
    assert out["error"]["code"] == "needs_web" and P.exit_code(out) == 4
    assert service.handle(P.TASK_START, {"text": ""}, "c")["error"]["code"] == "bad_request"
    long = service2.handle(P.TASK_START, {"text": "x" * (P.MAX_TASK_TEXT + 1)}, "c")
    assert long["error"]["code"] == "too_large"


def test_list_and_not_found(task_bot):
    bot, service = task_bot(["好的。"])
    out = _start(bot, service, "說好")
    rows = service.handle(P.TASK_LIST, {}, "cli")["tasks"]
    assert rows[0]["task"] == out["task"] and rows[0]["status"] == "completed"
    assert _get(service, "t-00000000")["error"]["code"] == "not_found"


def test_hour_limit(task_bot):
    bot, service = task_bot(["好"] * 3)
    service.tasks._started = [service._clock()] * tasks_mod.MAX_PER_HOUR
    out = service.handle(P.TASK_START, {"text": "再一件"}, "c")
    assert out["error"]["code"] == "rate_limited"


def test_cancel_a_queued_task(task_bot):
    bot, service = task_bot(["好"])
    service._ai_slots.acquire()                                 # 假裝已經有一件在跑
    try:
        out = service.handle(P.TASK_START, {"text": "排隊的"}, "c")
        assert _get(service, out["task"])["note"] == "排隊中"
        got = service.handle(P.TASK_CANCEL, {"id": out["task"]}, "c")
        assert got["status"] == "cancelled" and P.exit_code(got) == 7
    finally:
        service._ai_slots.release()
    bot.app.tasks.wait(10)
    assert _get(service, out["task"])["status"] == "cancelled"


def test_hub_turns_are_not_deferred(task_bot):
    from types import SimpleNamespace
    from synox.agent import deferred
    bot, service = task_bot(["好"])
    loop = bot.app.extras["synox_agent"]
    ctx = SimpleNamespace(kind="user", parent=None, rerun="", api=SimpleNamespace(hub_task="t-12345678"),
                          chat_id=OWNER_ID, user_id=OWNER_ID)
    assert deferred.consider(loop, ctx, SimpleNamespace(), RuntimeError("x")) is None


# ── 紀錄 ──

def test_tasks_are_saved_in_the_vault_and_a_restart_fails_running_ones(make_bot, tmp_path):
    bot = make_bot(["好"])
    vault = bot.app.extras["vault"]
    data_dir = bot.app.extras["synox_config"].data_dir
    store = TaskStore(data_dir, vault)
    done = store.new(kind="ai", title="a", client="c", chat="c1")
    store.update(done["id"], status=P.COMPLETED, answer="好")
    running = store.new(kind="ai", title="b", client="c", chat="c2")
    path = os.path.join(data_dir, "hub", "tasks.json.enc")
    assert os.path.exists(path) and b"\xe5\xa5\xbd" not in open(path, "rb").read()      # 密文，不是明文的「好」
    again = TaskStore(data_dir, vault)
    assert again.get(done["id"])["status"] == "completed"
    assert again.get(running["id"])["status"] == "failed" and "重開" in again.get(running["id"])["note"]


def test_unversioned_tasks_file_is_upgraded(make_bot):
    bot = make_bot(["好"])
    vault = bot.app.extras["vault"]
    data_dir = bot.app.extras["synox_config"].data_dir
    hub_vault = vault.at(os.path.join(data_dir, "hub"))
    hub_vault.save_json("tasks", {"tasks": [{"id": "t-0000abcd", "status": "completed", "kind": "ai"},
                                            {"id": "nope", "status": "completed"}, "junk"]})
    store = TaskStore(data_dir, vault)
    assert store.get("t-0000abcd")["status"] == "completed" and store.get("nope") is None
    store.update("t-0000abcd", note="x")
    assert hub_vault.load_json("tasks")["schema_version"] == HUB_TASKS.current


def test_newer_tasks_file_is_not_overwritten(make_bot):
    bot = make_bot(["好"])
    vault = bot.app.extras["vault"]
    data_dir = bot.app.extras["synox_config"].data_dir
    hub_vault = vault.at(os.path.join(data_dir, "hub"))
    hub_vault.save_json("tasks", {"schema_version": 99, "tasks": []})
    store = TaskStore(data_dir, vault)
    store.new(kind="ai", title="a", client="c", chat="c1")
    assert hub_vault.load_json("tasks")["schema_version"] == 99


def test_exit_codes_map_to_states():
    assert tasks_mod.status_of_exit("answered") == "completed"
    assert tasks_mod.status_of_exit("carded") == "input_required"
    assert tasks_mod.status_of_exit("asked") == "input_required"
    assert tasks_mod.status_of_exit("cancelled") == "cancelled"
    assert tasks_mod.status_of_exit("out_of_steps", "summary") == "completed"
    assert tasks_mod.status_of_exit("out_of_steps", "blocked") == "failed"
    assert tasks_mod.status_of_exit("llm_error") == "failed"
    assert tasks_mod.status_of_exit("claim_blocked") == "failed"


# ── 審查之後補的（ADR 0071 決定 6、8）──

def test_private_tools_are_withheld_in_hub_turns_even_for_a_local_ai(make_bot, tmp_path):
    from tests.conftest import FIXTURE_PACKS
    from tests.test_hub_call import DIARY, DIARY_PY, _python_pack
    _python_pack(str(tmp_path / "extra" / "diary"), DIARY, DIARY_PY)
    bot = make_bot([{"tool": "diary__read", "args": {}}, "讀不到。"], pack_dirs=(FIXTURE_PACKS, str(tmp_path / "extra")))
    service = hub.of(bot.app)
    service._elevated = (lambda: False)
    service.settings.enable(days=30, write=False, by=OWNER_ID, via="test")
    service.on_change()
    out = _start(bot, service, "把今天的日記念給我聽")
    got = _get(service, out["task"])
    assert got["tools"] == [{"tool": "diary__read", "ok": False, "effect": "read"}], got
    assert "今天的日記" not in (got.get("answer") or "")
    sent = bot.app.extras["synox_agent"].adapter.calls[0][1]
    assert not any(t.name.startswith("diary__") for t in sent)       # 工具清單裡就沒有
    bot2 = make_bot([{"tool": "diary__read", "args": {}}, "好"], pack_dirs=(FIXTURE_PACKS, str(tmp_path / "extra")))
    bot2.talk(OWNER_ID, "念日記")                                    # 擁有者自己的對話（本機 AI）照舊拿得到
    assert any(t.name == "diary__read" for t in bot2.app.extras["synox_agent"].adapter.calls[0][1])


def test_every_turn_in_a_hub_chat_needs_a_card_for_writes(task_bot):
    bot, service = task_bot(["好的，我會等你的指示。", {"tool": "note__add", "args": {"text": "擁有者接著說的"}},
                             "要你按確認。"])
    out = _start(bot, service, "等一下")
    chat = _get(service, out["task"])["chat"]
    ui = bot.app.extras["synox_web"]
    owner = bot.app.users.get_or_create(OWNER_ID)
    with guard_origin.using(guard_origin.Origin("web", OWNER_ID, surface="web")):
        ui.send(owner, chat, {"text": "記一筆擁有者接著說的"})
    bot.app.tasks.wait(10)
    assert any(m.get("buttons") for m in _chat(bot, chat)["messages"])   # 那一段的寫入一律要卡
    listed = service.handle(P.CALL, {"tool": "note", "action": "list"}, "cli")
    assert "擁有者接著說的" not in listed["text"]


def test_hub_chats_are_remembered_after_tasks_are_pruned(make_bot):
    bot = make_bot(["好"])
    vault = bot.app.extras["vault"]
    data_dir = bot.app.extras["synox_config"].data_dir
    store = TaskStore(data_dir, vault)
    first = store.new(kind="ai", title="a", client="c", chat="c7")
    store.update(first["id"], status=P.COMPLETED)
    for i in range(tasks_mod.KEEP + 5):
        t = store.new(kind="call", title=str(i), client="c", chat="c1")
        store.update(t["id"], status=P.COMPLETED)
    assert store.get(first["id"]) is None and store.is_chat("c7")      # 任務被擠掉，「那一段是外部交辦的」還記得
    assert TaskStore(data_dir, vault).is_chat("c7")


def test_unfinished_tasks_are_never_pushed_out(make_bot):
    bot = make_bot(["好"])
    store = TaskStore(bot.app.extras["synox_config"].data_dir, None)
    waiting = store.new(kind="ai", title="等卡", client="c", chat="c3", status=P.INPUT_REQUIRED)
    for i in range(tasks_mod.KEEP + 5):
        t = store.new(kind="call", title=str(i), client="c", chat="c1")
        store.update(t["id"], status=P.COMPLETED)
    assert store.get(waiting["id"])["status"] == P.INPUT_REQUIRED


def test_turning_off_cancels_queued_tasks(task_bot):
    bot, service = task_bot(["好"])
    service._ai_slots.acquire()
    try:
        out = service.handle(P.TASK_START, {"text": "排隊的"}, "c")
        service.settings.disable(by=OWNER_ID, via="cli")
        service.on_change()
        assert _get(service, out["task"])["status"] == "cancelled"
    finally:
        service._ai_slots.release()
    bot.app.tasks.wait(10)
    assert _get(service, out["task"])["status"] == "cancelled"
    assert bot.app.extras["synox_agent"].adapter.calls == []             # 沒有叫 AI


def test_no_later_button_for_hub_turns(task_bot):
    from types import SimpleNamespace
    from synox.agent import deferred
    bot, service = task_bot(["好"])
    loop = bot.app.extras["synox_agent"]
    ctx = SimpleNamespace(kind="user", user_id=OWNER_ID, key=(OWNER_ID, "thread:c1"))
    api = SimpleNamespace(channel_name="web", hub_task="t-12345678")
    assert deferred.later_for(loop, api, OWNER_ID, None, ctx, SimpleNamespace(text="x"), RuntimeError("x")) is None
