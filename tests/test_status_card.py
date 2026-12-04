"""一輪一張不響的狀態卡＋送出順序（docs/adr/0050）：agent.status_card 開著時，聊天裡多一張不響、結束就收掉的卡，
一輪產生的東西照「答案 → 面板 → 核准卡 → 提醒 → 錯誤」送，一輪正常只有一則響；關著（預設）、通道撐不住時跟以前一模一樣。

假通道記下每一個呼叫（不響的 post／一般的 send_message／改／刪／retract）；FakeAdapter 劇本、假時鐘；不連網、不開埠、不叫真的 AI。"""

import json
import re
import threading
from types import SimpleNamespace

import pytest

from isdtelekit.core.richtext import plain
from isdtelekit.testing import FakeChannel

from synox.agent import kernel as K
from synox.agent import turnout as outbox_mod
from synox.agent import statuscard, steer, stop
from synox.agent.kernel import TurnHook
from synox.agent.wake import CardOutcome
from synox.config import parse_agent
from synox.llm.base import LLMError, Reply, ToolCall

pytestmark = pytest.mark.usefixtures("no_sockets")

SECRET = "QZV-參數值-7731"
ON = {"status_card": True}


# ── 假通道 ────────────────────────────────────────────────────────────

class Tg(FakeChannel):
    """Telegram 樣子的假通道：post("sendMessage") 帶 disable_notification＝不響；send_message＝響。"""
    channel_name = "telegram"

    def __init__(self, *, post_ok=True, delete_ok=True, edit_out=None, post_out=None):
        super().__init__()
        self.calls = []
        self.posts = []
        self.post_ok = post_ok
        self.post_out = post_out
        self.delete_ok = delete_ok
        self.edit_out = edit_out

    def post(self, method, data, **kw):
        if method != "sendMessage":
            self.calls.append(("post", method))
            return {"ok": True}
        self.posts.append(dict(data))
        if not self.post_ok:
            self.calls.append(("post-failed", data["text"]))
            if isinstance(self.post_out, Exception):
                raise self.post_out
            return self.post_out if self.post_out is not None else {"ok": False, "status": 400, "description": "nope"}
        markup = json.loads(data["reply_markup"]) if "reply_markup" in data else None
        out = FakeChannel.send_message(self, data["chat_id"], data["text"], reply_markup=markup)
        self.calls.append(("quiet", plain(data["text"]), bool(markup), data.get("disable_notification")))
        return out

    def send_message(self, chat_id, text, reply_markup=None, **kw):
        out = super().send_message(chat_id, text, reply_markup=reply_markup, **kw)
        self.calls.append(("loud", plain(text), bool((reply_markup or {}).get("inline_keyboard"))))
        return out

    def edit_message_text(self, chat_id, message_id, text, reply_markup=None, **kw):
        super().edit_message_text(chat_id, message_id, text, reply_markup=reply_markup)
        self.calls.append(("edit", message_id, plain(text)))
        return self.edit_out if self.edit_out is not None else {"ok": True}

    def delete_message(self, chat_id, message_id):
        super().delete_message(chat_id, message_id)
        self.calls.append(("delete", message_id))
        return {"ok": self.delete_ok}

    # 給測試看的
    def loud(self):
        return [c[1] for c in self.calls if c[0] == "loud"]

    def card_texts(self):
        """卡上出現過的每一版字（開卡＋每次改）。"""
        first = [c[1] for c in self.calls if c[0] == "quiet" and c[1].startswith(statuscard.HEAD)]
        return first + [c[2] for c in self.calls if c[0] == "edit"]


class Dc(FakeChannel):
    channel_name = "discord"

    def __init__(self):
        super().__init__()
        self.calls = []

    def send_message(self, chat_id, text, reply_markup=None, quiet=False, **kw):
        out = super().send_message(chat_id, text, reply_markup=reply_markup)
        self.calls.append(("send", plain(text), bool(quiet)))
        return out

    def delete_message(self, chat_id, message_id):
        self.calls.append(("delete", message_id))
        return {"ok": True}


class Rec(FakeChannel):
    """記下送出的每一則（給「關著時逐字照舊」比對）。"""

    def __init__(self, name="telegram"):
        super().__init__()
        self.channel_name = name
        self.log = []

    def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.log.append((chat_id, plain(text), bool((reply_markup or {}).get("inline_keyboard"))))
        return super().send_message(chat_id, text, reply_markup=reply_markup, **kw)


class Exits(TurnHook):
    name = "exits"
    order = 95

    def __init__(self):
        self.ends = []
        self.ctx = []

    def on_turn_start(self, ctx, info):
        self.ctx.append(ctx)

    def on_turn_end(self, ctx):
        self.ends.append(ctx.exit)


def setup(make_bot, owner, script, *, agent=None, llm=None):
    raw = {"agent": dict(agent or {})}
    bot = make_bot(script, llm=llm, raw=raw)
    loop = bot.app.extras["synox_agent"]
    loop.set_memory(None)                      # 同一個測試裡建好幾支 bot（同一個資料夾）：記憶不經檔案互相帶過去
    hook = Exits()
    loop.add_hook(hook)
    return bot, loop, bot.app.users.get_or_create(owner), hook


def mem(loop, key):
    return [(m.role, m.content) for m in loop.history.get(key, [])]


def boom(error):
    def step(messages, tools):
        raise error
    return step


