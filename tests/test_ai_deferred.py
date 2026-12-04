"""AI 不可用時的延後工作（ADR 0053）：排不排、放出來、只自動一次、接著做、通知重傳、探測、期限、取消、備援卡、存檔、入口。
全部假資料：FakeAdapter 劇本、假時鐘、tmp_path、真的 Vault（測試金鑰）、假通道；不連網、不開埠、不叫真的 AI。"""

import json
import os
from types import SimpleNamespace

import pytest

from isdtelekit.core.richtext import plain
from isdtelekit.testing import FakeChannel

from synox.agent import aicall, deferred, kernel as K
from synox.agent.approve import NOT_YOURS
from synox.agent.deferred import ASK, AUTO, NOTIFY, DeferredStore, Job
from synox.agent.fallback_card import HALFWAY, LATER_LABEL
from synox.datastore.migrate import JsonCodec
from synox.llm.base import LLMError, Reply

pytestmark = pytest.mark.usefixtures("no_sockets")

T0 = 1_800_000_000.0
RL = "Claude Code 回了錯誤：rate limit。是不是還沒登入？"


class Tg(FakeChannel):
    """Telegram 樣子的假通道：不響的那幾則走 post("sendMessage", disable_notification)。"""
    channel_name = "telegram"

    def __init__(self):
        super().__init__()
        self.quiet = []

    def post(self, method, payload):
        if method != "sendMessage":
            return {"ok": False}
        assert payload.get("disable_notification") is True
        self.quiet.append(payload["text"])
        return self.send_message(payload["chat_id"], payload["text"])


def boom(error):
    def step(messages, tools):
        raise error
    return step


def rate_limited(wait=None):
    return LLMError(RL, kind="rate_limited", retry_after=wait)


@pytest.fixture
def setup(make_bot, owner):
    def factory(script=None, *, raw=None, llm=None):
        bot = make_bot(script, raw=raw, llm=llm)
        tg = Tg()
        bot.app.home = tg
        loop = bot.app.extras["synox_agent"]
        rel = deferred.of(bot.app)
        now = [T0]
        clock = lambda: now[0]                                    # noqa: E731
        if rel is not None:
            rel._clock = rel.store._clock = clock
            rel._rand = lambda: 0.5
        aicall.health_of(bot.app)._clock = clock
        user = bot.app.users.get_or_create(owner)
        return SimpleNamespace(bot=bot, tg=tg, loop=loop, rel=rel, now=now, user=user)
    return factory


def cb(data, clicker, message_id=1, chat_id=None):
    return SimpleNamespace(data=data, clicker_id=clicker, cq_id="q", chat_id=chat_id or clicker, message_id=message_id)


def buttons(sent):
    return [b for row in (sent.reply_markup or {}).get("inline_keyboard", []) for b in row]


def mem(loop, key):
    return [(m.role, m.content) for m in loop.history.get(key, [])]


def release(s):
    out = s.rel.tick()
    s.bot.app.tasks.wait(10)
    return out


# ── 1. 關著逐字照舊 ──────────────────────────────────────────────────

def test_off_is_word_for_word_the_old_behaviour(setup, owner, tmp_path):
    s = setup([boom(rate_limited(30))], raw={"agent": {"deferred": False}})
    assert s.rel is None and s.loop.deferred is False
    assert s.bot.app.registry.node("agent.ai_retry_list") is None
    from synox import runtime
    assert "system.agent_deferred" not in runtime.of(s.bot.app).loop.tasks
    s.loop.run_turn(s.tg, owner, s.user, "嗨")
    assert s.tg.texts() == [f"⚠️ AI 沒有回應：{RL}"]
    assert not os.path.exists(tmp_path / "data" / "agent_deferred")
    assert "deferred" not in [h.name for h in s.loop.hooks]


def test_off_keeps_the_fallback_card_buttons(setup, owner):
    s = setup(raw={"agent": {"deferred": False}})
    e = LLMError("主要來源：額度用完", kind="quota_exhausted")
    e.choices, e.adapter = [("backup", "備援甲")], s.loop.adapter
    s.loop.adapter.script = [boom(e)]
    s.loop.run_turn(s.tg, owner, s.user, "嗨")
    assert [b["text"] for b in buttons(s.tg.sent[-1])] == ["改用 備援甲 重送", "❌ 不用"]


# ── 5. auto：排、放、重跑、記憶 ───────────────────────────────────────

def test_auto_is_queued_then_rerun_once_the_ai_is_back(setup, owner, tmp_path):
    s = setup([boom(rate_limited()), "明天會下雨"])
    s.loop.run_turn(s.tg, owner, s.user, "幫我查明天的天氣")
    (job,) = s.rel.store.jobs(owner)
    assert (job.mode, job.kind, job.text, job.done) == (AUTO, "rate_limited", "幫我查明天的天氣", [])
    assert s.tg.texts() == [f"⚠️ AI 沒有回應：{RL}" + deferred.notice(job)]
    assert "等它恢復；/ai_retry_list" in s.tg.texts()[0]
    assert mem(s.loop, owner) == []                                      # 記憶照 E08 不寫
    folder = tmp_path / "data" / "agent_deferred"
    raw = s.rel.store._user_vault(owner).load_json(str(owner))
    assert raw["schema_version"] == 1 and raw["jobs"][0]["text"] == "幫我查明天的天氣"
    assert "rate limit" not in json.dumps(raw, ensure_ascii=False)        # 不存錯誤原文
    index = (folder / "index.json").read_text(encoding="utf-8")
    assert "天氣" not in index and str(owner) in index                    # 索引沒有任何字
    s.now[0] += 60
    assert s.rel.tick() == "idle"                                         # 還沒到時間
    s.now[0] += 300
    assert release(s) == "released"
    at = deferred.clock_text(job.created)
    assert s.tg.quiet[0] == f"🔁 AI 恢復了，重跑你 {at} 那句：「幫我查明天的天氣」"
    assert s.tg.texts()[-1] == "明天會下雨"
    assert mem(s.loop, owner) == [("user", "幫我查明天的天氣"), ("assistant", "明天會下雨")]
    assert s.rel.store.jobs(owner) == [] and s.rel.inflight is None


def test_retry_after_decides_the_first_probe(setup, owner):
    s = setup([boom(rate_limited(600)), "好"])
    s.loop.run_turn(s.tg, owner, s.user, "嗨")
    (job,) = s.rel.store.jobs(owner)
    assert job.due >= T0 + 600
    assert "約 10 分鐘後" in s.tg.texts()[0]
    other = _add(s, owner)                                                # 沒有 retry_after 的：2 分鐘後就到
    s.now[0] = other.due + 1
    assert s.now[0] < T0 + 600
    assert s.rel.tick() == "waiting"                                      # AI 已知不能用：改排到恢復時間、不探測
    assert all(j.due >= T0 + 600 for j in s.rel.store.jobs(owner))


# ── 6. 只自動一次 ─────────────────────────────────────────────────────

