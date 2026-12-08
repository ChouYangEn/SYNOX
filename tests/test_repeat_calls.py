"""同一輪裡重複的工具呼叫與小 context（docs/adr/0058）：

- 這一輪已經成功過的同一個唯讀呼叫（工具名＋參數值一樣）不再執行、不再送東西給使用者，把上一次的結果再給 AI，後面附一行；
  連續兩步整步都是重複 → 下一步不給工具，請 AI 直接回答（只對步數用完的總結開著的來源：llm.summarize_on_limit，
  auto＝本地／私網來源）。寫入的呼叫照常執行；中間有寫入，之前記的結果就不算數。
- context 預算放不下（系統提示＋工具規格＋回覆上限本身就超過）時，這一輪的工具結果有保底的空間，不會每一步都被換成省略。
- 追蹤檔多一行 context.fit（只有數字）、tool.result 的 outcome 多一個 repeat。

全部假資料：FakeAdapter 劇本、掛在指令樹上的假工具，不連網、不叫真的 AI。"""

import json
import os

import pytest

from isdtelekit.core.registry import READ, Field

from synox.agent import context, kernel, loop as loop_mod, trace
from synox.llm import textproto
from synox.llm.base import TOOL, USER
from synox.packs import kit

pytestmark = pytest.mark.usefixtures("no_sockets")

CHORD = {"tool": "chord__show", "args": {"name": "D/F#"}}
FINGERING = "D/F# 和弦：6 弦 2 格、5 弦不彈、4 弦空弦、3 弦 2 格、2 弦 3 格、1 弦 2 格。" + "指法說明" * 60
CARD = {"inline_keyboard": [[{"text": "換把位", "callback_data": "x"}]]}
WEAK = {"kind": "fake", "summarize_on_limit": "on"}     # 像本地來源：步數用完會不帶工具叫模型總結（docs/adr/0012）


def install_chord(app, *, fail_first=False):
    """假的和弦工具（唯讀）：每執行一次就直接送一張帶按鈕的卡給使用者，再回一段按法給 AI。回執行紀錄（每次的和弦名）。"""
    ran = []
    group = app.registry.define_group("chord", "和弦", "查和弦的按法", private_only=True)
    fields = (Field("name", "和弦名稱", required=True),)

    def show(api, chat_id, user, argv):
        values, _missing, _errors = kit.parse_args(fields, argv, positional=0)
        ran.append(values["name"])
        if fail_first and len(ran) == 1:
            raise RuntimeError("第一次查不到")
        api.send_message(chat_id, f"🎸 {values['name']} 和弦圖", reply_markup=CARD)
        api.send_message(chat_id, FINGERING)

    node = group.leaf("show", show, "查一個和弦的按法", effect=READ)
    node.fields = fields
    return ran


def run(bot, owner, text="D/F# 和弦怎麼按"):
    loop = bot.app.extras["synox_agent"]
    loop.run_turn(bot.api, owner, bot.app.users.get_or_create(owner), text)
    return loop


def results(messages):
    return [m for m in messages if context.is_result(m)]


def cards(bot):
    return [t for t in bot.texts() if "和弦圖" in t]


def trace_lines(bot):
    folder = bot.app.config.path("agent_trace")
    out = []
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            out += [json.loads(line) for line in f if line.strip()]
    return out


# ── 重複的唯讀呼叫 ───────────────────────────────────────────────────

def test_same_read_call_runs_once_and_posts_one_card(make_bot, owner):
    bot = make_bot([CHORD, CHORD, CHORD, "D/F# 這樣按：6 弦 2 格…"], llm=dict(WEAK))
    ran = install_chord(bot.app)
    loop = run(bot, owner)
    calls = loop.adapter.calls
    assert ran == ["D/F#"] and len(cards(bot)) == 1                    # 只真的執行一次、使用者只收到一張卡
    assert bot.texts()[-1] == "D/F# 這樣按：6 弦 2 格…" and len(calls) == 4
    first, again = results(calls[1][0])[-1], results(calls[2][0])[-1]
    assert loop_mod.REPEAT_CALL_NOTE not in first.content
    assert again.content.endswith(loop_mod.REPEAT_CALL_NOTE)           # 第 2 次：上一次的結果＋系統說的一行
    assert FINGERING in again.content and "已直接傳給使用者" in again.content
    assert again.content.startswith("⟦SYNOX-TOOL-")                    # 結果照樣包在這一輪的分隔符裡，那一行在外面
    assert calls[1][1] and calls[2][1]                                 # 重複一步之後仍然給工具（讓它換參數或換工具）
    last = results(calls[3][0])[-1]
    assert calls[3][1] == [] and last.content.endswith(loop_mod.ANSWER_NOW)   # 連續兩步都是重複：這一步不給工具
    assert [e.tool for e in loop.last_ledger()] == ["chord__show"]     # 沒有執行的不進證據帳本


