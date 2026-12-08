"""一輪的每一個出口（ADR 0048 §5 的 E01～E18）：送了什麼（照順序：哪個聊天、什麼字、有沒有按鈕、經 say 還是直接送）、
對話記憶記了什麼。這是特徵測試：先在還沒拆步驟的 loop 上跑綠，拆完要一字不差。

- 「say」＝經 AgentLoop.say（呈現層）；「raw」＝直接 api.send_message。測試把 loop.say 包一層做記號，
  另外 presentation.enabled 開著時，經 say 的那幾則一定是呈現層畫過的 Html（直接送的不是）——開與關各跑一次。
- 全部假資料、FakeAdapter 劇本，不連網、不叫真的 AI。"""

import logging

import pytest

from isdtelekit.core.richtext import Html, plain
from isdtelekit.testing import FakeChannel

from synox.agent import claims, kernel as K, loop as loop_mod, tools as tools_mod
from synox.agent.approve import IN_DM
from synox.agent.fallback_card import HALFWAY
from synox.agent.kernel import TurnHook
from synox.agent.wake import CardOutcome
from synox.llm import vision
from synox.llm.base import LLMError, Reply, ToolCall
from synox.llm.fake import FakeAdapter

pytestmark = pytest.mark.usefixtures("no_sockets")


@pytest.fixture
def logs_on():
    """別的測試（評測腳本）可能留下 logging.disable(…)：這裡先打開、測完還原（跟 test_web_report 一樣）。"""
    before = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    yield
    logging.disable(before)

OTHER_CHAT = 777                                   # 不是這個人的聊天（正號：網頁以外的「群組」情境，卡片照樣私訊）


class Rec(FakeChannel):
    """記下每一則：(via, chat_id, 純文字, 有沒有按鈕)；presentation 開著時另外記是不是 Html。"""

    def __init__(self, name: str = "fake"):
        super().__init__()
        self.channel_name = name
        self.via = "raw"
        self.log = []
        self.html = []

    def send_message(self, chat_id, text, reply_markup=None, **kw):
        buttons = bool((reply_markup or {}).get("inline_keyboard"))
        self.log.append((self.via, chat_id, plain(text), buttons))
        self.html.append(isinstance(text, Html))
        return super().send_message(chat_id, text, reply_markup=reply_markup, **kw)


class Budget:
    """伺服器版成員額度的替身：after＝記了幾次用量之後算用完（0＝一開始就用完）。"""

    def __init__(self, after: int = 0):
        self.records = 0
        self.after = after

    def exhausted(self, user) -> bool:
        return self.records >= self.after

    def exempt(self, user) -> bool:
        return False

    def record(self, tg_id, usage) -> float:
        self.records += 1
        return 0.0

    def cost(self, usage) -> float:
        return 0.0


class ExitRec(TurnHook):
    """記下每一輪結束時的出口代號（ctx.exit、ctx.exit_detail）。"""
    name = "exit-rec"
    order = 90

    def __init__(self):
        self.ends = []

    def on_turn_end(self, ctx):
        self.ends.append((ctx.exit, ctx.exit_detail) if ctx.exit_detail else ctx.exit)


def exits(loop):
    return next(h for h in loop.hooks if isinstance(h, ExitRec)).ends


@pytest.fixture(params=[False, True], ids=["plain", "presented"])
def presented(request):
    return request.param


@pytest.fixture
def turn(make_bot, owner, presented):
    """turn(script, llm=…, adapter=…) → (bot, loop, rec, user)。rec 是這一輪用的通道。"""
    made = []

    def factory(script=None, *, adapter=None, llm=None, raw=None):
        raw = dict(raw or {})
        if presented:
            raw["presentation"] = {"enabled": True}
        bot = make_bot(script, adapter=adapter, llm=llm, raw=raw)
        loop = bot.app.extras["synox_agent"]
        loop.add_hook(ExitRec())
        rec = Rec("telegram" if presented else "fake")
        original = loop.say

        def say(api, chat_id, text):
            rec.via = "say"
            try:
                return original(api, chat_id, text)
            finally:
                rec.via = "raw"
        loop.say = say
        made.append(rec)
        return bot, loop, rec, bot.app.users.get_or_create(owner)
    yield factory
    for rec in made:                                   # 呈現層開著：經 say 的都畫過，直接送的都沒有
        if presented:
            assert rec.html == [via == "say" for via, *_ in rec.log], rec.log
        else:
            assert not any(rec.html)


