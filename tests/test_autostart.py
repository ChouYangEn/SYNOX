"""登入時常駐（docs/adr/0070）：監工、記號檔、工作排程器 XML、開啟前的身分與資料夾權限檢查、托盤的邏輯、短效登入連結。

全部用假的：假的工作排程器（conftest.FakeScheduler）、假的子程序、假的時鐘、假的 Windows API。
不會建立任何真的排程工作、不會開任何程序、不會碰「啟動」資料夾以外的暫存資料夾。
"""

import json
import os
import types

import pytest

from synox import __main__ as cli
from synox import autostart, osident, supervise
from synox.tray import logic as tray
from synox.web import restart

from conftest import FakeScheduler

ME = "S-1-5-21-1000-2000-3000-1001"
OTHER = "S-1-5-21-1000-2000-3000-1002"
AUTH_USERS = "S-1-5-11"
USERS = "S-1-5-32-545"
OK_IDENT = osident.Ident(elevated=False, sid=ME, session=1, uac=True)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8-sig") as f:
        return f.read()


# ── 假的時鐘、子程序 ────────────────────────────────────────────────

class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeProc:
    """跑 runs 秒後以 code 結束；kill 之後下一次 poll 就結束。"""

    def __init__(self, clock, runs, code=1, on_tick=None):
        self.clock, self.end, self.code = clock, clock() + runs, code
        self.killed = False
        self.on_tick = on_tick
        self.pid = 999

    def poll(self):
        if self.on_tick:
            self.on_tick(self)
        if self.killed or self.clock() >= self.end:
            return -9 if self.killed else self.code
        return None


def make_sup(tmp_path, clock, procs, **kw):
    data = str(tmp_path / "data")
    os.makedirs(data, exist_ok=True)
    spawned = []

    def spawn(argv):
        spawned.append(argv)
        if not procs:
            raise AssertionError("spawned more often than the test expected")
        p = procs.pop(0)
        return p(clock) if callable(p) else p

    def kill(proc):
        proc.killed = True

    sup = supervise.Supervisor(str(tmp_path), data, spawn=spawn, kill=kill, clock=clock, sleep=clock.sleep,
                               alive=lambda pid, created: False, python="py", claim=lambda p: None,
                               release=lambda p: None, out=lambda s: None, **kw)
    return sup, data, spawned


# ── 1. 正常停止的記號：監工看到就不重開 ────────────────────────────────

def test_stop_mark_written_after_start_means_no_restart(tmp_path):
    clock = Clock()
    data = str(tmp_path / "data")

    def tick(proc):
        if clock() >= 1_000_010 and not os.path.exists(os.path.join(data, supervise.STOP_MARK)):
            supervise.write_mark(data, supervise.STOP_MARK, "stop", clock)       # synox stop 寫記號 → 停本體
            proc.end = clock()
    sup, data, spawned = make_sup(tmp_path, clock, [lambda c: FakeProc(c, 3600, code=1, on_tick=tick)])
    assert sup.run() == 0
    assert len(spawned) == 1                                   # 沒有重開
    assert supervise.read_state(data)["last"] == "stop"


def test_crash_without_mark_restarts_with_backoff_then_gives_up(tmp_path):
    clock = Clock()
    procs = [lambda c: FakeProc(c, 1, code=1) for _ in range(supervise.MAX_PER_HOUR + 1)]
    sup, data, spawned = make_sup(tmp_path, clock, procs)
    assert sup.run() == 1                                      # 一小時太多次：放棄
    assert len(spawned) == supervise.MAX_PER_HOUR + 1
    st = supervise.read_state(data)
    assert st["gave_up"] is True and st["schema_version"] == supervise.STATE.current
    with open(os.path.join(data, "security_audit.jsonl"), encoding="utf-8") as f:
        rows = [json.loads(x) for x in f]
    assert {r["code"] for r in rows} == {"crash", "gave_up"}
    assert all(r["origin"] == "supervise" for r in rows)


def test_backoff_grows(tmp_path):
    clock = Clock()
    starts = []
    procs = [lambda c: starts.append(c()) or FakeProc(c, 1, code=1) for _ in range(4)]
    sup, data, spawned = make_sup(tmp_path, clock, procs)
    procs.append(lambda c: (supervise.write_mark(data, supervise.STOP_MARK, "stop", c), FakeProc(c, 0, 1))[1])
    sup.run()
    gaps = [round(b - a) for a, b in zip(starts, starts[1:])]
    assert gaps[0] >= supervise.BACKOFF[0] and gaps[1] >= supervise.BACKOFF[1] and gaps[2] >= supervise.BACKOFF[2]


def test_visible_window_closed_by_user_means_stop_not_crash(tmp_path):
    clock = Clock()
    sup, data, spawned = make_sup(tmp_path, clock, [lambda c: FakeProc(c, 5, code=0xC000013A)], visible=True)
    assert sup.run() == 0 and len(spawned) == 1               # 關掉 SYNOX 視窗＝停止（跟 Start.bat 一樣）
    clock2 = Clock()
    hidden, data2, spawned2 = make_sup(tmp_path / "b", clock2, [lambda c: FakeProc(c, 5, code=0xC000013A),
                                                                  lambda c: (supervise.write_mark(
                                                                      str(tmp_path / "b" / "data"), supervise.STOP_MARK,
                                                                      "stop", c), FakeProc(c, 0, 0))[1]])
    hidden.run()
    assert len(spawned2) == 2                                  # 沒有視窗（有托盤）時同一個結束碼＝當掉、重開