def test_rerun_failing_again_asks_instead_of_queueing(setup, owner):
    s = setup([boom(rate_limited()), boom(rate_limited()), "這次好了"])
    s.loop.run_turn(s.tg, owner, s.user, "幫我查")
    s.now[0] += 300
    release(s)
    card = s.tg.sent[-1]
    assert plain(card.text).startswith("⚠️ 重跑你 ") and "還是失敗了" in plain(card.text)
    assert [b["text"] for b in buttons(card)] == ["🔁 再試", "❌ 不用了"]
    (kept,) = s.rel.store.jobs(owner)                                     # 沒有再排新的；原本那件留成先問（不再自動跑）
    assert (kept.mode, kept.state, kept.why) == (ASK, deferred.ASKED, deferred.FAILED_AGAIN)
    again = buttons(card)[0]["callback_data"]
    s.rel.on_button(s.tg, cb(again, owner + 1, card.message_id))
    assert s.tg.answers[-1] == NOT_YOURS                                  # 別人按不動、卡還在
    s.rel.on_button(s.tg, cb(again, owner, card.message_id))
    s.bot.app.tasks.wait(10)
    assert s.tg.texts()[-1] == "這次好了"
    assert s.rel.store.jobs(owner) == []                                  # 真的跑完了才拿掉


# ── 7. ask：做到一半、接著做不重做 ─────────────────────────────────────

def test_halfway_turn_asks_and_continues_without_redoing(setup, owner):
    seen = []

    def answer(messages, tools):
        seen.append(messages[-1].content)
        return Reply(text="記好了，買牛奶已經在筆記裡")
    s = setup([{"tool": "note__add", "args": {"text": "買牛奶"}}, boom(rate_limited()), answer],
              llm={"kind": "fake", "completion_guard": "on"})
    s.loop.run_turn(s.tg, owner, s.user, "記買牛奶再幫我想晚餐")
    (job,) = s.rel.store.jobs(owner)
    assert job.mode == ASK and [d["tool"] for d in job.done] == ["note__add"]
    assert set(job.done[0]) == {"tool", "effect", "result"} and len(job.done[0]["result"]) <= 200
    stored = s.rel.store._user_vault(owner).load_json(str(owner))["jobs"][0]["done"]
    assert [set(d) for d in stored] == [{"tool", "effect", "result"}]     # 只有工具名、effect、結果；沒有參數
    assert "做到一半" in s.tg.texts()[0]
    s.now[0] += 300
    release(s)
    card = s.tg.sent[-1]
    assert "做到一半（已經做了：" in plain(card.text) and "要接著做嗎" in plain(card.text)
    assert [b["text"] for b in buttons(card)] == ["▶ 接著做", "❌ 不用了"]
    assert [j.state for j in s.rel.store.jobs(owner)] == [deferred.ASKED]   # 卡只是畫面：那件留在佇列等他決定
    calls_before = len(s.loop.adapter.calls)
    s.rel.on_button(s.tg, cb(buttons(card)[0]["callback_data"], owner, card.message_id))
    s.bot.app.tasks.wait(10)
    assert len(s.loop.adapter.calls) == calls_before + 1                  # 只叫一次 AI，沒有重新執行工具
    assert seen and seen[0].startswith("（接著做剛才因為 AI 不能用而中斷的事。原本的要求：「記買牛奶再幫我想晚餐」")
    assert "⟦SYNOX-TOOL-" in seen[0] and "note__add" in seen[0]          # 做過的包在這一輪的分隔符裡
    assert s.tg.texts()[-1] == "記好了，買牛奶已經在筆記裡"                 # 閘門有證據，不擋
    assert mem(s.loop, owner)[-2:] == [("user", "記買牛奶再幫我想晚餐"), ("assistant", "記好了，買牛奶已經在筆記裡")]
    assert s.rel.store.jobs(owner) == []                                  # 跑完才拿掉


def test_web_thread_rerun_goes_back_to_the_same_conversation(setup, owner):
    from synox.web.channel import WebChannel
    s = setup([boom(rate_limited()), "網頁這段的答案"])
    ui = s.bot.app.extras["synox_web"]
    chat = ui.chats.new_chat(owner)["id"]
    web = WebChannel(ui.chats, owner, chat, home=s.tg)
    s.loop.run_turn(web, owner, s.user, "網頁上問的")
    (job,) = s.rel.store.jobs(owner)
    assert (job.channel, job.key) == ("web", f"thread:{chat}")
    s.now[0] += 300
    release(s)
    texts = [m["text"] for m in ui.chats.get(owner, chat)["messages"] if m.get("from") == "bot"]
    assert texts[-2].startswith("🔁 AI 恢復了，重跑你 ") and texts[-1] == "網頁這段的答案"
    assert mem(s.loop, (owner, f"thread:{chat}"))[-1] == ("assistant", "網頁這段的答案")


# ── 8. notify：附件 ───────────────────────────────────────────────────

def test_attachment_turn_only_notifies(setup, owner):
    s = setup([boom(rate_limited())])
    s.loop.run_turn(s.tg, owner, s.user, "看這份清單", files=[("清單.txt", "牛奶、雞蛋")])
    (job,) = s.rel.store.jobs(owner)
    assert job.mode == NOTIFY and "〔附件：清單.txt〕" in job.text and "雞蛋" not in job.text
    assert "這句有附件" in s.tg.texts()[0]
    s.now[0] += 300
    release(s)
    assert s.tg.quiet[-1].endswith("有附件，請再傳一次。") and s.rel.store.jobs(owner) == []


# ── 9. 不排的 ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("error", [
    LLMError("金鑰不對", kind="auth_invalid"), LLMError("對話太長", kind="context_too_long"),
    LLMError("出錯了", kind="unknown"), LLMError("沒有種類"), LLMError("（已強制停）", kind="aborted"),
    LLMError("這把 API key 已被管理員停用（403）", kind="rate_limited")])
def test_lasting_errors_are_not_queued(setup, owner, error):
    s = setup([boom(error)])
    s.loop.run_turn(s.tg, owner, s.user, "嗨")
    assert s.tg.texts() == [f"⚠️ AI 沒有回應：{error}"]
    assert s.rel.store.jobs(owner) == []


def test_wake_console_group_and_room_turns_are_not_queued(setup, owner):
    from synox.agent.wake import CardOutcome
    s = setup([boom(rate_limited())] * 4)
    s.loop.wake_turn(s.tg, owner, s.user, CardOutcome("/note_clear", True, ok=True, result="清了", tool="note__clear"))
    plain_api = FakeChannel()                                             # 終端機那種：之後沒地方送
    s.loop.run_turn(plain_api, owner, s.user, "嗨")
    s.loop.run_turn(s.tg, -100, s.user, "嗨")
    s.loop.turn_kind = K.TURN_ROOM
    try:
        s.loop.run_turn(s.tg, owner, s.user, "嗨")
    finally:
        s.loop.turn_kind = K.TURN_USER
    assert s.rel.store.jobs(owner) == []


def test_a_stopped_turn_is_not_queued(setup, owner):
    s = setup()

    def stop_then_fail(messages, tools):
        s.loop._turn_ctx().cancel.request("user")
        raise rate_limited()
    s.loop.adapter.script = [stop_then_fail]
    s.loop.run_turn(s.tg, owner, s.user, "嗨")
    assert s.rel.store.jobs(owner) == []
    assert s.tg.texts()[-1].startswith("⏹ 停了")


