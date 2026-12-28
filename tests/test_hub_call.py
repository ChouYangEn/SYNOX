# -*- coding: utf-8 -*-
"""外部入口的 B（直接執行工具，不經 AI；ADR 0071 決定 4–8）：權限跟 AI 的工具呼叫同一套、寫入與危險出核准卡到網頁、
按了之後結果記回任務、私人工具不給、預設關不讀、提權不讀。用 tests/fixtures/packs 的 notes（note__list 讀、note__add 寫、
note__clear 危險）。不開埠、不連網、不叫 AI。"""
import json
import os

import pytest

from isdtelekit.testing import OWNER_ID

from synox import hub
from synox.guard import origin as guard_origin
from synox.hub import protocol as P
from synox.hub.service import LOG_TITLE

DIARY = {"name": "diary", "title": "📔 日記", "summary": "私人日記", "version": "0.1.0", "kind": "python",
         "group": "diary", "access": "owner", "surfaces": ["dm"], "data": "user", "python": {"module": "pack"},
         "agent": {"remote": False}, "skill": "SKILL.md"}
DIARY_PY = '''
from synox.packs import kit
from isdtelekit.core.registry import Field


def install(app, pack):
    def read(api, chat_id, user, values):
        api.send_message(chat_id, "📔 今天的日記：（假的）")
    kit.command(pack.group, "read", read, "讀日記", fields=[Field("day", "哪一天")])
'''

CALLER_PY = '''
from synox.packs import kit
from synox.guard import origin as guard_origin


def install(app, pack):
    def who(api, chat_id, user, values):
        o = guard_origin.current()
        api.send_message(chat_id, f"kind={o.kind} behalf={getattr(o.on_behalf, 'kind', '')} human={kit.caller().human}")
    kit.command(pack.group, "who", who, "誰在叫")
'''


def _python_pack(folder, manifest, code):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "pack.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False)
    with open(os.path.join(folder, "pack.py"), "w", encoding="utf-8") as f:
        f.write(code)
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(f"---\nname: {manifest['name']}\ndescription: 測試\n---\n")


@pytest.fixture
def hub_bot(make_bot, tmp_path):
    from tests.conftest import FIXTURE_PACKS

    def factory(*, write=False, raw=None, extra_packs=True, elevated=False):
        dirs = [FIXTURE_PACKS]
        if extra_packs:
            extra = tmp_path / "extra"
            _python_pack(str(extra / "diary"), DIARY, DIARY_PY)
            _python_pack(str(extra / "caller"), {**DIARY, "name": "caller", "title": "誰", "group": "caller",
                                                 "agent": {}}, CALLER_PY)
            dirs.append(str(extra))
        bot = make_bot(raw=raw, pack_dirs=tuple(dirs))
        service = hub.of(bot.app)
        service._elevated = (lambda: elevated)
        service.settings.enable(days=30, write=write, by=OWNER_ID, via="test")
        service.on_change()
        return bot, service
    return factory


def _call(service, tool, action="", **named):
    return service.handle(P.CALL, {"tool": tool, "action": action, "args": named}, "test-client")


def _log_chat(bot):
    ui = bot.app.extras["synox_web"]
    chat = next(c for c in ui.chats.list_chats(OWNER_ID) if c.get("title") == LOG_TITLE)
    return ui, ui.chats.get(OWNER_ID, chat["id"])


def _press(bot, chat, label="✅"):
    ui = bot.app.extras["synox_web"]
    msg = next(m for m in reversed(chat["messages"]) if m.get("buttons"))
    data = next(b["data"] for row in msg["buttons"] for b in row if b["text"].startswith(label))
    owner = bot.app.users.get_or_create(OWNER_ID)
    with guard_origin.using(guard_origin.Origin("web", OWNER_ID, surface="web")):
        ui.press(owner, chat["id"], {"message_id": msg["id"], "data": data})
    bot.app.tasks.wait(10)


