# -*- coding: utf-8 -*-
"""連接的本機服務的長工作（packs/link_jobs.py、packs/cli_events.py；ADR 0067「長工作」）：
進度事件把閒置計時歸零、沒有進度就收整棵樹、硬上限延不了、宣告超過上限被夾住、沒宣告的照舊 600 秒、
取消、SYNOX 關掉時收掉、同一個服務一次一個、事件協定（MCP 欄位、不認得的忽略、結果信封不會被事件蓋掉）。

一律假的 JobRunner（真的 JobRunner 的 deadline／extend／cancel／逾時邏輯，只把「開子程序」換成假的程序物件）、
暫存資料夾、假的宣告；不執行任何外部程式、不開埠、不連網。"""

import json
import os
import subprocess
import threading
import time
from datetime import datetime, timedelta

import pytest

from conftest import OWNER_ID

from isdtelekit.jobs.cli import last_json
from isdtelekit.jobs.runner import Job, JobRunner

from synox import procs
from synox.packs import cli_events, link, link_jobs
from synox.packs.manifest import read

from test_pack_link import do_link, manifest, unlocked, write_service

pytestmark = pytest.mark.usefixtures("no_sockets", "no_subprocess")


@pytest.fixture(autouse=True)
def _not_elevated(monkeypatch):
    monkeypatch.setattr(link, "_probe", lambda: "")


# ── 假的 JobRunner：只換掉「開程序」與「殺程序」，計時與狀態用真的 ─────────────

class FakeProc:
    def __init__(self):
        self._ev = threading.Event()
        self.returncode = None
        self.pid = None
        self.killed = False

    def wait(self, timeout=None):
        if not self._ev.wait(timeout):
            raise subprocess.TimeoutExpired("fake", timeout)
        return self.returncode

    def poll(self):
        return self.returncode if self._ev.is_set() else None

    def kill(self):
        self.killed = True
        self.exit(-9)

    def exit(self, rc):
        if not self._ev.is_set():
            self.returncode = rc
            self._ev.set()


class FakeRunner(JobRunner):
    def __init__(self, tmp_path):
        self.now = datetime(2026, 1, 1, 9, 0, 0)
        super().__init__(log_root=str(tmp_path / "job_logs"), poll_seconds=3600, clock=lambda: self.now)
        self.dir = tmp_path / "job_logs"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.procs = {}
        self.started = []

    def start(self, name, argv, *, cwd=None, timeout=None, env=None, on_done=None, input_text=None,
              deadline=None, **_kw):
        job_id = str(next(self._ids))
        log = self.dir / f"{job_id}.log"
        log.write_bytes(b"")
        job = Job(job_id, name, list(argv), cwd or ".", str(log), timeout, self.now, deadline=deadline)
        proc = FakeProc()
        with self._lock:
            self._jobs[job_id] = job
            self._handles[job_id] = (proc, None)
        self.procs[job_id] = proc
        self.started.append({"argv": list(argv), "timeout": timeout, "deadline": deadline, "stdin": input_text,
                             "env": dict(env or {})})
        threading.Thread(target=self._watch, args=(job, on_done), daemon=True).start()
        if deadline is not None:
            self._track(job, None)
        return job

    @staticmethod
    def _kill(process, win_job):
        process.kill()

    # 測試用
    def write(self, job_id, *lines):
        with open(self.dir / f"{job_id}.log", "ab") as f:
            for line in lines:
                f.write((line if isinstance(line, str) else json.dumps(line, ensure_ascii=False)).encode("utf-8") + b"\n")

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)
        self.check_deadlines()


class FakeCli:
    def __init__(self, runner, problem=None):
        self._jobs = runner
        self.cwd = "."
        self._problem = problem

    def unavailable(self):
        return self._problem

    def _job_name(self, args):
        return "svc_" + (args[0] if args else "")

    def argv(self, *args):
        return ["svc"] + list(args) + ["--json"]

    def _env(self):
        return {}


class Api:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text, **_kw):
        self.sent.append(text)