def test_max_jobs(setup, owner):
    s = setup([boom(rate_limited())] * 3, raw={"agent": {"deferred_max_jobs": 2}})
    for word in ("一", "二", "三"):
        s.loop.run_turn(s.tg, owner, s.user, word)
    assert [j.text for j in s.rel.store.jobs(owner)] == ["一", "二"]
    assert s.tg.texts()[-1] == f"⚠️ AI 沒有回應：{RL}"


# ── 10、11. 一次放一件、探測便宜、探測遇到不可排的錯 ─────────────────────

def _add(s, person, mode=NOTIFY, text="排著的", **kw):
    job = s.rel.new_job(person=person, key="dm", chat_id=person, channel="telegram", text=text, mode=mode,
                        kind="rate_limited", wait=kw.get("wait"), done=[])
    s.rel.store.add(job)
    return job


def test_one_probe_and_one_release_per_tick(setup, owner):
    s = setup()
    for p in (owner, owner + 1, owner + 2):
        _add(s, p)
    probes = []
    adapter = s.loop.adapter
    adapter.probe = lambda: probes.append(1) or None
    s.now[0] += 300
    assert s.rel.tick() == "released" and len(probes) == 1 and len(s.rel.store.jobs()) == 2
    assert s.rel.tick() == "released" and len(probes) == 2 and len(s.rel.store.jobs()) == 1
    assert s.rel.next_hint(s.now[0]) == s.now[0]                          # 恢復了：一件接一件


def test_failed_probe_backs_off_and_releases_nothing(setup, owner):
    s = setup()
    job = _add(s, owner)
    adapter = s.loop.adapter

    def down():
        adapter.probe_kind = "overloaded"
        return "服務忙碌"
    adapter.probe = down
    s.now[0] += 300
    assert s.rel.tick() == "probe-failed"
    (left,) = s.rel.store.jobs(owner)
    assert left.tries == 1 and left.due == pytest.approx(s.now[0] + 5 * 60, rel=0.25)
    assert s.tg.texts() == []
    adapter.probe_retry_after = 1200

    def later():
        adapter.probe_kind, adapter.probe_retry_after = "quota_exhausted", 1200
        return "額度用完"
    adapter.probe = later
    s.now[0] = left.due + 1
    s.rel.tick()
    assert s.rel.store.jobs(owner)[0].due >= s.now[0] + 1200
    assert job.id == s.rel.store.jobs(owner)[0].id


def _probe_says(s, kind, text="出錯了", *, empty=False):
    """讓探測回一種錯（kind=None＝健康）；回探測次數的清單。"""
    adapter = s.loop.adapter
    probes = []

    def probe():
        probes.append(kind)
        if kind is None:
            return None
        adapter.probe_kind, adapter.probe_empty = kind, empty
        return text
    adapter.probe = probe
    return probes


def test_needs_fix_pauses_keeps_and_notifies_once_per_person(setup, owner):
    """探測說要修（金鑰錯）：暫停、句子全部留著、每個人只通知一次（不是清空）。ADR 0053「探測不丟資料」。"""
    s = setup()
    one = _add(s, owner, mode=AUTO, text="一")
    _add(s, owner, mode=AUTO, text="二")
    _add(s, owner + 1, mode=AUTO, text="別人的")
    probes = _probe_says(s, "auth_invalid", "金鑰不對")
    s.now[0] += 300
    assert s.rel.tick() == "paused"
    assert sorted(j.text for j in s.rel.store.jobs()) == ["一", "二", "別人的"]
    until = deferred.clock_text(one.expires)
    assert sorted(s.tg.quiet) == sorted([
        f"⚠️ AI 來源現在有問題（金鑰不對或已失效）：你排著的 2 句先幫你留著（{until} 前有效）。"
        "修好之後會自動接著處理；/ai_retry_list 可以看或取消。",
        f"⚠️ AI 來源現在有問題（金鑰不對或已失效）：你排著的 1 句先幫你留著（{until} 前有效）。"
        "修好之後會自動接著處理；/ai_retry_list 可以看或取消。"])
    assert not any("max_tokens" in t or "context_size" in t for t in s.tg.quiet)
    assert s.rel.paused["kind"] == "auth_invalid" and s.rel.paused["notified"] == {owner, owner + 1}
    s.now[0] = s.rel.next_probe_at + 1
    assert s.rel.tick() == "paused" and len(probes) == 2                 # 一小時後再探測，還是壞的
    assert len(s.tg.quiet) == 2                                           # 同一次暫停不再通知
    _add(s, owner + 2, mode=AUTO, text="後來的")                          # 暫停期間才排的人：下一次探測時通知他一次
    s.now[0] = s.rel.next_probe_at + 1
    assert s.rel.tick() == "paused" and len(s.tg.quiet) == 3
    _probe_says(s, None)                                                  # 修好了：照常放、暫停歸零
    s.now[0] = s.rel.next_probe_at + 1
    assert release(s) == "released" and s.rel.paused is None


def test_key_disabled_counts_as_needs_fix():
    assert deferred.Releaser.classify(LLMError("這把 API key 已被管理員停用（403）", kind="rate_limited")) == deferred.BROKEN
    assert deferred.Releaser.classify(LLMError("x", kind="model_not_found")) == deferred.BROKEN
    assert deferred.Releaser.classify(LLMError("x", kind="connection")) == deferred.TRANSIENT
    assert deferred.Releaser.classify(LLMError("x", kind="bad_response")) == deferred.UNCLEAR
    assert deferred.Releaser.classify(LLMError("x")) == deferred.UNCLEAR


def test_paused_reprobes_hourly_and_immediately_on_source_change(setup, owner):
    from synox.agent import set_adapter
    from synox.llm.fake import FakeAdapter
    s = setup()
    _add(s, owner, mode=AUTO, text="等修好")
    probes = _probe_says(s, "model_not_found", "找不到模型")
    s.now[0] += 300
    assert s.rel.tick() == "paused"
    assert s.rel.next_probe_at == pytest.approx(s.now[0] + 3600)        # 每 60 分鐘（抖動 0.5＝剛好）
    for _ in range(3):
        s.now[0] += 15 * 60
        assert s.rel.tick() == "paused"
    assert len(probes) == 1
    s.loop.adapter = FakeAdapter([])                                      # 換了 adapter 物件（指紋不同）：立刻探測
    probes = _probe_says(s, "model_not_found", "找不到模型")
    assert s.rel.tick() == "paused" and len(probes) == 1
    s.now[0] += 60
    assert s.rel.tick() == "paused" and len(probes) == 1
    assert len(s.tg.quiet) == 2                                           # 換了來源還是壞的＝新的一次暫停，再通知一次
    fixed = FakeAdapter(["修好了的答案"])                                   # 設定頁存了新的來源：set_adapter 叫 source_changed
    set_adapter(s.bot.app, fixed, SimpleNamespace(llm=dict(s.loop.llm), agent=dict(s.loop.agent)))
    assert s.rel.paused is None and s.rel.next_probe_at == 0.0
    assert release(s) == "released"
    assert s.tg.texts()[-1] == "修好了的答案" and s.rel.store.jobs() == []


