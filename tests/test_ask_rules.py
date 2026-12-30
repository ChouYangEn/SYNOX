# -*- coding: utf-8 -*-
"""問使用者的規則＋觸發詞撞到時讓使用者選（docs/adr/0079；agent/ask.py、agent/trigger_pick.py）。

- AI 的問題：按鈕帶編號、可以標建議（不會自己套用）；只打號碼或選項原字＝按了那一顆；新題取代舊題時舊的那一則明說；
- 觸發詞撞到：先問要用哪個工具（按了＝同一句話開一輪人話）、可以記住、記住的照用、讓 AI 判斷＝照舊；
  沒撞到、關著、不是私訊＝照舊；按鈕只是選工具，權限不變；記住的選擇有版本、太新的不讀不寫；
- 安裝報告提醒撞到的觸發字與說明書名字；網頁設定頁看得到、改得到。
整支 bot 跑在記憶體裡（假 AI、假通道），不連網、不開埠。"""

import json
import os
from types import SimpleNamespace

import pytest

from conftest import OTHER_ID, OWNER_ID

from isdtelekit.core.channel import CallbackInfo

from synox.agent import ask, index, prompt as prompt_mod, toolpick, tools as tools_mod, trigger_pick as tp
from synox.llm.base import SYSTEM, USER, ToolSpec

pytestmark = pytest.mark.usefixtures("no_sockets")

ON = {"agent": {}}
Q = "記錯的那筆要怎麼處理？"
OPTS = ["先刪錯的再重記", "直接改那一筆", "先不要動"]


def _ask(question=Q, options=OPTS, **extra):
    return {"tool": tools_mod.ASK_USER, "args": {"question": question, "options": list(options), **extra}}


def _loop(bot):
    return bot.app.extras["synox_agent"]


def _last_user(bot):
    messages, _tools = _loop(bot).adapter.calls[-1]
    return [m for m in messages if m.role == USER][-1].content


def _last_system(bot):
    messages, _tools = _loop(bot).adapter.calls[-1]
    return "\n".join(m.content for m in messages if m.role == SYSTEM)


def _question_msg(bot):
    return next(m for m in reversed(bot.api.sent)
                if any(b.startswith(ask.PREFIX) for b in bot.api.buttons_of(m.message_id)))


# ── 1. 建議與編號 ─────────────────────────────────────────────────────

def test_recommended_is_marked_and_follows_dropped_options():
    out = ask.clean({"question": "要哪個？", "options": ["123456", "A", "B"], "recommended": 3})
    assert out.options == ["A", "B"] and out.recommended == 1           # 第 1 個像驗證碼被拿掉，建議跟著對到 B
    assert ask.clean({"question": "q", "options": ["A", "B"], "recommended": "1"}).recommended == 0
    for bad in (0, 3, "x", True, None, -1, 2.5):
        assert ask.clean({"question": "q", "options": ["A", "B"], "recommended": bad}).recommended in (-1, 1)
    assert ask.clean({"question": "q", "options": ["A", "B"], "recommended": 9}).recommended == -1
    assert ask.clean({"question": "q", "options": ["123456", "B"], "recommended": 1}).recommended == -1   # 建議的被拿掉＝沒有建議
    rows = ask.markup("abcd1234", ["A", "B"], 1)["inline_keyboard"]
    assert [r[0]["text"] for r in rows[:2]] == ["1. A", "2. " + ask.STAR + "B"]
    assert "B" not in rows[1][0]["callback_data"]
    assert ask.memory_text("要哪個？", ["A", "B"], 1).endswith("（建議：B）")
    assert ask.memory_text("要哪個？", ["A", "B"]) == ask.memory_text("要哪個？", ["A", "B"], -1)