def test_trace_shows_the_repeats_without_argument_values(make_bot, owner):
    bot = make_bot([CHORD, CHORD, "好了"])
    install_chord(bot.app)
    run(bot, owner)
    lines = trace_lines(bot)
    outcomes = [r["outcome"] for r in lines if r["stage"] == "tool.result"]
    assert outcomes == ["ok", "repeat"] and "repeat" in kernel.TOOL_OUTCOMES
    assert [r["args"] for r in lines if r["stage"] == "tool.call"] == ["name(4)", "name(4)"]
    raw = json.dumps(lines, ensure_ascii=False)
    assert "D/F#" not in raw and "指法說明" not in raw                 # 參數值與結果照樣不落檔
    assert next(r for r in lines if r["stage"] == "turn.end")["exit"] == kernel.EXIT_ANSWERED


def test_different_arguments_both_run(make_bot, owner):
    bot = make_bot([CHORD, {"tool": "chord__show", "args": {"name": "Am7"}}, "兩個都查到了"])
    ran = install_chord(bot.app)
    loop = run(bot, owner, "D/F# 跟 Am7 怎麼按")
    assert ran == ["D/F#", "Am7"] and len(cards(bot)) == 2
    assert not any(loop_mod.REPEAT_CALL_NOTE in m.content for m in results(loop.adapter.calls[2][0]))


def test_identical_calls_in_one_reply_run_once_and_tools_stay(make_bot, owner):
    bot = make_bot([[CHORD, CHORD], "好了"])
    ran = install_chord(bot.app)
    loop = run(bot, owner)
    assert ran == ["D/F#"] and len(cards(bot)) == 1
    got = results(loop.adapter.calls[1][0])
    assert len(got) == 2 and got[1].content.endswith(loop_mod.REPEAT_CALL_NOTE)
    assert loop.adapter.calls[1][1]                                    # 這一步有真的執行：下一步照常給工具


def test_a_write_in_between_makes_the_read_run_again(make_bot, owner):
    script = [{"tool": "note__list", "args": {}}, {"tool": "note__add", "args": {"text": "買牛奶"}},
              {"tool": "note__list", "args": {}}, "記好了"]
    bot = make_bot(script)
    loop = run(bot, owner, "看一下筆記，記買牛奶，再看一次")
    got = results(loop.adapter.calls[3][0])
    assert "還沒有筆記" in got[0].content and "買牛奶" in got[2].content       # 第二次的清單是重新查的
    assert not any(loop_mod.REPEAT_CALL_NOTE in m.content for m in got)
    assert [e.tool for e in loop.last_ledger()] == ["note__list", "note__add", "note__list"]


def test_identical_write_in_one_turn_is_done_once(make_bot, owner):
    """擁有者真機：context 太小時 AI 看不到第一次記帳的結果，又記一次＝兩筆一樣的。同一輪、同樣參數、成功過的寫入不再做第二次，
    告訴 AI 已經做過了（使用者真的要兩筆：下一輪再說一次）。"""
    add = {"tool": "note__add", "args": {"text": "買牛奶"}}
    bot = make_bot([add, add, "記好了", add, "又記了一筆"])
    loop = run(bot, owner, "記買牛奶")
    got = results(loop.adapter.calls[2][0])
    assert "第 1 筆" in got[0].content and "第 2 筆" not in got[1].content
    assert got[1].content.endswith(loop_mod.REPEAT_WRITE_NOTE) and "第 1 筆" in got[1].content
    assert [e.tool for e in loop.last_ledger()] == ["note__add"]
    run(bot, owner, "再記一筆一樣的")                                   # 新的一輪不擋
    assert "第 2 筆" in results(loop.adapter.calls[4][0])[-1].content