def test_unknown_three_times_then_pause_not_clear(setup, owner):
    """看不懂的探測結果（格式真的看不懂、沒有種類、探測自己出例外）：先當暫時性退避，連續 3 次才暫停；都不清空。"""
    s = setup()
    _add(s, owner, mode=AUTO, text="一")
    probes = _probe_says(s, "bad_response", "回的格式看不懂")
    s.now[0] += 300
    assert s.rel.tick() == "probe-unclear" and s.tg.quiet == []
    s.now[0] = s.rel.next_probe_at + 1
    adapter = s.loop.adapter

    def crash():
        raise RuntimeError("壞了")
    adapter.probe = crash
    assert s.rel.tick() == "probe-crashed" and s.tg.quiet == []
    _probe_says(s, "", "不知道為什麼")
    s.now[0] = s.rel.next_probe_at + 1
    assert s.rel.tick() == "paused"
    assert [j.text for j in s.rel.store.jobs()] == ["一"]
    assert len(s.tg.quiet) == 1 and "先幫你留著" in s.tg.quiet[0] and "（出錯了）" in s.tg.quiet[0]
    assert len(probes) == 1
    _probe_says(s, "overloaded", "服務忙碌")                                # 中間有一次暫時性的＝連續次數歸零
    s.rel.source_changed()
    s.now[0] += 1
    assert s.rel.tick() == "probe-failed" and s.rel.unclear == 0


def test_probe_answered_but_empty_counts_as_recovered(setup, owner):
    """會先思考的模型在探測的小額度下常回空白（bad_response＋probe_empty）：接得通＝恢復，放出來、不清、不通知壞掉。"""
    s = setup([boom(rate_limited()), "明天會下雨"])
    s.loop.run_turn(s.tg, owner, s.user, "幫我查明天的天氣")
    adapter = s.loop.adapter

    def empty():
        adapter.probe_kind, adapter.probe_empty = "bad_response", True
        return "接得通，但模型這次沒有回出字。"
    adapter.probe = empty
    s.now[0] += 300
    assert release(s) == "released"
    assert s.tg.quiet[0].startswith("🔁 AI 恢復了，重跑你")
    assert not any("AI 來源出錯了" in t for t in s.tg.texts())
    assert s.tg.texts()[-1] == "明天會下雨" and s.rel.store.jobs() == []


def test_probe_bad_response_not_empty_is_unclear_not_broken(setup, owner):
    """格式真的看不懂（bad_response、probe_empty=False）：以前清空；現在先退避（看不懂），句子留著、不通知。"""
    s = setup()
    _add(s, owner, text="一")
    _probe_says(s, "bad_response", "回的格式看不懂")
    s.now[0] += 300
    assert s.rel.tick() == "probe-unclear"
    assert [j.text for j in s.rel.store.jobs()] == ["一"] and s.tg.quiet == []


def test_local_server_down_probe_keeps_queue(setup, owner):
    """kind=local 的伺服器沒開（最常見）：探測是 connection＝暫時性，照退避；佇列還在、沒有任何「清掉」的通知。"""
    import urllib.error
    from synox.llm.local import LocalAdapter
    s = setup()
    _add(s, owner, mode=AUTO, text="本地模型關著時說的")

    def refused(request, timeout):
        raise urllib.error.URLError(ConnectionRefusedError(10061, "refused"))
    s.loop.adapter = LocalAdapter("qwen3.5:9b", opener=refused)
    s.now[0] += 300
    seen = []
    for _ in range(6):                                                    # 2、5、15、30、60、60 分鐘…都只是退避
        seen.append(s.rel.tick())
        assert s.rel.next_probe_at > s.now[0]
        s.now[0] = s.rel.next_probe_at + 1
    assert seen == ["probe-failed"] * 6
    assert s.loop.adapter.probe_kind == "connection" and s.rel.paused is None
    assert [j.text for j in s.rel.store.jobs(owner)] == ["本地模型關著時說的"]
    assert s.tg.texts() == []


def test_probe_falls_back_to_probe_without_health_probe(setup, owner):
    """舊式 adapter（沒有 health_probe）：照舊用 probe()；空白標記不看。"""
    s = setup()
    _add(s, owner, text="一")

    class OldStyle:
        name, kind, probe_empty = "舊式", "x", True

        def __init__(self):
            self.probe_kind = ""

        def probe(self):
            self.probe_kind = "bad_response"
            return "回的格式看不懂"
    with pytest.raises(LLMError) as e:
        type(s.rel)._probe(OldStyle())
    assert e.value.kind == "bad_response"
    seen = []

    class OkOld:
        def probe(self):
            seen.append(1)
            return None
    type(s.rel)._probe(OkOld())
    assert seen == [1]


def test_router_health_probe_goes_to_the_primary():
    from synox.llm.router import RouterAdapter

    class Primary:
        def __init__(self, with_health):
            self.calls = []
            if with_health:
                self.health_probe = lambda: self.calls.append("health") or None

        def probe(self):
            self.calls.append("probe")
            return "x"
    r = RouterAdapter.__new__(RouterAdapter)
    r.primary = Primary(True)
    assert r.health_probe() is None and r.primary.calls == ["health"]
    r.primary = Primary(False)
    assert r.health_probe() == "x" and r.primary.calls == ["probe"]


# ── 12. 排太久、之後有新的一輪 ─────────────────────────────────────────

def test_old_auto_job_asks_instead_of_running(setup, owner):
    s = setup()
    _add(s, owner, mode=AUTO, text="幫我整理")
    s.now[0] += 2 * 3600
    calls = len(s.loop.adapter.calls)
    release(s)
    card = s.tg.sent[-1]
    assert "已經排了約 2 小時" in plain(card.text) and [b["text"] for b in buttons(card)] == ["▶ 重跑", "❌ 不用了"]
    assert len(s.loop.adapter.calls) == calls                             # 沒有自己跑
    s.rel.on_button(s.tg, cb(buttons(card)[1]["callback_data"], owner, card.message_id))
    assert s.tg.texts()[-1] == "好，不做了。"


def test_a_newer_successful_turn_turns_auto_into_ask(setup, owner):
    s = setup([boom(rate_limited()), "好"])
    s.loop.run_turn(s.tg, owner, s.user, "第一句")
    s.now[0] += 10
    s.loop.run_turn(s.tg, owner, s.user, "第二句")
    (job,) = s.rel.store.jobs(owner)
    assert (job.mode, job.why) == (ASK, "newer")
    s.now[0] += 300
    release(s)
    assert "排著的時候你又說了別的" in plain(s.tg.sent[-1].text)


# ── 13. 期限 ─────────────────────────────────────────────────────────

def test_expired_jobs_are_dropped_and_told(setup, owner):
    s = setup()
    job = _add(s, owner, mode=AUTO, text="很久以前")
    adapter = s.loop.adapter
    adapter.probe = lambda: "還是不行"
    s.now[0] += 25 * 3600
    s.rel.tick()
    assert s.rel.store.jobs(owner) == []
    assert s.tg.quiet[0] == (f"⌛ 你 {deferred.clock_text(job.created)} 說的這句排了 24 小時還沒等到 AI 恢復，先收掉了。"
                             "要做的話，把下面這句再傳一次：\n「很久以前」")