class Run:
    """一次 start 的回呼：finish（拿到的 reply）、cleanup、結束的 Event。"""

    def __init__(self):
        self.replies = []
        self.cleaned = 0
        self.over = threading.Event()

    def finish(self, reply):
        self.replies.append(reply)
        self.over.set()

    def cleanup(self):
        self.cleaned += 1
        self.over.set()


def start(jobs, runner, spec=None, *, pack="svc", lock=None, stdin=None, api=None, run=None, cancel_file=""):
    run = run or Run()
    api = api or Api()
    job, text = jobs.start(pack=pack, group=pack, command="note", cli=FakeCli(runner), args=["note"], stdin=stdin,
                           spec={"events": True, **(spec or {})}, api=api, chat_id=1, user=None,
                           finish=run.finish, cleanup=run.cleanup, write_lock=lock, cancel_file=cancel_file)
    return job, text, run, api


PROGRESS = {"synox": "progress", "progress": 1, "total": 10, "message": "轉第 1 段"}


# ── 協定（cli_events） ────────────────────────────────────────────────

def test_event_lines_use_mcp_fields_and_ignore_the_unknown():
    e = cli_events.parse(json.dumps({"synox": "progress", "progress": 3, "total": 10, "message": "轉第 3 段",
                                     "x_extra": 1}))
    assert (e.kind, e.progress, e.total, e.message) == ("progress", 3, 10, "轉第 3 段")
    rpc = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 2, "progressToken": "t"}}
    assert cli_events.parse(json.dumps(rpc)).progress == 2
    assert cli_events.parse('{"synox": "heartbeat"}').kind == "heartbeat"
    for line in ('{"synox": "log", "message": "x"}', '{"synox": "progress"}', '{"synox": "progress", "progress": "3"}',
                 '{"synox": "progress", "progress": -1}', '{"ok": true}', "progress 3/10", "",
                 json.dumps({"synox": "progress", "progress": 1, "message": "x" * 5000})):
        assert cli_events.parse(line) is None, line
    long_msg = cli_events.parse(json.dumps({"synox": "progress", "progress": 1, "message": "a\x1b[31m" + "字" * 500}))
    assert len(long_msg.message) <= cli_events.MAX_MESSAGE + 1 and "\x1b" not in long_msg.message


def test_result_is_the_last_non_event_json():
    out = "\n".join([json.dumps({"ok": True, "n": 1}), json.dumps(PROGRESS), "雜訊", '{"synox": "heartbeat"}'])
    assert last_json(out) == {"synox": "heartbeat"}               # 舊的 last_json 會把事件當結果
    assert cli_events.result_of(out) == {"ok": True, "n": 1}
    assert cli_events.result_of(json.dumps(PROGRESS)) is None
    tail = '{"synox": "log", "message": "x"}\n{"jsonrpc": "2.0", "method": "notifications/message", "params": {}}'
    assert cli_events.result_of('{"ok": true}\n' + tail) == {"ok": True}      # 不認得的事件種類也不是結果
    assert cli_events.result_of('{"jsonrpc": "2.0", "id": 1, "result": {}}') == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert cli_events.is_event_line('{"synox": "whatever"}') and not cli_events.is_event_line('{"ok": true}')


def test_progress_must_increase_heartbeat_always_counts():
    t = cli_events.Tracker()
    assert t.feed(cli_events.Event("progress", 1, 10, "a")) is True
    assert t.feed(cli_events.Event("progress", 1, 10, "a")) is False   # 一樣的不算
    assert t.feed(cli_events.Event("progress", 0.5)) is False           # 倒退的不算
    assert t.feed(cli_events.Event("heartbeat")) is True
    assert t.feed(cli_events.Event("progress", 4)) is True
    assert t.text().startswith("4/10（40%）")


# ── 宣告 ─────────────────────────────────────────────────────────────

