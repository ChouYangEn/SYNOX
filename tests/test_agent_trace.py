"""AI 助理一輪的追蹤檔（ADR 0048 §6，agent/trace.py）：每一行的欄位、參數值永遠不落檔、預設不記內容、
agent.trace_text、工具宣告「內容不寫」、寫不進去不影響這一輪、保留天數、找回一輪。全部假資料，追蹤檔都在 tmp。"""

import json
import logging
import os
from datetime import date, timedelta

import pytest

from synox.agent import kernel, trace
from synox.agent.kernel import TurnHook
from synox.config import DEFAULT_AGENT, SynoxConfig, parse_agent
from synox.packs import manifest

pytestmark = pytest.mark.usefixtures("no_sockets")


@pytest.fixture
def logs_on():
    """別的測試（評測腳本）可能留下 logging.disable(…)：這裡先打開、測完還原（跟 test_web_report 一樣）。"""
    before = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    yield
    logging.disable(before)

SECRET_VALUE = "ZQX-參數值-不該出現-9431"          # 一個明顯的假值：掃整個檔都不能出現


def _folder(bot):
    return bot.app.config.path("agent_trace")


def _lines(bot):
    folder = _folder(bot)
    out = []
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            out += [json.loads(line) for line in f if line.strip()]
    return out


def _raw_text(bot):
    folder = _folder(bot)
    return "".join(open(os.path.join(folder, n), encoding="utf-8").read() for n in os.listdir(folder))


def _talk(bot, owner, text="記一下"):
    loop = bot.app.extras["synox_agent"]
    loop.run_turn(bot.api, owner, bot.app.users.get_or_create(owner), text)
    return loop


def test_every_line_has_its_stage_fields_and_no_argument_values(make_bot, owner):
    bot = make_bot([{"tool": "note__add", "args": {"text": SECRET_VALUE}}, "記好了"])
    _talk(bot, owner, "幫我記一筆")
    lines = _lines(bot)
    stages = [r["stage"] for r in lines]
    assert stages == ["turn.start", "model.call", "model.reply", "tool.call", "tool.result", "model.call",
                      "model.reply", "turn.end"]
    turn_id = lines[0]["turn"]
    for r in lines:
        assert r["v"] == trace.VERSION and r["turn"] == turn_id and r["ts"] and "parent" not in r
        missing = [f for f in trace.STAGE_FIELDS[r["stage"]] if f not in r]
        assert not missing, (r["stage"], missing)
    assert SECRET_VALUE not in _raw_text(bot)                            # 參數值（以及工具結果）都沒有落檔
    call = next(r for r in lines if r["stage"] == "tool.call")
    assert call["tool"] == "note__add" and call["args"] == f"text({len(SECRET_VALUE)})" and call["recovered"] is False
    result = next(r for r in lines if r["stage"] == "tool.result")
    assert result["outcome"] == "ok" and result["ok"] is True and result["carded"] is False
    start, end = lines[0], lines[-1]
    assert start["key"] == "dm" and start["kind"] == "user" and start["depth"] == 0 and start["limits"]["steps"] == 6
    assert end["exit"] == kernel.EXIT_ANSWERED and end["steps"] == 2 and end["tool_calls"] == 1
    assert end["sent"] == ["answer"] and end["usage"] == {"input": 20, "output": 10}
    for r in lines:                                                      # 預設不記任何自由文字
        assert not set(r) & {"prompt", "text", "reply"}
    assert "幫我記一筆" not in _raw_text(bot) and "記好了" not in _raw_text(bot)


def test_trace_text_adds_the_three_fields(make_bot, owner):
    bot = make_bot([{"tool": "note__add", "args": {"text": "買牛奶"}}, "記好了"], raw={"agent": {"trace_text": True}})
    _talk(bot, owner, "幫我記買牛奶")
    lines = _lines(bot)
    assert lines[0]["prompt"] == "幫我記買牛奶"
    assert "買牛奶" in next(r for r in lines if r["stage"] == "tool.result")["text"]
    assert lines[-1]["reply"] == "記好了"
    call = next(r for r in lines if r["stage"] == "tool.call")
    assert call["args"] == "text(3)"                                     # 參數值開了 trace_text 也不寫