def test_expiry_note_contains_full_text(setup, owner, monkeypatch):
    s = setup()
    long_text = "長" * 1600
    _add(s, owner, mode=AUTO, text=long_text)
    asked = _add(s, owner, mode=ASK, text="問過的那句也照樣附回")
    s.rel.store.settle(asked.id, owner, state=deferred.ASKED)
    s.now[0] += 25 * 3600
    s.rel.tick()
    assert s.rel.store.jobs(owner) == []
    (long_note,) = [t for t in s.tg.quiet if "長長" in t]
    assert long_note.endswith("「" + "長" * 1500 + "…」")
    assert any(t.endswith("「問過的那句也照樣附回」") for t in s.tg.quiet)
    s2 = setup([boom(rate_limited()), "不該被叫到"])                        # 權限被收回：照舊不跑，通知也附原句
    s2.loop.run_turn(s2.tg, owner, s2.user, "權限收回前說的整句話")
    monkeypatch.setattr(s2.rel, "_may_use_ai", lambda *a: False)
    s2.now[0] += 300
    release(s2)
    assert s2.tg.quiet[-1].endswith("把下面這句再傳一次：\n「權限收回前說的整句話」")


# ── 14. /ai_retry_list：看、取消、別人、AI 看不到 ───────────────────────

def test_retry_list_shows_and_cancels(setup, owner):
    s = setup()
    one = _add(s, owner, mode=AUTO, text="第一件")
    _add(s, owner, mode=ASK, text="第二件")
    _add(s, owner + 1, mode=AUTO, text="別人的")
    s.bot.say(owner, "/ai_retry_list")
    shown = s.bot.api.sent[-1]
    text = plain(shown.text)
    assert "#1" in text and "第一件" in text and "等你決定" in text and "別人的" not in text
    labels = [b["text"] for b in buttons(shown)]
    assert labels == ["❌ 取消 #1", "▶ #2 現在做", "❌ 取消 #2", "全部取消"]
    first = buttons(shown)[0]["callback_data"]
    s.rel.on_button(s.tg, cb(first, owner + 1))
    assert s.tg.answers[-1] == NOT_YOURS and len(s.rel.store.jobs(owner)) == 2
    s.rel.on_button(s.tg, cb(first, owner))
    assert [j.text for j in s.rel.store.jobs(owner)] == ["第二件"]
    s.rel.on_button(s.tg, cb(first, owner))
    assert s.tg.texts()[-1] == "這件已經不在了。"
    s.rel.on_button(s.tg, cb(buttons(shown)[-1]["callback_data"], owner))
    assert s.rel.store.jobs(owner) == [] and len(s.rel.store.jobs(owner + 1)) == 1
    node = s.bot.app.registry.node("agent.ai_retry_list")
    assert node is not None and node.ai is False
    assert one.id not in [j.id for j in s.rel.store.jobs()]


def test_retry_list_empty(setup, owner):
    s = setup()
    s.bot.say(owner, "/ai_retry_list")
    assert plain(s.bot.api.sent[-1].text) == "現在沒有排著的。"


# ── 15. 備援卡多一顆鍵 ────────────────────────────────────────────────

def _ask_error(loop):
    e = LLMError("主要來源：額度用完", kind="quota_exhausted")
    e.choices, e.adapter = [("backup", "備援甲")], loop.adapter
    return e


def test_fallback_card_has_the_later_button(setup, owner):
    s = setup()
    s.loop.adapter.script = [boom(_ask_error(s.loop))]
    s.loop.run_turn(s.tg, owner, s.user, "幫我查")
    card = s.tg.sent[-1]
    assert [b["text"] for b in buttons(card)] == ["改用 備援甲 重送", LATER_LABEL, "❌ 不用"]
    desk = s.bot.app.extras["synox_fallback_desk"]
    desk.on_button(s.tg, cb(buttons(card)[1]["callback_data"], owner, card.message_id))
    assert s.tg.texts()[-1] == deferred.LATER_OK
    (job,) = s.rel.store.jobs(owner)
    assert (job.mode, job.text) == (AUTO, "幫我查")


def test_fallback_card_halfway_has_no_later_button(setup, owner):
    s = setup()
    s.loop.adapter.script = [{"tool": "note__add", "args": {"text": "買牛奶"}}, boom(_ask_error(s.loop))]
    s.loop.run_turn(s.tg, owner, s.user, "記買牛奶")
    assert s.tg.texts()[-1] == "⚠️ AI 沒有回應：主要來源：額度用完\n" + HALFWAY
    assert s.rel.store.jobs(owner) == []


# ── 16. 存檔 ─────────────────────────────────────────────────────────

def _job(person=42, **kw):
    base = dict(id="d0000abcd", person=person, key="dm", chat_id=person, channel="telegram", bot="", text="早安",
                mode=AUTO, kind="rate_limited", created=T0, due=T0 + 120, expires=T0 + 86400)
    base.update(kw)
    return Job(**base)


def _vault(tmp_path):
    from synox.vault import Vault
    return Vault(b"t" * 32, str(tmp_path))


def test_store_survives_a_restart(tmp_path):
    vault = _vault(tmp_path)
    DeferredStore(str(tmp_path), vault, clock=lambda: T0).add(_job())
    again = DeferredStore(str(tmp_path), vault, clock=lambda: T0)
    assert [j.text for j in again.jobs(42)] == ["早安"]
    assert again.next_due() == pytest.approx(T0 + 120, abs=0.1)
    assert again.earliest(T0 + 200).id == "d0000abcd"


def test_without_a_vault_it_stays_in_memory(tmp_path):
    store = DeferredStore(str(tmp_path), None)
    store.add(_job())
    assert store.jobs(42) and not os.path.exists(tmp_path / "agent_deferred")
    assert DeferredStore(str(tmp_path), None).jobs(42) == []


def test_a_broken_file_is_moved_aside(tmp_path):
    vault = _vault(tmp_path)
    store = DeferredStore(str(tmp_path), vault)
    store.add(_job())
    path = store.path(42)
    with open(path, "wb") as f:
        f.write(b"not a vault file")
    fresh = DeferredStore(str(tmp_path), vault)
    assert fresh.jobs(42) == []
    assert any(n.startswith("42.json.enc.corrupt-") for n in os.listdir(tmp_path / "agent_deferred"))


def test_old_format_is_upgraded_with_a_backup(tmp_path):
    vault = _vault(tmp_path)
    store = DeferredStore(str(tmp_path), vault)
    uv = store._user_vault(42)
    os.makedirs(store.folder, exist_ok=True)
    old = {"person": 42, "jobs": [_job().to_dict()]}                       # 沒有 schema_version
    with open(store.path(42), "wb") as f:
        f.write(uv.encrypt(old))
    with open(store.index_path(), "w", encoding="utf-8") as f:
        json.dump({"people": {"42": {"due": T0, "count": 1}}}, f)          # 索引也是舊格式
    fresh = DeferredStore(str(tmp_path), vault)
    assert [j.text for j in fresh.jobs(42)] == ["早安"]
    with open(fresh.path(42), "rb") as f:
        assert uv.decrypt(f.read())["schema_version"] == 1
    assert os.listdir(os.path.join(store.folder, "_migration_backups"))
    assert JsonCodec().decode(open(fresh.index_path(), "rb").read(), "x")["schema_version"] == 1


