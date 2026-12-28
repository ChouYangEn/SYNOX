"""登入時常駐的網頁卡（web/autostart_api.py）與精靈／Setup.bat 的「開機自動啟動」勾選（autostart.enable_from_setup；ADR 0070）。

全部用假的：假的工作排程器（conftest.FakeScheduler；預設的那個一建立就讓測試失敗）、假的身分、假的資料夾權限、
假的監工 pid、假的計時器。「啟動」資料夾是 conftest 換好的暫存資料夾。不會建立任何真的排程工作、不會停或開任何程序。
"""

import json
import os

import pytest

from isdtelekit.users.roles import BasicRoles

from synox import autostart, osident, supervise
from synox.web import autostart_api

from conftest import OTHER_ID, FakeScheduler
from test_web import Client, ui_of
from test_web_restart import FakeTimer, fake_restarter

ME = "S-1-5-21-1000-2000-3000-1001"
AUTH_USERS = "S-1-5-11"
OK_IDENT = osident.Ident(elevated=False, sid=ME, session=1, uac=True)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8-sig") as f:
        return f.read()


class FakeAcl:
    """{normcase(abspath): (擁有者, [(型別, 旗標, 遮罩, SID)])}；沒列的＝只有我。"""

    def __init__(self, table=None):
        self.table = table or {}

    def acl(self, path):
        return self.table.get(os.path.normcase(os.path.abspath(path)), (ME, [(0, 0, 0x1F01FF, ME)]))


def _synox_tree(tmp_path):
    root = tmp_path / "SYNOX"
    (root / ".venv" / "Scripts").mkdir(parents=True)
    (root / ".venv" / "Scripts" / "pythonw.exe").write_bytes(b"")
    (root / "data").mkdir()
    return str(root), str(root / "data")


def _legacy(folder):
    from synox.wizard import shortcuts
    path = os.path.join(folder, shortcuts.STARTUP_NAME + ".cmd")
    with open(path, "w", encoding="ascii") as f:
        f.write("@echo off\r\n")
    return path


@pytest.fixture
def startup():
    from synox.wizard import shortcuts
    return shortcuts.startup_dir()                  # conftest：暫存資料夾


# ── 精靈／Setup.bat：同一套檢查，舊的「啟動」資料夾收掉 ─────────────────────

def test_setup_enable_creates_the_task_and_retires_the_startup_shortcut(tmp_path, monkeypatch, startup):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    old = _legacy(startup)
    sch = FakeScheduler()
    ok, lines = autostart.enable_from_setup(root, data, scheduler=sch, ident=OK_IDENT, acl_api=FakeAcl())
    assert ok and list(sch.tasks) == [autostart.task_name(root)]
    assert not os.path.exists(old) and not autostart.legacy_present()
    assert any("已經設好" in x for x in lines)
    info = autostart.parse_task(sch.tasks[autostart.task_name(root)])
    assert info["runlevel"] == "LeastPrivilege" and info["logon"] == "InteractiveToken"


def test_setup_enable_refuses_when_another_account_can_write_and_says_start_by_hand(tmp_path, monkeypatch, startup):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    old = _legacy(startup)
    bad = FakeAcl({os.path.normcase(os.path.abspath(root)): (ME, [(0, 0, 0x1301BF, AUTH_USERS)])})
    sch = FakeScheduler()
    ok, lines = autostart.enable_from_setup(root, data, scheduler=sch, ident=OK_IDENT, acl_api=bad)
    assert not ok and sch.tasks == {} and "create" not in sch.calls
    text = "\n".join(lines)
    assert "Authenticated Users" in text and "搬到你自己的使用者資料夾" in text
    assert "桌面的 SYNOX 捷徑手動開" in text and autostart.ON_COMMAND in text
    assert not os.path.exists(old)                  # 舊做法退休：檢查不過也不留一條沒檢查過的路