def mem(loop, key):
    return [(m.role, m.content) for m in loop.history.get(key, [])]


def pair(said, answer):
    return [("user", said), ("assistant", answer)]


def boom(error):
    def step(messages, tools):
        raise error
    return step


# ── E01／E02：開輪前額度用完 ─────────────────────────────────────────

def test_e01_budget_before(turn, owner):
    from synox.agent.budget import EXHAUSTED
    bot, loop, rec, user = turn(["不該被叫到"])
    loop.budget = Budget(after=0)
    loop.run_turn(rec, owner, user, "嗨")
    assert rec.log == [("raw", owner, EXHAUSTED, False)]
    assert mem(loop, owner) == [] and loop.adapter.calls == []
    assert exits(loop) == [K.EXIT_BUDGET_BEFORE]


def test_e02_wake_budget_before(turn, owner):
    bot, loop, rec, user = turn(["不該被叫到"])
    loop.budget = Budget(after=0)
    loop.wake_turn(rec, owner, user, CardOutcome("/note_clear", True, ok=True, result="清了", tool="note__clear"))
    assert rec.log == [] and mem(loop, owner) == [] and loop.adapter.calls == []
    assert exits(loop) == [K.EXIT_BUDGET_BEFORE]


# ── E03～E05：看圖 ──────────────────────────────────────────────────

def _part():
    from test_vision import part
    return part()


def test_e03_vision_none(turn, owner):
    bot, loop, rec, user = turn(["不該被叫到"])
    loop.run_turn(rec, owner, user, "看這個", images=[_part()])
    words = vision.no_vision_text(loop.adapter)
    assert rec.log == [("say", owner, words, False)]
    assert mem(loop, owner) == pair(vision.placeholder("看這個", 1), words) and loop.adapter.calls == []
    assert exits(loop) == [K.EXIT_VISION_NONE]


def test_vision_none_with_files_is_not_an_exit(turn, owner):
    bot, loop, rec, user = turn(["看了檔案"])
    loop.run_turn(rec, owner, user, "看這個", images=[_part()], files=[("清單.txt", "牛奶")])
    assert rec.log == [("raw", owner, "🖼️ " + vision.no_vision_text(loop.adapter), False),
                       ("say", owner, "看了檔案", False)]
    assert mem(loop, owner) == pair("看這個\n〔附件：清單.txt〕（附件內容沒有保留，要再看請重傳）", "看了檔案")
    assert exits(loop) == [K.EXIT_ANSWERED]


def _empty_loader():
    def loader():
        return [], ["圖太大，沒有送給 AI。"]
    loader.count = 1
    return loader


def test_e04_vision_no_parts(turn, owner):
    bot, loop, rec, user = turn(adapter=FakeAdapter(["不該被叫到"], supports_vision=True))
    loop.run_turn(rec, owner, user, "", images=_empty_loader())
    assert rec.log == [("raw", owner, "🖼️ 圖太大，沒有送給 AI。", False)]
    assert mem(loop, owner) == [] and loop.adapter.calls == []
    assert exits(loop) == [K.EXIT_VISION_NO_PARTS]


def test_vision_no_parts_with_text_is_not_an_exit(turn, owner):
    bot, loop, rec, user = turn(adapter=FakeAdapter(["好"], supports_vision=True))
    loop.run_turn(rec, owner, user, "這是什麼", images=_empty_loader())
    said = "這是什麼\n（使用者有附圖片，但圖片沒有收到，你看不到；不要假裝看過。）"
    assert rec.log == [("raw", owner, "🖼️ 圖太大，沒有送給 AI。", False), ("say", owner, "好", False)]
    assert mem(loop, owner) == pair(said, "好")
    assert exits(loop) == [K.EXIT_ANSWERED]