def test_too_new_file_is_neither_read_nor_written(tmp_path):
    vault = _vault(tmp_path)
    store = DeferredStore(str(tmp_path), vault)
    os.makedirs(store.folder, exist_ok=True)
    with open(store.path(42), "wb") as f:
        f.write(store._user_vault(42).encrypt({"schema_version": 99, "person": 42, "jobs": []}))
    before = open(store.path(42), "rb").read()
    fresh = DeferredStore(str(tmp_path), vault)
    assert fresh.jobs(42) == []
    fresh.add(_job())
    assert open(store.path(42), "rb").read() == before


def test_chains_have_no_gaps_and_the_index_has_no_words(tmp_path):
    assert deferred.DEFERRED.gaps() == [] and deferred.DEFERRED_INDEX.gaps() == []
    store = DeferredStore(str(tmp_path), _vault(tmp_path))
    store.add(_job(text="很私人的一句話"))
    assert "私人" not in open(store.index_path(), encoding="utf-8").read()


def test_person_must_match_the_file_name(tmp_path):
    vault = _vault(tmp_path)
    store = DeferredStore(str(tmp_path), vault)
    store.add(_job())
    with open(store.path(42), "wb") as f:
        f.write(store._user_vault(42).encrypt({"schema_version": 1, "person": 7, "jobs": [_job().to_dict()]}))
    assert DeferredStore(str(tmp_path), vault).jobs(42) == []


# ── 17. 四個入口 ─────────────────────────────────────────────────────

def test_every_ai_call_goes_through_aicall(setup, owner, monkeypatch):
    s = setup(["好"], llm={"kind": "fake", "max_steps": 1, "summarize_on_limit": "on"})
    seen = []
    real = aicall.call

    def spy(app, purpose, fn):
        seen.append(purpose)
        return real(app, purpose, fn)
    monkeypatch.setattr(aicall, "call", spy)
    s.loop.adapter.script = [{"tool": "note__add", "args": {"text": "x"}}, "做到這裡"]
    s.loop.run_turn(s.tg, owner, s.user, "記兩筆")
    assert seen[:2] == [aicall.STEP, aicall.SUMMARY]
    from synox import runtime
    mother = runtime.of(s.bot.app).mother
    mother.adapter.script = ["你好", "QUIET"]
    mother.chat("嗨")
    mother.supervise("沒事", when="10:00")
    assert seen[-2:] == [aicall.MOTHER_CHAT, aicall.PATROL]


def test_vision_failure_does_not_touch_health(setup):
    from synox.llm.fake import FakeAdapter
    s = setup()
    health = aicall.health_of(s.bot.app)
    health.ok()
    side = FakeAdapter([boom(rate_limited())], supports_vision=True)
    with pytest.raises(LLMError):
        aicall.call(s.bot.app, aicall.VISION, lambda: side.chat([]))
    assert health.snapshot()["state"] == "ok"
    assert set(health.snapshot()) == {"v", "state", "kind", "until", "since"}


def test_patrol_is_skipped_while_the_ai_is_known_down(setup):
    from synox import runtime
    s = setup()
    mother = runtime.of(s.bot.app).mother
    mother._clock = lambda: s.now[0]
    aicall.health_of(s.bot.app).failed(rate_limited(600))
    mother.adapter.script = ["不該被叫到"]
    verdict = mother.supervise("沒事", when="10:00")
    assert verdict.called is False and mother.adapter.script == ["不該被叫到"]
    aicall.health_of(s.bot.app).failed(LLMError("金鑰不對", kind="auth_invalid"))   # 不可排的不算「暫時不能用」
    assert aicall.health_of(s.bot.app).is_down()


def test_config_values_are_checked():
    from synox.config import parse_agent
    out, problems = parse_agent({"deferred": "yes", "deferred_hours": 0, "deferred_max_jobs": 5})
    assert "deferred" not in out and "deferred_hours" not in out and out["deferred_max_jobs"] == 5
    assert len(problems) == 2
    assert parse_agent({"trace": True})[0] == {"trace": True, "trace_text": False, "trace_days": 30}


# ── 審核修正：任何路徑都不能自動重放做過的寫入；取消了就絕不再跑 ─────────────

def test_m1_a_running_job_read_back_after_a_restart_is_asked_not_rerun(setup, owner, tmp_path):
    vault = _vault(tmp_path)
    store = DeferredStore(str(tmp_path), vault, clock=lambda: T0)
    store.add(_job(person=owner, chat_id=owner, state=deferred.RUNNING))
    (back,) = DeferredStore(str(tmp_path), vault).jobs(owner)
    assert (back.state, back.mode, back.why) == (deferred.WAITING, ASK, deferred.INTERRUPTED)
    s = setup()
    s.rel.store.add(dataclass_replace(back))
    calls = len(s.loop.adapter.calls)
    s.now[0] += 300
    release(s)
    card = s.tg.sent[-1]
    assert "上次重跑到一半被中斷了" in plain(card.text) and [b["text"] for b in buttons(card)] == ["▶ 再跑一次", "❌ 不用了"]
    assert len(s.loop.adapter.calls) == calls                             # 沒有自己跑


def dataclass_replace(job, **kw):
    import dataclasses
    return dataclasses.replace(job, **kw)


def test_m1_a_stuck_release_is_asked_and_can_expire(setup, owner):
    s = setup()
    job = _add(s, owner, mode=AUTO, text="卡住的")
    job.state = deferred.RUNNING
    s.rel.store.update(job)
    s.rel.inflight, s.rel.inflight_at = job.id, s.now[0]
    s.rel.active[job.id] = job
    s.loop.adapter.probe_kind = "overloaded"
    s.loop.adapter.probe = lambda: "還是不行"
    s.now[0] += deferred.STUCK_S + 1
    s.rel.tick()
    (left,) = s.rel.store.jobs(owner)
    assert (left.state, left.mode, left.why) == (deferred.WAITING, ASK, deferred.INTERRUPTED)
    assert s.rel.inflight is None and job.id not in s.rel.active
    s.now[0] = left.expires + 1
    s.rel.tick()
    assert s.rel.store.jobs(owner) == []                                  # 過期照樣收得掉


def test_m2_a_continued_turn_failing_again_is_ask_with_what_was_done(setup, owner):
    s = setup([boom(rate_limited())])
    done = [{"tool": "note__add", "effect": "write", "result": "記好了：買牛奶"}]
    prior = _job(person=owner, chat_id=owner, mode=ASK, done=done, text="記買牛奶再想晚餐")
    s.loop.run_turn(s.tg, owner, s.user, prior.text,
                    resume=deferred.Resume(deferred.continue_text(prior), deferred.evidence_of(prior)))
    (job,) = s.rel.store.jobs(owner)
    assert job.mode == ASK and [d["tool"] for d in job.done] == ["note__add"]   # 不是 auto、不會整句重做


def test_m3_rerun_that_ran_a_tool_then_failed_offers_continue(setup, owner):
    seen = []

    def answer(messages, tools):
        seen.append(messages[-1].content)
        return Reply(text="好了")
    s = setup([boom(rate_limited()), {"tool": "note__add", "args": {"text": "買牛奶"}}, boom(rate_limited()), answer])
    s.loop.run_turn(s.tg, owner, s.user, "記買牛奶再想晚餐")
    s.now[0] += 300
    release(s)
    card = s.tg.sent[-1]
    assert "做到一半又失敗了" in plain(card.text) and "已經做了：" in plain(card.text)
    assert [b["text"] for b in buttons(card)] == ["▶ 接著做", "❌ 不用了"]
    calls = len(s.loop.adapter.calls)
    s.rel.on_button(s.tg, cb(buttons(card)[0]["callback_data"], owner, card.message_id))
    s.bot.app.tasks.wait(10)
    assert len(s.loop.adapter.calls) == calls + 1 and seen and "note__add" in seen[0]
    assert seen[0].startswith("（接著做剛才因為 AI 不能用而中斷的事。")