def test_omitted_tool_writes_only_the_length(make_bot, owner):
    bot = make_bot([{"tool": "note__add", "args": {"text": "買牛奶"}}, "記好了：買牛奶"],
                   raw={"agent": {"trace_text": True}})
    notes = next(p for p in bot.app.extras["synox_packs"] if p.manifest.group == "note")
    notes.manifest.agent["trace"] = "omit"                               # 等於 pack.json 寫了 agent.trace: "omit"
    _talk(bot, owner)
    lines = _lines(bot)
    result = next(r for r in lines if r["stage"] == "tool.result")
    assert result["text"].startswith("〔不寫：") and result["text"].endswith(" 字〕")
    assert lines[-1]["reply"] == trace.omitted(len("記好了：買牛奶"))      # 碰過那種工具：回答也不寫
    assert "買牛奶" not in json.dumps(lines[1:], ensure_ascii=False)


def test_synox_own_omitted_groups(make_bot):
    bot = make_bot(["好"])
    assert trace.omit_tool(bot.app, "unlock__on") is True                # 解鎖：SYNOX 自己的，內容一律不寫
    assert trace.omit_tool(bot.app, "note__add") is False


def test_pack_json_accepts_agent_trace_omit_only(tmp_path):
    out, bad = manifest.parse_agent({"agent": {"trace": "omit"}}, str(tmp_path), "python", {}, True)
    assert bad == [] and out["trace"] == "omit"
    out, bad = manifest.parse_agent({"agent": {"trace": "all"}}, str(tmp_path), "python", {}, True)
    assert bad and "agent.trace" in bad[0] and "trace" not in out
    out, bad = manifest.parse_agent({"agent": {"index": "記帳"}}, str(tmp_path), "python", {}, True)
    assert "trace" not in out                                            # 沒寫的工具：agent 區塊跟以前一樣


def test_gate_and_card_and_wake_lines(make_bot, owner):
    bot = make_bot(["已記下買牛奶", {"tool": "note__clear", "args": {}}], llm={"kind": "fake", "completion_guard": "on"})
    _talk(bot, owner, "記買牛奶然後清空")
    lines = _lines(bot)
    gate = next(r for r in lines if r["stage"] == "gate.claim")
    assert gate["action"] == "retry" and gate["reason"] == "claim_without_call" and gate["retries"] == 1
    end = lines[-1]
    assert end["exit"] == kernel.EXIT_CARDED and end["retries"] == 1 and end["sent"] == ["card"]
    assert next(r for r in lines if r["stage"] == "tool.result")["outcome"] == "carded"


def test_hook_error_is_one_line_without_the_message(make_bot, owner):
    class Bad(TurnHook):
        name = "bad"

        def after_model(self, ctx, info):
            raise ValueError("祕密的例外訊息")
    bot = make_bot(["好"])
    bot.app.extras["synox_agent"].add_hook(Bad())
    _talk(bot, owner)
    errors = [r for r in _lines(bot) if r["stage"] == "turn.error"]
    assert errors == [{**errors[0], "where": "hook:bad", "type": "ValueError"}]
    assert "祕密的例外訊息" not in _raw_text(bot)
    assert bot.api.last(owner) == "好"


def test_crash_is_traced(make_bot, owner):
    bot = make_bot([{"tool": "note__add", "args": {"text": "一"}}])
    loop = bot.app.extras["synox_agent"]

    def broken(*_a, **_k):
        raise RuntimeError("不能寫進追蹤的訊息")
    loop.call_tool = broken
    with pytest.raises(RuntimeError):
        _talk(bot, owner)
    lines = _lines(bot)
    assert [r["stage"] for r in lines][-2:] == ["turn.error", "turn.end"]
    assert lines[-2]["where"] == "body" and lines[-2]["type"] == "RuntimeError" and lines[-1]["exit"] == "crash"
    assert "不能寫進追蹤的訊息" not in _raw_text(bot)


def test_unwritable_folder_does_not_break_the_turn(make_bot, owner, caplog, logs_on):
    bot = make_bot(["好", "第二輪"])
    os.makedirs(bot.app.config.data_dir, exist_ok=True)
    with open(_folder(bot), "w", encoding="utf-8") as f:                 # 資料夾的位置是一個檔：寫不進去
        f.write("不是資料夾")
    with caplog.at_level(logging.WARNING):
        _talk(bot, owner)
        _talk(bot, owner)
    assert bot.api.texts(owner)[-2:] == ["好", "第二輪"]
    assert caplog.text.count("[AGENT] trace: could not write") == 1      # 當天只警告一次


def test_trace_off_writes_nothing(make_bot, owner):
    bot = make_bot(["好"], raw={"agent": {"trace": False}})
    _talk(bot, owner)
    assert bot.api.last(owner) == "好" and not os.path.exists(_folder(bot))