def test_e05_vision_failed(turn, owner):
    bot, loop, rec, user = turn(["不該被叫到"], llm={"kind": "fake", "vision_model": {"kind": "fake"}})
    loop.vision_adapter = FakeAdapter([boom(LLMError("連不到看圖模型"))], supports_vision=True)
    loop.run_turn(rec, owner, user, "這是什麼", images=[_part()])
    assert rec.log == [("raw", owner, "⚠️ 看圖模型沒有回應：連不到看圖模型", False)]
    assert mem(loop, owner) == pair(vision.placeholder("這是什麼", 1), "（看圖模型沒有回應，這張圖沒有看）")
    assert loop.adapter.calls == []
    assert exits(loop) == [K.EXIT_VISION_FAILED]


# ── E06：做到一半額度用完 ─────────────────────────────────────────────

def test_e06_budget_mid(turn, owner):
    from synox.agent.budget import EXHAUSTED
    bot, loop, rec, user = turn([{"tool": "note__add", "args": {"text": "買牛奶"}}, "不該到這裡"])
    loop.budget = Budget(after=1)                   # 第一步記了用量之後就用完
    loop.run_turn(rec, owner, user, "記買牛奶")
    assert rec.log == [("raw", owner, EXHAUSTED, False)]
    assert mem(loop, owner) == pair("記買牛奶", "（額度用完，沒做完）") and len(loop.adapter.calls) == 1
    assert exits(loop) == [K.EXIT_BUDGET_MID]


def test_e06_budget_mid_on_a_gate_retry(turn, owner):
    from synox.agent.budget import EXHAUSTED
    bot, loop, rec, user = turn(["已記下買牛奶", "不該到這裡"], llm={"kind": "fake", "completion_guard": "on"})
    loop.budget = Budget(after=1)
    loop.run_turn(rec, owner, user, "記買牛奶")
    assert rec.log == [("raw", owner, EXHAUSTED, False)]
    assert mem(loop, owner) == pair("記買牛奶", "（額度用完，沒做完）") and len(loop.adapter.calls) == 1
    assert exits(loop) == [K.EXIT_BUDGET_MID]


# ── E07～E09：叫不動 AI ──────────────────────────────────────────────

def _ask_error(loop=None):
    e = LLMError("主要來源：額度用完")
    e.choices = [("backup", "備援甲")]
    e.adapter = loop.adapter if loop is not None else None
    return e


def test_e07_fallback_ask_without_desk(turn, owner):
    bot, loop, rec, user = turn()
    loop.adapter.script = [boom(_ask_error())]
    bot.app.extras.pop("synox_fallback_desk")
    loop.run_turn(rec, owner, user, "嗨")
    assert rec.log == [("raw", owner, "⚠️ AI 沒有回應：主要來源：額度用完", False)]
    assert mem(loop, owner) == []
    assert exits(loop) == [K.EXIT_FALLBACK_ASK]


def test_e07_fallback_ask_in_a_negative_chat(turn, owner):
    bot, loop, rec, user = turn()
    loop.adapter.script = [boom(_ask_error())]
    loop.run_turn(rec, -100, user, "嗨")
    assert rec.log == [("raw", -100, "⚠️ AI 沒有回應：主要來源：額度用完", False)]
    assert mem(loop, (-100, owner)) == []
    assert exits(loop) == [K.EXIT_FALLBACK_ASK]


def test_e07_fallback_ask_halfway(turn, owner):
    bot, loop, rec, user = turn()
    loop.adapter.script = [{"tool": "note__add", "args": {"text": "買牛奶"}}, boom(_ask_error())]
    loop.run_turn(rec, owner, user, "記買牛奶")
    assert rec.log == [("raw", owner, "⚠️ AI 沒有回應：主要來源：額度用完\n" + HALFWAY, False)]
    assert mem(loop, owner) == []
    assert exits(loop) == [K.EXIT_FALLBACK_ASK]


