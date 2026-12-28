# -*- coding: utf-8 -*-
"""連接的本機服務的「輸出不留紀錄」（commands[].log: false；packs/quiet_jobs.py、ADR 0067「不留紀錄的指令」）
＋工具知道「是不是這台電腦送來的請求」（Origin.local／kit.caller().local／SYNOX_CALLER_LOCAL；ADR 0067「本機的請求」）。

一律假的 JobRunner（真的 JobRunner 的狀態與逾時邏輯，只把「開子程序」換成假的程序物件）、暫存資料夾、假的宣告；
不執行任何外部程式、不開埠、不連網。"""

import json
import os
import threading
import time

import pytest

from conftest import OWNER_ID

from isdtelekit.jobs.cli import JsonCli
from isdtelekit.jobs.runner import Job

from synox.guard import origin as guard_origin
from synox.guard.origin import Origin
from synox.packs import kit, link, link_jobs, quiet_jobs
from synox.packs.manifest import ManifestError, read

from test_link_jobs import FakeProc, FakeRunner, PROGRESS, Api, Run
from test_pack_link import do_link, manifest, unlocked, write_service

pytestmark = pytest.mark.usefixtures("no_sockets", "no_subprocess")

SECRET = "今天的日記：秘密的內文 SECRET-1234"


@pytest.fixture(autouse=True)
def _not_elevated(monkeypatch):
    monkeypatch.setattr(link, "_probe", lambda: "")