def test_off_by_default_nothing_is_created(make_bot):
    bot = make_bot()
    service = hub.of(bot.app)
    assert service is not None and service.status()["enabled"] is False
    assert service.tick() == "關著"
    assert not os.path.exists(service.root)
    assert hub.service.TASK_ID not in bot.app.extras["synox_runtime"].loop.tasks    # 關著＝不登記任務
    loop = bot.app.extras["synox_agent"]
    assert not any(getattr(h, "name", "") == "hub" for h in loop.hooks)           # 也不掛 AI 一輪的掛點


def test_catalog_lists_only_what_ai_may_use_and_hides_private_tools(hub_bot):
    bot, service = hub_bot()
    out = service.handle(P.TOOLS, {}, "cli")
    names = {a["tool"]: a for t in out["tools"] for a in t["actions"]}
    assert {"note__list", "note__add", "note__clear"} <= set(names)
    assert names["note__list"]["effect"] == "read" and names["note__add"]["effect"] == "write"
    assert names["note__clear"]["effect"] == "danger"
    assert not any(n.startswith("diary__") for n in names)      # 私人工具（agent.remote: false）
    assert "webui__web" not in names and "web" not in names       # ai=False 的指令
    one = service.handle(P.TOOLS, {"tool": "note"}, "cli")
    assert [t["name"] for t in one["tools"]] == ["note"]
    assert service.handle(P.TOOLS, {"tool": "nope"}, "cli")["error"]["code"] == "unknown_tool"


def test_read_runs_directly_and_returns_text(hub_bot):
    bot, service = hub_bot()
    out = _call(service, "note", "list")
    assert out["ok"] is True and out["status"] == "completed" and "還沒有筆記" in out["text"]
    assert P.exit_code(out) == 0


def test_name_can_be_one_word(hub_bot):
    bot, service = hub_bot()
    assert _call(service, "note__list")["ok"] is True


def test_write_needs_a_card_by_default_and_completes_after_the_owner_presses(hub_bot):
    bot, service = hub_bot()
    out = _call(service, "note", "add", text="買牛奶")
    assert out["status"] == "input_required" and out["task"].startswith("t-") and P.exit_code(out) == 5
    assert "還沒有筆記" in _call(service, "note", "list")["text"]          # 還沒寫進去
    ui, chat = _log_chat(bot)
    card = next(m for m in chat["messages"] if m.get("buttons"))
    assert "外部呼叫" in card["text"] and "test-client" in card["text"] and "/note" in card["text"]
    _press(bot, chat)
    task = service.handle(P.TASK_GET, {"id": out["task"]}, "cli")
    assert task["status"] == "completed", task
    assert "買牛奶" in _call(service, "note", "list")["text"]


def test_cancel_on_the_card_marks_the_task_cancelled(hub_bot):
    bot, service = hub_bot()
    out = _call(service, "note", "add", text="不要寫")
    _ui, chat = _log_chat(bot)
    _press(bot, chat, label="❌")
    task = service.handle(P.TASK_GET, {"id": out["task"]}, "cli")
    assert task["status"] == "cancelled"
    assert "還沒有筆記" in _call(service, "note", "list")["text"]


def test_write_switch_lets_writes_run_but_danger_still_needs_a_card(hub_bot):
    bot, service = hub_bot(write=True)
    out = _call(service, "note", "add", text="直接寫")
    assert out["status"] == "completed" and "記下了" in out["text"]
    _ui, chat = _log_chat(bot)
    assert any("寫入" in m["text"] and m["from"] == "note" for m in chat["messages"])     # 寫入留一行小字
    danger = _call(service, "note", "clear")
    assert danger["status"] == "input_required"
    assert "直接寫" in _call(service, "note", "list")["text"]


def test_tool_sees_ai_origin_on_behalf_of_hub_not_a_human(hub_bot):
    bot, service = hub_bot()
    out = _call(service, "caller", "who")
    assert "kind=ai" in out["text"] and "behalf=hub" in out["text"] and "human=False" in out["text"]