class Budget:
    def __init__(self, after=0):
        self.records, self.after = 0, after

    def exhausted(self, user):
        return self.records >= self.after

    def exempt(self, user):
        return False

    def record(self, tg_id, usage):
        self.records += 1
        return 0.0

    def cost(self, usage):
        return 0.0


def panel_tool(bot, loop, *, kind="cli"):
    """一個會送「帶按鈕的訊息」的工具（zz__panel）；kind＝cli 時 loop 把它當成 cli 工具（面板延後）。"""
    from isdtelekit.core.registry import READ
    app = bot.app

    def panel(api, chat_id, user, args):
        api.send_message(chat_id, "面板：今天三件事", reply_markup={"inline_keyboard": [[
            {"text": "看第一件", "callback_data": "zz:1"}]]})
        api.send_message(chat_id, "查到三件")
    app.registry.ensure_group("zz", "🧪 測試面板", "測試")
    app.registry.group("zz").leaf("panel", panel, "送一個面板", effect=READ)
    if kind:
        real = loop._pack
        fake = SimpleNamespace(name="zz", manifest=SimpleNamespace(kind=kind, group="zz"))
        loop._pack = lambda node: fake if node.path.startswith("zz") else real(node)


def run(make_bot, owner, script, api, *, agent=None, llm=None, text="幫我記一下", prep=None):
    bot, loop, user, hook = setup(make_bot, owner, script, agent=agent, llm=llm)
    if prep is not None:
        prep(bot, loop)
    loop.run_turn(api, owner, user, text)
    return bot, loop, user, hook


# ── 開關、通道 ─────────────────────────────────────────────────────────

def test_config_keys_only_when_written():
    out, problems = parse_agent({})
    assert "status_card" not in out and "status_card_end" not in out and problems == []
    out, problems = parse_agent({"status_card": True, "status_card_end": "line"})
    assert out["status_card"] is True and out["status_card_end"] == "line" and problems == []
    out, problems = parse_agent({"status_card": "yes", "status_card_end": "keep"})
    assert "status_card" not in out and "status_card_end" not in out and len(problems) == 2
    assert statuscard.enabled({"trace": True}) is False and statuscard.enabled(None) is False
    assert statuscard.enabled({"status_card": True}) is True
    assert statuscard.end_mode({"status_card_end": "weird"}) == "delete"


def test_support_by_channel():
    class Console(FakeChannel):
        channel_name = "console"

    class WebNoRetract(FakeChannel):
        channel_name = "web"

    class WebRetract(WebNoRetract):
        def retract_message(self, chat_id, message_id):
            return {"ok": True}

    assert statuscard.support(Tg()) == "delete"
    assert statuscard.support(Dc()) == "delete"
    assert statuscard.support(WebRetract()) == "retract"
    assert statuscard.support(WebNoRetract()) is None
    assert statuscard.support(Console()) is None
    assert statuscard.support(FakeChannel()) is None
    assert statuscard.support(SimpleNamespace(channel_name="multi")) is None