def test_tool_spec_and_prompt_carry_the_rules():
    spec = tools_mod.ask_spec()
    assert "recommended" in spec.parameters["properties"]
    assert "一輪只問一題" in spec.description
    text = prompt_mod.conduct([spec, ToolSpec("x__y", "d", {})])
    assert prompt_mod.CONDUCT_ASK in text and prompt_mod.CONDUCT_ASK_RULES in text
    assert "反問" in text and "驗證碼" in text and "不是核准" in text
    plain = prompt_mod.conduct([ToolSpec("x__y", "d", {})])                 # 沒給 ask_user：一字不變
    assert prompt_mod.CONDUCT_ASK_RULES not in plain and prompt_mod.CONDUCT_CHOOSE in plain


def test_recommended_never_applies_itself(make_bot):
    bot = make_bot([_ask(recommended=2)], raw=ON)
    bot.talk(OWNER_ID, "剛剛那筆記錯了")
    msg = _question_msg(bot)
    labels = [b["text"] for row in msg.reply_markup["inline_keyboard"] for b in row]
    assert labels[1] == "2. " + ask.STAR + OPTS[1]
    calls = len(_loop(bot).adapter.calls)
    desk = bot.app.extras["synox_ask_desk"]
    desk.clock = lambda: 10 ** 12                                     # 過期
    assert desk.pending() == 0
    bot.talk(OWNER_ID, "2")                                           # 過期之後打號碼＝一般的話，不是建議被套用
    assert _last_user(bot) == "2" and len(_loop(bot).adapter.calls) == calls + 1


# ── 2. 打號碼或原字＝按那一顆 ─────────────────────────────────────────

@pytest.mark.parametrize("typed, want", [("2", 1), ("２", 1), ("#2", 1), ("2.", 1), (" 3 ", 2),
                                         ("直接改那一筆", 1), ("先不要動", 2), ("ＡＢ", None), ("4", None),
                                         ("0", None), ("2 好了", None), ("1\n2", None), ("", None),
                                         ("123456", None), ("直接改", None)])
def test_typed_choice(typed, want):
    assert ask.typed_choice(typed, OPTS) == want


def test_typing_the_number_answers_the_open_question(make_bot):
    bot = make_bot([_ask(), "好，直接改。"], raw=ON)
    bot.talk(OWNER_ID, "剛剛那筆記錯了")
    calls = len(_loop(bot).adapter.calls)
    bot.talk(OWNER_ID, "2")
    assert len(_loop(bot).adapter.calls) == calls + 1
    said = _last_user(bot)
    assert said.endswith("直接改那一筆") and Q in said and "剛才問他的問題" in said   # 跟按鈕同一條路
    assert any("👉 你選了：直接改那一筆" in e for m in bot.api.sent for e in m.edits)
    assert bot.app.extras["synox_ask_desk"].pending() == 0


def test_other_text_is_a_new_message_and_the_question_stays(make_bot):
    bot = make_bot([_ask(), "今天晴天", "好，直接改。"], raw=ON)
    bot.talk(OWNER_ID, "剛剛那筆記錯了")
    bot.talk(OWNER_ID, "今天天氣如何")
    assert _last_user(bot) == "今天天氣如何"
    assert bot.app.extras["synox_ask_desk"].pending() == 1
    bot.talk(OWNER_ID, "直接改那一筆")                                 # 之後打原字照樣接上
    assert Q in _last_user(bot)


def test_six_digits_are_still_a_code_not_an_answer(make_bot):
    bot = make_bot([_ask(Q, ["改", "刪"])], raw=ON)
    bot.talk(OWNER_ID, "剛剛那筆記錯了")
    bot.talk(OWNER_ID, "123456")                                      # 6 位數不會被當成選項（intercept_code 在前、號碼最多兩位）
    assert bot.app.extras["synox_ask_desk"].pending() == 1
    assert Q not in _last_user(bot)