def test_limits_are_clamped_and_default_to_the_maximum():
    assert link_jobs.limits_of({"events": True}) == (600, 21600)
    assert link_jobs.limits_of({"events": True, "idle_timeout": 99999, "max_runtime": 99999}) == (600, 21600)
    assert link_jobs.HARD_MAX_S == 6 * 3600                  # 擁有者 2026-12-29 決定 6 小時（原本 4）
    assert link_jobs.limits_of({"events": True, "idle_timeout": 120, "max_runtime": 1800}) == (120, 1800)
    assert link_jobs.limits_of({"events": True, "idle_timeout": 1, "max_runtime": 1}) == (30, 60)
    assert link_jobs.limits_of({"events": True, "idle_timeout": 300, "max_runtime": 100}) == (300, 300)


def test_field_shapes():
    assert link_jobs.field_problems({"events": True, "idle_timeout": 60, "max_runtime": 600}, "c") == []
    assert link_jobs.field_problems({"events": "yes"}, "c")
    assert link_jobs.field_problems({"events": True, "idle_timeout": 0}, "c")
    assert link_jobs.field_problems({"events": True, "max_runtime": True}, "c")
    assert any("events" in p for p in link_jobs.field_problems({"max_runtime": 600}, "c"))
    assert not link_jobs.is_long({"events": False}) and not link_jobs.is_long({})
    assert link_jobs.field_problems({"events": True, "cancel": "file", "grace": 5}, "c") == []
    assert link_jobs.field_problems({"events": True, "cancel": "stdin"}, "c")      # stdin 不當取消管道
    assert link_jobs.field_problems({"events": True, "grace": 5}, "c")             # grace 要配 cancel: "file"
    assert link_jobs.field_problems({"cancel": "file"}, "c")                       # 要配 events
    assert link_jobs.grace_of({"events": True}) == 0
    assert link_jobs.grace_of({"events": True, "cancel": "file"}) == link_jobs.GRACE_DEFAULT_S
    assert link_jobs.grace_of({"events": True, "cancel": "file", "grace": 999}) == link_jobs.GRACE_MAX_S


def _service(tmp_path, *commands, **cli_over):
    raw = manifest()
    raw["cli"]["commands"] += list(commands)
    raw["cli"].update(cli_over)
    folder = write_service(tmp_path / "svc", raw)
    return read(folder)


NOTE = {"name": "note", "argv": ["note"], "effect": "WRITE", "summary": "做影片筆記", "events": True,
        "idle_timeout": 600, "max_runtime": 21600}


def test_link_tightening_for_long_jobs(tmp_path):
    assert link.tighten_problems(_service(tmp_path, NOTE)) == []
    m = _service(tmp_path, {**NOTE, "effect": "READ"})
    assert any("寫入類" in p for p in link.tighten_problems(m))
    assert link.tighten_problems(_service(tmp_path, {**NOTE, "cancel": "file", "grace": 5})) == []
    m = _service(tmp_path, NOTE, {"name": "jobs", "argv": ["jobs"], "effect": "READ", "summary": "x"})
    assert any("jobs" in p for p in link.tighten_problems(m))


def test_undeclared_commands_keep_the_600_second_cap(tmp_path):
    m = _service(tmp_path, {"name": "slow", "argv": ["slow"], "effect": "WRITE", "summary": "x", "timeout": 601})
    assert any("最多 600 秒" in p for p in link.tighten_problems(m))
    assert link.tighten_problems(_service(tmp_path, {"name": "slow", "argv": ["slow"], "effect": "WRITE",
                                                     "summary": "x", "timeout": 600})) == []
    assert not link_jobs.is_long({"name": "slow", "timeout": 600})


def test_manifest_rejects_bad_long_fields(tmp_path):
    from synox.packs.manifest import ManifestError
    raw = manifest()
    raw["cli"]["commands"].append({**NOTE, "idle_timeout": "ten"})
    folder = write_service(tmp_path / "svc", raw)
    with pytest.raises(ManifestError, match="idle_timeout"):
        read(folder, strict=True)


# ── 計時（真的 JobRunner 的 deadline／extend／timeout） ─────────────────────