SCENARIOS = {
    "answer": (["好的，這是答案"], None, None),
    "tool": ([{"tool": "note__add", "args": {"text": "買牛奶"}}, "記好了"], None, None),
    "llm_error": ([boom(LLMError("連不上"))], None, None),
    "repeat": ([{"tool": "nope__x", "args": {"a": "1"}}] * 3 + ["不該到這裡"], None, None),
    "steps": ([{"tool": "note__add", "args": {"text": f"第{i}筆"}} for i in range(2)] + ["不該到這裡"],
              {"kind": "fake", "max_steps": 2}, None),
    "carded": ([Reply(text="我來清掉", tool_calls=[ToolCall("note__clear", {}, id="c1")])], None, None),
    "warned": ([Reply(text="答案在這", warnings=["提示可能被截斷"])], None, None),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_off_or_unsupported_is_identical(make_bot, owner, name):
    """關著（預設）＝送出的字、順序、按鈕、記憶跟以前一樣；開著但通道撐不住（假通道、終端機）也一樣，而且沒有送出匣。"""
    script, llm, _ = SCENARIOS[name]
    results = []
    for agent, channel in ((None, "telegram"), (ON, "fake"), (ON, "console")):
        rec = Rec(channel)
        bot, loop, user, hook = run(make_bot, owner, list(script), rec, agent=agent, llm=llm)
        results.append((rec.log, mem(loop, owner), hook.ends))
        assert all(c.card is None and c.outbox is None for c in hook.ctx)
    assert results[0] == results[1] == results[2]


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_on_same_words_only_order_and_ring_change(make_bot, owner, name):
    """開著（Telegram）：每一則的字、記憶、出口跟關著一樣；多的只有一張會消失的卡；一輪只有一則響。"""
    script, llm, _ = SCENARIOS[name]
    rec = Rec("telegram")
    _b, off_loop, _u, off_hook = run(make_bot, owner, list(script), rec, llm=llm)
    tg = Tg()
    _b, loop, _u, hook = run(make_bot, owner, list(script), tg, agent=ON, llm=llm)
    words = sorted(c[1] for c in tg.calls if c[0] in ("loud", "quiet") and not c[1].startswith(statuscard.HEAD))
    assert words == sorted(t for _c, t, _b2 in rec.log)
    assert mem(loop, owner) == mem(off_loop, owner) and hook.ends == off_hook.ends
    assert len(tg.loud()) == 1, tg.calls
    assert tg.calls[0][0] == "quiet" and tg.calls[0][1].startswith(statuscard.HEAD)          # 卡先出現、不響
    deleted = [i for i, c in enumerate(tg.calls) if c[0] == "delete"]
    assert len(deleted) == 1 and all(c[0] != "delete" for c in tg.calls[deleted[0] + 1:])
    assert all(c[0] in ("loud", "quiet") for c in tg.calls[deleted[0] + 1:])            # 收卡之後才送這一輪的東西


# ── 一般問答、順序、響不響 ─────────────────────────────────────────────

def test_plain_answer_card_then_delete_then_answer(make_bot, owner):
    tg = Tg()
    bot, loop, user, hook = run(make_bot, owner, ["這是答案"], tg, agent=ON, text="今天天氣如何\n第二行")
    assert [c[0] for c in tg.calls] == ["quiet", "delete", "loud"]
    card = tg.calls[0]
    assert card[1] in ("🤖 今天天氣如何\n⏳ 準備中", "🤖 今天天氣如何\n💭 想一下") and card[3] == "true"
    assert card[2] is True                                                         # 插話開著：卡上有〔⏹ 停〕
    assert tg.buttons_of(1) == [stop.STOP_PREFIX + hook.ctx[0].turn_id]
    assert tg.sent[0].reply_markup == {"inline_keyboard": [[{"text": "⏹ 停", "callback_data":
                                                                stop.STOP_PREFIX + hook.ctx[0].turn_id}]]}
    assert tg.calls[1] == ("delete", 1) and tg.loud() == ["這是答案"]
    assert mem(loop, owner) == [("user", "今天天氣如何\n第二行"), ("assistant", "這是答案")]
    assert hook.ctx[0].title == "今天天氣如何"


def test_no_stop_button_when_steering_off(make_bot, owner):
    tg = Tg()
    run(make_bot, owner, ["答"], tg, agent={"status_card": True, "steering": False})
    assert tg.calls[0][0] == "quiet" and tg.calls[0][2] is False and tg.sent[0].reply_markup is None


def test_telegram_post_failure_falls_back_to_a_normal_send(make_bot, owner):
    tg = Tg(post_ok=False)
    run(make_bot, owner, ["答"], tg, agent=ON)
    kinds = [c[0] for c in tg.calls]
    assert kinds[:2] == ["post-failed", "loud"] and tg.calls[1][1].startswith(statuscard.HEAD)   # 卡還是有（會響一次）
    assert ("delete", 1) in tg.calls and tg.calls[-1] == ("loud", "答", False)


@pytest.mark.parametrize("out", [{"ok": False, "error": "Read timed out"}, {"ok": False, "error": "invalid_json"},
                                 TimeoutError("timed out")], ids=["timeout", "garbled", "raised"])
def test_telegram_network_error_is_not_resent(make_bot, owner, out):
    """不響的送法遇到網路錯誤／逾時：不再用一般送重送（Telegram 可能已經收下了，重送會多一則）。只有明確被拒（4xx）才重送。"""
    tg = Tg(post_ok=False, post_out=out)
    bot, loop, user, hook = run(make_bot, owner, ["答"], tg, agent=ON)
    assert [c[0] for c in tg.calls] == ["post-failed", "loud"] and tg.loud() == ["答"]     # 卡沒有重送，只有答案
    assert outbox_mod.rejected({"ok": False, "error_code": 403}) and not outbox_mod.rejected({"ok": False, "status": 502})


def test_quiet_send_keeps_link_preview_and_reply_to():
    tg = Tg()
    outbox_mod.quiet_send(None, tg, 7, "一次性連結 https://example.invalid/x", link_preview=False, reply_to=42)
    sent = tg.posts[-1]
    assert json.loads(sent["link_preview_options"]) == {"is_disabled": True}
    assert json.loads(sent["reply_parameters"])["message_id"] == 42
    outbox_mod.sender(None, tg, 7, "答", link_preview=False, quiet=True)(True)            # 送出匣不響那條路也帶著
    assert "link_preview_options" in tg.posts[-1] and "quiet" not in tg.posts[-1]
    seen = []

    class Dc2(Dc):
        def send_message(self, chat_id, text, reply_markup=None, quiet=False, **kw):
            seen.append((quiet, kw))
            return super().send_message(chat_id, text, reply_markup=reply_markup, quiet=quiet)
    outbox_mod.quiet_send(None, Dc2(), 7, "答", link_preview=False, reply_to=9)
    assert seen == [(True, {"link_preview": False, "reply_to": 9})]


def test_cli_panel_goes_after_the_answer_and_is_quiet(make_bot, owner):
    tg = Tg()
    bot, loop, user, hook = run(make_bot, owner, [{"tool": "zz__panel", "args": {}}, "幫你查好了"], tg, agent=ON,
                                prep=lambda b, l: panel_tool(b, l, kind="cli"))
    after = tg.calls[[c[0] for c in tg.calls].index("delete") + 1:]
    assert after == [("loud", "幫你查好了", False), ("quiet", "面板：今天三件事", True, "true")]
    on_result = [m.content for m in loop.adapter.calls[1][0] if m.role == "tool"]
    rec = Rec("telegram")
    _b, off_loop, _u, _h = run(make_bot, owner, [{"tool": "zz__panel", "args": {}}, "幫你查好了"], rec,
                               prep=lambda b, l: panel_tool(b, l, kind="cli"))
    assert [t for _c, t, _x in rec.log] == ["面板：今天三件事", "幫你查好了"]          # 關著：面板在答案上面（以前的順序）
    off_result = [m.content for m in off_loop.adapter.calls[1][0] if m.role == "tool"]
    nonce = re.compile(r"SYNOX-TOOL-[a-z0-9]+")
    assert [nonce.sub("N", t) for t in on_result] == [nonce.sub("N", t) for t in off_result]   # AI 拿到的字一樣
    assert "〔已直接傳給使用者一則帶按鈕的訊息〕" in on_result[0]


def test_python_tool_panel_is_sent_right_away(make_bot, owner):
    tg = Tg()
    run(make_bot, owner, [{"tool": "zz__panel", "args": {}}, "幫你查好了"], tg, agent=ON,
        prep=lambda b, l: panel_tool(b, l, kind=""))
    kinds = [c[0] for c in tg.calls]
    panel = kinds.index("loud")
    assert tg.calls[panel] == ("loud", "面板：今天三件事", True) and panel < kinds.index("delete")
    assert tg.calls[-1] == ("loud", "幫你查好了", False)


def test_source_note_and_budget_note_after_the_answer_quiet(make_bot, owner):
    tg = Tg()

    def prep(bot, loop):
        real = loop._turn_body

        def body(*a, **kw):
            loop._ctx.budget["stats"]["capped"] = ["note__add"]      # 這一輪截過工具結果：輪結束時有 context 預算的提醒
            return real(*a, **kw)
        loop._turn_body = body
    bot, loop, user, hook = run(make_bot, owner, [Reply(text="答案在這", warnings=["提示可能被截斷"])], tg,
                                agent=ON, prep=prep)
    after = tg.calls[[c[0] for c in tg.calls].index("delete") + 1:]
    assert after[0] == ("loud", "答案在這", False)
    assert after[1][:2] == ("quiet", "⚠️ AI 來源的提醒：提示可能被截斷")
    assert after[2][0] == "quiet" and len(after) == 3 and len(tg.loud()) == 1


# ── 核准卡 ────────────────────────────────────────────────────────────

def test_carded_with_words_answer_rings_card_quiet(make_bot, owner):
    tg = Tg()
    clear = Reply(text="我來清掉", tool_calls=[ToolCall("note__clear", {}, id="c1")])
    bot, loop, user, hook = run(make_bot, owner, [clear], tg, agent=ON, text="清空筆記")
    after = tg.calls[[c[0] for c in tg.calls].index("delete") + 1:]
    assert after[0] == ("loud", "我來清掉", False)
    assert after[1][0] == "quiet" and "AI 想執行：/note_clear" in after[1][1] and after[1][2] is True
    assert mem(loop, owner) == [("user", "清空筆記"), ("assistant", "我來清掉\n" + loop.carded_note("note__clear"))]
    assert hook.ends == [K.EXIT_CARDED]
    go = [b for b in tg.buttons() if b.startswith("agent_ok:go:")]
    assert go and bot.app.extras["synox_approval_desk"].pending._items          # 卡的 token 出卡當下就有效


def test_carded_without_words_card_rings(make_bot, owner):
    tg = Tg()
    bot, loop, user, hook = run(make_bot, owner, [{"tool": "note__clear", "args": {}}], tg, agent=ON)
    after = tg.calls[[c[0] for c in tg.calls].index("delete") + 1:]
    assert len(after) == 1 and after[0][0] == "loud" and "AI 想執行：/note_clear" in after[0][1]
    assert mem(loop, owner)[-1] == ("assistant", loop.carded_note("note__clear"))


def test_approval_card_button_still_works(make_bot, owner):
    tg = Tg()
    bot, loop, user, hook = run(make_bot, owner, [{"tool": "note__clear", "args": {}}, "〔沒事〕"], tg, agent=ON)
    go = next(b for b in tg.buttons() if b.startswith("agent_ok:go:"))
    bot.press_and_wait(owner, go)
    from synox.agent.approve import EXPIRED
    assert bot.api.sent and EXPIRED not in bot.api.texts(owner)                       # 按得到：卡在送出前就登記好了
    assert not bot.app.extras["synox_approval_desk"].pending._items


# ── 出錯 ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("case", ["budget_mid", "llm_error", "crash", "repeat"])
def test_errors_card_gone_error_last_and_loud(make_bot, owner, case):
    from synox.agent.budget import EXHAUSTED
    first = {"tool": "zz__panel", "args": {}}
    scripts = {
        "budget_mid": [first, "不該到這裡"],
        "llm_error": [first, boom(LLMError("連不上"))],
        "crash": [first, boom(ValueError("壞了"))],
        "repeat": [first] + [{"tool": "nope__x", "args": {"a": "1"}}] * 3,
    }

    def prep(bot, loop):
        panel_tool(bot, loop, kind="cli")
        if case == "budget_mid":
            loop.budget = Budget(after=1)
    rec = Rec("telegram")
    _b, off_loop, _u, _h = run(make_bot, owner, scripts[case], rec, prep=prep)
    tg = Tg()
    _b, loop, _u, _h = run(make_bot, owner, scripts[case], tg, agent=ON, prep=prep)
    error = rec.log[-1][1]
    if case == "budget_mid":
        assert error == EXHAUSTED
    after = tg.calls[[c[0] for c in tg.calls].index("delete") + 1:]
    assert after == [("quiet", "面板：今天三件事", True, "true"), ("loud", error, False)]     # 面板先（不響）、錯誤最後（響）
    assert tg.loud() == [error] and mem(loop, owner) == mem(off_loop, owner)


def test_fallback_card_goes_out_after_the_card(make_bot, owner):
    error = LLMError("沒額度")
    error.choices = [("b", "備用模型")]
    tg = Tg()
    run(make_bot, owner, [boom(error)], tg, agent=ON)
    kinds = [c[0] for c in tg.calls]
    assert kinds[0] == "quiet" and "delete" in kinds
    assert kinds == ["quiet", "delete", "loud"] and "沒額度" in tg.calls[-1][1] and tg.calls[-1][2] is True


def test_body_crash_still_sends_registered_card_and_raises(make_bot, owner):
    tg = Tg()
    bot, loop, user, hook = setup(make_bot, owner, [{"tool": "note__clear", "args": {}}], agent=ON)

    def broken(tool):
        raise RuntimeError("carded note broke")
    loop.carded_note = broken
    with pytest.raises(RuntimeError):
        loop.run_turn(tg, owner, user, "清空")
    kinds = [c[0] for c in tg.calls]
    assert kinds[0] == "quiet" and "delete" in kinds
    assert tg.calls[-1][0] == "loud" and "AI 想執行：/note_clear" in tg.calls[-1][1]
    assert hook.ends == [K.EXIT_CRASH]


# ── 卡上的字、節流、429 ────────────────────────────────────────────────

def test_card_never_shows_tool_names_args_or_ids(make_bot, owner, monkeypatch):
    monkeypatch.setattr(statuscard, "MIN_EDIT_GAP", 0.0)
    gate = threading.Event()
    tg = Tg()

    def slow_second(messages, tools):
        gate.wait(0.5)                                         # 給改卡的執行緒一點時間
        return Reply(tool_calls=[ToolCall("note__add", {"text": SECRET + "二"}, id="b")])

    script = [{"tool": "note__add", "args": {"text": SECRET}}, slow_second, "兩筆都記好了"]
    bot, loop, user, hook = run(make_bot, owner, script, tg, agent=ON, text="記兩筆")
    texts = tg.card_texts()
    turn_id = hook.ctx[0].turn_id
    assert texts and all(t.startswith("🤖 記兩筆\n") for t in texts[:-1] or texts)
    for t in texts:
        for bad in ("note__add", "note_add", SECRET, turn_id, "第 1 步", "第1步", "step", "token", "US$"):
            assert bad not in t, (bad, t)
    allowed = {statuscard.STEP_READY, statuscard.STEP_THINK, statuscard.step_for_tool(bot.app, "note__add")}
    assert {t.split("\n")[1] for t in texts} <= allowed, texts


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def unit_card(api, clock, **kw):
    ctx = SimpleNamespace(api=api, chat_id=7, turn_id="abcd1234", elapsed=0.0)
    card = statuscard.StatusCard(None, ctx, "delete", clock=clock, threaded=False, **kw)
    card.title = "記兩筆"
    return card


def test_throttle_edits_at_most_every_five_seconds():
    clock, tg = Clock(), Tg()
    card = unit_card(tg, clock)
    assert card.open() and tg.calls[0][1] == "🤖 記兩筆\n⏳ 準備中"
    clock.now = 2.0
    card.step(statuscard.STEP_THINK)
    assert card.pump() is False                                # 離開卡不到 5 秒：不改
    clock.now = 6.0
    assert card.pump() is True and tg.calls[-1] == ("edit", 1, "🤖 記兩筆\n💭 想一下")
    clock.now = 7.0
    card.step("⏳ 記帳…")
    clock.now = 8.0
    card.step("⏳ 隨手記…")                                    # 2 秒內換兩次：只改一次
    assert card.pump() is False
    clock.now = 11.0
    assert card.pump() is True and tg.calls[-1] == ("edit", 1, "🤖 記兩筆\n⏳ 隨手記…")
    assert card.pump() is False                                # 字沒變：不改
    assert [c[0] for c in tg.calls].count("edit") == 2


def test_rate_limited_edit_waits_retry_after_then_retries():
    clock, tg = Clock(), Tg(edit_out={"ok": False, "retry_after": 3})
    card = unit_card(tg, clock)
    card.open()
    clock.now = 6.0
    card.step(statuscard.STEP_THINK)
    assert card.pump() is False and tg.calls[-1][0] == "edit"   # 429
    tg.edit_out = {"ok": True}
    clock.now = 8.0
    assert card.pump() is False                                # retry_after 之內不改
    clock.now = 9.5
    assert card.pump() is True and tg.calls[-1] == ("edit", 1, "🤖 記兩筆\n💭 想一下")
    assert statuscard._retry_after({"ok": False, "parameters": {"retry_after": 4}}) == 4.0
    assert statuscard._retry_after({"ok": False, "result": {"retry_after": 1.5}}) == 1.5


def test_steer_and_stop_lines():
    clock, tg = Clock(), Tg()
    card = unit_card(tg, clock, stop_button=True)
    card.open()
    card.steer(2)
    assert card.text() == "🤖 記兩筆\n⏳ 準備中\n📥 收到 2 則補充"
    card.steer(0)
    clock.now = 1.0
    card.stopping()                                             # 叫停：不等 5 秒
    assert card.pump() is True
    assert tg.calls[-1] == ("edit", 1, "🤖 記兩筆\n" + statuscard.STEP_STOPPING)
    assert tg.buttons_of(1) == [stop.STOP_PREFIX + "abcd1234"] and tg.sent[0].reply_markup["inline_keyboard"][0][0][
        "text"] == stop.FORCE_BUTTON
    card.forcing(stop.FORCE_WAIT_MODEL)
    assert card.pump() is True and tg.sent[0].reply_markup == {"inline_keyboard": []}


def test_step_words_for_tools(make_bot):
    bot = make_bot([])
    app = bot.app
    assert statuscard.step_for_tool(app, "skill_read") == statuscard.STEP_SKILL
    assert statuscard.step_for_tool(app, "system__cannot_do") is None
    assert statuscard.step_for_tool(app, "system__delegate") == statuscard.STEP_DELEGATE
    assert statuscard.step_for_tool(app, "note__add") == "⏳ " + stop.feature_name(app, "note__add") + "…"
    assert "note" not in statuscard.step_for_tool(app, "note__add")
    assert statuscard.step_for_tool(app, "nope__x") == statuscard.STEP_UNKNOWN
    assert statuscard.title_of("  \n" + "很長" * 20) == "很長" * 12 + "…"
    assert statuscard.title_of("") == statuscard.TITLE_EMPTY


# ── 收卡 ─────────────────────────────────────────────────────────────

def test_delete_fails_then_card_becomes_one_line(make_bot, owner):
    tg = Tg(delete_ok=False)
    run(make_bot, owner, ["答"], tg, agent=ON)
    kinds = [c[0] for c in tg.calls]
    assert kinds == ["quiet", "delete", "edit", "loud"]
    assert tg.calls[2][2].startswith("✅ 完成 · ") and tg.calls[2][2].endswith(" 秒")


def test_end_line_mode(make_bot, owner):
    tg = Tg()
    run(make_bot, owner, [{"tool": "note__clear", "args": {}}], tg,
        agent={"status_card": True, "status_card_end": "line"})
    assert ("edit", 1, statuscard.LINE_CARDED) in tg.calls and not any(c[0] == "delete" for c in tg.calls)
    tg2 = Tg()
    run(make_bot, owner, [boom(LLMError("連不上"))], tg2, agent={"status_card": True, "status_card_end": "line"})
    assert any(c[0] == "edit" and c[2].startswith("⚠️ 沒做完 · ") for c in tg2.calls)
    assert tg2.sent[0].reply_markup == {"inline_keyboard": []}                     # 收成一行：按鈕拿掉


# ── 叫醒 ─────────────────────────────────────────────────────────────

def test_wake_quiet_shows_no_card(make_bot, owner):
    tg = Tg()
    bot, loop, user, hook = setup(make_bot, owner, ["〔沒事〕"], agent=ON)
    loop.wake_turn(tg, owner, user, CardOutcome("/note_clear", True, ok=True, result="清了", tool="note__clear"))
    assert tg.calls == []
    assert hook.ends == [K.EXIT_WAKE_QUIET]


def test_wake_with_a_tool_opens_the_card_at_the_first_tool(make_bot, owner):
    tg = Tg()
    bot, loop, user, hook = setup(make_bot, owner, [{"tool": "note__add", "args": {"text": "補一筆"}}, "補好了"],
                                  agent=ON)
    loop.wake_turn(tg, owner, user, CardOutcome("/note_clear", True, ok=True, result="清了", tool="note__clear"))
    assert tg.calls[0][0] == "quiet"
    assert tg.calls[0][1] == "🤖 接著做剛才確認的事\n" + statuscard.step_for_tool(bot.app, "note__add")
    assert [c[0] for c in tg.calls][1:] == ["delete", "loud"] and tg.loud() == ["補好了"]


# ── 其他通道 ──────────────────────────────────────────────────────────

def test_discord_card_is_sent_with_quiet(make_bot, owner):
    dc = Dc()
    run(make_bot, owner, ["答"], dc, agent=ON)
    assert dc.calls[0][0] == "send" and dc.calls[0][1].startswith(statuscard.HEAD) and dc.calls[0][2] is True
    assert dc.calls[1] == ("delete", 1) and dc.calls[2] == ("send", "答", False)


def test_web_card_is_retracted_without_a_trace(make_bot, owner, tmp_path):
    from synox.web.channel import WebChannel
    from synox.web.chats import ChatStore
    store = ChatStore(str(tmp_path / "chats"))
    store.new_chat(owner, "新對話", chat_id="c1")
    api = WebChannel(store, owner, "c1")
    bot, loop, user, hook = run(make_bot, owner, ["網頁的答案"], api, agent=ON)
    messages = store.get(owner, "c1")["messages"]
    assert [m["text"] for m in messages] == ["網頁的答案"]                          # 卡不在、也沒有「已刪除」
    assert store.list_chats(owner)[0]["last"] == "網頁的答案"
    events, _rev = store.events(owner, "c1", since=1)
    assert [e for e in events if e.get("hidden")] and all(set(e) == {"id", "rev", "hidden"}
                                                          for e in events if e.get("hidden"))


def test_web_without_retract_has_no_card(make_bot, owner, tmp_path):
    from synox.web.channel import WebChannel
    from synox.web.chats import ChatStore

    class OldWeb(WebChannel):
        retract_message = None
    store = ChatStore(str(tmp_path / "chats"))
    store.new_chat(owner, "新對話", chat_id="c1")
    bot, loop, user, hook = run(make_bot, owner, ["網頁的答案"], OldWeb(store, owner, "c1"), agent=ON)
    assert [m["text"] for m in store.get(owner, "c1")["messages"]] == ["網頁的答案"]
    assert hook.ctx[0].card is None and hook.ctx[0].outbox is None


def test_group_chat_has_no_card(make_bot, owner):
    tg = Tg()
    bot, loop, user, hook = setup(make_bot, owner, ["群組的答案"], agent=ON)
    loop.run_turn(tg, -100, user, "在群組裡問")
    assert hook.ctx[0].card is None and tg.calls == [("loud", "群組的答案", False)]


def test_room_agent_never_gets_a_card(make_bot, owner):
    bot, loop, user, hook = setup(make_bot, owner, [], agent=ON)
    ctx = SimpleNamespace(turn_id="x", outbox=None, card=None)
    loop.turn_kind = K.TURN_ROOM
    loop._card_for(ctx, Tg(), owner, user, K.TURN_ROOM)
    assert ctx.card is None and ctx.outbox is None


# ── 停、插話（docs/adr/0051 接到卡上）───────────────────────────────────

class Gate:
    def __init__(self, reply):
        self.reply = reply
        self.entered, self.release = threading.Event(), threading.Event()

    def __call__(self, messages, tools):
        self.entered.set()
        assert self.release.wait(10)
        return Reply(text=self.reply) if isinstance(self.reply, str) else self.reply


def running_turn(make_bot, owner, script, agent=ON):
    bot, loop, user, hook = setup(make_bot, owner, script, agent=agent)
    tg = Tg()
    errors = []

    def go():
        try:
            loop.run_turn(tg, owner, user, "做一件事")
        except Exception as e:                      # pragma: no cover - 失敗時讓斷言看得到
            errors.append(e)
    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return bot, loop, user, hook, tg, thread, errors


def test_stop_button_on_the_card(make_bot, owner):
    g = Gate(Reply(tool_calls=[ToolCall("note__add", {"text": "咖啡"}, id="a")]))
    bot, loop, user, hook, tg, thread, errors = running_turn(make_bot, owner, [g, "不該到這裡"])
    assert g.entered.wait(5)
    ctx = hook.ctx[0]
    assert tg.buttons_of(1) == [stop.STOP_PREFIX + ctx.turn_id]
    other = bot.app.users.get_or_create(555)
    assert stop.request(loop, tg, 555, other, source="button", turn_id=ctx.turn_id,
                        cb=SimpleNamespace(cq_id="q1")) == stop_not_yours()
    assert tg.answers[-1] == stop_not_yours()
    out = stop.request(loop, tg, owner, user, source="button", turn_id=ctx.turn_id, cb=SimpleNamespace(cq_id="q2"))
    assert out == stop.STOP_ACK and not any(c[0] == "loud" and c[1] == stop.STOP_ACK for c in tg.calls)
    assert ctx.card._step == statuscard.STEP_STOPPING and ctx.stop_ack is None   # 卡就是收到的表示，沒有另一則
    g.release.set()
    thread.join(10)
    assert not errors and hook.ends == [K.EXIT_CANCELLED]
    after = tg.calls[[c[0] for c in tg.calls].index("delete") + 1:]
    assert after == [("loud", "⏹ 停了（還沒做任何動作）", False)] and len(tg.loud()) == 1
    assert stop.request(loop, tg, owner, user, source="button", turn_id=ctx.turn_id,
                        cb=SimpleNamespace(cq_id="q3")) == stop.ENDED              # 輪結束之後按＝明說已經結束


def stop_not_yours():
    from synox.agent.approve import NOT_YOURS
    return NOT_YOURS


def test_late_stop_with_a_card_still_says_it_had_finished(make_bot, owner):
    """叫停落在最後一個檢查點之後（這一輪照常答完）：卡上顯示過「⏹ 收到」、卡收掉了——補一則不響的「⏹ 這一輪剛好已經做完」，
    排在答案後面（跟 0051 沒卡時把「⏹ 收到」那一則改成這句一樣，不多響）。"""
    tg = Tg()
    bot, loop, user, hook = setup(make_bot, owner, ["答案"], agent=ON)
    real = loop.say

    def say(api, chat_id, text):
        stop.request(loop, tg, owner, user, source="command")      # 最後一個檢查點已經過了
        return real(api, chat_id, text)
    loop.say = say
    loop.run_turn(tg, owner, user, "問一件事")
    assert hook.ends == [K.EXIT_ANSWERED]
    after = tg.calls[[c[0] for c in tg.calls].index("delete") + 1:]
    assert after == [("loud", "答案", False), ("quiet", "⏹ 這一輪剛好已經做完（還沒做任何動作）", False, "true")]
    assert tg.loud() == ["答案"] and not any(c[1] == stop.STOP_ACK for c in tg.calls if len(c) > 1)


def test_force_stop_text_goes_on_the_card(make_bot, owner):
    g = Gate("答")
    bot, loop, user, hook, tg, thread, errors = running_turn(make_bot, owner, [g])
    assert g.entered.wait(5)
    ctx = hook.ctx[0]
    stop.request(loop, tg, owner, user, source="command")
    out = stop.request(loop, tg, owner, user, source="command")
    assert out in (stop.FORCE_WAIT_MODEL, stop.FORCE_KILLED)
    assert ctx.card._step == out and ctx.card._button == ""
    assert not any(c[0] == "loud" for c in tg.calls)                               # 強制停的說明在卡上，不另送
    g.release.set()
    thread.join(10)
    assert hook.ends == [K.EXIT_FORCED] and len(tg.loud()) == 1


def test_steer_line_on_the_card_instead_of_a_reply(make_bot, owner):
    g = Gate(Reply(tool_calls=[ToolCall("note__add", {"text": "咖啡"}, id="a")]))
    bot, loop, user, hook, tg, thread, errors = running_turn(make_bot, owner, [g, "照補充做好了"],
                                                             agent={"status_card": True, "steer_ack": "reply"})
    assert g.entered.wait(5)
    ctx = hook.ctx[0]
    from synox.guard import origin
    with origin.using(origin.Origin("telegram", owner, surface="telegram")):      # 人打的字才能插話
        assert steer.offer(loop, tg, owner, user, "改成拿鐵") == steer.INJECTED
    assert ctx.card._steer == 1 and "📥 收到 1 則補充" in ctx.card.text()
    assert not any(c[1] in (steer.ACK_FIRST,) for c in tg.calls if c[0] in ("quiet", "loud"))   # 有卡就不送短回覆
    g.release.set()
    thread.join(10)
    assert ctx.card._steer == 0 and hook.ends == [K.EXIT_ANSWERED] and tg.loud() == ["照補充做好了"]


# ── 送出匣本身 ─────────────────────────────────────────────────────────

def test_outbox_order_ring_and_late_adds():
    box = outbox_mod.TurnOutbox("t")
    seen = []

    def item(name):
        return lambda quiet: seen.append((name, quiet))
    box.add(outbox_mod.ERROR, item("error"))
    box.add(outbox_mod.NOTE, item("note"))
    box.add(outbox_mod.APPROVAL, item("card"))
    box.add(outbox_mod.PANEL, item("panel"))
    box.add(outbox_mod.ANSWER, item("answer"))

    def broken(quiet):
        raise RuntimeError("x")
    box.add(outbox_mod.PANEL, broken)
    assert box.flush() == ["answer", "panel", "panel", "approval", "note", "error"]
    assert seen == [("answer", False), ("panel", True), ("card", True), ("note", True), ("error", False)]
    assert box.flush() == []
    box.add(outbox_mod.ANSWER, item("late"))                    # 輪結束之後才來的：當場送
    assert seen[-1][0] == "late"
    lone = outbox_mod.TurnOutbox("u")
    lone.add(outbox_mod.APPROVAL, item("only-card"))
    lone.flush()
    assert seen[-1] == ("only-card", False)                     # 只有核准卡、沒有答案：照舊響
    with pytest.raises(ValueError):
        lone.add("weird", item("x"))


def test_quiet_send_uses_the_real_chat_for_a_linked_owner():
    tg = Tg()
    app = SimpleNamespace(extras={"telegram_link": SimpleNamespace(real=lambda chat: 4242 if chat == 7 else chat)})
    out = outbox_mod.quiet_send(app, tg, 7, "嗨", {"inline_keyboard": [[{"text": "a", "callback_data": "b"}]]})
    assert out["ok"] and tg.sent[0].chat_id == 4242 and tg.calls[0][3] == "true"


# ── 網頁的 hidden ──────────────────────────────────────────────────────

def test_chatstore_hidden_removes_without_trace(tmp_path):
    from synox.web.chats import ChatStore
    store = ChatStore(str(tmp_path / "c"), keep=3)
    store.new_chat(1, "新對話", chat_id="c1")
    a = store.append(1, "c1", "bot", "第一則")
    card = store.append(1, "c1", "bot", "🤖 卡")
    rev_before = store.rev(1)
    assert store.edit(1, card["id"], hidden=True) is True
    assert store.rev(1) == rev_before + 1
    assert [m["text"] for m in store.get(1, "c1")["messages"]] == ["第一則"]
    assert store.find(1, card["id"]) == (None, None) and store.edit(1, card["id"], hidden=True) is False
    assert store.reply_target(1, "c1", card["id"]) is None
    events, _ = store.events(1, "c1", since=a["rev"])
    assert {"id": card["id"], "rev": rev_before + 1, "hidden": True} in events
    assert all(not e.get("hidden") for e in store.events(1, "c1", since=0)[0])   # 第一次載入不帶拿掉的
    for i in range(3):
        store.append(1, "c1", "bot", f"後來的 {i}")
    assert len(store.get(1, "c1")["messages"]) == 3                             # 拿掉的不佔 KEEP 的位子


def test_chatstore_old_file_without_hidden_still_loads(tmp_path):
    from synox.web.chats import ChatStore
    folder = tmp_path / "c"
    folder.mkdir()
    (folder / "1.json").write_text(json.dumps({"rev": 3, "next_id": 3, "chats": [
        {"id": "c1", "title": "舊的", "created": 1, "updated": 2, "messages": [
            {"id": 1, "rev": 1, "from": "me", "text": "嗨", "buttons": [], "at": 1},
            {"id": 2, "rev": 2, "from": "bot", "text": "你好", "buttons": [], "at": 2}]}]}, ensure_ascii=False),
        encoding="utf-8")
    store = ChatStore(str(folder))
    assert [m["text"] for m in store.get(1, "c1")["messages"]] == ["嗨", "你好"]
    assert store.events(1, "c1", since=1)[0][0]["text"] == "你好"
    assert store.edit(1, 2, hidden=True) and [m["text"] for m in store.get(1, "c1")["messages"]] == ["嗨"]


def test_web_retract_only_own_chat(tmp_path):
    from synox.web.channel import WebChannel
    from synox.web.chats import ChatStore
    store = ChatStore(str(tmp_path / "c"))
    store.new_chat(1, "新對話", chat_id="c1")
    api = WebChannel(store, 1, "c1")
    mid = api.send_message(1, "🤖 卡")["result"]["message_id"]
    assert api.retract_message(2, mid) == {"ok": False}
    assert api.retract_message(1, "x") == {"ok": False}
    assert api.retract_message(1, mid) == {"ok": True} and store.get(1, "c1")["messages"] == []