def test_different_writes_in_one_turn_all_run(make_bot, owner):
    bot = make_bot([{"tool": "note__add", "args": {"text": "買牛奶"}}, {"tool": "note__add", "args": {"text": "買蛋"}}, "好了"])
    loop = run(bot, owner, "記買牛奶跟買蛋")
    got = results(loop.adapter.calls[2][0])
    assert "第 1 筆" in got[0].content and "第 2 筆" in got[1].content
    assert not any(loop_mod.REPEAT_WRITE_NOTE in m.content for m in got)


def test_a_failed_read_is_run_again(make_bot, owner):
    bot = make_bot([CHORD, CHORD, CHORD, "查到了"])
    ran = install_chord(bot.app, fail_first=True)
    loop = run(bot, owner)
    assert ran == ["D/F#", "D/F#"] and len(cards(bot)) == 1             # 失敗的不記；成功之後的第三次才是重複
    got = results(loop.adapter.calls[3][0])
    assert FINGERING not in got[0].content and FINGERING in got[1].content
    assert got[2].content.endswith(loop_mod.REPEAT_CALL_NOTE)


def test_repeated_skill_read_is_not_read_again(make_bot, owner):
    read = {"tool": "skill_read", "args": {"name": "notes"}}
    bot = make_bot([read, read, "看完了"])
    loop = run(bot, owner, "筆記怎麼用")
    got = results(loop.adapter.calls[2][0])
    assert got[1].content.endswith(loop_mod.REPEAT_CALL_NOTE)
    assert got[1].content.startswith(got[0].content)                    # 同一段說明書再給一次（同一個分隔符）


def test_text_protocol_repeats(make_bot, owner):
    bot = make_bot([CHORD, CHORD, CHORD, "D/F# 這樣按"], supports_tools=False, llm=dict(WEAK))
    ran = install_chord(bot.app)
    loop = run(bot, owner)
    assert ran == ["D/F#"] and len(cards(bot)) == 1 and bot.texts()[-1] == "D/F# 這樣按"
    last = loop.adapter.calls[3][0][-1]
    assert last.role == USER and last.content.startswith(textproto.RESULT_PREFIX + "chord__show")
    assert loop_mod.REPEAT_CALL_NOTE in last.content and last.content.endswith(loop_mod.ANSWER_NOW)


def test_model_that_never_stops_repeating_still_ends_at_the_step_limit(make_bot, owner):
    bot = make_bot([CHORD] * 6 + ["D/F# 的按法查到了"], llm=dict(WEAK))
    ran = install_chord(bot.app)
    loop = run(bot, owner)
    assert ran == ["D/F#"] and len(cards(bot)) == 1                     # 以前：執行 6 次、6 張一樣的卡
    assert bot.texts()[-1] == "（做了 6 步還沒做完，先停在這裡。）D/F# 的按法查到了"
    offered = [bool(tools) for _m, tools in loop.adapter.calls]
    assert offered == [True, True, True, False, False, False, False]    # 第 4 步起不給工具；最後一次是步數用完的總結


def test_sources_without_the_summary_keep_their_tools(make_bot, owner):
    """雲端這類來源（步數用完的總結預設關）：重複的呼叫一樣不執行、不送卡，但不會不帶工具叫模型、也沒有那一行。"""
    bot = make_bot([CHORD] * 6 + ["不該到這裡"])
    ran = install_chord(bot.app)
    loop = run(bot, owner)
    assert ran == ["D/F#"] and len(cards(bot)) == 1
    assert bot.texts()[-1] == "（做了 6 步還沒做完，先停在這裡。可以換個說法再試。）" and len(loop.adapter.calls) == 6
    assert all(tools for _m, tools in loop.adapter.calls)
    last = results(loop.adapter.calls[5][0])[-1].content
    assert last.endswith(loop_mod.REPEAT_CALL_NOTE) and loop_mod.ANSWER_NOW not in last


# ── 小 context：這一輪的工具結果有保底的空間 ────────────────────────────