def test_typed_answer_from_someone_else_is_not_taken():
    desk = ask.AskDesk(SimpleNamespace(extras={}))
    api = SimpleNamespace(channel_name="telegram", thread="")
    desk.open(OWNER_ID, OWNER_ID, ("telegram", ""), Q, OPTS)
    assert desk.claim_typed(api, OWNER_ID, SimpleNamespace(tg_id=OTHER_ID), "1") is None
    assert desk.claim_typed(api, OTHER_ID, SimpleNamespace(tg_id=OWNER_ID), "1") is None
    other_surface = SimpleNamespace(channel_name="discord", thread="")
    assert desk.claim_typed(other_surface, OWNER_ID, SimpleNamespace(tg_id=OWNER_ID), "1") is None
    assert desk.claim_typed(api, OWNER_ID, SimpleNamespace(tg_id=OWNER_ID), "1") == (OPTS[0], Q)
    assert desk.claim_typed(api, OWNER_ID, SimpleNamespace(tg_id=OWNER_ID), "1") is None      # 用一次就沒了


def test_new_question_says_the_old_one_was_replaced(make_bot):
    bot = make_bot([_ask(), _ask("要記在哪一天？", ["今天", "昨天"])], raw=ON)
    bot.talk(OWNER_ID, "記錯了")
    old = _question_msg(bot)
    bot.talk(OWNER_ID, "其實是另一筆")
    assert any(ask.SUPERSEDED in e for e in old.edits)                 # 舊的那一則明說，不悄悄作廢
    assert not [b for b in bot.api.buttons_of(old.message_id) if b.startswith(ask.PREFIX)]


# ── 3. 觸發詞撞到 ─────────────────────────────────────────────────────

def _entry(name, triggers, title=None):
    return index.Entry(name=name, title=title or name.upper(), group=name, source="system", triggers=list(triggers))


def test_find_only_when_triggers_overlap():
    remind = _entry("remind", ["提醒", "鬧鐘"])
    tool_a = _entry("tool_a", ["提醒我"])
    money = _entry("money", ["記帳"])
    hit = tp.find([remind, tool_a, money], "提醒我明天買牛奶")
    assert hit is not None and [c.name for c in hit.candidates] == ["remind", "tool_a"]
    assert set(hit.words) == {"提醒", "提醒我"} and hit.key == "remind|tool_a"
    assert tp.find([remind, tool_a, money], "記帳後設個鬧鐘") is None     # 兩件事、字不重疊
    assert tp.find([remind, money], "提醒我記帳") is None
    assert tp.find([remind, _entry("tool_b", ["ＡＢＣ"])], "abc") is None  # 只有一個對到
    same = tp.find([_entry("tool_b", ["Daily"]), _entry("tool_c", ["daily"])], "my DAILY plan")
    assert same is not None and same.key == "tool_b|tool_c"            # 全半形、大小寫一樣算


def test_find_caps_the_candidates():
    many = [_entry(f"t{i}", ["同一個字"]) for i in range(7)]
    hit = tp.find(many, "同一個字")
    assert len(hit.candidates) == tp.MAX_CANDIDATES
    rows = tp.markup("abcd1234", hit)["inline_keyboard"]
    assert len(rows) <= 5 and all(len(b["callback_data"].encode()) <= 64 for r in rows for b in r)


def test_all_conflicts_pairs():
    out = tp.all_conflicts([_entry("remind", ["提醒"]), _entry("tool_a", ["提醒我"]), _entry("money", ["記帳"])])
    assert out == [{"a": "remind", "a_title": "REMIND", "b": "tool_a", "b_title": "TOOL_A", "words": ["提醒／提醒我"]}]


def test_toolpick_drop_removes_the_losers_triggers():
    tools = [ToolSpec(f"t{i}__run", "說明", {}) for i in range(4)] + [ToolSpec("tool_a__add", "說明", {}),
                                                                     ToolSpec("remind__add", "說明", {})]
    trig = {"tool_a__": ["提醒我"], "remind__": ["提醒"]}
    both = toolpick.pick(tools, "提醒我買牛奶", 2, triggers=trig)
    assert {t.name for t in both} == {"tool_a__add", "remind__add"}
    only = toolpick.pick(tools, "提醒我買牛奶", 2, triggers={k: v for k, v in trig.items() if k != "remind__"})
    assert "tool_a__add" in {t.name for t in only} and "remind__add" not in {t.name for t in only}