def test_spawn_tree_console_flag():
    import subprocess
    from synox import procs
    seen = {}
    procs.spawn_tree(["x"], popen=lambda argv, **kw: seen.update(kw), console=True)
    if os.name == "nt":
        assert seen["creationflags"] & subprocess.CREATE_NEW_CONSOLE
        assert not seen["creationflags"] & subprocess.CREATE_NO_WINDOW
    procs.spawn_tree(["x"], popen=lambda argv, **kw: seen.update(kw))
    if os.name == "nt":
        assert seen["creationflags"] & subprocess.CREATE_NO_WINDOW


def test_stale_marks_from_before_start_are_cleared(tmp_path):
    clock = Clock()
    data = str(tmp_path / "data")
    os.makedirs(data)
    supervise.write_mark(data, supervise.STOP_MARK, "stop", lambda: clock() - 500)      # 上次留下的
    supervise.write_mark(data, supervise.RESTART_MARK, "tray", lambda: clock() - 500)
    procs = [lambda c: (supervise.write_mark(data, supervise.STOP_MARK, "stop", c), FakeProc(c, 5, 0))[1]]
    sup, data, spawned = make_sup(tmp_path, clock, procs)
    assert sup.run() == 0
    assert len(spawned) == 1                                   # 舊的停止記號沒有擋住這次開機


def test_request_stop_writes_mark_before_killing(tmp_path):
    data = str(tmp_path)
    order = []
    alive_pids = {11: True, 22: True}

    def alive(pid, created):
        return alive_pids.get(int(pid), False)

    def kill(pid):
        order.append(("kill", pid, os.path.exists(os.path.join(data, supervise.STOP_MARK))))
        alive_pids[pid] = False
    with open(os.path.join(data, "host.lock"), "w") as f:
        json.dump({"pid": 11}, f)
    with open(os.path.join(data, supervise.LOCK_FILE), "w") as f:
        json.dump({"pid": 22}, f)
    clock = Clock()
    lines = supervise.request_stop(data, alive=alive, kill=kill, sleep=clock.sleep, clock=clock, wait=2)
    assert order[0] == ("kill", 11, True)                      # 記號先寫，才停本體
    assert ("kill", 22, True) in order                         # 監工沒自己結束（假的）→ 逾時直接停
    assert any("停了" in x for x in lines)
    assert not os.path.exists(os.path.join(data, supervise.UPDATE_MARK))


def test_cmd_stop_goes_through_marks_when_supervisor_runs(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"owner_id": 1, "data_dir": str(tmp_path / "data")}), encoding="utf-8")
    calls = []
    monkeypatch.setattr(supervise, "supervisor_pid", lambda d, alive=None: 22)
    rc = cli.cmd_stop(types.SimpleNamespace(config=str(cfg), for_update=False),
                      request=lambda d, **kw: calls.append(kw) or ["ok"])
    assert rc == 0 and calls == [{"by": "stop", "for_update": False}]


def test_stop_bat_update_and_uninstall_use_the_marks():
    assert "-m synox stop" in _read("Stop.bat")                               # Stop.bat → synox stop（會寫記號）
    update = _read("setup/update.ps1")
    assert "-m synox -q stop --for-update" in update
    assert "-m synox -q autostart resume" in update
    assert update.index("autostart resume") < update.index("Start.bat")       # 先問排程器，沒有才 Start.bat
    uninstall = _read("setup/uninstall.ps1")
    assert "autostart off" in uninstall and "stop --for-update" in uninstall


# ── 更新記號：監工、托盤讓位；換完檔 resume 清掉 ──────────────────────

def test_update_mark_stops_supervisor_and_blocks_start(tmp_path):
    clock = Clock()
    data = str(tmp_path / "data")
    os.makedirs(data)
    supervise.write_mark(data, supervise.UPDATE_MARK, "update", clock)
    sup, data, spawned = make_sup(tmp_path, clock, [])
    assert sup.run() == 0 and spawned == []
    clock.t += supervise.UPDATE_STALE + 1                      # 很舊的更新記號＝殘骸，不擋
    assert supervise.updating(data, clock) is False


def test_request_stop_for_update_waits_for_supervisor_and_tray(tmp_path):
    data = str(tmp_path)
    clock = Clock()
    ends = {22: 1_000_001.0, 33: 1_000_002.0}                  # 監工一秒後、托盤兩秒後自己結束

    def alive(pid, created):
        return clock() < ends.get(int(pid), 0)
    for name, pid in ((supervise.LOCK_FILE, 22), (supervise.TRAY_LOCK, 33)):
        with open(os.path.join(data, name), "w") as f:
            json.dump({"pid": pid}, f)
    killed = []
    lines = supervise.request_stop(data, for_update=True, alive=alive, kill=killed.append, sleep=clock.sleep,
                                   clock=clock, wall=clock)
    assert killed == []                                        # 自己結束了，不用砍
    assert os.path.exists(os.path.join(data, supervise.UPDATE_MARK))
    assert any("托盤" in x for x in lines) and any("監工" in x for x in lines)


