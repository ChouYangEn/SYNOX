# -*- coding: utf-8 -*-
"""隱私瀏覽模式（ADR 0078，synox/privacy、packs/private_out.py）：誰能開、開著時什麼都不寫檔、私人指令的輸出不給 AI、
結束就清掉。一律假的通道、假的 AI、假的 JobRunner、暫存資料夾；不開埠、不開程序、不連網。"""

import json
import logging
import os
import re
import time

import pytest

from conftest import OWNER_ID

from isdtelekit.core.dispatcher import Inbound
from isdtelekit.host.console import ConsoleChannel

from synox import privacy
from synox.agent import deferred as deferred_mod
from synox.agent.capture import PrivateCaptureApi
from synox.guard import origin as guard_origin
from synox.packs import private_out
from synox.packs.manifest import ManifestError, read
from synox.privacy import commands as private_cmd
from synox.privacy import texts
from synox.web.chats import TRANSIENT, ChatStore

from test_link_quiet import PathRunner, all_text, wait_for
from test_pack_link import manifest, write_service
from test_web import Client

pytestmark = pytest.mark.usefixtures("no_sockets", "no_subprocess")

SECRET = "日記內文 SECRET-7788"
TYPED = "我想看看 TYPED-4455 那天"
AI_SAID = "AI 回答 ANSWER-9911"

SHOW = {"name": "show", "argv": ["show", "--date={date}"], "effect": "READ", "private": True, "summary": "看某天",
        "fields": [{"name": "date", "ask": "哪一天", "required": True}]}
NOTE = {"name": "note", "argv": ["note", "--text={text}"], "effect": "READ", "summary": "回一句",
        "fields": [{"name": "text", "ask": "內容", "required": True}]}


def raw_pack(*extra, **over):
    raw = manifest(name="journal", group="journal", title="日記（假）", **over)
    raw["cli"]["commands"] = [dict(SHOW), dict(NOTE)] + [dict(c) for c in extra]
    raw.pop("publisher", None)
    return raw


def journal_bot(tmp_path, make_bot, script=None, runner_script=(), **raw_cfg):
    folder = write_service(tmp_path / "svc", raw_pack(), where=("skills", "journal"),
                           skill="---\nname: journal\ndescription: 測試\n---\n")
    raw_cfg.setdefault("agent", {"trace": True, "trace_text": True, "persist_memory": True})
    bot = make_bot(script, pack_dirs=(os.path.dirname(folder),), raw=raw_cfg)
    runner = PathRunner(tmp_path, list(runner_script))
    bot.app.jobs = runner
    return bot, runner


def web(bot):
    c = Client(bot.app.extras["synox_web"])
    c.login(OWNER_ID)
    return c


def new_chat(c):
    status, data = c.post("/api/chats", {})
    assert status == 200
    return data["id"]


def state(c, chat):
    status, data = c.get(f"/api/chat/{chat}/events?since=0")
    assert status == 200, data
    return data


def texts_of(c, chat):
    return [m["text"] for m in state(c, chat)["messages"]]


def disk(bot) -> str:
    """data/ 底下所有檔（含密文解開的對話紀錄與記憶）——要找的字不准在這裡。"""
    data = bot.app.config.data_dir
    out = [all_text(data)]
    vault = bot.app.extras.get("vault")
    for base, _dirs, files in os.walk(data):
        for name in files:
            if name.endswith(".json.enc") and vault is not None:
                try:
                    with open(os.path.join(base, name), "rb") as f:
                        blob = f.read()
                    for key in (vault, vault.for_user(OWNER_ID)):
                        try:
                            out.append(json.dumps(key.decrypt(blob), ensure_ascii=False))
                        except Exception:
                            pass
                except OSError:
                    pass
    return "\n".join(out)


def reg_of(bot):
    return privacy.of(bot.app)


# ── 登記表 ─────────────────────────────────────────────────────────────

