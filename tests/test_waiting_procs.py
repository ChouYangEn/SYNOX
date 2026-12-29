# -*- coding: utf-8 -*-
"""「在等你的」總表（/pending、GET /api/waiting）與 SYNOX 開的外部程式清單（/api/settings/procs）（docs/adr/0075）。

假通道、假時鐘（tick 直接給時間）、假的子程序（只登記在帳本上的假物件，不開任何程序）、假 AI；直接呼叫 WebUI.handle，不開埠。
"""

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest

from isdtelekit.testing import OWNER_ID

from synox import procs
from synox.agent import ask, tools as tools_mod
from synox.runtime import waiting
from synox.schedule.runner import RESUME_PREFIX

from conftest import OTHER_ID
from test_web import Client, ui_of

pytestmark = pytest.mark.usefixtures("no_sockets")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MON = datetime(2027, 1, 4, 8, 0, 5)
REMOTE = {"X-Forwarded-For": "203.0.113.9"}


def _card(bot):
    desk = bot.app.extras["synox_approval_desk"]
    owner = bot.app.users.get_or_create(OWNER_ID)
    desk.request(bot.api, OWNER_ID, owner, bot.app.registry.node("note.clear"), [])
    return next(b for b in bot.buttons(OWNER_ID) if b.startswith("agent_ok:go:"))


def _paused_schedule(bot):
    from synox.schedule.commands import store_for
    store_for(bot.app).of(OWNER_ID).add("command", "08:00", OWNER_ID, command="/gone_away")
    runner = bot.app.extras["synox_schedule_runner"]
    for d in range(3):
        runner.tick(MON + timedelta(days=d))


def _collect(bot, full=True):
    return waiting.collect(bot.app, bot.app.users.get_or_create(OWNER_ID), full=full)


# ── 聚合 ─────────────────────────────────────────────────────────────

def test_empty(make_bot):
    bot = make_bot()
    data = _collect(bot)
    assert data["waiting"] == waiting.WAITING_VERSION and data["count"] == 0 and data["items"] == []
    bot.say(OWNER_ID, "/pending")
    assert bot.last(OWNER_ID) == waiting.EMPTY


def test_cards_schedules_and_inbox_are_listed(make_bot):
    bot = make_bot()
    go = _card(bot)
    _paused_schedule(bot)
    from synox import notify
    from synox.notify import inbox
    notify.of(bot.app).store.add(OWNER_ID, inbox.UNVERIFIED.format(name="demo") + "\n秘密的內文 XYZ", kind=inbox.KIND,
                                 data={"inbox": "demo", "unverified": True})
    data = _collect(bot)
    kinds = [it["kind"] for it in data["items"]]
    assert kinds == ["approval", "inbox", "schedule"]                                 # 等你處理的在前、暫停中的在後
    card, note, sched = data["items"]
    assert card["title"] == "/note_clear" and card["state"] == "waiting" and card["recall"] and card["expires"]
    assert go.split(":")[-1] not in json.dumps(data)                                  # 不給 token
    assert sched["state"] == "paused" and "/schedule_resume 1" in sched["where"]
    assert note["title"].startswith("收件夾 1 張") and "「demo」" in note["detail"]
    assert "XYZ" not in json.dumps(data, ensure_ascii=False)                          # 紙條內文不在這裡
    for it in data["items"]:
        assert set(it) == {"id", "kind", "title", "state", "since", "expires", "where", "detail", "recall"}


def test_ringing_alarms_come_from_the_agenda(make_bot):
    bot = make_bot()
    bot.say(OWNER_ID, "/remind_add 08:00 吃藥")
    bot.app.extras["synox_schedule_runner"].tick(MON)
    data = _collect(bot)
    assert any(it["kind"] == "schedule" and it["title"] == "吃藥" for it in data["items"])


def test_long_jobs_are_listed_for_the_owner(make_bot):
    from synox.packs import link_jobs
    bot = make_bot()
    jobs = link_jobs.manager(bot.app)
    job = link_jobs.LongJob("1", "demo", "export", OWNER_ID, OWNER_ID, 60.0, 600.0, datetime.now(), group="demo")
    jobs._jobs[job.id] = job
    [it] = [i for i in _collect(bot)["items"] if i["kind"] == "job"]
    assert it["state"] == "running" and it["title"] == "demo.export" and "/demo_jobs" in it["where"]


def test_other_people_do_not_see_the_owners_cards(make_bot):
    bot = make_bot(raw={"mode": "server"})
    _card(bot)
    other = bot.app.users.get_or_create(OTHER_ID)
    assert waiting.collect(bot.app, other)["items"] == []