def _conflict_bot(make_bot, script, raw=None):
    bot = make_bot(script, raw=raw or ON)
    index.register_system(bot.app, "tool_a", title="📝 A 工具", group="tool_a", triggers=["提醒我"])
    index.build(bot.app, write=False)
    return bot


def _trig_buttons(bot, action):
    return [b for b in bot.buttons(OWNER_ID) if b.startswith(f"{tp.PREFIX}{action}:")]


def test_conflict_asks_first_and_the_choice_runs_the_same_sentence(make_bot):
    bot = _conflict_bot(make_bot, ["好，用 A 工具記下來。"])
    calls = len(_loop(bot).adapter.calls)
    bot.talk(OWNER_ID, "提醒我明天買牛奶")
    assert len(_loop(bot).adapter.calls) == calls                     # 先問，不交給 AI 猜
    asked = bot.api.sent[-1]
    assert asked.text.startswith("🔀") and "提醒我明天買牛奶" in asked.text
    assert len(_trig_buttons(bot, "c")) == 2
    tool_a = next(b for b in _trig_buttons(bot, "c") if b.endswith(":1"))
    bot.press_and_wait(OWNER_ID, tool_a)
    assert len(_loop(bot).adapter.calls) == calls + 1
    assert _last_user(bot) == "提醒我明天買牛奶"                       # 同一句話，一字不變
    assert "〔觸發詞撞到〕" in _last_system(bot) and "A 工具" in _last_system(bot)
    assert any("👉 你選了：📝 A 工具" in e for m in bot.api.sent for e in m.edits)
    assert bot.app.extras["synox_trigger_desk"].pending() == 0


def test_remembered_choice_is_used_next_time(make_bot):
    bot = _conflict_bot(make_bot, ["好。", "又好了。", "第三次。"])
    bot.talk(OWNER_ID, "提醒我買牛奶")
    remember = next(b for b in _trig_buttons(bot, "r") if b.endswith(":1"))
    bot.press_and_wait(OWNER_ID, remember)
    assert any(tp.TEXT["remembered"] in e for m in bot.api.sent for e in m.edits)
    assert tp.picks_of(bot.app).all(OWNER_ID) == {"remind|tool_a": "tool_a"}
    calls = len(_loop(bot).adapter.calls)
    bot.talk(OWNER_ID, "提醒我買蛋")
    assert len(_loop(bot).adapter.calls) == calls + 1                 # 不再問
    assert "〔觸發詞撞到〕" in _last_system(bot)
    used = [m.text for m in bot.api.sent if m.text.startswith("（照你記住的選擇")]
    assert len(used) == 1
    bot.talk(OWNER_ID, "提醒我買麵包")
    assert len([m for m in bot.api.sent if m.text.startswith("（照你記住的選擇")]) == 1   # 這次開機只說一次


def test_ai_decides_and_drop(make_bot):
    bot = _conflict_bot(make_bot, ["AI 自己挑。", "記住讓 AI。"])
    bot.talk(OWNER_ID, "提醒我買牛奶")
    bot.press_and_wait(OWNER_ID, _trig_buttons(bot, "a")[0])
    assert "〔觸發詞撞到〕" not in _last_system(bot)                    # 照舊：沒有選工具的那一行
    calls = len(_loop(bot).adapter.calls)
    bot.talk(OWNER_ID, "提醒我買蛋")
    bot.press_and_wait(OWNER_ID, _trig_buttons(bot, "x")[0])
    assert len(_loop(bot).adapter.calls) == calls                     # 這句不用了：不叫 AI
    assert any(tp.TEXT["dropped"] in e for m in bot.api.sent for e in m.edits)
    bot.talk(OWNER_ID, "提醒我買麵包")
    bot.press_and_wait(OWNER_ID, _trig_buttons(bot, "A")[0])           # 以後都讓 AI 判斷
    assert tp.picks_of(bot.app).all(OWNER_ID) == {"remind|tool_a": tp.AI}
    calls = len(_loop(bot).adapter.calls)
    bot.talk(OWNER_ID, "提醒我買水")
    assert len(_loop(bot).adapter.calls) == calls + 1 and "〔觸發詞撞到〕" not in _last_system(bot)