def test_m3_continued_turn_gets_no_resend_or_later_button(setup, owner):
    s = setup()
    s.loop.adapter.script = [boom(_ask_error(s.loop))]
    prior = _job(person=owner, chat_id=owner, mode=ASK, text="記買牛奶",
                 done=[{"tool": "note__add", "effect": "write", "result": "ok"}])
    s.loop.run_turn(s.tg, owner, s.user, prior.text,
                    resume=deferred.Resume(deferred.continue_text(prior), deferred.evidence_of(prior)))
    assert s.tg.texts()[-1] == "⚠️ AI 沒有回應：主要來源：額度用完\n" + HALFWAY   # 沒有「改用 X 重送」、沒有〔⏰〕
    assert s.rel.store.jobs(owner) == []


def test_m4_cancelled_while_probing_is_not_released(setup, owner):
    s = setup()
    job = _add(s, owner, mode=AUTO, text="取消掉的")
    calls = len(s.loop.adapter.calls)

    def probe_and_cancel():
        assert s.rel.store.cancel(job.id, owner) is not None              # 使用者剛好在探測的時候按了取消
        return None
    s.loop.adapter.probe = probe_and_cancel
    s.now[0] += 300
    assert s.rel.tick() == "gone"
    assert s.tg.sent == [] and len(s.loop.adapter.calls) == calls and s.rel.store.jobs(owner) == []


def test_m4_released_job_cannot_be_cancelled_and_ticks_do_not_overlap(setup, owner):
    s = setup()
    job = _add(s, owner, mode=AUTO, text="跑著的")
    assert s.rel.store.claim(job.id, owner).state == deferred.RUNNING
    assert s.rel.store.cancel(job.id, owner) is None and s.rel.store.claim(job.id, owner) is None
    s.rel._ticking.acquire()
    try:
        assert s.rel.tick() == "busy"
    finally:
        s.rel._ticking.release()


def test_m5_many_due_jobs_and_a_failing_probe_probe_only_once(setup, owner):
    s = setup()
    for word in ("一", "二", "三"):
        _add(s, owner, text=word)
    probes = []
    adapter = s.loop.adapter

    def down():
        probes.append(1)
        adapter.probe_kind = "overloaded"
        return "服務忙碌"
    adapter.probe = down
    s.now[0] += 300
    assert s.rel.tick() == "probe-failed"
    for _ in range(5):
        s.now[0] += 30
        assert s.rel.tick() == "backoff"
    assert len(probes) == 1 and len(s.rel.store.jobs(owner)) == 3
    assert s.rel.next_hint(s.now[0]) >= s.rel.next_probe_at
    s.now[0] = s.rel.next_probe_at + 1
    s.rel.tick()
    assert len(probes) == 2


def test_rerun_origin_is_system_and_button_runs_keep_the_pressers(setup, owner):
    from synox.guard import origin as guard_origin
    kinds_seen = []

    def note_origin(messages, tools):
        kinds_seen.append(guard_origin.current().kind)
        return Reply(text="好")
    s = setup([boom(rate_limited()), note_origin, note_origin])
    s.loop.run_turn(s.tg, owner, s.user, "嗨")
    s.now[0] += 300
    release(s)
    assert kinds_seen == ["system"]
    _add(s, owner, mode=ASK, text="問我的")
    s.now[0] += 400
    release(s)
    card = s.tg.sent[-1]
    with guard_origin.using(guard_origin.Origin("telegram", user_id=owner)):
        s.rel.on_button(s.tg, cb(buttons(card)[0]["callback_data"], owner, card.message_id))
    s.bot.app.tasks.wait(10)
    assert kinds_seen == ["system", "telegram"]


def test_rerun_checks_permission_first(setup, owner, monkeypatch):
    s = setup([boom(rate_limited()), "不該被叫到"])
    s.loop.run_turn(s.tg, owner, s.user, "嗨")
    monkeypatch.setattr(s.rel, "_may_use_ai", lambda *a: False)
    calls = len(s.loop.adapter.calls)
    s.now[0] += 300
    release(s)
    assert "沒有重跑：你現在不能用 AI 助理" in s.tg.quiet[-1]
    assert len(s.loop.adapter.calls) == calls and s.rel.store.jobs(owner) == []


def test_a_successful_rerun_does_not_turn_the_others_into_ask(setup, owner):
    s = setup([boom(rate_limited()), boom(rate_limited()), "第一句的答案"])
    s.loop.run_turn(s.tg, owner, s.user, "第一句")
    s.now[0] += 1
    s.loop.run_turn(s.tg, owner, s.user, "第二句")
    s.now[0] += 300
    release(s)
    assert s.tg.texts()[-1] == "第一句的答案"
    (left,) = s.rel.store.jobs(owner)
    assert (left.text, left.mode, left.why) == ("第二句", AUTO, "")


# ── 2026-12：探測不丟資料（佇列是正本，卡只是畫面；ADR 0053 文末）──────────────

def _cards_on_fake_clock(s):
    s.rel.cards._clock = lambda: s.now[0]


def test_ask_card_expiry_keeps_job_listed_until_expiry(setup, owner):
    from synox.agent.approve import EXPIRED
    s = setup(["接著做的答案"])
    _cards_on_fake_clock(s)
    job = _add(s, owner, mode=ASK, text="做到一半的事")
    s.now[0] += 300
    release(s)
    card = s.tg.sent[-1]
    assert "要接著做嗎" in plain(card.text)
    assert [(j.id, j.state) for j in s.rel.store.jobs(owner)] == [(job.id, deferred.ASKED)]
    assert s.rel.tick() == "idle"                                         # 在問你的不會再被挑出來
    s.now[0] += s.rel.ttl() + 1                                           # 卡過期了
    s.rel.on_button(s.tg, cb(buttons(card)[0]["callback_data"], owner, card.message_id))
    assert s.tg.texts()[-1] == EXPIRED
    assert [j.id for j in s.rel.store.jobs(owner)] == [job.id]            # 那件還在
    s.bot.say(owner, "/ai_retry_list")
    shown = s.bot.api.sent[-1]
    assert "等你決定" in plain(shown.text) and "做到一半的事" in plain(shown.text)
    now_button = buttons(shown)[0]
    assert now_button["text"] == "▶ #1 現在做"
    s.rel.on_button(s.tg, cb(now_button["callback_data"], owner))
    s.bot.app.tasks.wait(10)
    assert s.tg.texts()[-1] == "接著做的答案" and s.rel.store.jobs(owner) == []
    late = _add(s, owner, mode=ASK, text="一直沒決定")                      # 一直不決定：到期限才收、附原句
    s.rel.store.settle(late.id, owner, state=deferred.ASKED)
    s.now[0] = late.expires + 1
    s.rel.tick()
    assert s.rel.store.jobs(owner) == [] and s.tg.quiet[-1].endswith("「一直沒決定」")