def test_e07_fallback_ask_card(turn, owner):
    bot, loop, rec, user = turn()
    loop.adapter.script = [boom(_ask_error(loop))]
    loop.run_turn(rec, owner, user, "嗨")
    ((via, chat, text, buttons),) = rec.log
    assert (via, chat, buttons) == ("raw", owner, True)
    assert text.startswith("⚠️ 主要來源：額度用完\n按「改用」會用那個來源把剛剛那句重送一次。\n（") and text.endswith("分鐘內有效）")
    assert mem(loop, owner) == []
    assert exits(loop) == [K.EXIT_FALLBACK_ASK]


def test_e07_fallback_ask_card_from_another_chat(turn, owner):
    bot, loop, rec, user = turn()
    loop.adapter.script = [boom(_ask_error(loop))]
    loop.run_turn(rec, OTHER_CHAT, user, "嗨")
    assert [(v, c, b) for v, c, _t, b in rec.log] == [("raw", owner, True), ("raw", OTHER_CHAT, False)]
    assert rec.log[1][2] == IN_DM
    assert mem(loop, (OTHER_CHAT, owner)) == []
    assert exits(loop) == [K.EXIT_FALLBACK_ASK]


def test_e08_llm_error(turn, owner):
    bot, loop, rec, user = turn()
    loop.adapter.script = [boom(LLMError("連不到 AI 伺服器"))]
    loop.run_turn(rec, owner, user, "嗨")
    assert rec.log == [("raw", owner, "⚠️ AI 沒有回應：連不到 AI 伺服器", False)]
    assert mem(loop, owner) == []
    assert exits(loop) == [K.EXIT_LLM_ERROR]


def test_e09_adapter_crash(turn, owner, caplog, logs_on):
    """刻意的行為改變（docs/adr/0054，agent.plain_errors 預設開）：畫面只有固定一句，類別名與原文只在 log。
    關掉的樣子見下一題（跟 ADR 0048 §5 的 E09 一字不差）。"""
    bot, loop, rec, user = turn()
    loop.adapter.script = [boom(RuntimeError("插頭鬆了"))]
    with caplog.at_level(logging.ERROR):
        loop.run_turn(rec, owner, user, "嗨")
    assert rec.log == [("raw", owner, loop_mod.CRASH_TEXT, False)]
    assert "RuntimeError" not in rec.log[0][2] and "插頭鬆了" not in rec.log[0][2]
    assert mem(loop, owner) == [] and "[AGENT] adapter failed" in caplog.text and "插頭鬆了" in caplog.text
    assert exits(loop) == [(K.EXIT_ADAPTER_CRASH, "RuntimeError")]


def test_e09_adapter_crash_plain_errors_off(turn, owner, caplog, logs_on):
    bot, loop, rec, user = turn(raw={"agent": {"plain_errors": False}})
    loop.adapter.script = [boom(RuntimeError("插頭鬆了"))]
    with caplog.at_level(logging.ERROR):
        loop.run_turn(rec, owner, user, "嗨")
    assert rec.log == [("raw", owner, "⚠️ AI 出錯了：RuntimeError: 插頭鬆了", False)]
    assert mem(loop, owner) == [] and "[AGENT] adapter failed" in caplog.text
    assert exits(loop) == [(K.EXIT_ADAPTER_CRASH, "RuntimeError")]


# ── E10：叫醒那一輪沒事 ──────────────────────────────────────────────

def test_e10_wake_quiet(turn, owner):
    bot, loop, rec, user = turn(["〔沒事〕"])
    loop.wake_turn(rec, owner, user, CardOutcome("/note_clear", True, ok=True, result="清了", tool="note__clear"))
    assert rec.log == [] and mem(loop, owner) == [] and len(loop.adapter.calls) == 1
    assert exits(loop) == [K.EXIT_WAKE_QUIET]


# ── E11～E13：沒有工具呼叫的回答 ─────────────────────────────────────

ON = {"kind": "fake", "completion_guard": "on"}