def test_progress_resets_the_idle_timer(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    job, text, run, _api = start(jobs, runner)
    assert job is not None and "#1" in text
    rj = job.runner_job
    assert runner.started[0]["deadline"] == runner.now + timedelta(seconds=600)
    for _ in range(5):                                   # 每 500 秒有一次進度：跑了 2500 秒都沒被收
        runner.advance(500)
        runner.write(rj.id, "一般的雜訊行", {**PROGRESS, "progress": job.tracker.events + 1})
        assert jobs.pump(job) == 1
        assert rj.deadline == runner.now + timedelta(seconds=600)
        runner.check_deadlines()
        assert not rj.done.is_set()
    runner.write(rj.id, {"ok": True, "message": "筆記好了"})
    runner.procs[rj.id].exit(0)
    assert run.over.wait(5)
    assert run.replies[0].ok and run.replies[0].data == {"ok": True, "message": "筆記好了"}
    assert job.state == link_jobs.COMPLETED and job.tracker.text().startswith("5/10")


def test_no_progress_kills_the_tree_at_the_idle_timeout(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    job, _text, run, api = start(jobs, runner, {"idle_timeout": 120})
    rj = job.runner_job
    runner.write(rj.id, PROGRESS)
    jobs.pump(job)
    runner.write(rj.id, PROGRESS, PROGRESS)              # 一樣的進度不算（不延）
    runner.advance(100)
    jobs.pump(job)
    runner.advance(21)
    assert run.over.wait(5)
    assert runner.procs[rj.id].killed                      # JobRunner.cancel／deadline＝收整棵樹（Windows 是 Job Object）
    assert job.state == link_jobs.FAILED and job.why == link_jobs.WHY_IDLE
    reply = run.replies[0]
    assert not reply.ok and "沒有新的進度" in reply.error and "逾時" in reply.error
    assert any("結束" in t for t in api.sent)


def test_heartbeat_counts_as_alive(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    job, _text, _run, _api = start(jobs, runner, {"idle_timeout": 60})
    runner.advance(50)
    runner.write(job.runner_job.id, '{"synox": "heartbeat"}')
    jobs.pump(job)
    runner.advance(50)
    assert not job.runner_job.done.is_set()
    runner.procs[job.runner_job.id].exit(0)


def test_hard_cap_cannot_be_extended_by_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(link_jobs, "IDLE_MIN_S", 0)
    monkeypatch.setattr(link_jobs, "HARD_MIN_S", 0)
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    job, _text, run, _api = start(jobs, runner, {"idle_timeout": 0.1, "max_runtime": 0.4})
    rj = job.runner_job
    assert runner.started[0]["timeout"] == 0.4             # 硬上限＝JobRunner 的 timeout（沒有延長的方法）

    def chatty():                                          # 一直印進度（閒置一直被延），硬上限照樣到
        n = 1
        while not rj.done.is_set():
            runner.write(rj.id, {**PROGRESS, "progress": n})
            jobs.tick()                                    # runtime 任務 link.jobs 做的事
            n += 1
            rj.done.wait(0.02)
    threading.Thread(target=chatty, daemon=True).start()
    assert run.over.wait(5)
    assert job.why == link_jobs.WHY_HARD and job.state == link_jobs.FAILED
    assert runner.procs[rj.id].killed and rj.timeout == 0.4
    assert "小時的上限" in run.replies[0].error


def test_declared_values_above_the_caps_are_clamped_when_started(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    job, _text, _run, _api = start(jobs, runner, {"idle_timeout": 86400, "max_runtime": 864000})
    assert runner.started[0]["timeout"] == 21600
    assert runner.started[0]["deadline"] == runner.now + timedelta(seconds=600)
    assert runner.started[0]["stdin"] is None              # 沒宣告 stdin：照舊 DEVNULL
    runner.procs[job.runner_job.id].exit(0)


def test_cancel_stops_the_tree_and_does_not_call_finish(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    lock = threading.Lock()
    job, _text, run, api = start(jobs, runner, lock=lock)
    assert lock.locked()
    assert jobs.cancel(job.id) is job
    assert run.over.wait(5)
    assert runner.procs[job.runner_job.id].killed
    assert run.replies == [] and run.cleaned == 1
    assert job.state == link_jobs.CANCELLED and job.why == link_jobs.WHY_USER
    assert any("已取消" in t for t in api.sent)
    assert not lock.locked()                               # 寫入還回去了
    assert jobs.cancel(job.id) is None


def test_polite_cancel_writes_the_cancel_file_then_kills_after_grace(tmp_path, monkeypatch):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    cancel_file = link_jobs.new_cancel_file(str(tmp_path / "data"))
    job, _text, run, api = start(jobs, runner, {"cancel": "file", "grace": 20}, cancel_file=cancel_file)
    rj = job.runner_job
    assert job.grace == 20
    clock = [1000.0]
    monkeypatch.setattr(link_jobs.time, "monotonic", lambda: clock[0])
    assert jobs.cancel(job.id) is job
    assert os.path.isfile(cancel_file)                       # 先建取消檔（程式看 SYNOX_CANCEL_FILE）
    assert not runner.procs[rj.id].killed and job.state == link_jobs.WORKING
    assert jobs.cancel(job.id) is None                       # 已經在停了
    jobs.tick()
    clock[0] += 19
    jobs.tick()
    assert not runner.procs[rj.id].killed                    # 寬限還沒到
    clock[0] += 2
    jobs.tick()
    assert run.over.wait(5) and runner.procs[rj.id].killed   # 寬限到了還在跑：整棵收
    assert job.state == link_jobs.CANCELLED and run.cleaned == 1 and run.replies == []
    assert not os.path.exists(os.path.dirname(cancel_file))  # 取消檔與它的資料夾收掉了


def test_program_that_stops_by_itself_after_the_cancel_file_counts_as_cancelled(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    cancel_file = link_jobs.new_cancel_file(str(tmp_path / "data"))
    job, _text, run, api = start(jobs, runner, {"cancel": "file", "grace": 30}, cancel_file=cancel_file)
    jobs.cancel(job.id)
    runner.write(job.runner_job.id, {"ok": True, "message": "收尾了"})
    runner.procs[job.runner_job.id].exit(0)
    assert run.over.wait(5)
    assert not runner.procs[job.runner_job.id].killed
    assert job.state == link_jobs.CANCELLED and run.replies == [] and any("已取消" in t for t in api.sent)


def test_without_cancel_file_declared_cancel_is_immediate(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    cancel_file = link_jobs.new_cancel_file(str(tmp_path / "data"))
    job, _text, run, _api = start(jobs, runner, cancel_file=cancel_file)
    assert job.grace == 0
    jobs.cancel(job.id)
    assert run.over.wait(5) and runner.procs[job.runner_job.id].killed


def test_synox_shutdown_kills_long_jobs(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    job, _text, run, api = start(jobs, runner)
    assert [c["kind"] for c in procs.snapshot()] == ["link_job"]
    assert procs.kill_all("shutdown") == 1               # app.on_stop／atexit 叫的那一個
    assert run.over.wait(5)
    assert runner.procs[job.runner_job.id].killed
    assert job.state == link_jobs.CANCELLED and job.why == link_jobs.WHY_SHUTDOWN
    assert any("不會活過重開" in t for t in api.sent)
    assert procs.snapshot() == []


def test_one_long_job_per_service_and_it_holds_the_write_slot(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    lock = threading.Lock()
    job, _text, _run, _api = start(jobs, runner, lock=lock)
    second, text, run2, _api2 = start(jobs, runner, lock=lock)
    assert second is None and "已經有一個長工作" in text and run2.cleaned == 1
    assert "正在做長工作 #1" in jobs.busy_text("svc", "svc")
    other, _t, _r, _a = start(jobs, runner, pack="other")       # 別的服務不受影響
    assert other is not None
    runner.procs[job.runner_job.id].exit(0)
    runner.procs[other.runner_job.id].exit(0)


def test_a_short_write_holding_the_slot_refuses_the_long_job(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    lock = threading.Lock()
    lock.acquire()
    job, text, run, _api = start(jobs, runner, lock=lock)
    assert job is None and "正在寫別的東西" in text and run.cleaned == 1 and runner.started == []
    lock.release()


def test_program_that_cannot_start_reports_and_frees_everything(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    lock = threading.Lock()
    run = Run()
    job, text = jobs.start(pack="svc", group="svc", command="note", cli=FakeCli(runner, problem="找不到 svc。"),
                           args=["note"], stdin=None, spec={"events": True}, api=Api(), chat_id=1, user=None,
                           finish=run.finish, cleanup=run.cleanup, write_lock=lock)
    assert job is None and "找不到" in text and run.cleaned == 1 and not lock.locked()
    assert jobs.running("svc") is None and procs.snapshot() == []


def test_sandbox_runtime_limit_is_the_hard_cap_and_never_above_the_ceiling(tmp_path):
    from types import SimpleNamespace
    from synox import sandbox
    config = SimpleNamespace(data_dir=str(tmp_path / "data"), raw={})
    m = SimpleNamespace(name="svc", folder=str(tmp_path), kind="cli", cli={"timeout": 60}, capabilities=[], data="none")
    cancel_file = str(tmp_path / "data" / "link_jobs" / "ab" / "cancel")
    g = sandbox.grants_for(m, config, {"cancel_file": cancel_file}, runtime_max=21600)
    assert g.timeout == 21600                                 # RuntimeMaxSec＝硬上限，不是閒置秒數
    assert any(p.endswith("ab") for p in g.read)              # 沙盒只放行這一次的取消檔資料夾
    assert sandbox.grants_for(m, config, {}).timeout == 60
    m.cli = {"timeout": 999999}
    assert sandbox.grants_for(m, config, {}).timeout == link_jobs.HARD_MAX_S     # 天花板
    out, _env = sandbox.SystemdSandbox(which=lambda n: "/usr/bin/" + n).wrap(["x"], {}, str(tmp_path), g)
    assert "RuntimeMaxSec=21600" in out


def test_flood_without_newlines_is_dropped(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    job, _text, _run, _api = start(jobs, runner)
    with open(runner.dir / f"{job.runner_job.id}.log", "ab") as f:
        f.write(b"x" * (cli_events.MAX_LINE * 3))
    assert jobs.pump(job) == 0 and job._buf == b""
    runner.procs[job.runner_job.id].exit(0)


# ── 經過 loader：連接的服務、聊天指令 ────────────────────────────────────

def _linked_bot(tmp_path, make_bot, *, writer=True):
    raw = manifest()
    raw["cli"]["commands"].append(NOTE)
    folder, data, _cfg, _ = do_link(tmp_path, tmp_path / "svc", raw=raw)
    if writer:
        link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    runner = FakeRunner(tmp_path)
    bot.app.jobs = runner
    return bot, runner, data


def test_long_command_through_chat_reports_and_sends_the_result_back(tmp_path, make_bot, monkeypatch):
    from isdtelekit.jobs import cli as jobs_cli
    calls = []
    monkeypatch.setattr(jobs_cli.JsonCli, "call", lambda self, *a, **k: calls.append(a) or jobs_cli.CliReply(0, {"ok": True}))
    bot, runner, _data = _linked_bot(tmp_path, make_bot)
    assert bot.app.registry.node("ledger.jobs") is not None and bot.app.registry.node("ledger.cancel_job") is not None
    bot.say(OWNER_ID, "/ledger_note")
    bot.app.tasks.wait(5)
    assert any("長工作 #1" in t for t in bot.texts(OWNER_ID))
    assert len(runner.started) == 1 and runner.started[0]["timeout"] == 21600 and calls == []
    cancel_file = runner.started[0]["env"].get("SYNOX_CANCEL_FILE", "")
    assert cancel_file.endswith("cancel") and os.path.isdir(os.path.dirname(cancel_file))
    assert not os.path.exists(cancel_file) and runner.started[0]["stdin"] is None
    rj = runner.get("1")

    bot.say(OWNER_ID, "/ledger_add 5")                     # 同一個服務的一般寫入：不排隊，直接說
    bot.app.tasks.wait(5)
    assert calls == [] and any("正在做長工作 #1" in t for t in bot.texts(OWNER_ID))
    bot.say(OWNER_ID, "/ledger")                           # READ 不受影響
    bot.app.tasks.wait(5)
    assert calls == [("month",)], bot.texts(OWNER_ID)[-3:]

    runner.write(rj.id, {**PROGRESS, "progress": 3})
    link_jobs.manager(bot.app).pump(link_jobs.manager(bot.app).get("1"))
    bot.say(OWNER_ID, "/ledger_jobs")
    bot.app.tasks.wait(5)
    assert any("#1 note" in t and "3/10" in t for t in bot.texts(OWNER_ID))

    runner.write(rj.id, {"ok": True, "message": "筆記好了"})
    runner.procs[rj.id].exit(0)
    item = link_jobs.manager(bot.app).get("1")
    for _ in range(100):
        if item.state != link_jobs.WORKING:
            break
        time.sleep(0.05)
    bot.app.tasks.wait(5)
    texts = bot.texts(OWNER_ID)
    assert item.state == link_jobs.COMPLETED
    assert any("結束" in t for t in texts) and any("筆記好了" in t for t in texts)
    assert not os.path.exists(os.path.dirname(cancel_file))


def test_cancel_from_chat_needs_the_writer_and_stops_the_job(tmp_path, make_bot):
    bot, runner, data = _linked_bot(tmp_path, make_bot)
    bot.say(OWNER_ID, "/ledger_note")
    bot.app.tasks.wait(5)
    rj = runner.get("1")
    bot.say(OWNER_ID, "/ledger_cancel_job 9")
    bot.app.tasks.wait(5)
    assert any("沒有在跑的長工作 #9" in t for t in bot.texts(OWNER_ID))
    bot.say(OWNER_ID, "/ledger_cancel_job 1")
    bot.app.tasks.wait(5)
    assert rj.done.wait(5) and runner.procs[rj.id].killed
    item = link_jobs.manager(bot.app).get("1")
    for _ in range(100):
        if item.state != link_jobs.WORKING:
            break
        time.sleep(0.05)
    assert item.state == link_jobs.CANCELLED

    from isdtelekit.core.registry import AI, TYPED
    from synox import policy
    user = bot.app.dispatcher.user_manager.get_or_create(OWNER_ID)
    link.set_writer(data, "ledger", False, by=OWNER_ID, via="console")
    assert not policy.decide(bot.app, user, bot.app.registry.node("ledger.cancel_job"), via=TYPED).allowed
    assert policy.decide(bot.app, user, bot.app.registry.node("ledger.jobs"), via=TYPED).allowed
    from synox.agent.loop import ai_decision                # 兩個都不給 AI
    assert ai_decision(bot.app, user, bot.app.registry.node("ledger.jobs")) is None


def test_writer_off_means_no_long_job(tmp_path, make_bot):
    bot, runner, _data = _linked_bot(tmp_path, make_bot, writer=False)
    bot.say(OWNER_ID, "/ledger_note")
    bot.app.tasks.wait(5)
    assert runner.started == [] and any("只能讀" in t for t in bot.texts(OWNER_ID))


# ── 舊程式的輸出當心跳（擁有者 2026-12-29 決定、暫定；每個服務一個開關、預設關）──────────────

def test_plain_output_only_counts_when_the_service_turned_output_alive_on(tmp_path):
    runner, jobs = FakeRunner(tmp_path), link_jobs.LongJobs()
    job, _text, _run, _api = start(jobs, runner, {"idle_timeout": 120})
    assert job.output_alive is False
    rj = job.runner_job
    first = rj.deadline
    runner.advance(100)
    runner.write(rj.id, "舊程式印的一般文字")
    jobs.pump(job)
    assert rj.deadline == first                                     # 預設關：一般輸出不算
    runner.procs[rj.id].exit(0)

    runner2, jobs2 = FakeRunner(tmp_path / "b"), link_jobs.LongJobs()
    run = Run()
    job2, _t = jobs2.start(pack="svc", group="svc", command="note", cli=FakeCli(runner2), args=["note"], stdin=None,
                           spec={"events": True, "idle_timeout": 120, "max_runtime": 600}, api=Api(), chat_id=1,
                           user=None, finish=run.finish, cleanup=run.cleanup, output_alive=True)
    rj2 = job2.runner_job
    for _ in range(10):                                             # 每 100 秒印一行字：跑了 1000 秒都沒因閒置被收
        runner2.advance(100)
        runner2.write(rj2.id, "還在跑…")
        jobs2.pump(job2)
        assert rj2.deadline == runner2.now + timedelta(seconds=120)
        runner2.check_deadlines()
        assert not rj2.done.is_set()
    assert rj2.timeout == 600                                       # 硬上限照舊：輸出只動閒置
    runner2.advance(100)
    runner2.write(rj2.id, "   \n")                                  # 只有空白不算
    jobs2.pump(job2)
    assert rj2.deadline < runner2.now + timedelta(seconds=120)
    runner2.procs[rj2.id].exit(0)


def test_output_alive_switch_is_local_only_needs_long_commands_and_resets_on_reapprove(tmp_path):
    raw = manifest()
    raw["cli"]["commands"].append(NOTE)
    folder, data, _cfg, _ = do_link(tmp_path, tmp_path / "svc", raw=raw)
    assert link.output_alive_on(data, "ledger") is False             # 預設關
    with pytest.raises(link.LinkError):
        link.set_output_alive(data, "ledger", True, by=OWNER_ID, via="telegram", unlock=unlocked())   # 不是這台電腦
    with pytest.raises(link.LinkError, match="解鎖"):
        link.set_output_alive(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked(enrolled=True))
    link.set_output_alive(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())
    assert link.output_alive_on(data, "ledger") is True
    item = [i for i in link.links(data) if i["name"] == "ledger"][0]
    assert item["long"] is True and item["output_alive"] is True
    link.set_output_alive(data, "ledger", False, by=OWNER_ID, via="console")
    assert link.output_alive_on(data, "ledger") is False
    link.set_output_alive(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())
    with open(os.path.join(folder, "run.py"), "a", encoding="utf-8") as f:
        f.write("# edit\n")
    with pytest.raises(link.LinkError, match="changed"):
        link.set_output_alive(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())
    link.reapprove("ledger", data, approved_by=OWNER_ID, via="console", publisher=manifest()["publisher"],
                   unlock=unlocked())
    assert link.output_alive_on(data, "ledger") is False             # 重新核准之後退回關


def test_output_alive_needs_a_long_command(tmp_path):
    _folder, data, _cfg, _ = do_link(tmp_path, tmp_path / "svc")
    with pytest.raises(link.LinkError, match="長工作"):
        link.set_output_alive(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())
    assert [i for i in link.links(data) if i["name"] == "ledger"][0]["long"] is False


def test_loader_passes_the_switch_to_the_long_job(tmp_path, make_bot, monkeypatch):
    from isdtelekit.jobs import cli as jobs_cli
    monkeypatch.setattr(jobs_cli.JsonCli, "call", lambda self, *a, **k: jobs_cli.CliReply(0, {"ok": True}))
    bot, runner, data = _linked_bot(tmp_path, make_bot)
    link.set_output_alive(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())
    bot.say(OWNER_ID, "/ledger_note")
    bot.app.tasks.wait(5)
    job = link_jobs.manager(bot.app).list("ledger")[0]
    assert job.output_alive is True
    link_jobs.manager(bot.app).cancel(job.id)