def _fixed_over_budget(loop, bot, owner, margin):
    """把 context 上限設成「系統提示＋工具規格＋回覆上限」加 margin（負的＝光是固定的部分就放不下）。"""
    user = bot.app.users.get_or_create(owner)
    tools = loop.pick_tools(loop.tools_for(user, owner), "D/F# 和弦怎麼按")
    specs = context.estimate(json.dumps([{"name": t.name, "description": t.description, "parameters": t.parameters}
                                         for t in tools], ensure_ascii=False))
    probe = loop.system_prompt([], tools, True, user, "x" * 8)
    loop.llm["context_size"] = context.estimate(probe) + specs + int(loop.llm["max_tokens"]) + margin
    return loop.llm["context_size"]


LOCAL = {"kind": "fake", "max_tokens": 4096}          # 回覆上限跟本地模型的預設一樣（config.LOCAL_MAX_TOKENS）


def test_small_context_keeps_this_turns_results(make_bot, owner):
    """擁有者看到的情況：模型的 context 小到連固定的部分都放不下。以前每一步都把這一輪較早的結果換成省略、最新一則截到
    200 字；現在這一輪的結果留著（保底的空間從回覆上限那一份借），照樣告訴使用者超過了。"""
    other = {"tool": "chord__show", "args": {"name": "Am7"}}
    bot = make_bot([CHORD, other, "兩個都查到了"], llm=dict(LOCAL))
    install_chord(bot.app)
    loop = bot.app.extras["synox_agent"]
    limit = _fixed_over_budget(loop, bot, owner, -300)
    for i in range(4):
        loop.remember(owner, f"第 {i} 輪" + "問" * 150, f"第 {i} 輪的回答" + "答" * 150)
    run(bot, owner, "D/F# 跟 Am7 怎麼按")
    step2, step3 = loop.adapter.calls[1][0], loop.adapter.calls[2][0]
    assert [FINGERING in m.content for m in results(step2)] == [True]            # 完整的結果，沒有被截
    assert [FINGERING in m.content for m in results(step3)] == [True, True]      # 較早的那一則也還在
    assert not any(context.OMITTED in m.content for m in step3)
    assert not any("第 0 輪" in m.content for m in step3)                         # 較舊的對話照樣先丟
    note = bot.texts()[-1]
    assert note.startswith("⚠️ 對話超過 context 預算") and "仍然太長" in note and "工具結果" not in note
    fits = [r for r in trace_lines(bot) if r["stage"] == "context.fit"]
    assert [r["step"] for r in fits] == [1, 2, 3] and all(r["limit"] == limit and r["over"] for r in fits)
    for r in fits:
        assert not [f for f in trace.STAGE_FIELDS["context.fit"] if f not in r]
        assert r["fixed"] > r["budget"] and r["omitted_results"] == 0 and r["cut_chars"] == 0
        assert r["room"] == limit // 8 and r["reply"] == 4096 and r["purpose"] == "step" and r["source"] == "config"
    stages = [r["stage"] for r in trace_lines(bot)][:4]
    assert stages == ["turn.start", "model.call", "context.fit", "model.reply"]


def test_results_beyond_the_room_are_still_trimmed_oldest_first(make_bot, owner):
    names = ["C", "G", "Am", "F", "Dm"]
    bot = make_bot([{"tool": "chord__show", "args": {"name": n}} for n in names] + ["都查到了"], llm=dict(LOCAL))
    install_chord(bot.app)
    loop = bot.app.extras["synox_agent"]
    _fixed_over_budget(loop, bot, owner, -300)
    run(bot, owner, "這五個和弦怎麼按")
    got = results(loop.adapter.calls[5][0])
    assert got[0].content == context.OMITTED and FINGERING in got[-1].content     # 最舊的先省略，最新的留著
    assert "已經執行過" in context.OMITTED
    assert "個較早的工具結果" in bot.texts()[-1]


def test_no_budget_means_no_fit_line(make_bot, owner):
    bot = make_bot([CHORD, "好了"])
    install_chord(bot.app)
    run(bot, owner)
    assert not [r for r in trace_lines(bot) if r["stage"] == "context.fit"]      # 沒有 context 預算＝不裁、不多寫
    assert all(m.role != TOOL or FINGERING in m.content for m in bot.app.extras["synox_agent"].adapter.calls[1][0])