def test_e11_claim_blocked(turn, owner):
    bot, loop, rec, user = turn(["已記下買牛奶", "好的，已經記下來了", "記好了！"], llm=ON)
    loop.run_turn(rec, owner, user, "記買牛奶")
    reason = claims.CLAIM_WITHOUT_CALL
    assert rec.log == [("say", owner, claims.blocked_message(reason, "記好了！", []), False)]
    assert mem(loop, owner) == pair("記買牛奶", claims.memory_note(reason))
    assert exits(loop) == [(K.EXIT_CLAIM_BLOCKED, claims.CLAIM_WITHOUT_CALL)]


def test_e11_claim_blocked_with_a_source_warning(turn, owner):
    bot, loop, rec, user = turn([Reply(text="已記下買牛奶", warnings=["提示很可能被截斷"]), "已記下", "已記下了"], llm=ON)
    loop.run_turn(rec, owner, user, "記買牛奶")
    reason = claims.CLAIM_WITHOUT_CALL
    assert rec.log == [("say", owner, claims.blocked_message(reason, "已記下了", []), False),
                       ("raw", owner, "⚠️ AI 來源的提醒：提示很可能被截斷", False)]
    assert mem(loop, owner) == pair("記買牛奶", claims.memory_note(reason))
    assert exits(loop) == [(K.EXIT_CLAIM_BLOCKED, claims.CLAIM_WITHOUT_CALL)]


def test_e11_promise_mismatch_keeps_only_the_receipt(turn, owner):
    from test_claims_promise import ADD, _rec, _remind_emits
    bot, loop, rec, user = turn([ADD] + ["好，明天早上 9 點會提醒你。"] * 3)
    _remind_emits(bot, _rec())
    loop.run_turn(rec, owner, user, "明天早上 8 點提醒我吃藥")
    receipts = claims.receipts_of(loop.last_ledger())
    reason = claims.PROMISE_MISMATCH
    assert receipts
    assert rec.log == [("say", owner, claims.blocked_message(reason, "好，明天早上 9 點會提醒你。", receipts), False)]
    assert mem(loop, owner) == pair("明天早上 8 點提醒我吃藥", claims.blocked_message(reason, "", receipts))
    assert exits(loop) == [(K.EXIT_CLAIM_BLOCKED, claims.PROMISE_MISMATCH)]


def test_e12_claim_nudged(turn, owner):
    bot, loop, rec, user = turn(["我來幫你查一下。"] * 3, llm=ON)
    loop.run_turn(rec, owner, user, "這個月花多少")
    sent = claims.nudged_message("我來幫你查一下。")
    assert rec.log == [("say", owner, sent, False)]
    assert mem(loop, owner) == pair("這個月花多少", sent)
    assert exits(loop) == [(K.EXIT_CLAIM_NUDGED, "progress_only")]


def test_e13_answered(turn, owner):
    bot, loop, rec, user = turn(["好，知道了"])
    loop.run_turn(rec, owner, user, "嗨")
    assert rec.log == [("say", owner, "好，知道了", False)]
    assert mem(loop, owner) == pair("嗨", "好，知道了")
    assert exits(loop) == [K.EXIT_ANSWERED]


def test_e13_empty_answer(turn, owner):
    bot, loop, rec, user = turn([Reply(text="   ")])
    loop.run_turn(rec, owner, user, "嗨")
    assert rec.log == [("say", owner, "（AI 沒有說話）", False)]
    assert mem(loop, owner) == pair("嗨", "（AI 沒有說話）")
    assert exits(loop) == [K.EXIT_ANSWERED]


def test_e13_answered_with_a_source_warning(turn, owner):
    bot, loop, rec, user = turn([Reply(text="好", warnings=["回覆被切掉了", "第二個提醒"])])
    loop.run_turn(rec, owner, user, "嗨")
    assert rec.log == [("say", owner, "好", False), ("raw", owner, "⚠️ AI 來源的提醒：回覆被切掉了", False)]
    assert mem(loop, owner) == pair("嗨", "好")
    assert exits(loop) == [K.EXIT_ANSWERED]