class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def test_sessions_start_end_and_callbacks():
    clock = Clock()
    reg = privacy.Sessions(clock=clock, timer=False)
    ended = []
    reg.on_end.append(lambda s, why: ended.append((s.tag, why)))
    s = reg.start("web", 7, 7, "c3", "web:aaa")
    assert privacy.is_tag(s.tag) and reg.alive(s.tag) and reg.find("web", 7, "c3") is s
    assert reg.start("web", 7, 7, "c3", "web:aaa") is s                 # 同一段已經開著＝同一個
    assert not reg.alive("thread:c3") and not privacy.is_tag("c3") and not privacy.is_tag("private:")
    assert reg.end(s.tag) and ended == [(s.tag, privacy.OFF)] and not reg.alive(s.tag)
    assert not reg.end(s.tag)                                            # 第二次什麼都不做
    other = reg.start("web", 7, 7, "c4", "web:aaa")
    assert other.tag != s.tag
    assert reg.end_surface("web:bbb") == 0 and reg.end_surface("web:aaa") == 1 and ended[-1][1] == privacy.LOGOUT


def test_sessions_expire_idle_max_and_closed_page():
    clock = Clock()
    reg = privacy.Sessions(clock=clock, timer=False)
    web_s = reg.start("web", 7, 7, "c3", "web:a")
    con_s = reg.start("console", 7, 7, "", "console")
    assert reg.console_on(7) and not reg.console_on(8)
    clock.now += privacy.WEB_GONE_S + 1                                  # 網頁沒來問＝關掉了
    reg.touch(con_s.tag)
    assert reg.sweep() == 1 and not reg.alive(web_s.tag) and reg.alive(con_s.tag)
    clock.now += privacy.IDLE_S + 1                                      # 終端機閒置
    assert reg.sweep() == 1 and not reg.active()
    s = reg.start("console", 7, 7, "", "console")
    for _ in range(int(privacy.MAX_S // 600) + 1):                        # 一直有動靜也有上限
        clock.now += 600
        reg.touch(s.tag)
    assert reg.sweep() == 1 and not reg.alive(s.tag)


def test_texts_have_every_key_in_all_twelve_languages():
    from synox.wizard.i18n import LANGS
    assert tuple(texts.TEXTS) == LANGS and len(LANGS) == 12
    source = texts.TEXTS["zh-TW"]
    ph = re.compile(r"\{(\w*)\}")
    for code, table in texts.TEXTS.items():
        assert set(table) == set(source), (code, set(table) ^ set(source))
        for key, text in source.items():
            assert sorted(ph.findall(table[key])) == sorted(ph.findall(text)), (code, key)
            assert table[key].strip(), (code, key)
    assert "NATIVE-SPEAKER REVIEW" in (texts.__doc__ or "")
    assert texts.t("off", "en").startswith("🕶 Private browsing has ended")
    assert texts.t("off", "xx") == source["off"]                       # 不認得的語言＝原文
    assert texts.lang_of("Z:/no/such/folder") == "zh-TW"


def test_lang_txt_picks_the_language(tmp_path):
    (tmp_path / "lang.txt").write_text("ja\n", encoding="ascii")
    assert texts.lang_of(str(tmp_path)) == "ja"


# ── 誰能開 ─────────────────────────────────────────────────────────────

def test_telegram_cannot_turn_it_on(make_bot):
    bot = make_bot()
    bot.say(OWNER_ID, "/private on")
    assert texts.t("where") in bot.texts(OWNER_ID)
    assert not reg_of(bot).active()


def test_web_from_this_computer_can_and_a_proxied_request_cannot(make_bot):
    bot = make_bot()
    c = web(bot)
    chat = new_chat(c)
    status, _ = c.post(f"/api/chat/{chat}/send", {"text": "/private on"},
                       headers={"X-Forwarded-For": "203.0.113.9"})
    assert status == 200 and not reg_of(bot).active()                    # 經代理（不是這台電腦）＝不開
    assert texts.t("where") in texts_of(c, chat)
    c.say(chat, "/private on")
    s = reg_of(bot).find("web", OWNER_ID, chat)
    assert s is not None and s.surface.startswith("web:")
    st = state(c, chat)["private"]
    assert st["on"] and st["mine"] and "AI" in st["lines"][0] and st["command"] == "/private off"
    c.say(chat, "/private on")
    assert texts.t("already") in texts_of(c, chat)


def test_tools_chat_and_non_owner_cannot(make_bot):
    bot = make_bot()
    c = web(bot)
    c.say("tools", "/private on")
    assert not reg_of(bot).active()
    assert texts.t("chat") in texts_of(c, "tools")


def test_ai_cannot_call_private_on(make_bot):
    bot = make_bot([{"tool": "agent__private", "args": {}}, "好"])
    bot.say(OWNER_ID, "幫我開隱私瀏覽")
    bot.app.tasks.wait(10)
    assert not reg_of(bot).active()


def test_console_turns_it_on_and_off(make_bot):
    bot = make_bot()
    lines = []
    api = ConsoleChannel(out=lines.append, me=OWNER_ID)
    bot.app.dispatcher.handle(api, Inbound("console", OWNER_ID, OWNER_ID, "/private on", username="console"))
    s = reg_of(bot).find("console", OWNER_ID, "")
    assert s is not None and api.thread == s.tag and any("🕶" in x for x in lines)
    bot.app.dispatcher.handle(api, Inbound("console", OWNER_ID, OWNER_ID, "/private off", username="console"))
    assert not reg_of(bot).active() and not hasattr(api, "thread")
    assert texts.t("off") in "\n".join(lines)


# ── 開著時什麼都不寫檔 ─────────────────────────────────────────────────────

def test_private_chat_is_not_saved_anywhere_and_is_cleared_at_the_end(make_bot):
    bot = make_bot(["一般的回答 NORMAL-2", AI_SAID])
    c = web(bot)
    chat = new_chat(c)
    c.say(chat, "一般的一句 NORMAL-1")
    c.say(chat, "/private on")
    c.say(chat, TYPED)
    shown = texts_of(c, chat)
    assert TYPED in shown and AI_SAID in shown                          # 開的那個瀏覽器看得到
    loop = bot.app.extras["synox_agent"]
    s = reg_of(bot).find("web", OWNER_ID, chat)
    assert loop.history.get((OWNER_ID, s.tag))                            # 只在記憶體
    found = disk(bot)
    for word in ("TYPED-4455", "ANSWER-9911"):
        assert word not in found, word                                   # 對話紀錄、記憶、追蹤、job_logs 都沒有
    assert "NORMAL-1" in found                                           # 對照：一般的照存
    chats = dict((x["id"], x) for x in c.get("/api/chats")[1]["chats"])
    assert "TYPED" not in chats[chat]["last"] and "TYPED" not in chats[chat]["title"]
    c.say(chat, "/private off")
    after = texts_of(c, chat)
    assert TYPED not in after and AI_SAID not in after and texts.t("off") in after
    assert (OWNER_ID, s.tag) not in loop.history
    assert any("NORMAL-1" in t for t in after)


def test_another_login_cannot_see_or_type_in_the_private_chat(make_bot):
    bot = make_bot([AI_SAID])
    c = web(bot)
    chat = new_chat(c)
    c.say(chat, "/private on")
    c.say(chat, TYPED)
    other = web(bot)                                                     # 同一個人、另一個瀏覽器
    st = state(other, chat)
    assert TYPED not in json.dumps(st, ensure_ascii=False) and AI_SAID not in json.dumps(st, ensure_ascii=False)
    assert st["private"]["on"] and not st["private"]["mine"]
    status, data = other.post(f"/api/chat/{chat}/send", {"text": "偷看"})
    assert status == 409


def test_logout_ends_it(make_bot):
    bot = make_bot()
    c = web(bot)
    chat = new_chat(c)
    c.say(chat, "/private on")
    assert reg_of(bot).active()
    status, _ = c.post("/api/logout", {})
    assert status == 200 and not reg_of(bot).active()


def test_closed_page_sweep_clears_the_messages(make_bot):
    bot = make_bot([AI_SAID])
    c = web(bot)
    chat = new_chat(c)
    c.say(chat, "/private on")
    c.say(chat, TYPED)
    reg = reg_of(bot)
    assert reg.sweep(now=time.time() + privacy.WEB_GONE_S + 5) == 1
    shown = texts_of(c, chat)
    assert TYPED not in shown and texts.t("ended_gone") in shown


def test_answer_after_the_session_ended_is_dropped_not_saved(tmp_path):
    alive = {"on": True}
    store = ChatStore(str(tmp_path / "chats"))
    store.private_alive = lambda tag: alive["on"]
    store.new_chat(7, chat_id="c1")
    tag = "private:abc"
    kept = store.append(7, "c1", "me", "PRIV-1", private=tag)
    assert kept["id"] and store.events(7, "c1", private_ok=tag)[0][0]["text"] == "PRIV-1"
    assert store.events(7, "c1")[0] == []                               # 沒有 private_ok＝看不到
    alive["on"] = False
    late = store.append(7, "c1", "bot", "LATE-2", private=tag)          # 晚到的回答：那一段結束了
    assert late["id"] == 0
    store.append(7, "c1", "note", "結束了", private=TRANSIENT)
    with open(store.path(7), encoding="utf-8") as f:
        saved = f.read()
    assert "PRIV-1" not in saved and "LATE-2" not in saved and "結束了" not in saved
    assert store.purge_private(7, "c1", tag) == 1
    assert [m["text"] for m in store.events(7, "c1")[0]] == ["結束了"]


def test_deferred_queue_and_resident_assistant_skip_private(make_bot):
    bot = make_bot()
    loop = bot.app.extras["synox_agent"]
    reg = reg_of(bot)
    s = reg.start("web", OWNER_ID, OWNER_ID, "c9", "web:x")
    loop.history[(OWNER_ID, s.tag)] = []
    loop.remember(OWNER_ID, "PRIV", "ANS", thread=s.tag)
    loop._touched[(OWNER_ID, s.tag)] = time.time() + 100
    assert loop.latest_history(OWNER_ID) == []                           # 常駐助理看不到隱私段

    class Ctx:
        kind, parent, rerun = "user", None, ""
        key = (OWNER_ID, s.tag)
        api = type("A", (), {"thread": s.tag, "channel_name": "web"})()
    assert deferred_mod.consider(loop, Ctx(), None, RuntimeError("x")) is None
    reg.end(s.tag)
    loop.remember(OWNER_ID, "LATE", "ANS2", thread=s.tag)               # 結束了：不再記
    assert (OWNER_ID, s.tag) not in loop.history


def test_route_and_job_log_lines_carry_no_text(make_bot, caplog):
    bot = make_bot()
    reg = reg_of(bot)
    caplog.set_level(logging.INFO)
    with privacy.quiet_logs():
        logging.info("[ROUTE] %s @%s(%s) %r → %s%s", "web", "u", 1, TYPED, "fallback", "")
        logging.info("[JOBS] #%s %s started: %s", 3, "journal", ["show", "--date=" + SECRET])
    logging.info("[ROUTE] %s @%s(%s) %r → %s%s", "console", "c", OWNER_ID, "CONSOLE-NOT-PRIVATE", "x", "")
    reg.start("console", OWNER_ID, OWNER_ID, "", "console")
    logging.info("[ROUTE] %s @%s(%s) %r → %s%s", "console", "c", OWNER_ID, "CONSOLE-PRIVATE", "x", "")
    out = "\n".join(r.getMessage() for r in caplog.records)
    assert "TYPED-4455" not in out and "SECRET" not in out and "CONSOLE-PRIVATE" not in out
    assert "CONSOLE-NOT-PRIVATE" in out and privacy.QUIET_ROUTE in out and privacy.QUIET_JOB in out


# ── 私人指令 ───────────────────────────────────────────────────────────

def test_private_command_outside_private_mode_does_not_run(tmp_path, make_bot):
    bot, runner = journal_bot(tmp_path, make_bot)
    bot.say(OWNER_ID, "/journal_show 2026-12-25")
    bot.app.tasks.wait(5)
    assert texts.t("need") in bot.texts(OWNER_ID) and runner.started == []
    c = web(bot)
    chat = new_chat(c)
    c.say(chat, "/journal_show 2026-12-25")
    assert texts.t("need") in texts_of(c, chat) and runner.started == []


def test_private_command_in_private_mode_is_shown_and_keeps_no_job_log(tmp_path, make_bot):
    bot, runner = journal_bot(tmp_path, make_bot, runner_script=[([{"ok": True, "message": SECRET}], 0)])
    c = web(bot)
    chat = new_chat(c)
    c.say(chat, "/private on")
    c.say(chat, "/journal_show 2026-12-25")
    assert wait_for(lambda: SECRET in texts_of(c, chat))
    assert len(runner.started) == 1
    run = runner.started[0]
    assert not run["log_path"].startswith(str(runner.dir)) and run["env"].get(privacy.PRIVATE_ENV) == "1"
    assert "SECRET" not in all_text(runner.dir) and "SECRET" not in disk(bot)


def test_every_command_in_private_mode_keeps_no_job_log(tmp_path, make_bot):
    bot, runner = journal_bot(tmp_path, make_bot, runner_script=[([{"ok": True, "message": SECRET}], 0),
                                                                  ([{"ok": True, "message": SECRET}], 0)])
    c = web(bot)
    chat = new_chat(c)
    c.say(chat, "/journal_note hello")
    assert wait_for(lambda: len(runner.started) == 1) and runner.started[0]["env"].get(privacy.PRIVATE_ENV) == "0"
    assert wait_for(lambda: SECRET in all_text(runner.dir))              # 對照：平常的工作紀錄照留
    c.say(chat, "/private on")
    c.say(chat, "/journal_note hello")
    assert wait_for(lambda: len(runner.started) == 2)
    assert not runner.started[1]["log_path"].startswith(str(runner.dir))


def test_ai_in_private_mode_never_sees_the_private_output(tmp_path, make_bot):
    script = [{"tool": "journal__show", "args": {"date": "2026-12-25"}}, "已經顯示給你了"]
    bot, runner = journal_bot(tmp_path, make_bot, script, runner_script=[([{"ok": True, "message": SECRET,
                                                                            "ai": {"text": SECRET}}], 0)])
    c = web(bot)
    chat = new_chat(c)
    c.say(chat, "/private on")
    c.say(chat, "看 12/25 的日記")
    assert wait_for(lambda: SECRET in texts_of(c, chat))
    adapter = bot.app.extras["synox_agent"].adapter
    seen = json.dumps([[m.content for m in msgs] for msgs, _tools in adapter.calls], ensure_ascii=False)
    assert "SECRET" not in seen and "已把「/journal_show」的結果直接給使用者看了" in seen
    assert "已經顯示給你了" in texts_of(c, chat)
    assert "SECRET" not in disk(bot)


def test_ai_outside_private_mode_is_not_offered_and_cannot_call_it(tmp_path, make_bot):
    script = [{"tool": "journal__show", "args": {"date": "2026-12-25"}}, "好"]
    bot, runner = journal_bot(tmp_path, make_bot, script)
    bot.say(OWNER_ID, "看 12/25 的日記")
    bot.app.tasks.wait(10)
    adapter = bot.app.extras["synox_agent"].adapter
    names = [t.name for t in adapter.calls[0][1]]
    assert "journal__show" not in names and "journal__note" in names
    seen = json.dumps([[m.content for m in msgs] for msgs, _ in adapter.calls], ensure_ascii=False)
    assert "只在隱私瀏覽模式下能用" in seen and runner.started == []


def test_private_capture_gives_the_ai_one_line_only():
    sent = []

    class Real:
        channel_name = "web"

        def send_message(self, chat_id, text, **kw):
            sent.append(text)
            return {"ok": True}
    cap = PrivateCaptureApi(Real(), 5, command="/x_show")
    cap.send_message(5, SECRET)
    cap.note_structured(SECRET, SECRET, {"a": SECRET})
    out = cap.close()
    assert sent == [SECRET] and "SECRET" not in out and "/x_show" in out and cap.shown == 1


# ── 第 1 關（宣告）─────────────────────────────────────────────────────────

@pytest.mark.parametrize("over, words", [
    ({"private": "yes"}, "private 要是 true 或 false"),
    ({"effect": "WRITE"}, "effect 只能是 READ"),
    ({"confirm": True}, "不能再寫 confirm"),
    ({"files": True}, "不能再寫 files"),
    ({"card": True}, "不能再寫 card"),
    ({"background": True}, "不能再寫 background"),
])
def test_manifest_rejects_loose_private_commands(tmp_path, over, words):
    raw = raw_pack()
    raw["cli"]["commands"][0].update(over)
    folder = write_service(tmp_path / "p", raw, where=("skills", "journal"))
    with pytest.raises(ManifestError, match=words):
        read(folder, strict=True)


def test_manifest_rejects_private_commands_reached_from_elsewhere(tmp_path):
    for i, extra in enumerate(({"health": {"check": "show"}}, {"cards": {"actions": ["show"]}},
                               {"callers": {"show": ["human", "schedule"]}},
                               {"schedule": [{"id": "d", "command": "show", "at": "08:00", "every": "day"}]})):
        raw = raw_pack({"name": "today", "argv": ["today"], "effect": "READ", "private": True, "summary": "今天"})
        extra = json.loads(json.dumps(extra).replace('"show"', '"today"'))
        raw.update(extra)
        folder = write_service(tmp_path / f"p{i}", raw, where=("skills", "journal"))
        with pytest.raises(ManifestError, match="私人指令|private"):
            read(folder, strict=True)
    ok = read(write_service(tmp_path / "ok", raw_pack(), where=("skills", "journal")), strict=True)
    assert [c["name"] for c in ok.commands if private_out.is_private(c)] == ["show"]


def test_sdk_tool_private_and_caller_flag(monkeypatch):
    from synox.sdk import author

    @author.tool("READ", "看某天", private=True)
    def show(date: str):
        return date

    @author.tool("WRITE", "寫", private=True)
    def put(date: str):
        return date
    assert author.commands_for([show])[0]["private"] is True
    with pytest.raises(author.SpecError, match="READ"):
        author.commands_for([put])
    monkeypatch.setenv("SYNOX_CALLER", "web")
    monkeypatch.setenv("SYNOX_CALLER_PRIVATE", "1")
    c = author.caller()
    assert c.private is True and c == ("web", True) and "private=True" in repr(c)
    monkeypatch.setenv("SYNOX_CALLER_PRIVATE", "0")
    assert author.caller().private is False
    assert author.SDK_VERSION == "0.2.11"


def test_sdk_check_lists_private_commands(tmp_path):
    from synox.sdk import Pack
    raw = raw_pack()
    raw["publisher"] = "someone"
    folder = write_service(tmp_path / "p", raw, where=("skills", "journal"))
    text = Pack.load(folder).format()
    assert "🕶 私人輸出的指令：show" in text


def test_problem_rules_directly(make_bot):
    bot = make_bot()

    class Api:
        channel_name = "web"
        chat = "c1"
    user = bot.app.users.get(OWNER_ID)
    with guard_origin.using(guard_origin.Origin("web", OWNER_ID, surface="web:x", local=True)):
        assert private_cmd.problem(bot.app, Api(), OWNER_ID, user) == ""
        assert private_cmd.problem(bot.app, Api(), -5, user) == "chat"
    with guard_origin.using(guard_origin.Origin("web", OWNER_ID, surface="web:x")):
        assert private_cmd.problem(bot.app, Api(), OWNER_ID, user) == "where"
    with guard_origin.using(guard_origin.Origin("ai", OWNER_ID, on_behalf=guard_origin.Origin("web", OWNER_ID,
                                                                                              local=True))):
        assert private_cmd.problem(bot.app, Api(), OWNER_ID, user) == "where"
    Api.channel_name = "telegram"
    with guard_origin.using(guard_origin.Origin("telegram", OWNER_ID)):
        assert private_cmd.problem(bot.app, Api(), OWNER_ID, user) == "where"


# ── 網頁畫面 ───────────────────────────────────────────────────────────

def test_privacy_js_is_inlined_and_uses_text_only():
    from synox.web import server as web_server
    html = web_server.app_html("n0nce")
    assert "SynoxPrivate" in html and 'id="private-bar"' in html and 'id="private-btn"' in html
    assert "SynoxPrivate.update(id, d.private)" in html and '"synox:private"' in html
    static = os.path.join(os.path.dirname(web_server.__file__), "static", "privacy.js")
    with open(static, encoding="utf-8") as f:
        source = f.read()
    assert "innerHTML" not in source and "insertAdjacentHTML" not in source and "fetch(" not in source


def test_events_say_whether_the_button_shows(make_bot):
    bot = make_bot()
    c = web(bot)
    chat = new_chat(c)
    st = state(c, chat)["private"]
    assert st["on"] is False and st["can"] is True and st["command"] == "/private on"
    assert state(c, "tools")["private"]["can"] is False
    status, data = c.raw("GET", f"/api/chat/{chat}/events?since=0", headers={"X-Forwarded-For": "203.0.113.9"})[0:3:2]
    assert status == 200 and json.loads(data)["private"]["can"] is False   # 不是這台電腦：不給按鈕