@pytest.mark.parametrize("ident, word", [
    (osident.Ident(True, ME, 1, True), "系統管理員"),
    (osident.Ident(False, osident.SYSTEM, 0, True), "系統帳號"),
    (osident.Ident(False, ME, 0, True), "背景工作階段"),
    (osident.Ident(None, "", None, None), "看不出"),
])
def test_setup_enable_keeps_every_identity_check(tmp_path, monkeypatch, ident, word):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    sch = FakeScheduler()
    ok, lines = autostart.enable_from_setup(root, data, scheduler=sch, ident=ident, acl_api=FakeAcl())
    assert not ok and sch.tasks == {} and word in lines[0]


def test_setup_enable_scheduler_error_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)

    class Broken(FakeScheduler):
        def create(self, name, xml_text):
            raise autostart.SchedulerError("access denied")
    ok, lines = autostart.enable_from_setup(root, data, scheduler=Broken(), ident=OK_IDENT, acl_api=FakeAcl())
    assert not ok and "access denied" in lines[0]


def test_setup_disable_removes_task_and_startup_shortcut(tmp_path, monkeypatch, startup):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, _data = _synox_tree(tmp_path)
    old = _legacy(startup)
    sch = FakeScheduler({autostart.task_name(root): autostart.task_xml(root, ME)})
    lines = autostart.disable_from_setup(root, scheduler=sch)
    assert sch.tasks == {} and not os.path.exists(old) and any("關掉" in x for x in lines)
    assert autostart.disable_from_setup(root, scheduler=FakeScheduler(refuse=True)) == []   # 沒有工作：不刪任何東西


def test_wizard_apply_autostart_uses_the_new_way(monkeypatch):
    from synox.wizard import pages
    seen = []
    monkeypatch.setattr(autostart, "enable_from_setup", lambda root, data: seen.append(("on", root, data))
                        or (False, ["沒有開：理由", autostart.MANUAL_HINT]))
    monkeypatch.setattr(autostart, "disable_from_setup", lambda root: seen.append(("off", root)) or [])
    out = pages.apply_autostart(True, "R", "D")
    assert seen == [("on", "R", "D")] and "❌" in out[0] and "理由" in out[0] and "手動開" in out[0]
    assert pages.apply_autostart(False, "R", "D") == [] and seen[-1] == ("off", "R")
    monkeypatch.setattr(autostart, "enable_from_setup", lambda root, data: (True, ["✅"]))
    assert "✅" in pages.apply_autostart(True, "R", "D")[0]
    from synox.wizard import logic
    assert logic.data_dir_of("F", {}) == os.path.join("F", "data")
    assert logic.data_dir_of("F", {"data_dir": "d2"}) == os.path.join("F", "d2")


def test_wizard_no_longer_writes_the_startup_folder():
    pages = _read("src/synox/wizard/pages.py")
    assert "shortcuts.enable_autostart(" not in pages and "apply_autostart(auto.get()" in pages
    assert "autostart.enable_from_setup" in pages and "autostart.disable_from_setup" in pages


def test_setup_bat_text_mode_runs_autostart_on_in_the_same_console():
    from test_private_python import _function
    body = _function(_read("setup/bootstrap.ps1"), "Enable-Autostart")
    assert "'autostart', 'on'" in body and "-NoNewWindow" in body and "-Wait" in body
    assert "enable_autostart" not in body and "Tr 'autostart_failed'" in body and "Tr 'autostart_on'" in body


def test_exe_installer_no_longer_drops_a_startup_shortcut():
    iss = _read("setup/installer/synox.iss")
    assert "{userstartup}" not in iss
    assert 'Name: "autostart"; Description: "{cm:TaskAutostart}"' in iss      # 仍是精靈完成頁那一格的預設


# ── 網頁卡：只有擁有者；看狀態誰都（擁有者）可以，停止／重開只收這台電腦上的 ─────────