def test_not_this_computer_gets_names_and_states_only(make_bot):
    bot = make_bot()
    _card(bot)
    _paused_schedule(bot)
    c = Client(ui_of(bot))
    c.login(OWNER_ID)
    status, data = c.get("/api/waiting")
    assert status == 200 and data["full"] is True and data["items"][0]["where"]
    h = {"Host": c.host, "Cookie": c.cookie, **REMOTE}
    status, _h, raw = ui_of(bot).handle("GET", "/api/waiting", h)
    remote = json.loads(raw)
    assert status == 200 and remote["full"] is False and remote["count"] == 2
    for it in remote["items"]:
        assert set(it) == set(waiting.PUBLIC_KEYS)


def test_waiting_api_has_no_actions(make_bot):
    bot = make_bot()
    _card(bot)
    c = Client(ui_of(bot))
    c.login(OWNER_ID)
    for path in ("/api/waiting", "/api/waiting/approval:x/run_now", "/api/waiting/run"):
        status, _r = c.post(path, {})
        assert status in (404, 405), path
    assert any(b.startswith("agent_ok:go:") for b in bot.buttons(OWNER_ID))         # 卡還在、沒被動到


# ── /pending ─────────────────────────────────────────────────────────

def test_pending_lists_and_recalls_the_same_card(make_bot):
    bot = make_bot()
    go = _card(bot)
    bot.say(OWNER_ID, "/pending")
    text = bot.last(OWNER_ID)
    assert "📥 在等你的（1 件）" in text and "1. ⚠️ /note_clear（等你處理）" in text
    bot.say(OWNER_ID, "/pending 1")
    assert "叫回在等你的確認卡" in bot.last(OWNER_ID)
    assert go in bot.buttons(OWNER_ID)                                                # 同一張卡（同一個 token）
    bot.say(OWNER_ID, "/note 留著")
    bot.press(OWNER_ID, go)                                                           # 按叫回的那一張：走原本的流程
    assert "全部筆記都刪掉了" in bot.last(OWNER_ID)
    bot.say(OWNER_ID, "/pending")
    assert bot.last(OWNER_ID) == waiting.EMPTY
    bot.say(OWNER_ID, "/pending 1")
    assert "沒有第 1 件" in bot.last(OWNER_ID)


def test_paused_schedule_number_follows_schedule_list(make_bot):
    """總表照時間排；說的編號要是 /schedule_list 的編號。"""
    from synox.schedule.commands import store_for
    bot = make_bot()
    store = store_for(bot.app).of(OWNER_ID)
    store.add("command", "23:00", OWNER_ID, command="/money_month")             # 第 1 個（比較晚、排在後面）
    store.add("command", "08:00", OWNER_ID, command="/gone_away")               # 第 2 個（會失敗）
    runner = bot.app.extras["synox_schedule_runner"]
    for d in range(3):
        runner.tick(MON + timedelta(days=d))
    [it] = [i for i in _collect(bot)["items"] if i["kind"] == "schedule"]
    assert it["title"] == "/gone_away" and "/schedule_resume 2" in it["where"]


def test_pending_for_other_kinds_says_where_to_go(make_bot):
    bot = make_bot()
    _paused_schedule(bot)
    bot.say(OWNER_ID, "/pending 1")
    assert "/schedule_resume 1" in bot.last(OWNER_ID)
    assert not bot.buttons(OWNER_ID) or not any(b.startswith(RESUME_PREFIX) for b in bot.api.buttons_of(
        bot.api.sent[-1].message_id))                                                 # /pending 自己不出按鈕


def test_pending_recalls_an_ai_question_in_the_same_chat(make_bot):
    bot = make_bot([{"tool": tools_mod.ASK_USER, "args": {"question": "要怎麼處理？", "options": ["刪掉", "留著"]}}],
                   raw={"agent": {}})
    bot.talk(OWNER_ID, "剛剛那筆記錯了")
    [it] = [i for i in _collect(bot)["items"] if i["kind"] == "question"]
    assert it["title"] == "要怎麼處理？" and it["recall"]
    before = [b for b in bot.buttons(OWNER_ID) if b.startswith(ask.PREFIX)]
    bot.say(OWNER_ID, "/pending 1")
    assert bot.last(OWNER_ID) == "🔁 要怎麼處理？"
    assert [b for b in bot.buttons(OWNER_ID) if b.startswith(ask.PREFIX)] == before   # 同一組按鈕


def test_pending_is_for_people_only(make_bot):
    bot = make_bot()
    node = bot.app.registry.node("waiting.pending")
    assert node is not None and node.command == "/pending" and node.ai is False
    bot.say(OWNER_ID, "/pending", chat_id=-100)                                       # 群組裡不行
    assert "📥" not in bot.last(-100)


# ── 外部程式清單 ──────────────────────────────────────────────────────

class FakeProc:
    def __init__(self, pid):
        self.pid = pid
        self.killed = 0

    def poll(self):
        return 0 if self.killed else None


@pytest.fixture
def ledger():
    made = []

    def add(kind, label, pid):
        p = FakeProc(pid)

        def kill():
            p.killed += 1
        made.append(procs.track(kind, label, p, kill=kill))
        return made[-1], p
    yield add
    for t in made:
        procs.untrack(t)