def test_e13_answered_after_a_tool(turn, owner):
    bot, loop, rec, user = turn([{"tool": "note__add", "args": {"text": "買牛奶"}}, "記好了"])
    loop.run_turn(rec, owner, user, "記買牛奶")
    assert rec.log == [("say", owner, "記好了", False)]                 # 工具的字交給 AI，不直接送給人
    assert mem(loop, owner) == pair("記買牛奶", "記好了")
    assert exits(loop) == [K.EXIT_ANSWERED]


# ── E14～E16：工具呼叫那一段的出口 ───────────────────────────────────

def test_e14_cannot_do_after_an_earlier_call(turn, owner):
    bot, loop, rec, user = turn([[{"tool": "note__add", "args": {"text": "買牛奶"}},
                                  {"tool": tools_mod.CANNOT_DO, "args": {"reason": "沒有寄信的工具"}},
                                  {"tool": "note__add", "args": {"text": "不該跑"}}]])
    loop.run_turn(rec, owner, user, "記下來再寄信")
    assert rec.log == [("say", owner, "做不到：沒有寄信的工具", False)]
    assert mem(loop, owner) == pair("記下來再寄信", "做不到：沒有寄信的工具")
    assert [e.tool for e in loop.last_ledger()] == ["note__add"]          # 排在前面的執行了、後面的沒有
    assert exits(loop) == [K.EXIT_CANNOT_DO]


def test_e14_cannot_do_without_a_reason(turn, owner):
    bot, loop, rec, user = turn([{"tool": tools_mod.CANNOT_DO, "args": {}}])
    loop.run_turn(rec, owner, user, "寄信")
    assert rec.log == [("say", owner, "做不到：（AI 沒有說原因）", False)]
    assert mem(loop, owner) == pair("寄信", "做不到：（AI 沒有說原因）")
    assert exits(loop) == [K.EXIT_CANNOT_DO]


def test_e22_asked_with_buttons(turn, owner):
    """system__ask_user（docs/adr/0059）：一則問題＋按鈕（直接送，不經 say）、記憶記問題與選項、後面的呼叫不執行。"""
    bot, loop, rec, user = turn([[{"tool": tools_mod.ASK_USER, "args": {"question": "要記在哪一天？",
                                                                          "options": ["今天", "昨天"]}},
                                  {"tool": "note__add", "args": {"text": "不該跑"}}]])
    loop.run_turn(rec, owner, user, "記一筆")
    assert rec.log == [("raw", owner, "要記在哪一天？", True)]
    assert mem(loop, owner) == pair("記一筆", "要記在哪一天？\n（選項：今天／昨天；也可以自己輸入。等使用者回答）")
    assert loop.last_ledger() == []
    assert exits(loop) == [K.EXIT_ASKED]


def test_e15_carded_in_dm(turn, owner):
    """刻意的行為改變（docs/adr/0054，agent.keep_text 預設開）：AI 同一個回覆裡說的話經 say 先送、再出卡；
    記憶是「說的話＋換行＋carded_note」。關掉的樣子見下一題（跟 ADR 0048 §5 的 E15 一字不差）。"""
    clear = Reply(text="我來清掉", tool_calls=[ToolCall("note__clear", {}, id="c1"),
                                             ToolCall("note__add", {"text": "不該跑"}, id="c2")])
    bot, loop, rec, user = turn([clear, "不該到這裡"])
    loop.run_turn(rec, owner, user, "清空筆記")
    first, (via, chat, text, buttons) = rec.log
    assert first == ("say", owner, "我來清掉", False)                     # 先說話
    assert (via, chat, buttons) == ("raw", owner, True) and "AI 想執行：/note_clear" in text
    assert "我來清掉" not in text
    assert mem(loop, owner) == pair("清空筆記", "我來清掉\n" + loop.carded_note("note__clear"))
    assert mem(loop, owner)[-1][1] == "我來清掉\n（已送出確認卡：note__clear，等使用者按）"
    assert len(loop.adapter.calls) == 1 and [e.tool for e in loop.last_ledger()] == ["note__clear"]
    assert exits(loop) == [K.EXIT_CARDED]