class PathRunner(FakeRunner):
    """照 log_path 放輸出（真的 JobRunner 也是）；script＝[(輸出的行, 結束碼)]，依序給每一次 start。
    結束碼 None＝不自己結束（測逾時、長工作）。"""

    def __init__(self, tmp_path, script=()):
        super().__init__(tmp_path)
        self.script = list(script)
        self.paths = []

    def start(self, name, argv, *, cwd=None, timeout=None, env=None, on_done=None, input_text=None,
              deadline=None, log_path=None, **_kw):
        job_id = str(next(self._ids))
        log = log_path or str(self.dir / f"{job_id}.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        lines, rc = self.script.pop(0) if self.script else ((), 0)
        with open(log, "wb") as f:
            for line in lines:
                f.write((line if isinstance(line, str) else json.dumps(line, ensure_ascii=False)).encode("utf-8") + b"\n")
        self.paths.append(log)
        job = Job(job_id, name, list(argv), cwd or ".", log, timeout, self.now, deadline=deadline)
        proc = FakeProc()
        with self._lock:
            self._jobs[job_id] = job
            self._handles[job_id] = (proc, None)
        self.procs[job_id] = proc
        self.started.append({"argv": list(argv), "timeout": timeout, "deadline": deadline, "stdin": input_text,
                             "env": dict(env or {}), "log_path": log})
        if rc is not None:
            proc.exit(rc)
        threading.Thread(target=self._watch, args=(job, on_done), daemon=True).start()
        if deadline is not None:
            self._track(job, None)
        return job

    def write(self, job_id, *lines):
        path = self._jobs[job_id].log_path
        with open(path, "ab") as f:
            for line in lines:
                f.write((line if isinstance(line, str) else json.dumps(line, ensure_ascii=False)).encode("utf-8") + b"\n")


def all_text(folder) -> str:
    out = []
    for base, _dirs, files in os.walk(str(folder)):
        for name in files:
            with open(os.path.join(base, name), "rb") as f:
                out.append(f.read().decode("utf-8", errors="replace"))
    return "\n".join(out)


def quiet_cli(runner, data_dir, label="ledger.show", **kw):
    return quiet_jobs.QuietCli(runner, ["svc"], data_dir=str(data_dir), label=label, name="ledger", **kw)


def wait_for(cond, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


# ── 宣告 ─────────────────────────────────────────────────────────────

def test_log_field_must_be_a_boolean_and_defaults_to_keeping_the_log(tmp_path):
    bad = manifest()
    bad["cli"]["commands"][0]["log"] = "no"
    folder = write_service(tmp_path / "bad", bad)
    with pytest.raises(ManifestError, match="log 要是 true 或 false"):
        read(folder, strict=True)
    good = manifest()
    good["cli"]["commands"][0]["log"] = False
    m = read(write_service(tmp_path / "good", good), strict=True)
    assert quiet_jobs.is_quiet(m.commands[0]) and not quiet_jobs.is_quiet(m.commands[1])
    assert link.tighten_problems(m) == []
    assert not quiet_jobs.is_quiet({"name": "x"}) and not quiet_jobs.is_quiet({"log": True})


# ── 一般指令：成功、失敗、逾時、背景 ───────────────────────────────────────

def test_success_keeps_only_the_summary_and_the_result_still_reaches_the_caller(tmp_path):
    data = tmp_path / "data"
    runner = PathRunner(tmp_path, [([f"進度：{SECRET}", {"ok": True, "message": SECRET}], 0)])
    reply = quiet_cli(runner, data).call("show")
    assert reply.ok and reply.data["message"] == SECRET            # 給人看、給 AI 的照常
    assert not runner.paths[0].startswith(str(runner.dir))         # 跑的時候輸出也不在 job_logs
    assert os.path.dirname(runner.paths[0]) == quiet_jobs.quiet_dir(str(data))
    assert not os.path.exists(runner.paths[0]) and os.listdir(quiet_jobs.quiet_dir(str(data))) == []
    logs = all_text(runner.dir)
    assert SECRET not in logs and "SECRET" not in logs
    assert "command: ledger.show" in logs and "exit: 0" in logs and "state: succeeded" in logs
    assert "output_bytes: " in logs and "output_bytes: 0" not in logs and "started: " in logs


def test_failure_without_json_does_not_put_the_output_in_the_error(tmp_path):
    runner = PathRunner(tmp_path, [([SECRET], 1)])
    reply = quiet_cli(runner, tmp_path / "data").call("show")
    assert not reply.ok and SECRET not in reply.error and "SECRET" not in reply.error
    assert "沒有回 JSON" in reply.error and "位元組" in reply.error
    assert SECRET not in all_text(runner.dir) and "exit: 1" in all_text(runner.dir)
    # 對照：沒標的指令照舊（錯誤附輸出的最後一段、輸出整份留在 job_logs）
    plain = PathRunner(tmp_path / "plain", [([SECRET], 1)])
    reply = JsonCli(plain, ["svc"], name="ledger").call("show")
    assert SECRET in reply.error and SECRET in all_text(plain.dir)


def test_timeout_keeps_no_output(tmp_path):
    runner = PathRunner(tmp_path, [([SECRET], None)])
    reply = quiet_cli(runner, tmp_path / "data", timeout=0.2).call("show")
    assert not reply.ok and "timed_out" in reply.error and SECRET not in reply.error
    logs = all_text(runner.dir)
    assert SECRET not in logs and "state: timed_out" in logs
    assert os.listdir(quiet_jobs.quiet_dir(str(tmp_path / "data"))) == []


def test_background_start_scrubs_after_the_result_is_read(tmp_path):
    runner = PathRunner(tmp_path, [([{"ok": True, "message": SECRET}], 0)])
    got = []
    quiet_cli(runner, tmp_path / "data").start("show", on_done=got.append)
    assert wait_for(lambda: got and runner.get("1").log_path.startswith(str(runner.dir)))
    assert got[0].ok and got[0].data["message"] == SECRET
    assert SECRET not in all_text(runner.dir) and "command: ledger.show" in all_text(runner.dir)


def test_purge_removes_leftovers_but_not_running_outputs(tmp_path):
    data = str(tmp_path / "data")
    folder = quiet_jobs.quiet_dir(data)
    os.makedirs(folder)
    stale = os.path.join(folder, "leftover.out")
    with open(stale, "w", encoding="utf-8") as f:
        f.write(SECRET)
    running = quiet_jobs._new_path(data)
    with open(running, "w", encoding="utf-8") as f:
        f.write("在跑")
    try:
        assert quiet_jobs.purge(data) == 1
        assert not os.path.exists(stale) and os.path.exists(running)
    finally:
        quiet_jobs._forget(running)
    assert quiet_jobs.purge(data) == 1 and os.listdir(folder) == []


# ── 長工作 ───────────────────────────────────────────────────────────

def _long(jobs, cli, run, api):
    return jobs.start(pack="ledger", group="ledger", command="note", cli=cli, args=["note"], stdin=None,
                      spec={"events": True}, api=api, chat_id=1, user=None, finish=run.finish, cleanup=run.cleanup)


def test_long_job_reads_progress_then_keeps_only_the_summary(tmp_path):
    runner = PathRunner(tmp_path, [([], None)])
    jobs, run, api = link_jobs.LongJobs(), Run(), Api()
    job, _text = _long(jobs, quiet_cli(runner, tmp_path / "data", label="ledger.note"), run, api)
    rj = job.runner_job
    assert not rj.log_path.startswith(str(runner.dir))
    runner.write(rj.id, {**PROGRESS, "message": "第 1 段"}, SECRET, {"ok": True, "message": SECRET})
    assert jobs.pump(job) == 1 and job.tracker.progress == 1
    runner.procs[rj.id].exit(0)
    assert run.over.wait(5) and run.replies[0].ok and run.replies[0].data["message"] == SECRET
    assert wait_for(lambda: rj.log_path.startswith(str(runner.dir)))
    logs = all_text(runner.dir)
    assert SECRET not in logs and "command: ledger.note" in logs
    assert os.listdir(quiet_jobs.quiet_dir(str(tmp_path / "data"))) == []


def test_long_job_failure_and_cancel_keep_no_output(tmp_path):
    runner = PathRunner(tmp_path, [([], None), ([], None)])
    jobs, run, api = link_jobs.LongJobs(), Run(), Api()
    cli = quiet_cli(runner, tmp_path / "data", label="ledger.note")
    job, _ = _long(jobs, cli, run, api)
    runner.write(job.runner_job.id, SECRET)
    runner.procs[job.runner_job.id].exit(3)
    assert run.over.wait(5) and not run.replies[0].ok
    assert SECRET not in run.replies[0].error and "位元組" in run.replies[0].error
    run2 = Run()
    job2, _ = _long(jobs, cli, run2, api)
    runner.write(job2.runner_job.id, SECRET)
    jobs.cancel(job2.id)
    assert run2.over.wait(5) and run2.cleaned == 1
    assert wait_for(lambda: job2.runner_job.log_path.startswith(str(runner.dir)))
    assert SECRET not in all_text(runner.dir)
    assert os.listdir(quiet_jobs.quiet_dir(str(tmp_path / "data"))) == []


# ── 經過 loader ──────────────────────────────────────────────────────

SHOW = {"name": "show", "argv": ["show", "--day={day}"], "effect": "READ", "summary": "讀一天", "log": False,
        "fields": [{"name": "day", "ask": "哪一天", "required": True}]}


def _bot(tmp_path, make_bot, script, *, linked=True):
    raw = manifest()
    raw["cli"]["commands"].append(dict(SHOW))
    if linked:
        folder, _data, _cfg, _ = do_link(tmp_path, tmp_path / "svc", raw=raw)
        bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    else:
        folder = write_service(tmp_path / "svc", raw)
        bot = make_bot(pack_dirs=(os.path.dirname(folder),))
    runner = PathRunner(tmp_path, script)
    bot.app.jobs = runner
    return bot, runner


def test_linked_command_with_log_false_through_chat(tmp_path, make_bot):
    bot, runner = _bot(tmp_path, make_bot, [([{"ok": True, "message": SECRET}], 0)])
    bot.say(OWNER_ID, "/ledger_show 2026-01-01")
    bot.app.tasks.wait(5)
    assert any(SECRET in t for t in bot.texts(OWNER_ID))           # 使用者看得到
    assert len(runner.started) == 1 and not runner.started[0]["log_path"].startswith(str(runner.dir))
    logs = all_text(runner.dir)
    assert SECRET not in logs and "command: ledger.show" in logs and "exit: 0" in logs


def test_linked_command_failure_through_chat_shows_no_output(tmp_path, make_bot):
    bot, runner = _bot(tmp_path, make_bot, [([SECRET], 2)])
    bot.say(OWNER_ID, "/ledger_show 2026-01-01")
    bot.app.tasks.wait(5)
    assert not any(SECRET in t for t in bot.texts(OWNER_ID)) and bot.texts(OWNER_ID)
    assert SECRET not in all_text(runner.dir)
    assert SECRET not in all_text(tmp_path / "data")


def test_other_commands_of_the_same_service_keep_their_log(tmp_path, make_bot):
    bot, runner = _bot(tmp_path, make_bot, [([{"ok": True, "message": SECRET}], 0)])
    bot.say(OWNER_ID, "/ledger")
    bot.app.tasks.wait(5)
    assert len(runner.started) == 1 and runner.started[0]["log_path"].startswith(str(runner.dir))
    assert SECRET in all_text(runner.dir)


def test_installed_tools_cannot_hide_their_output(tmp_path, make_bot):
    bot, runner = _bot(tmp_path, make_bot, [([{"ok": True, "message": SECRET}], 0)], linked=False)
    if bot.app.registry.node("ledger.show") is None:
        pytest.skip("這個假服務沒有以一般工具載入")
    bot.say(OWNER_ID, "/ledger_show 2026-01-01")
    bot.app.tasks.wait(5)
    assert runner.started and runner.started[0]["log_path"].startswith(str(runner.dir))
    assert SECRET in all_text(runner.dir)


# ── 本機的請求：Origin.local ─────────────────────────────────────────────

def test_origin_local_only_for_this_computer():
    assert Origin("console").local is True                          # 終端機一定在這台電腦
    assert Origin("web").local is False                             # 網頁要 server 驗過才給
    assert Origin("web", local=True).local is True
    for kind in ("telegram", "discord", "remote", "ai", "schedule", "system", "unknown"):
        assert Origin(kind, local=True).local is False, kind        # 誰都不能替這些種類標本機
    inner = Origin("ai", on_behalf=Origin("web", local=True), local=True)
    assert inner.local is False                                     # AI 代叫一律不是
    assert Origin("web", 1, local=True) == Origin("web", 1)         # 比較時不看（不影響既有的來源比對）


def test_kit_caller_has_the_local_flag():
    with guard_origin.using(Origin("web", 1, local=True)):
        c = kit.caller()
        assert c == ("web", True) and c.local is True                # 二元組照舊（舊工具的比較、拆包不壞）
        kind, human = c
        assert (kind, human) == ("web", True) and "local=True" in repr(c)
    with guard_origin.using(Origin("web", 1)):
        assert kit.caller().local is False
    with guard_origin.using(Origin("console", 1)):
        assert kit.caller().local is True
    with guard_origin.using(Origin("remote", 1)):
        c = kit.caller()
        assert c.kind == "remote" and c.local is False


def test_sdk_caller_reads_the_env_and_fails_closed(monkeypatch):
    from synox.sdk import author
    monkeypatch.delenv("SYNOX_CALLER_LOCAL", raising=False)
    monkeypatch.setenv("SYNOX_CALLER", "web")
    assert author.caller().local is False                            # 舊版 SYNOX 沒給＝不是
    monkeypatch.setenv("SYNOX_CALLER_LOCAL", "1")
    c = author.caller()
    assert c == ("web", True) and c.local is True and len(c) == 2
    monkeypatch.setenv("SYNOX_CALLER", "remote")
    assert author.caller().local is False                            # 只有 web／console 才可能是
    monkeypatch.setenv("SYNOX_CALLER", "console")
    monkeypatch.setenv("SYNOX_CALLER_LOCAL", "yes")
    assert author.caller().local is False                            # 只認 "1"


def test_context_env_passes_the_local_flag(tmp_path):
    from synox.packs import loader
    m = read(write_service(tmp_path / "svc", manifest()), strict=True)

    class Cfg:
        mode = "personal"
    for o, want in ((Origin("web", 1, local=True), "1"), (Origin("web", 1), "0"), (Origin("console", 1), "1"),
                    (Origin("remote", 1), "0"), (Origin("ai", 1), "0")):
        with guard_origin.using(o):
            env = loader.context_env(m, Cfg(), {"tg_id": "1"})
        assert env["SYNOX_CALLER_LOCAL"] == want, o


# ── 網頁：本機的瀏覽器＝真；對外網址、反向代理、中繼＝假 ────────────────────────

def _seen_local(ui, client, path="/api/me", **kw):
    seen = []
    original = ui._route

    def spy(*a, **k):
        seen.append(guard_origin.current())
        return original(*a, **k)
    ui._route = spy
    try:
        client.raw("GET", path, **kw)
    finally:
        ui._route = original
    assert seen and seen[-1].kind == "web"
    return seen[-1].local


def test_web_requests_are_local_only_from_this_computer(make_bot, owner):
    from test_web import Client
    bot = make_bot()
    ui = bot.app.extras["synox_web"]
    c = Client(ui)
    c.login(bot.app.config.owner_id)
    assert _seen_local(ui, c) is True
    assert _seen_local(ui, c, headers={"X-Forwarded-For": "203.0.113.9"}) is False       # 經代理
    assert _seen_local(ui, c, headers={"Via": "1.1 relay"}) is False
    far = Client(ui, host="synox.example.com")
    far.login(bot.app.config.owner_id)
    assert _seen_local(ui, far) is False                                                # 對外網址的 Host


def test_web_requests_are_never_local_with_a_public_url(make_bot, owner):
    from test_web import Client
    bot = make_bot(raw={"web": {"public_url": "https://synox.example.com"}})
    ui = bot.app.extras["synox_web"]
    c = Client(ui)
    c.login(bot.app.config.owner_id)
    assert _seen_local(ui, c) is False                         # 反向代理到本機的連線看起來也是 127.0.0.1


def test_web_request_from_a_remote_peer_is_not_local(make_bot, owner):
    from test_web import Client
    bot = make_bot()
    ui = bot.app.extras["synox_web"]
    c = Client(ui)
    c.login(bot.app.config.owner_id)
    seen = []
    original = ui._route

    def spy(*a, **k):
        seen.append(guard_origin.current())
        return original(*a, **k)
    ui._route = spy
    try:
        ui.handle("GET", "/api/me", {"Host": "127.0.0.1:8830", "Cookie": c.cookie}, b"", peer="198.51.100.7")
    finally:
        ui._route = original
    assert seen and seen[-1].local is False


def test_linked_service_sees_local_only_from_this_computers_browser(tmp_path, make_bot):
    """經網頁對話叫連接的服務：這台電腦的瀏覽器＝SYNOX_CALLER_LOCAL=1；經代理標頭進來的＝0；終端機那條（console）＝1。"""
    from test_web import Client
    bot, runner = _bot(tmp_path, make_bot, [([{"ok": True, "message": "本月"}], 0)] * 3)
    ui = bot.app.extras["synox_web"]
    c = Client(ui)
    c.login(OWNER_ID)
    chat = c.post("/api/chats")[1]["id"]
    c.say(chat, "/ledger")
    assert runner.started[-1]["env"]["SYNOX_CALLER"] == "web"
    assert runner.started[-1]["env"]["SYNOX_CALLER_LOCAL"] == "1"
    status, _h, _b = c.raw("POST", f"/api/chat/{chat}/send", json.dumps({"text": "/ledger"}).encode("utf-8"),
                           headers={"X-Forwarded-For": "203.0.113.9"})
    assert status == 200
    ui.app.tasks.wait(10)
    assert len(runner.started) == 2 and runner.started[-1]["env"]["SYNOX_CALLER_LOCAL"] == "0"
    bot.say(OWNER_ID, "/ledger")                                     # 假的 Telegram 私訊
    bot.app.tasks.wait(5)
    assert runner.started[-1]["env"]["SYNOX_CALLER"] == "telegram"
    assert runner.started[-1]["env"]["SYNOX_CALLER_LOCAL"] == "0"