def test_listing_is_only_the_ledger(ledger):
    a, _pa = ledger("mcp", "demo-server", 4242)
    b, _pb = ledger("link_job", "demo.export", 4343)
    got = {i["id"]: i for i in procs.listing()}
    assert set(got) >= {a, b} and got[a]["kind"] == "mcp" and got[a]["pid"] == 4242
    assert procs.stop(999999) is None                                                  # 不在帳本上：什麼都不做


def test_stop_only_here_with_confirm(make_bot, ledger):
    token, proc = ledger("mcp", "demo-server", 4242)
    bot = make_bot()
    ui = ui_of(bot)
    c = Client(ui)
    c.login(OWNER_ID)
    status, data = c.get("/api/settings/procs")
    assert status == 200 and data["here"] is True
    row = next(i for i in data["items"] if i["id"] == token)
    assert row["kind_text"] == "MCP 工具伺服器" and row["label"] == "demo-server"
    h = {"Host": c.host, "Cookie": c.cookie, "X-SYNOX-CSRF": c.csrf, **REMOTE}
    status, _h, raw = ui.handle("GET", "/api/settings/procs", {k: v for k, v in h.items() if k != "X-SYNOX-CSRF"})
    remote = json.loads(raw)
    assert remote["here"] is False and all(set(i) == {"kind_text", "label", "state"} for i in remote["items"])
    status, _h, raw = ui.handle("POST", f"/api/settings/procs/{token}/stop", h, json.dumps({"confirm": True}).encode())
    assert status == 403 and json.loads(raw)["code"] == "not_here" and proc.killed == 0
    status, r = c.post(f"/api/settings/procs/{token}/stop", {})
    assert status == 400 and r["code"] == "confirm" and proc.killed == 0
    status, r = c.post(f"/api/settings/procs/{token}/stop", {"confirm": True})
    assert status == 200 and "demo-server" in r["message"] and proc.killed == 1
    assert token not in {i["id"] for i in procs.listing()}
    status, r = c.post(f"/api/settings/procs/{token}/stop", {"confirm": True})
    assert status == 404 and proc.killed == 1
    with open(os.path.join(bot.app.config.data_dir, "security_audit.jsonl"), encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if '"proc_stop"' in line]
    assert [r["code"] for r in rows] == ["not_here", "confirm", "", "gone"]
    assert all("demo-server" not in json.dumps(r) for r in rows)


def test_stop_is_owner_only_and_needs_csrf(make_bot, ledger):
    token, proc = ledger("mcp", "demo-server", 4242)
    bot = make_bot(raw={"mode": "server"})
    bot.say(OWNER_ID, f"/user_role {OTHER_ID} member")
    bot.say(OTHER_ID, "/start")
    c = Client(ui_of(bot))
    c.login(OTHER_ID)
    assert c.get("/api/settings/procs")[0] == 403
    assert c.post(f"/api/settings/procs/{token}/stop", {"confirm": True})[0] == 403
    o = Client(ui_of(bot))
    o.login(OWNER_ID)
    status, _h, _b = o.raw("POST", f"/api/settings/procs/{token}/stop", json.dumps({"confirm": True}).encode(),
                           headers={"X-SYNOX-CSRF": "nope"})
    assert status == 403 and proc.killed == 0


def test_stop_asks_for_unlock_when_the_owner_turned_it_on(make_bot, ledger):
    """/api/settings/ 底下：開了「危險的動作也要先解鎖」＝先過 stepup.gate（server.api 統一做）。"""
    from synox.guard.stepup import sensitive_action
    assert sensitive_action("POST", "/api/settings/procs/1/stop")
    assert sensitive_action("GET", "/api/settings/procs") is None


# ── 畫面 ─────────────────────────────────────────────────────────────

def test_waiting_js_with_fake_fetch():
    node = shutil.which("node")
    if not node:
        pytest.skip("這台沒有 node：tests/js/test_waiting.js 沒跑")
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP")}
    proc = subprocess.run([node, os.path.join(ROOT, "tests", "js", "test_waiting.js")], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_waiting_js_is_inlined_and_mounted():
    from synox.web import server as web_server
    html = web_server.app_html("n0nce")
    assert "SynoxWaiting = api" in html and html.index("SynoxWaiting = api") < html.index("SynoxControl = api")
    static = os.path.join(ROOT, "src", "synox", "web", "static")
    with open(os.path.join(static, "control.js"), encoding="utf-8") as f:
        control = f.read()
    assert "SynoxWaiting.open(ui.dom.waiting, ui.dom.procs" in control and "SynoxWaiting.leave()" in control
    with open(os.path.join(static, "waiting.js"), encoding="utf-8") as f:
        source = f.read()
    assert "innerHTML" not in source and "insertAdjacentHTML" not in source