def test_e15_carded_in_dm_keep_text_off(turn, owner):
    clear = Reply(text="我來清掉", tool_calls=[ToolCall("note__clear", {}, id="c1"),
                                             ToolCall("note__add", {"text": "不該跑"}, id="c2")])
    bot, loop, rec, user = turn([clear, "不該到這裡"], raw={"agent": {"keep_text": False}})
    loop.run_turn(rec, owner, user, "清空筆記")
    ((via, chat, text, buttons),) = rec.log
    assert (via, chat, buttons) == ("raw", owner, True) and "AI 想執行：/note_clear" in text
    assert "我來清掉" not in text                                         # 關著：AI 同一個回覆裡說的話不送
    assert mem(loop, owner) == pair("清空筆記", loop.carded_note("note__clear"))
    assert mem(loop, owner)[-1][1] == "（已送出確認卡：note__clear，等使用者按）"
    assert len(loop.adapter.calls) == 1 and [e.tool for e in loop.last_ledger()] == ["note__clear"]
    assert exits(loop) == [K.EXIT_CARDED]


def test_e15_carded_from_another_chat(turn, owner):
    bot, loop, rec, user = turn([{"tool": "note__clear", "args": {}}])
    # 測試用的工具都只給私訊（surfaces: dm）：把「給不給 AI」換成照私訊判斷，才走得到「卡片私訊、群組說一聲」那條路
    loop.decision = lambda u, node, chat_id: loop_mod.ai_decision(bot.app, u, node, chat_id=u.tg_id)
    loop.run_turn(rec, OTHER_CHAT, user, "清空筆記")
    assert [(v, c, b) for v, c, _t, b in rec.log] == [("raw", owner, True), ("raw", OTHER_CHAT, False)]
    assert rec.log[1][2] == IN_DM
    assert mem(loop, (OTHER_CHAT, owner)) == pair("清空筆記", "（已送出確認卡：note__clear，等使用者按）")
    assert exits(loop) == [K.EXIT_CARDED]


def test_e16_repeat_fail(turn, owner):
    bot, loop, rec, user = turn([{"tool": "nope__x", "args": {"a": "1"}}] * 3 + ["不該到這裡"])
    loop.run_turn(rec, owner, user, "做一件事")
    assert rec.log == [("raw", owner, loop_mod.REPEAT_STOP, False)]
    assert mem(loop, owner) == pair("做一件事", loop_mod.REPEAT_MEMORY)
    assert len(loop.adapter.calls) == 3
    assert loop_mod.REPEAT_HINT in loop.adapter.calls[2][0][-1].content     # 第 2 次失敗之後給 AI 的那一行
    assert exits(loop) == [K.EXIT_REPEAT_FAIL]


# ── E17：步數用完 ────────────────────────────────────────────────────

def _adds(n):
    return [{"tool": "note__add", "args": {"text": f"第 {i} 筆"}} for i in range(n)]


def test_e17_out_of_steps_fallback(turn, owner):
    bot, loop, rec, user = turn(_adds(2) + ["不該到這裡"], llm={"kind": "fake", "max_steps": 2})
    loop.run_turn(rec, owner, user, "記三筆")
    assert rec.log == [("raw", owner, "（做了 2 步還沒做完，先停在這裡。可以換個說法再試。）", False)]
    assert mem(loop, owner) == pair("記三筆", "（步數用完，沒做完）") and len(loop.adapter.calls) == 2
    assert exits(loop) == [(K.EXIT_OUT_OF_STEPS, "fallback")]


def test_e17_out_of_steps_summary(turn, owner):
    bot, loop, rec, user = turn(_adds(2) + ["記了兩筆，還差第三筆"],
                                llm={"kind": "fake", "max_steps": 2, "summarize_on_limit": "on"})
    loop.run_turn(rec, owner, user, "記三筆")
    head = "（做了 2 步還沒做完，先停在這裡。"
    assert rec.log == [("say", owner, head + "）記了兩筆，還差第三筆", False)]
    assert mem(loop, owner) == pair("記三筆", "（步數用完，沒做完）記了兩筆，還差第三筆")
    assert loop.adapter.calls[2][1] == []                                 # 總結不帶工具
    assert exits(loop) == [(K.EXIT_OUT_OF_STEPS, "summary")]