def test_retry_list_now_button_owner_only_and_expires(setup, owner):
    from synox.agent.approve import EXPIRED
    s = setup()
    _cards_on_fake_clock(s)
    job = _add(s, owner, mode=ASK, text="等你決定的")
    text, markup = s.rel.list_text(owner)
    now_data = markup["inline_keyboard"][0][0]["callback_data"]
    assert now_data.startswith(deferred.PREFIX + "now:") and len(now_data.encode()) <= 64
    assert job.id not in now_data                                         # 帶的是有主人、有期限的 token，不是 job id
    s.rel.on_button(s.tg, cb(now_data, owner + 1))
    assert s.tg.answers[-1] == NOT_YOURS
    s.now[0] += s.rel.ttl() + 1
    s.rel.on_button(s.tg, cb(now_data, owner))
    assert s.tg.texts()[-1] == EXPIRED
    assert [j.id for j in s.rel.store.jobs(owner)] == [job.id]
    _, markup = s.rel.list_text(owner)                                    # 再叫一次列表＝新的 token
    fresh = markup["inline_keyboard"][0][0]["callback_data"]
    s.rel.store.cancel(job.id, owner)
    s.rel.on_button(s.tg, cb(fresh, owner))
    assert s.tg.texts()[-1] == "這件已經不在了。"
    registry = s.bot.app.registry
    node, _handler = registry.callback_for(fresh)                         # 綁在 /ai_retry_list 節點上（同一個 authorize）
    assert node.path == deferred.NODE and node.ai is False


def test_notify_send_failure_keeps_job(setup, owner):
    s = setup()
    job = _add(s, owner, mode=NOTIFY, text="〔附件：清單.txt〕")
    real_post = s.tg.post
    s.tg.post = lambda method, payload: {"ok": False}                   # 送不出去
    s.now[0] += 300
    s.rel.tick()
    (left,) = s.rel.store.jobs(owner)
    assert (left.id, left.state, left.tries) == (job.id, deferred.WAITING, 1) and left.due > s.now[0]
    assert s.rel.hurry is False and s.rel.tick() == "idle"                # 不會每半秒再挑同一件
    s.tg.post = real_post
    s.now[0] = left.due + 1
    s.rel.tick()
    assert s.tg.quiet[-1].endswith("有附件，請再傳一次。") and s.rel.store.jobs(owner) == []


def test_no_reply_api_keeps_job(setup, owner):
    s = setup()
    job = s.rel.new_job(person=owner, key="dm", chat_id=owner, channel="discord", text="那支 bot 被拿掉了", mode=AUTO,
                        kind="rate_limited", wait=None, done=[])
    job.bot = "removed-bot"
    s.rel.store.add(job)
    s.now[0] += 300
    s.rel.tick()
    (left,) = s.rel.store.jobs(owner)
    assert (left.state, left.mode) == (deferred.WAITING, AUTO) and left.due > s.now[0]
    assert s.rel.tick() == "idle"
    s.now[0] = left.expires + 1
    s.rel.tick()
    assert s.rel.store.jobs(owner) == []                                  # 到期限才收


def test_rerun_retryable_failure_keeps_job_as_ask_and_backs_off(setup, owner):
    s = setup([boom(rate_limited()), boom(rate_limited())])
    s.loop.run_turn(s.tg, owner, s.user, "幫我查")
    s.now[0] += 300
    release(s)
    assert "還是失敗了" in plain(s.tg.sent[-1].text)
    (kept,) = s.rel.store.jobs(owner)
    assert (kept.mode, kept.state, kept.done) == (ASK, deferred.ASKED, [])
    assert s.rel.probe_failures == 1 and s.rel.next_probe_at > s.now[0] and s.rel.hurry is False
    assert s.rel.tick() == "backoff"
    raw = s.rel.store._user_vault(owner).load_json(str(owner))["jobs"][0]
    assert raw["state"] == "asked" and "keep" not in raw                  # keep 只在記憶體


def test_release_failure_counts_as_probe_failure_one_at_a_time(setup, owner):
    s = setup([boom(rate_limited()), boom(rate_limited()), boom(rate_limited())])
    s.loop.run_turn(s.tg, owner, s.user, "第一句")
    s.now[0] += 1
    s.loop.run_turn(s.tg, owner + 0, s.user, "第二句")
    calls = len(s.loop.adapter.calls)
    s.now[0] += 300
    assert release(s) == "released"
    assert len(s.loop.adapter.calls) == calls + 1                         # 只放了一件
    for _ in range(3):
        s.now[0] += 10
        assert s.rel.tick() == "backoff"                                  # 不把第二句灌進壞掉的來源
    assert len(s.loop.adapter.calls) == calls + 1
    states = sorted((j.text, j.state) for j in s.rel.store.jobs(owner))
    assert states == [("第一句", deferred.ASKED), ("第二句", deferred.WAITING)]


def test_restart_asked_back_to_waiting(tmp_path):
    vault = _vault(tmp_path)
    store = DeferredStore(str(tmp_path), vault, clock=lambda: T0)
    store.add(_job(id="d00000001", mode=ASK, state=deferred.ASKED, why=deferred.STALE))
    store.add(_job(id="d00000002", mode=AUTO, state=deferred.ASKED))
    back = {j.id: j for j in DeferredStore(str(tmp_path), vault).jobs(42)}
    assert (back["d00000001"].state, back["d00000001"].mode, back["d00000001"].why) == (deferred.WAITING, ASK, "stale")
    assert (back["d00000002"].state, back["d00000002"].mode) == (deferred.WAITING, ASK)


def test_store_clear_never_called_by_tick(setup, owner, monkeypatch):
    s = setup()

    def forbidden():
        raise AssertionError("Releaser 不准清空佇列")
    monkeypatch.setattr(s.rel.store, "clear", forbidden)
    for word in ("一", "二"):
        _add(s, owner, mode=AUTO, text=word)
    for kind in ("auth_invalid", "bad_response", "", "connection", "unknown", "unknown", "unknown", "trust"):
        _probe_says(s, kind, "壞了")
        s.now[0] = max(s.now[0] + 300, s.rel.next_probe_at + 1)
        assert s.rel.tick() in ("paused", "probe-failed", "probe-unclear")
    assert sorted(j.text for j in s.rel.store.jobs(owner)) == ["一", "二"]


def test_store_claim_and_cancel_follow_the_new_states(tmp_path):
    store = DeferredStore(str(tmp_path), None)
    store.add(_job(id="d00000001", mode=ASK))
    store.add(_job(id="d00000002", mode=NOTIFY))
    assert store.claim("d00000001", 42).state == deferred.ASKED
    assert store.claim("d00000002", 42).state == deferred.WAITING        # 通知：送到了才拿掉
    assert store.claim("d00000001", 42) is None                           # 在問的不會再被放一次
    assert store.take("d00000001", 42).state == deferred.RUNNING
    assert store.cancel("d00000001", 42) is None                          # 在跑的拿不掉
    store.settle("d00000001", 42, state=deferred.ASKED)
    assert store.cancel("d00000001", 42) is not None                      # 在問的拿得掉（❌ 不用了）
    assert store.next_due() == pytest.approx(T0 + 120)