@pytest.fixture
def owner_card(make_bot, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    monkeypatch.setattr(autostart_api, "_probe", lambda: OK_IDENT)
    monkeypatch.setattr(autostart_api, "_acl_api", lambda: FakeAcl())
    monkeypatch.setattr(supervise, "tray_available", lambda: False)
    bot = make_bot()
    ui = ui_of(bot)
    c = Client(ui)
    c.login(bot.app.config.owner_id)
    return bot, ui, c


def _supervisor(monkeypatch, pid=4242):
    monkeypatch.setattr(supervise, "supervisor_pid", lambda data_dir, alive=None: pid)


def test_members_cannot_see_the_card(make_bot):
    bot = make_bot(raw={"mode": "server"})
    ui = ui_of(bot)
    bot.make(OTHER_ID, BasicRoles.MEMBER)
    m = Client(ui)
    m.login(OTHER_ID)
    assert m.get("/api/settings/autostart")[0] == 403
    assert m.post("/api/settings/autostart", {"action": "stop", "confirm": True})[0] == 403


def test_status_shows_task_supervisor_tray_last_crash_and_folder_check(owner_card, monkeypatch):
    bot, ui, c = owner_card
    data = bot.app.config.data_dir
    root = os.path.abspath(ui.config.root)
    sch = FakeScheduler({autostart.task_name(root): autostart.task_xml(root, ME)})
    monkeypatch.setattr(autostart, "default_scheduler", lambda: sch)
    _supervisor(monkeypatch)
    supervise.save_state(data, {"restarts": [1_700_000_000.0, 1_700_000_500.0], "last": "crash", "at": 1.0})
    status, d = c.get("/api/settings/autostart")
    assert status == 200
    assert d["supported"] and d["registered"] and d["supervisor"] and not d["tray"] and not d["tray_installed"]
    assert d["last"] == "crash" and "當掉" in d["last_text"] and d["last_crash_at"] == 1_700_000_500.0
    assert d["identity_ok"] and d["folder_checked"] and d["folder_ok"] and d["folder_problems"] == []
    assert d["local"] and d["can_stop"] and d["not_here"] == ""
    assert d["on_command"] == autostart.ON_COMMAND and "autostart off" in d["off_text"]
    assert "create" not in sch.calls and "delete" not in sch.calls and "run" not in sch.calls   # 只看


def test_status_lists_folder_problems_without_local_paths_or_sids(owner_card, monkeypatch):
    bot, ui, c = owner_card
    data = bot.app.config.data_dir
    flagged = {os.path.normcase(os.path.abspath(data)): (ME, [(0, 0, 0x1301BF, AUTH_USERS)])}
    monkeypatch.setattr(autostart_api, "_acl_api", lambda: FakeAcl(flagged))
    status, _h, body = c.raw("GET", "/api/settings/autostart")
    d = json.loads(body)
    assert status == 200 and not d["folder_ok"] and not d["can_enable_here"]
    assert d["folder_problems"][0]["who"] == ["Authenticated Users（所有登入的帳號）"]
    assert "搬到你自己的使用者資料夾" in d["folder_fix"]
    text = body.decode("utf-8")
    assert ME not in text                                           # SID 不出去
    assert os.path.abspath(data) not in text and os.path.abspath(data).replace("\\", "\\\\") not in text


def test_elevated_synox_is_shown_and_cannot_be_enabled(owner_card, monkeypatch):
    _bot, _ui, c = owner_card
    monkeypatch.setattr(autostart_api, "_probe", lambda: osident.Ident(True, ME, 1, True))
    d = c.get("/api/settings/autostart")[1]
    assert not d["identity_ok"] and "系統管理員" in d["identity_problem"] and not d["can_enable_here"]


def test_legacy_startup_shortcut_is_pointed_out(owner_card, startup):
    _bot, _ui, c = owner_card
    _legacy(startup)
    d = c.get("/api/settings/autostart")[1]
    assert d["legacy"] and "舊的「開機自動啟動」" in d["legacy_text"]


def test_the_web_can_never_turn_autostart_on(owner_card, monkeypatch):
    _bot, ui, c = owner_card
    sch = FakeScheduler()
    monkeypatch.setattr(autostart, "default_scheduler", lambda: sch)
    for action in ("on", "enable", "off", "", None):
        assert c.post("/api/settings/autostart", {"action": action, "confirm": True})[0] == 400
    assert sch.tasks == {} and "create" not in sch.calls and "delete" not in sch.calls
    page = _read("src/synox/web/static/app.html")
    assert 'askAutostart("stop")' in page and 'askAutostart("restart")' in page and 'askAutostart("on")' not in page


def test_stop_writes_the_mark_then_stops_after_the_reply(owner_card, monkeypatch):
    bot, ui, c = owner_card
    calls = fake_restarter(ui, mode="supervisor")
    _supervisor(monkeypatch)
    data = bot.app.config.data_dir
    assert c.post("/api/settings/autostart", {"action": "stop"})[0] == 400           # 要確認
    status, out = c.post("/api/settings/autostart", {"action": "stop", "confirm": True})
    assert status == 202 and out["ok"]
    assert supervise.mark_time(data, supervise.STOP_MARK) is not None
    assert calls["stop"] == 0                                                         # 回應送出去之前不關
    timer, = FakeTimer.made
    assert timer.started and timer.daemon
    timer.fn()
    assert calls["stop"] == 1 and calls["spawn"] == []
    assert c.post("/api/settings/autostart", {"action": "stop", "confirm": True})[0] == 409   # 已經在停
    rows = [json.loads(x) for x in open(os.path.join(data, "security_audit.jsonl"), encoding="utf-8")]
    row = [r for r in rows if r["event"] == "autostart"][0]
    assert row["ok"] and row["code"] == "ok" and row["target"] == "stop" and row["origin"] == "web"


def test_stop_without_a_supervisor_says_use_stop_bat(owner_card, monkeypatch):
    bot, ui, c = owner_card
    calls = fake_restarter(ui, mode="launcher")
    _supervisor(monkeypatch, pid=None)
    status, out = c.post("/api/settings/autostart", {"action": "stop", "confirm": True})
    assert status == 409 and "Stop.bat" in out["error"]
    assert supervise.mark_time(bot.app.config.data_dir, supervise.STOP_MARK) is None and calls["stop"] == 0


def test_restart_goes_through_the_same_restarter(owner_card, monkeypatch):
    bot, ui, c = owner_card
    calls = fake_restarter(ui, mode="supervisor")
    status, out = c.post("/api/settings/autostart", {"action": "restart", "confirm": True})
    assert status == 202 and out["boot"] == ui.boot_id
    assert supervise.mark_time(bot.app.config.data_dir, supervise.RESTART_MARK) is not None
    assert calls["spawn"] == []                                     # 監工底下：只寫記號，不開小幫手
    assert c.post("/api/settings/autostart", {"action": "restart", "confirm": True})[0] == 409   # 同一個 busy


@pytest.mark.parametrize("how", ["peer", "proxy_header", "public_url"])
def test_phone_or_relay_can_only_look(make_bot, monkeypatch, how):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    monkeypatch.setattr(autostart_api, "_probe", lambda: OK_IDENT)
    monkeypatch.setattr(autostart_api, "_acl_api", lambda: FakeAcl())
    raw = {"web": {"public_url": "https://synox.example.com"}} if how == "public_url" else None
    bot = make_bot(raw=raw) if raw else make_bot()
    ui = ui_of(bot)
    c = Client(ui)
    c.login(bot.app.config.owner_id)
    calls = fake_restarter(ui, mode="supervisor")
    _supervisor(monkeypatch)
    extra = {"X-Forwarded-For": "203.0.113.7"} if how == "proxy_header" else {}
    peer = "203.0.113.7" if how == "peer" else "127.0.0.1"
    h = {"Host": c.host, "Cookie": c.cookie, "X-SYNOX-CSRF": c.csrf, **extra}
    status, _h, body = ui.handle("GET", "/api/settings/autostart", h, b"", peer=peer)
    d = json.loads(body)
    assert status == 200 and not d["local"] and not d["can_stop"] and not d["can_restart"] and d["not_here"]
    for action in ("stop", "restart"):
        status, _h, body = ui.handle("POST", "/api/settings/autostart", h,
                                     json.dumps({"action": action, "confirm": True}).encode(), peer=peer)
        assert status == 403 and "這台電腦" in json.loads(body)["error"]
    data = bot.app.config.data_dir
    assert supervise.mark_time(data, supervise.STOP_MARK) is None
    assert supervise.mark_time(data, supervise.RESTART_MARK) is None
    assert calls == {"spawn": [], "stop": 0}


def test_card_post_needs_csrf_and_same_origin(owner_card, monkeypatch):
    bot, ui, c = owner_card
    calls = fake_restarter(ui, mode="supervisor")
    _supervisor(monkeypatch)
    body = json.dumps({"action": "stop", "confirm": True}).encode()
    assert c.raw("POST", "/api/settings/autostart", body, headers={"X-SYNOX-CSRF": "nope"})[0] == 403
    assert c.raw("POST", "/api/settings/autostart", body, headers={"Origin": "http://evil.example"})[0] == 403
    assert supervise.mark_time(bot.app.config.data_dir, supervise.STOP_MARK) is None and calls["stop"] == 0


def test_card_actions_are_step_up_sensitive():
    from synox.guard.stepup import sensitive_action
    assert sensitive_action("POST", "/api/settings/autostart") == "停止或重新啟動常駐的 SYNOX"
    assert sensitive_action("GET", "/api/settings/autostart") is None


def test_card_is_in_the_settings_page():
    page = _read("src/synox/web/static/app.html")
    assert 'id="set-autostart"' in page and "loadAutostart()" in page
    assert '"/api/settings/autostart"' in page and "SynoxUserMenu.watch" in page
    assert "watch: watch" in _read("src/synox/web/static/usermenu.js")


# ── 鬧鐘提醒：新的登入時常駐也算「開機會自己開」───────────────────────────

@pytest.mark.skipif(os.name != "nt", reason="alarms only look at autostart on Windows")
def test_alarm_warning_counts_the_task(monkeypatch, startup):
    from synox.config import ROOT
    from synox.notify import alarms
    autostart._HERE_CACHE.clear()
    monkeypatch.setattr(autostart, "default_scheduler", lambda: FakeScheduler(refuse=True))
    assert alarms._autostart_on() is False
    autostart._HERE_CACHE.clear()
    sch = FakeScheduler({autostart.task_name(ROOT): autostart.task_xml(ROOT, ME)})
    monkeypatch.setattr(autostart, "default_scheduler", lambda: sch)
    assert alarms._autostart_on() is True
    autostart._HERE_CACHE.clear()
    monkeypatch.setattr(autostart, "default_scheduler", lambda: FakeScheduler(refuse=True))
    _legacy(startup)
    assert alarms._autostart_on() is True
    autostart._HERE_CACHE.clear()


def test_registered_here_is_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    autostart._HERE_CACHE.clear()
    root = str(tmp_path)
    sch = FakeScheduler({autostart.task_name(root): autostart.task_xml(root, ME)})
    monkeypatch.setattr(autostart, "default_scheduler", lambda: sch)
    t = [100.0]
    assert autostart.registered_here(root, clock=lambda: t[0]) is True
    n = len(sch.calls)
    sch.tasks.clear()
    assert autostart.registered_here(root, clock=lambda: t[0]) is True and len(sch.calls) == n   # 一分鐘內不再問
    t[0] += autostart.HERE_TTL + 1
    assert autostart.registered_here(root, clock=lambda: t[0]) is False
    autostart._HERE_CACHE.clear()