def test_e17_out_of_steps_summary_blocked(turn, owner):
    script = [{"tool": "nope__a", "args": {}}, {"tool": "nope__b", "args": {}}, "已記下三筆"]
    bot, loop, rec, user = turn(script, llm={"kind": "fake", "max_steps": 2, "summarize_on_limit": "on",
                                             "completion_guard": "on"})
    loop.run_turn(rec, owner, user, "記三筆")
    head = "（做了 2 步還沒做完，先停在這裡。"
    blocked = claims.blocked_message(claims.CLAIM_WITHOUT_CALL, "已記下三筆", [])
    assert rec.log == [("say", owner, head + "）\n" + blocked, False)]
    assert mem(loop, owner) == pair("記三筆", "（步數用完，沒做完）")
    assert exits(loop) == [(K.EXIT_OUT_OF_STEPS, "blocked")]


def test_e17_out_of_steps_summary_fails(turn, owner):
    bot, loop, rec, user = turn(_adds(2) + [boom(LLMError("斷了"))],
                                llm={"kind": "fake", "max_steps": 2, "summarize_on_limit": "on"})
    loop.run_turn(rec, owner, user, "記三筆")
    assert rec.log == [("raw", owner, "（做了 2 步還沒做完，先停在這裡。可以換個說法再試。）", False)]
    assert mem(loop, owner) == pair("記三筆", "（步數用完，沒做完）")
    assert exits(loop) == [(K.EXIT_OUT_OF_STEPS, "fallback")]


# ── E18：沒接住的例外 ────────────────────────────────────────────────

def test_e18_crash_propagates_and_writes_nothing(turn, owner):
    bot, loop, rec, user = turn([{"tool": "note__add", "args": {"text": "買牛奶"}}, "好"])

    def broken(*_a, **_k):
        raise RuntimeError("不是工具本身的錯")
    loop.call_tool = broken
    with pytest.raises(RuntimeError, match="不是工具本身的錯"):
        loop.run_turn(rec, owner, user, "記買牛奶")
    assert rec.log == [] and mem(loop, owner) == []
    del loop.call_tool                                                     # 鎖有放掉：同一段對話下一輪照常
    loop.run_turn(rec, owner, user, "嗨")
    assert rec.log == [("say", owner, "好", False)]
    assert exits(loop) == [K.EXIT_CRASH, K.EXIT_ANSWERED]


# ── 頻道 AI：E01、E15 ────────────────────────────────────────────────

def test_room_e01_pool_exhausted(tmp_path):
    from synox.agent.budget import POOL_EXHAUSTED
    from test_discord_room_ai import ai_app, chat, rid
    adapter = FakeAdapter(["不該被叫到"])
    app, http, room = ai_app(tmp_path, adapter)
    room.agent.pool.exhausted = lambda: True
    room.agent.add_hook(ExitRec())
    assert chat(app, http, room, "你好") == [POOL_EXHAUSTED]
    assert adapter.calls == [] and room.agent.history.get(rid(app), []) == []
    assert exits(room.agent) == [K.EXIT_BUDGET_BEFORE]


def test_room_e15_needs_dm(tmp_path):
    from synox.agent.room import DM_ONLY
    from test_discord_room_ai import ai_app, chat, rid
    adapter = FakeAdapter([Reply(text="我來清", tool_calls=[ToolCall("board__wipe", {}, id="w")]), "不該到這裡"])
    app, http, room = ai_app(tmp_path, adapter)
    room.agent.add_hook(ExitRec())
    assert chat(app, http, room, "把佈告欄清掉") == [DM_ONLY]
    history = room.agent.history[rid(app)]
    assert history[-1].content == "（board__wipe 要到私訊做，已請對方私訊；頻道裡沒有執行）"
    assert len(adapter.calls) == 1
    assert exits(room.agent) == [K.EXIT_CARDED]