def test_retention_prunes_old_days(tmp_path):
    folder = str(tmp_path / "agent_trace")
    os.makedirs(folder)
    old = (date.today() - timedelta(days=31)).strftime("%Y-%m-%d")
    recent = (date.today() - timedelta(days=29)).strftime("%Y-%m-%d")
    for name in (old, recent, "notes"):
        open(os.path.join(folder, name + ".jsonl"), "w").close()
    trace.Tracer(folder, days=30).write({"turn": "t", "stage": "turn.error", "where": "body", "type": "X"})
    names = sorted(os.listdir(folder))
    assert old + ".jsonl" not in names and recent + ".jsonl" in names and "notes.jsonl" in names
    keep = str(tmp_path / "keep")
    os.makedirs(keep)
    open(os.path.join(keep, "2000-01-01.jsonl"), "w").close()
    trace.Tracer(keep, days=0).write({"turn": "t", "stage": "turn.error", "where": "body", "type": "X"})
    assert "2000-01-01.jsonl" in os.listdir(keep)                        # 0＝不刪


def test_turn_events_and_day_totals(make_bot, owner):
    bot = make_bot([{"tool": "note__add", "args": {"text": "一"}}, "好", "第二輪"])
    _talk(bot, owner)
    _talk(bot, owner)
    lines = _lines(bot)
    first = lines[0]["turn"]
    events = trace.turn_events(bot.app, first)
    assert [r["stage"] for r in events][0] == "turn.start" and events[-1]["stage"] == "turn.end"
    assert all(r["turn"] == first for r in events)
    with open(os.path.join(_folder(bot), date.today().strftime("%Y-%m-%d") + ".jsonl"), "a", encoding="utf-8") as f:
        f.write("{壞掉的一行\n")
    totals = trace.day_totals(bot.app, date.today().strftime("%Y-%m-%d"))
    assert totals == {"turns": 2, "tool_calls": 1, "errors": 0}
    assert trace.turn_events(_folder(bot), first) == events                # 也收資料夾路徑


def test_child_lines_carry_the_parent(tmp_path):
    tracer = trace.Tracer(str(tmp_path / "t"))
    parent = trace.TurnTrace(tracer, "aaaa1111")
    parent.child("bbbb2222", "aaaa1111").event("model.call", step=1, retry=0, purpose="step", messages=2)
    (line,) = trace.turn_events(str(tmp_path / "t"), "aaaa1111")
    assert line["turn"] == "bbbb2222" and line["parent"] == "aaaa1111"


def test_room_turns_are_traced_as_room(tmp_path):
    from synox.llm.fake import FakeAdapter
    from test_discord_room_ai import ai_app, chat
    app, http, room = ai_app(tmp_path, FakeAdapter(["大家好"]))
    assert chat(app, http, room, "你好") == ["大家好"]
    folder = app.config.path("agent_trace")
    lines = [json.loads(x) for n in os.listdir(folder) for x in open(os.path.join(folder, n), encoding="utf-8")]
    start = next(r for r in lines if r["stage"] == "turn.start")
    assert start["kind"] == "room" and start["key"] == "room" and start["chat"] < 0


# ── config 的 agent 區塊 ─────────────────────────────────────────────

def test_config_agent_block_defaults_and_bad_values(tmp_path):
    assert parse_agent(None) == (DEFAULT_AGENT, [])
    good, problems = parse_agent({"trace": False, "trace_text": True, "trace_days": 0, "future_key": 1})
    assert good == {"trace": False, "trace_text": True, "trace_days": 0} and problems == []
    bad, problems = parse_agent({"trace": "yes", "trace_days": -1})
    assert bad == DEFAULT_AGENT and len(problems) == 2 and "agent.trace " in problems[0] + " "
    assert parse_agent([1])[0] == DEFAULT_AGENT and parse_agent([1])[1]
    config = SynoxConfig.from_dict({"owner_id": 1, "agent": {"trace_days": "很多"}}, require_token=False,
                                   root=str(tmp_path))
    assert config.agent == DEFAULT_AGENT and "trace_days" in config.agent_problems[0]
    assert SynoxConfig.from_dict({"owner_id": 1}, require_token=False, root=str(tmp_path)).agent_problems == []


def test_doctor_prints_agent_problems(tmp_path):
    from synox import doctor
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"owner_id": 1, "data_dir": str(tmp_path / "data"), "vault": {"mode": "file"},
                                "agent": {"trace_text": "是"}}), encoding="utf-8")
    out = []
    doctor.run(offline=True, config_path=str(path), out=out.append)
    assert any("agent.trace_text 只能是 true 或 false" in line for line in out)