def test_resume_clears_update_mark_and_runs_task(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    data = str(tmp_path / "data")
    os.makedirs(data)
    supervise.write_mark(data, supervise.UPDATE_MARK, "update")
    sch = FakeScheduler()
    assert autostart.resume(str(tmp_path), data, scheduler=sch) == 3          # 沒有工作 → Start.bat
    assert not os.path.exists(os.path.join(data, supervise.UPDATE_MARK))
    sch.tasks[autostart.task_name(str(tmp_path))] = autostart.task_xml(str(tmp_path), ME)
    assert autostart.resume(str(tmp_path), data, scheduler=sch) == 0
    assert "run:" + autostart.task_name(str(tmp_path)) in sch.calls


# ── 2. 資料夾權限：別人寫得進去就拒絕 ─────────────────────────────────

def test_analyze_flags_authenticated_users_modify():
    aces = [(0, 0x10, 0x1F01FF, osident.SYSTEM), (0, 0x10, 0x1F01FF, osident.ADMINISTRATORS),
            (0, 0x10, 0x1F01FF, ME), (0, 0x10, 0x1301BF, AUTH_USERS),          # (I)(M)
            (0, 0x10, 0x1200A9, USERS)]                                       # (I)(RX)：只能讀
    assert osident.analyze(ME, aces, ME) == [AUTH_USERS]


def test_analyze_ignores_inherit_only_and_creator_owner_and_read_only():
    aces = [(0, 0x08 | 0x02, 0x1301BF, AUTH_USERS),                            # (OI)(CI)(IO)：只給子項目
            (0, 0x0B, 0x10000000, osident.CREATOR_OWNER), (0, 0, 0x1200A9, USERS), (0, 0, 0x1F01FF, ME)]
    assert osident.analyze(ME, aces, ME) == []


def test_analyze_owner_and_null_dacl():
    assert osident.analyze(OTHER, [], ME) == [OTHER]                          # 別人是擁有者＝隨時可以改權限
    assert osident.analyze(ME, None, ME) == ["S-1-1-0"]                       # NULL DACL＝任何人


def test_analyze_append_data_counts_as_write():
    assert osident.analyze(ME, [(0, 0x02, 0x4 | 0x100000 | 0x20000, USERS)], ME) == [USERS]     # (CI)(AD)


class FakeAcl:
    def __init__(self, table):
        self.table = table

    def acl(self, path):
        return self.table.get(os.path.normcase(os.path.abspath(path)), (ME, [(0, 0, 0x1F01FF, ME)]))


def _synox_tree(tmp_path):
    root = tmp_path / "SYNOX"
    (root / ".venv" / "Scripts").mkdir(parents=True)
    (root / ".venv" / "Scripts" / "pythonw.exe").write_bytes(b"")
    (root / "data").mkdir()
    return str(root), str(root / "data")


def test_enable_refuses_when_another_account_can_write(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    bad = FakeAcl({os.path.normcase(os.path.abspath(data)): (ME, [(0, 0x10, 0x1301BF, AUTH_USERS)])})
    sch = FakeScheduler()
    with pytest.raises(autostart.Refused) as e:
        autostart.enable(root, data, scheduler=sch, ident=OK_IDENT, acl_api=bad, interactive=True,
                         confirm=lambda q: True)
    assert "Authenticated Users" in str(e.value) and "搬到你自己的使用者資料夾" in str(e.value)
    assert "create" not in sch.calls


def test_enable_refuses_when_acl_unreadable(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)

    class Broken:
        def acl(self, path):
            raise OSError(5, "denied")
    with pytest.raises(autostart.Refused):
        autostart.check_can_enable(root, data, ident=OK_IDENT, acl_api=Broken(), interactive=True)


@pytest.mark.skipif(os.name != "nt", reason="reads a real Windows ACL (read-only)")
def test_real_acl_reader_reads_a_temp_folder(tmp_path):
    owner, aces = osident._api().acl(str(tmp_path))
    assert owner.startswith("S-1-") and isinstance(aces, list)


# ── 身分：提權、系統帳號、背景工作階段、不在電腦前 → 拒絕 ─────────────────

@pytest.mark.parametrize("ident, code", [
    (osident.Ident(True, ME, 1, True), "elevated"),
    (osident.Ident(True, ME, 1, False), "elevated"),           # UAC 關掉：管理員帳號的權杖就是完整的
    (osident.Ident(False, osident.SYSTEM, 0, True), "system"),
    (osident.Ident(False, ME, 0, True), "session0"),
    (osident.Ident(None, "", None, None), "unknown"),
    (osident.Ident(False, ME, None, True), "unknown"),         # 讀不到工作階段＝不知道，不准
    (osident.Ident(False, ME, 1, True), None),
])
def test_blocked(ident, code):
    assert osident.blocked(ident) == code


# ── 提權判斷只有一份（連接的本機服務、收件夾共用；取最嚴）──────────────────────

class _FakeIdentApi:
    def __init__(self, elevated=False, sid=ME, session=1, admin=False, broken=()):
        self.v = {"elevated": elevated, "user_sid": sid, "session": session, "is_admin": admin, "uac": True}
        self.broken = set(broken)

    def __getattr__(self, name):
        if name not in ("elevated", "user_sid", "session", "is_admin", "uac"):
            raise AttributeError(name)

        def call():
            if name in self.broken:
                raise OSError(5, name)
            return self.v[name]
        return call


@pytest.mark.parametrize("kw, code", [
    ({}, ""),
    ({"elevated": True}, "admin"),
    ({"admin": True}, "admin"),                                 # IsUserAnAdmin 說是就是（兩項取嚴）
    ({"sid": osident.SYSTEM}, "service"),
    ({"session": 0}, "service"),
    ({"broken": ("elevated",)}, "unknown"),                     # 讀不到權杖＝當作提權
    ({"broken": ("user_sid",)}, "unknown"),
    ({"broken": ("session",)}, "unknown"),
    ({"broken": ("is_admin",)}, "unknown"),                     # IsUserAnAdmin 問不到也算不知道
])
def test_elevated_reason_is_strictest(monkeypatch, kw, code):
    monkeypatch.setattr(osident.os, "name", "nt")
    assert osident.elevated_reason(_FakeIdentApi(**kw)) == code


def test_elevated_reason_without_windows_api_fails_closed(monkeypatch):
    monkeypatch.setattr(osident.os, "name", "nt")
    monkeypatch.setattr(osident, "_api", lambda: None)
    assert osident.elevated_reason() == "unknown"


def test_link_and_inbox_share_the_one_probe(monkeypatch):
    from synox.notify import inbox as inboxmod
    from synox.packs import link
    monkeypatch.setattr(osident, "elevated_reason", lambda api=None: "admin")
    assert link._probe_elevated() == "admin" and inboxmod._probe_elevated() == "admin"
    assert inboxmod.elevated() == "admin"
    from synox.hub import paths as hub_paths
    assert hub_paths.is_elevated() is True
    monkeypatch.setattr(osident, "elevated_reason", lambda api=None: "")
    assert hub_paths.is_elevated() is False


def test_enable_refuses_elevated_and_non_interactive(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    sch = FakeScheduler()
    with pytest.raises(autostart.Refused, match="系統管理員"):
        autostart.enable(root, data, scheduler=sch, ident=osident.Ident(True, ME, 1, True), acl_api=FakeAcl({}),
                         interactive=True, confirm=lambda q: True)
    with pytest.raises(autostart.Refused, match="本人在這台電腦前"):
        autostart.enable(root, data, scheduler=sch, ident=OK_IDENT, acl_api=FakeAcl({}), interactive=False,
                         confirm=lambda q: True)
    assert "create" not in sch.calls


def test_enable_needs_typed_yes_then_creates_task_and_removes_legacy(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    sch = FakeScheduler()
    legacy = []
    assert autostart.enable(root, data, scheduler=sch, ident=OK_IDENT, acl_api=FakeAcl({}), interactive=True,
                            confirm=lambda q: False, legacy_off=lambda: legacy.append(1)) == []
    assert sch.tasks == {} and legacy == []
    lines = autostart.enable(root, data, scheduler=sch, ident=OK_IDENT, acl_api=FakeAcl({}), interactive=True,
                             confirm=lambda q: True, legacy_off=lambda: legacy.append(1))
    assert list(sch.tasks) == [autostart.task_name(root)] and legacy == [1]
    assert any("已經設好" in x for x in lines)


def test_cli_on_prints_refusal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    monkeypatch.setattr(cli, "_root_and_data", lambda args: (None, root, data))
    rc = cli.cmd_autostart(types.SimpleNamespace(config="", autostart_action="on"), scheduler=FakeScheduler(),
                           ident=osident.Ident(True, ME, 1, True), acl_api=FakeAcl({}), interactive=True,
                           confirm=lambda q: True)
    assert rc == 2 and "沒有開" in capsys.readouterr().out


# ── 3. 只做「登入時、最低權限」：XML 逐欄位 ───────────────────────────

def test_task_xml_is_logon_least_privilege_and_not_hidden():
    root = "C:\\Users\\someone\\Documents\\SYNOX"
    xml = autostart.task_xml(root, ME)
    info = autostart.parse_task(xml)
    assert info["logon"] == "InteractiveToken" and info["runlevel"] == "LeastPrivilege"
    assert info["hidden"] == "false"
    assert info["command"].lower().endswith("\\.venv\\scripts\\pythonw.exe")
    assert info["arguments"] == "-m synox supervise" and info["workdir"] == root
    for must in ("<LogonTrigger>", f"<UserId>{ME}</UserId>", "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>",
                 "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>",
                 "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>",
                 "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>"):
        assert must in xml
    for never in ("HighestAvailable", "S4U", "Password", "BootTrigger", "<Hidden>true"):
        assert never not in xml                                # A2（S4U＋開機）與服務都不做
    assert autostart.points_here(info, root) and not autostart.points_here(info, "C:\\Other\\SYNOX")


def test_task_xml_rejects_non_sid_user():
    with pytest.raises(ValueError):
        autostart.task_xml("C:\\SYNOX", "someone")


def test_task_name_is_per_folder():
    a, b = autostart.task_name("C:\\A\\SYNOX"), autostart.task_name("C:\\B\\SYNOX")
    assert a != b and a.startswith("SYNOX (") and len(a) == len("SYNOX (12345678)")


def test_schtasks_wrapper_builds_expected_commands():
    seen = []

    class Out:
        def __init__(self, rc=0, out=b""):
            self.returncode, self.stdout, self.stderr = rc, out, b""

    def run(argv, **kw):
        seen.append(argv)
        if argv[1] == "/Query" and "/FO" in argv:
            return Out(0, b'"\\SYNOX (0123abcd)","N/A","Ready"\r\n"\\Other task","N/A","Ready"\r\n')
        return Out()
    sch = autostart.SchtasksScheduler(run=run)
    sch.create("SYNOX (0123abcd)", autostart.task_xml("C:\\SYNOX", ME))
    assert seen[0][:4] == ["schtasks", "/Create", "/TN", "SYNOX (0123abcd)"] and "/XML" in seen[0]
    assert "/RU" not in seen[0] and "/RP" not in seen[0]       # 不存密碼、不指定別人
    assert sch.names() == ["SYNOX (0123abcd)"]


# ── 一台一份：install-here／autostart on 刪掉別份的工作 ──────────────────

def test_remove_foreign_deletes_tasks_of_other_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    here, other = "C:\\Users\\x\\SYNOX", "D:\\Old\\SYNOX"
    sch = FakeScheduler({autostart.task_name(here): autostart.task_xml(here, ME),
                         autostart.task_name(other): autostart.task_xml(other, ME)})
    lines = autostart.remove_foreign(here, sch)
    assert list(sch.tasks) == [autostart.task_name(here)]
    assert any(other in x for x in lines)


@pytest.mark.skipif(os.name != "nt", reason="install-here relinks only on Windows")
def test_install_here_relink_removes_foreign_task(tmp_path, monkeypatch):
    from synox import instances
    from synox.wizard import shortcuts
    monkeypatch.setattr(shortcuts, "desktop_dir", lambda: str(tmp_path / "desk"))
    monkeypatch.setattr(shortcuts, "synoxpack_status", lambda root: [])
    other = "D:\\Old\\SYNOX"
    sch = FakeScheduler({autostart.task_name(other): autostart.task_xml(other, ME)})
    monkeypatch.setattr(autostart, "default_scheduler", lambda: sch)
    done = instances.relink(str(tmp_path))
    assert sch.tasks == {} and any("別份" in x for x in done)


# ── 5. 托盤的短效連結（建構子 ttl；登入那一刻檢查）────────────────────

def test_tray_link_lives_fifteen_minutes_and_only_the_tray_gets_the_exception(tmp_path):
    """擁有者 2026-12-29 決定：托盤的連結 15 分鐘（原本 2 分鐘）。只有 tray=True 能到 15 分鐘，其他照舊最多 10 分鐘。"""
    import time
    from synox.web import issue_owner_link, tokens
    config = types.SimpleNamespace(data_dir=str(tmp_path), owner_id=7, web={"port": 8830})
    now = [time.time()]
    assert tray.LINK_TTL == tokens.TRAY_TOKEN_TTL == 15 * 60
    link = issue_owner_link(config, ttl=tray.LINK_TTL, tray=True)
    token = link.split("t=", 1)[1]
    with open(os.path.join(str(tmp_path), "web_tokens.json"), encoding="utf-8") as f:
        stored = json.load(f)
    assert [898 <= v["expires"] - now[0] <= 902 for v in stored.values()] == [True]
    server_side = tokens.LoginTokens(os.path.join(str(tmp_path), "web_tokens.json"), clock=lambda: now[0])
    assert server_side.peek(token) == 7                        # SYNOX 的預設（10 分鐘）那一份也照逐筆的效期
    now[0] += 14 * 60
    assert server_side.peek(token) == 7                        # 14 分鐘：還能用（比聊天的 10 分鐘長，是擁有者給的例外）
    now[0] += 60 + 2
    assert server_side.redeem(token) is None                   # 過了 15 分鐘：按「登入」時已過期
    tray_long = issue_owner_link(config, ttl=10 * tokens.TRAY_TOKEN_TTL, tray=True)   # 托盤也拉不過 15 分鐘
    with open(os.path.join(str(tmp_path), "web_tokens.json"), encoding="utf-8") as f:
        stored = json.load(f)
    life = stored[tokens.digest(tray_long.split("t=", 1)[1])]["expires"] - time.time()
    assert tokens.TRAY_TOKEN_TTL - 5 <= life <= tokens.TRAY_TOKEN_TTL
    not_tray = issue_owner_link(config, ttl=tray.LINK_TTL)                  # 不是托盤：15 分鐘也夾回 10 分鐘
    with open(os.path.join(str(tmp_path), "web_tokens.json"), encoding="utf-8") as f:
        stored = json.load(f)
    life = stored[tokens.digest(not_tray.split("t=", 1)[1])]["expires"] - time.time()
    assert tokens.TOKEN_TTL - 5 <= life <= tokens.TOKEN_TTL
    long_link = issue_owner_link(config, ttl=10 * tokens.TOKEN_TTL)          # 更長的一律當預設
    with open(os.path.join(str(tmp_path), "web_tokens.json"), encoding="utf-8") as f:
        stored = json.load(f)
    life = stored[tokens.digest(long_link.split("t=", 1)[1])]["expires"] - time.time()
    assert tokens.TOKEN_TTL - 5 <= life <= tokens.TOKEN_TTL
    with pytest.raises(ValueError):
        issue_owner_link(config, ttl=0)


def test_login_bad_text_states_both_lifetimes():
    from synox.web import server
    assert "7 天" not in server.LOGIN_BAD                       # ADR 0074：聊天與捷徑的連結 10 分鐘
    assert "10 分鐘" in server.LOGIN_BAD and "15 分鐘" in server.LOGIN_BAD


# ── 6. 托盤叫監工：記號檔，不開埠 ─────────────────────────────────────

def _ctx(snap, calls, data):
    return tray.Ctx(snap=snap, issue_link=lambda ttl: calls.append(("link", ttl)) or "http://127.0.0.1:1/login?t=x",
                    open_url=lambda u: calls.append(("open", u)),
                    request_stop=lambda: calls.append(("stop",)) or ["🛑 SYNOX 停了"],
                    start_supervisor=lambda: calls.append(("start",)),
                    write_restart=lambda: supervise.write_mark(data, supervise.RESTART_MARK, "tray"),
                    open_path=lambda p: calls.append(("path", p)), logs_dir="L", help_path="H")


def test_tray_restart_writes_mark_and_supervisor_restarts_without_counting_a_crash(tmp_path):
    clock = Clock()
    data = str(tmp_path / "data")
    os.makedirs(data)
    calls = []
    snap = tray.snapshot({"supervisor": 22, "running": 11}, lambda: "ours")

    def tick(proc):
        if clock() >= 1_000_005 and not proc.__dict__.get("asked"):
            proc.asked = True
            supervise.write_mark(data, supervise.RESTART_MARK, "tray", clock)    # 托盤按「重新啟動」
    stop_second = lambda c: (supervise.write_mark(data, supervise.STOP_MARK, "stop", c), FakeProc(c, 0, 0))[1]
    sup, data, spawned = make_sup(tmp_path, clock, [lambda c: FakeProc(c, 3600, 1, on_tick=tick), stop_second])
    assert tray.run_action("restart", _ctx(snap, calls, data)) == "重新啟動中…"
    supervise.clear_mark(data, supervise.RESTART_MARK)          # （上面是單獨驗 run_action 寫記號；下面從監工的角度重來）
    assert sup.run() == 0
    assert len(spawned) == 2                                   # 被監工停掉、馬上再開
    assert supervise.read_state(data).get("restarts", []) == []                 # 不算當掉


def test_tray_actions(tmp_path):
    calls = []
    data = str(tmp_path)
    running = tray.snapshot({"supervisor": 22, "running": 11}, lambda: "ours")
    assert running.state == "running"
    tray.run_action("open_web", _ctx(running, calls, data))
    assert calls[:2] == [("link", 900), ("open", "http://127.0.0.1:1/login?t=x")]
    stopped = tray.snapshot({}, lambda: "free")
    assert stopped.state == "stopped"
    calls.clear()
    assert "還沒好" in tray.run_action("open_web", _ctx(stopped, calls, data)) and calls == []
    tray.run_action("start", _ctx(stopped, calls, data))
    tray.run_action("stop", _ctx(running, calls, data))
    assert ("start",) in calls and ("stop",) in calls
    calls.clear()
    manual = tray.snapshot({"running": 11}, lambda: "ours")    # Start.bat 開的（沒有監工）：停掉、改由監工開
    tray.run_action("restart", _ctx(manual, calls, data))
    assert calls == [("stop",), ("start",)]


def test_tray_menu_has_no_exit_and_enables_by_state():
    items = tray.menu_model(tray.snapshot({}, lambda: "free"))
    ids = [i.id for i in items]
    assert "exit" not in ids and "quit" not in ids
    on = {i.id: i.enabled for i in items}
    assert on["start"] and not on["stop"] and not on["open_web"]
    on = {i.id: i.enabled for i in tray.menu_model(tray.snapshot({"supervisor": 1, "running": 2}, lambda: "ours"))}
    assert on["open_web"] and on["stop"] and on["restart"] and not on["start"]
    upd = tray.snapshot({"updating": True, "supervisor": 1}, lambda: "ours")
    assert upd.state == "unsure" and not any(i.enabled for i in tray.menu_model(upd) if i.id in ("start", "stop"))
    assert tray.snapshot({"gave_up": True}, lambda: "free").state == "unsure"
    assert tray.snapshot({"running": 2}, lambda: "other").state == "unsure"


def test_tray_without_pystray_explains_how_to_install(monkeypatch, capsys):
    import builtins
    from synox.tray import app
    real = builtins.__import__

    def no_pystray(name, *a, **kw):
        if name == "pystray":
            raise ImportError("no pystray")
        return real(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", no_pystray)
    assert app.main() == 3
    assert "deps sync --add tray" in capsys.readouterr().out


def test_tray_is_an_optional_extra():
    text = _read("pyproject.toml")
    assert 'tray = ["pystray==0.19.5"' in text


def test_supervisor_only_starts_tray_when_installed(tmp_path):
    started = []
    assert supervise.start_tray_detached(str(tmp_path), str(tmp_path), available=lambda: False,
                                         popen=lambda *a, **k: started.append(a)) is False
    assert supervise.start_tray_detached(str(tmp_path), str(tmp_path), available=lambda: True,
                                         popen=lambda *a, **k: started.append(a[0]), alive=lambda p, c: False)
    assert started and started[0][-1] == "tray"


# ── 網頁「🔄 重新啟動」在監工底下：寫記號、不開小幫手 ─────────────────

def test_web_restart_under_supervisor_writes_mark(tmp_path):
    assert restart.start_mode({"SYNOX_LAUNCHER": "supervisor"}, "nt") == "supervisor"
    assert restart.start_mode({"SYNOX_LAUNCHER": "supervisor"}, "posix") == "manual"
    spawned, stopped = [], []

    class Timer:
        def __init__(self, delay, fn):
            self.fn, self.daemon = fn, False

        def start(self):
            self.fn()
    r = restart.Restarter(str(tmp_path), "C:\\SYNOX", stop=lambda: stopped.append(1),
                          spawn=lambda argv, cwd: spawned.append(argv), mode="supervisor", timer=Timer)
    assert r.status([])["can"] is True
    code, out, why = r.request()
    assert code == 202 and why == "ok"
    assert spawned == [] and stopped == [1]
    assert supervise.mark_time(str(tmp_path), supervise.RESTART_MARK) is not None


# ── 資料版本（ADR 0044）────────────────────────────────────────────

def test_supervise_state_versions(tmp_path):
    data = str(tmp_path)
    assert supervise.STATE.gaps() == []
    with open(os.path.join(data, supervise.STATE_FILE), "w", encoding="utf-8") as f:
        json.dump({"last": "crash"}, f)                        # 0 版（沒有版本號）
    st = supervise.read_state(data)
    assert st["schema_version"] == 1 and st["restarts"] == []
    with open(os.path.join(data, supervise.STATE_FILE), "w", encoding="utf-8") as f:
        json.dump({"schema_version": 99, "last": "x"}, f)      # 比較新的版本寫的：不讀、不寫
    st = supervise.read_state(data)
    assert st.get("_frozen") is True
    supervise.save_state(data, st)
    with open(os.path.join(data, supervise.STATE_FILE), encoding="utf-8") as f:
        assert json.load(f)["schema_version"] == 99


def test_autostart_status_cli_reads_fake_scheduler(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root = str(tmp_path)
    monkeypatch.setattr(cli, "_root_and_data", lambda args: (None, root, str(tmp_path / "data")))
    sch = FakeScheduler({autostart.task_name(root): autostart.task_xml(root, ME)})
    assert cli.cmd_autostart(types.SimpleNamespace(config="", autostart_action="status"), scheduler=sch,
                             ident=OK_IDENT) == 0
    out = capsys.readouterr().out
    assert "開著" in out and "一般權限" in out and ME not in out                # SID 不印出來


def test_autostart_off(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root = str(tmp_path)
    sch = FakeScheduler({autostart.task_name(root): autostart.task_xml(root, ME)})
    assert any("關掉" in x for x in autostart.disable(root, scheduler=sch))
    assert sch.tasks == {}
    assert any("沒有設" in x for x in autostart.disable(root, scheduler=sch))


def test_adr_0070_records_review_corrections():
    text = _read("docs/adr/0070-autostart-supervisor-tray.md")
    for must in ("A2", "S4U", "待實測", "v2.15.0", "v11.2", "supervise.stop", "supervise.restart", "120",
                 "LeastPrivilege", "不開埠"):
        assert must in text, must


# ── 7. 更新時把舊的「啟動」資料夾捷徑換成登入時常駐（擁有者 2026-12-29 決定；ADR 0070「擁有者的調整」A2）──
# 全部假的：假的排程器、暫存的「啟動」資料夾、假的身分與權限、假的 .lnk 讀取。這台電腦上不建任何排程工作。

def _legacy_cmd(startup, root, *, mark=True):
    from synox.wizard import shortcuts
    os.makedirs(startup, exist_ok=True)
    text = shortcuts.startup_cmd_text(root)
    if not mark:
        text = text.replace(autostart.LEGACY_MARK, "rem something else")
    path = os.path.join(startup, shortcuts.STARTUP_NAME + ".cmd")
    with open(path, "wb") as f:
        f.write(text.encode("ascii"))
    return path


def _migrate(root, data, startup, sch, **kw):
    kw.setdefault("ident", OK_IDENT)
    kw.setdefault("acl_api", FakeAcl({}))
    kw.setdefault("lnk_folder", lambda _p: "")
    return autostart.migrate_legacy(root, data, scheduler=sch, folder=startup, now="2026-12-29T20:00:00", **kw)


def test_migrate_replaces_our_legacy_shortcut_with_a_least_privilege_logon_task(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    startup = str(tmp_path / "Startup")
    cmd = _legacy_cmd(startup, root)
    sch = FakeScheduler()
    lines = _migrate(root, data, startup, sch)
    assert not os.path.exists(cmd)                                          # 舊的收掉了
    xml = sch.tasks[autostart.task_name(root)]
    info = autostart.parse_task(xml)
    assert info["runlevel"] == "LeastPrivilege" and info["logon"] == "InteractiveToken" and info["hidden"] == "false"
    assert xml == autostart.task_xml(root, ME)                              # 跟 autostart on 建的一模一樣（本人 SID）
    assert any("換成了新的「登入時常駐」" in x for x in lines)
    note = json.load(open(os.path.join(data, autostart.MIGRATED_NOTE), encoding="utf-8"))
    assert note["v"] == 1 and note["outcome"] == "done"
    sent = []
    app = types.SimpleNamespace(extras={}, notify_owner=lambda text: sent.append(text))
    autostart.announce_migrated(app, data)
    autostart.announce_migrated(app, data)                                  # 只說一次
    assert len(sent) == 1 and "登入時常駐" in sent[0]
    assert not os.path.exists(os.path.join(data, autostart.MIGRATED_NOTE))


def test_migrate_does_nothing_without_our_legacy_shortcut(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    startup = str(tmp_path / "Startup")
    sch = FakeScheduler()
    assert _migrate(root, data, startup, sch) == [] and sch.calls == []     # 沒有舊捷徑
    _legacy_cmd(startup, str(tmp_path / "other" / "SYNOX"))                 # 指著別份（install-here 的 relink 會先改指）
    assert _migrate(root, data, startup, sch) == [] and sch.calls == []
    cmd = _legacy_cmd(startup, root, mark=False)                            # 同名但不是 SYNOX 寫的
    assert _migrate(root, data, startup, sch) == [] and sch.calls == [] and os.path.exists(cmd)
    assert not os.path.exists(os.path.join(data, autostart.MIGRATED_NOTE))


def test_migrate_recognizes_our_lnk_shortcut(tmp_path, monkeypatch):
    from synox.wizard import shortcuts
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    startup = tmp_path / "Startup"
    startup.mkdir()
    lnk = startup / (shortcuts.STARTUP_NAME + ".lnk")
    lnk.write_bytes(b"not a real shortcut")
    sch = FakeScheduler()
    _migrate(root, data, str(startup), sch, lnk_folder=lambda p: root if p == str(lnk) else "")
    assert autostart.task_name(root) in sch.tasks and not lnk.exists()


def test_migrate_leaves_boot_service_mode_alone(tmp_path, monkeypatch):
    from synox import service
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    monkeypatch.setattr(service, "service_state", lambda root, control=None: "running")
    root, data = _synox_tree(tmp_path)
    startup = str(tmp_path / "Startup")
    cmd = _legacy_cmd(startup, root)
    sch = FakeScheduler()
    assert _migrate(root, data, startup, sch) == [] and sch.calls == [] and os.path.exists(cmd)


@pytest.mark.parametrize("why", ["admin", "acl", "scheduler", "readback", "legacy_stuck"])
def test_migrate_failure_keeps_the_old_shortcut(tmp_path, monkeypatch, why):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    startup = str(tmp_path / "Startup")
    cmd = _legacy_cmd(startup, root)
    sch = FakeScheduler()
    kw = {}
    if why == "admin":
        kw["ident"] = osident.Ident(True, ME, 1, True)                     # 拿著系統管理員權杖：不建
    elif why == "acl":
        kw["acl_api"] = FakeAcl({os.path.normcase(os.path.abspath(data)): (ME, [(0, 0x10, 0x1301BF, AUTH_USERS)])})
    elif why == "scheduler":
        def boom(name, xml):
            raise autostart.SchedulerError("access denied")
        sch.create = boom
    elif why == "readback":
        real = sch.create
        sch.create = lambda name, xml: real(name, xml.replace("LeastPrivilege", "HighestAvailable"))
    elif why == "legacy_stuck":
        kw["legacy_off"] = lambda: None                                     # 舊捷徑刪不掉
    lines = _migrate(root, data, startup, sch, **kw)
    assert os.path.exists(cmd)                                              # 舊的一定還在：不會變成沒有自動啟動
    assert sch.tasks == {}                                                  # 沒有留下新的（不會兩個一起開）
    assert len(lines) == 1 and "沒有換成" in lines[0] and "舊的捷徑留著" in lines[0]
    note = json.load(open(os.path.join(data, autostart.MIGRATED_NOTE), encoding="utf-8"))
    assert note["outcome"] == "kept"


def test_migrate_when_the_new_task_already_exists_only_retires_the_old_shortcut(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    root, data = _synox_tree(tmp_path)
    startup = str(tmp_path / "Startup")
    cmd = _legacy_cmd(startup, root)
    sch = FakeScheduler({autostart.task_name(root): autostart.task_xml(root, ME)})
    lines = _migrate(root, data, startup, sch)
    assert "create" not in sch.calls and not os.path.exists(cmd) and any("收掉了" in x for x in lines)


def test_migrated_note_is_versioned_and_bad_notes_are_dropped(tmp_path):
    data = str(tmp_path)
    with open(os.path.join(data, autostart.MIGRATED_NOTE), "w", encoding="utf-8") as f:
        json.dump({"v": 99, "outcome": "done", "text": "x"}, f)
    assert autostart.take_migrated_note(data) == "" and not os.path.exists(os.path.join(data, autostart.MIGRATED_NOTE))
    with open(os.path.join(data, autostart.MIGRATED_NOTE), "w", encoding="utf-8") as f:
        f.write("{broken")
    assert autostart.take_migrated_note(data) == "" and not os.path.exists(os.path.join(data, autostart.MIGRATED_NOTE))


@pytest.mark.skipif(os.name != "nt", reason="install-here migrates only on Windows")
def test_install_here_runs_the_migration(tmp_path, monkeypatch):
    from synox import instances
    called = []
    monkeypatch.setattr(instances, "relink", lambda root: [])
    monkeypatch.setattr(instances, "tidy", lambda root, data_dir=None: [])
    monkeypatch.setattr(instances, "remember", lambda root: None)
    monkeypatch.setattr(instances, "find_installs", lambda root: [])
    monkeypatch.setattr(autostart, "migrate_legacy", lambda root, data: called.append((root, data)) or ["換了"])
    lines = instances.install_here(str(tmp_path), str(tmp_path / "data"))
    assert called == [(str(tmp_path), str(tmp_path / "data"))] and "換了" in lines