def test_refusals(hub_bot):
    bot, service = hub_bot()
    assert _call(service, "nope", "x")["error"]["code"] == "unknown_tool"
    assert _call(service, "diary", "read")["error"]["code"] == "private_tool"
    assert _call(service, "webui", "web")["error"]["code"] in ("denied", "unknown_tool")
    bad = _call(service, "note", "rm", n="abc")
    assert bad["error"]["code"] == "gate4" and P.exit_code(bad) == 4
    assert service.handle(P.CALL, {"tool": "note", "action": "add", "args": {"text": {"x": 1}}}, "c")["error"][
        "code"] == "bad_request"                                  # 巢狀參數只給 schema 模式的 MCP 工具
    long = _call(service, "note", "add", text="x" * (P.MAX_ARG_CHARS + 1))
    assert long["error"]["code"] == "too_large"


def test_positional_values_fill_fields_in_order(hub_bot):
    bot, service = hub_bot(write=True)
    out = service.handle(P.CALL, {"tool": "note", "action": "add", "positional": ["一筆", "很長", "的內容"]}, "c")
    assert out["status"] == "completed" and "一筆 很長 的內容" in out["text"]


def test_without_web_cards_are_refused(hub_bot):
    bot, service = hub_bot(raw={"web": {"enabled": False}})
    out = _call(service, "note", "add", text="x")
    assert out["error"]["code"] == "needs_web" and P.exit_code(out) == 4
    assert _call(service, "note", "list")["ok"] is True          # 讀照樣可以


def test_every_request_is_audited_without_values(hub_bot):
    bot, service = hub_bot()
    _call(service, "note", "add", text="秘密的內容")
    _call(service, "nope", "x")
    path = os.path.join(bot.app.extras["synox_config"].data_dir, "security_audit.jsonl")
    lines = open(path, encoding="utf-8").read()
    assert "hub_call" in lines and "note__add" in lines and "unknown_tool" in lines
    assert "秘密的內容" not in lines


def test_tick_answers_requests_through_the_spool(hub_bot):
    from synox.hub.spool import Client
    bot, service = hub_bot()
    client = Client(service.root, poll=0.01)
    assert service.tick().startswith("開著")
    assert client.state()["enabled"] is True
    rid = client.send(P.CALL, {"tool": "note", "action": "list"}, client="cli")
    service.tick()
    bot.app.tasks.wait(10)
    out = client.wait(rid, timeout=2)
    assert out["ok"] is True and "還沒有筆記" in out["text"]


def test_elevated_synox_does_not_read_the_spool(hub_bot):
    from synox.hub.spool import Client
    bot, service = hub_bot(elevated=True)
    assert "系統管理員" in service.tick()
    assert service.status()["blocked"] == "elevated"
    assert Client(service.root).state() is None


def test_turning_off_clears_pending_requests_and_state(hub_bot):
    from synox.hub.spool import Client
    bot, service = hub_bot()
    service.tick()
    client = Client(service.root)
    client.send(P.PING, {})
    service.settings.disable(by=OWNER_ID, via="cli")
    service.on_change()
    assert os.listdir(os.path.join(service.root, "in", "new")) == []
    assert client.state() is None
    assert service.tick() == "關著"


def test_rate_limit_and_busy(hub_bot):
    bot, service = hub_bot()
    service._minute.extend([service._clock()] * P.PER_MINUTE)
    replies = []
    service.spool.respond = lambda rid, env: replies.append(env)
    service.dispatch("f" * 32, {"op": P.PING, "args": {}, "client": "c"})
    assert replies[-1]["error"]["code"] == "rate_limited"
    service._minute.clear()
    service._inflight = P.INFLIGHT
    service.dispatch("f" * 32, {"op": P.CALL, "args": {"tool": "note"}, "client": "c"})
    assert replies[-1]["error"]["code"] == "busy"


def test_read_calls_do_not_add_a_chat(hub_bot):
    bot, service = hub_bot()
    _call(service, "note", "list")
    titles = [c.get("title") for c in bot.app.extras["synox_web"].chats.list_chats(OWNER_ID)]
    assert LOG_TITLE not in titles                               # 讀的呼叫不在網頁多一段對話（只記安全紀錄）