def test_someone_else_cannot_pick_and_expired_does_nothing(make_bot):
    bot = _conflict_bot(make_bot, ["不該出現"], raw={"agent": {}, "mode": "server"})
    bot.talk(OWNER_ID, "提醒我買牛奶")
    desk = bot.app.extras["synox_trigger_desk"]
    data = _trig_buttons(bot, "c")[0]
    msg = bot.api.sent[-1].message_id
    calls = len(_loop(bot).adapter.calls)
    desk.on_button(bot.api, CallbackInfo(chat_id=OWNER_ID, message_id=msg, cq_id="cq", clicker_id=OTHER_ID,
                                         data=data, text=""))
    assert bot.answers()[-1] == tp.TEXT["not_yours"] and desk.pending() == 1
    desk.clock = lambda: 10 ** 12
    bot.press_and_wait(OWNER_ID, data)
    assert bot.answers()[-1] == tp.TEXT["expired"]
    assert len(_loop(bot).adapter.calls) == calls


def test_off_no_conflict_and_not_private_are_unchanged(make_bot):
    bot = _conflict_bot(make_bot, ["好"], raw={"agent": {"trigger_pick": False}})
    bot.talk(OWNER_ID, "提醒我買牛奶")
    assert _last_user(bot) == "提醒我買牛奶" and "〔觸發詞撞到〕" not in _last_system(bot)
    bot2 = _conflict_bot(make_bot, ["好"])
    bot2.talk(OWNER_ID, "幫我記帳")                                   # 沒撞到
    assert _last_user(bot2) == "幫我記帳"
    loop = _loop(bot2)
    owner = bot2.app.users.get_or_create(OWNER_ID)
    assert tp.check(bot2.app, loop, bot2.api, -100123, owner, "提醒我買牛奶") == ("go", None)   # 不是私訊


def test_a_pick_is_not_a_permission(make_bot):
    """選了工具只影響「先給哪些工具」與一行說明；工具清單裡有沒有、能不能用，照舊由權限決定。"""
    bot = _conflict_bot(make_bot, ["好"])
    loop = _loop(bot)
    owner = bot.app.users.get_or_create(OWNER_ID)
    before = [t.name for t in loop.tools_for(owner, OWNER_ID)]
    pick = tp.pick_for(tp.find(index.visible_entries(bot.app, owner), "提醒我"), "tool_a")
    loop.run_turn(bot.api, OWNER_ID, owner, "提醒我", pick=pick)
    _messages, offered = loop.adapter.calls[-1]
    assert not any(t.name.startswith("tool_a__") for t in offered)    # A 工具沒有指令：選了也不會變出工具
    assert [t.name for t in loop.tools_for(owner, OWNER_ID)] == before
    assert getattr(loop._ctx, "pick", None) is None                    # 這一輪結束就收掉


# ── 4. 記住的選擇：格式與版本 ──────────────────────────────────────────

def test_upgrade_versions():
    assert tp.upgrade(None) == {"version": 1, "picks": {}}
    assert tp.upgrade({"picks": {"a|b": "a"}}) == {"version": 1, "picks": {"a|b": "a"}}       # 0 → 1
    assert tp.upgrade({"version": 1, "picks": {"a|b": "*", "b|a": "a", "a|b|c": "z", "A|b": "A", "x": "x"}}) == \
        {"version": 1, "picks": {"a|b": "*"}}                         # 壞的、沒排序的、選了撞到以外的：丟掉
    assert tp.upgrade(tp.upgrade({"picks": {"a|b": "b"}})) == tp.upgrade({"picks": {"a|b": "b"}})   # 冪等
    with pytest.raises(tp.TooNewError):
        tp.upgrade({"version": 2, "picks": {}})


class _Prefs:
    def __init__(self, data=None):
        self.data = data or {}

    def get(self, tg_id, key, default=None):
        return self.data.get(key, default)

    def set(self, tg_id, key, value):
        if value is None:
            self.data.pop(key, None)
        else:
            self.data[key] = value


def test_picks_store_never_overwrites_a_newer_file():
    prefs = _Prefs({tp.KEY: {"version": 5, "picks": {"a|b": "a"}}})
    store = tp.Picks(prefs)
    with pytest.raises(tp.TooNewError):
        store.remember(1, "a|b", "b")
    assert prefs.data[tp.KEY]["version"] == 5                         # 一個字都沒動
    fresh = tp.Picks(_Prefs())
    fresh.remember(1, "a|b", "b")
    fresh.remember(1, "c|d", "*")
    assert fresh.all(1) == {"a|b": "b", "c|d": "*"}
    fresh.forget(1, "a|b")
    assert fresh.all(1) == {"c|d": "*"}
    fresh.forget(1)
    assert fresh.all(1) == {} and tp.KEY not in fresh.prefs.data


# ── 5. 安裝報告與網頁設定頁 ───────────────────────────────────────────

def test_install_warnings_from_the_index_file(tmp_path):
    (tmp_path / "agent_index.json").write_text(json.dumps({"version": 1, "entries": [
        {"name": "remind", "title": "⏰ 提醒（系統）", "triggers": ["提醒", "鬧鐘"], "skill": ""},
        {"name": "notes", "title": "📒 筆記", "triggers": ["筆記"], "skill": "notes"},
        {"name": "mine", "title": "舊版的我", "triggers": ["提醒"], "skill": ""}]}), encoding="utf-8")
    m = SimpleNamespace(name="mine", kind="cli", agent={"triggers": ["提醒我", "記一下"]}, skill="SKILL.md",
                        skill_path=str(tmp_path / "SKILL.md"))
    (tmp_path / "SKILL.md").write_text("---\nname: notes\ndescription: x\n---\nbody\n", encoding="utf-8")
    out = tp.install_warnings(m, str(tmp_path))
    assert len(out) == 2
    assert "⏰ 提醒（系統）" in out[0] and "提醒我" in out[0] and "提醒" in out[0]
    assert "notes" in out[1] and "📒 筆記" in out[1]                  # 說明書名字一樣
    assert all("舊版的我" not in line for line in out)                # 同名＝升級，不算
    assert tp.install_warnings(m, None) == [] and tp.install_warnings(m, str(tmp_path / "nope")) == []


def test_web_settings_list_change_and_forget(make_bot, owner):
    from tests.test_web import Client, ui_of
    bot = _conflict_bot(make_bot, ["好"])
    store = tp.picks_of(bot.app)
    store.remember(OWNER_ID, "remind|tool_a", "tool_a")
    c = Client(ui_of(bot))
    c.login(owner)
    status, data = c.get("/api/trigger_picks")
    assert status == 200
    assert any(x["a"] == "remind" and x["b"] == "tool_a" for x in data["conflicts"])
    assert data["picks"][0]["key"] == "remind|tool_a" and data["picks"][0]["pick_title"] == "📝 A 工具"
    assert c.post("/api/trigger_picks", {"key": "remind|tool_a", "pick": "money"})[0] == 400   # 只能選撞到的
    assert c.post("/api/trigger_picks", {"key": "x|y", "pick": "x"})[0] == 404                 # 只能改已記住的
    assert c.post("/api/trigger_picks", {"key": "remind|tool_a", "pick": "*"})[0] == 200
    assert store.all(OWNER_ID) == {"remind|tool_a": "*"}
    assert c.post("/api/trigger_picks", {"forget": "remind|tool_a"})[0] == 200
    assert store.all(OWNER_ID) == {}
    store.remember(OWNER_ID, "remind|tool_a", "remind")
    assert c.post("/api/trigger_picks", {"reset": True})[0] == 200 and store.all(OWNER_ID) == {}


def test_settings_page_script_has_the_section():
    here = os.path.dirname(os.path.abspath(__file__))
    js = open(os.path.join(here, "..", "src", "synox", "web", "static", "aliases.js"), encoding="utf-8").read()
    assert "/api/trigger_picks" in js and "textContent" in js and "innerHTML" not in js
