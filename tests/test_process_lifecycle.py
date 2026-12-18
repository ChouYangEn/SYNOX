"""子程序與記憶體的一生（docs/adr/0058）：全部用假的 Popen／killer／Job，不開任何真的程序。"""

from __future__ import annotations

import json
import subprocess
import threading
from types import SimpleNamespace

import pytest

from synox import procs
from synox.agent.kernel import CancelFlag
from synox.llm import claude_code
from synox.llm.base import ABORT, ABORTED, USER, LLMError, Message


class FakeProc:
    """communicate 第一次照 plan 做：'ok'＝馬上回結果、'hang'＝丟 TimeoutExpired、'wait'＝等 finished。"""
    pid = 4321

    def __init__(self, plan="ok", stdout=None, stderr=""):
        self.plan = plan
        self.returncode = None
        self.finished = threading.Event()
        self.inputs = []
        self.stdout_text = stdout if stdout is not None else json.dumps({"result": "好", "usage": {}})
        self.stderr_text = stderr
        self.seen_in_book = None

    def communicate(self, input=None, timeout=None):
        self.inputs.append(input)
        self.seen_in_book = procs.snapshot()
        if len(self.inputs) == 1:
            if self.plan == "hang":
                raise subprocess.TimeoutExpired("claude", timeout)
            if self.plan == "wait":
                assert self.finished.wait(10)
                return "", ""
            self.returncode = 0 if not self.stderr_text else 1
            return self.stdout_text, self.stderr_text
        return "", ""

    def poll(self):
        return self.returncode


def adapter_with(proc_or_list, **kw):
    made = []
    items = proc_or_list if isinstance(proc_or_list, list) else [proc_or_list]

    def popen(argv, **k):
        made.append((argv, k))
        return items[len(made) - 1]
    a = claude_code.ClaudeCodeAdapter(which=lambda: "claude", popen=popen, **kw)
    return a, made


# ── claude -p：正式那條路（沒注入 runner）────────────────────────────

def test_without_abort_production_path_uses_popen_and_tracks_the_child(tmp_path):
    proc = FakeProc()
    a, made = adapter_with(proc, workdir=str(tmp_path / "w"))
    assert a.chat([Message(USER, "嗨")]).text == "好"
    argv, kw = made[0]
    assert argv == a.argv("claude") and kw["stdin"] is subprocess.PIPE
    assert [c["kind"] for c in proc.seen_in_book] == ["claude_code"]      # 跑的時候在帳本上
    assert procs.snapshot() == []                                         # 跑完拿掉


def test_timeout_kills_the_whole_tree_even_without_abort(tmp_path):
    proc = FakeProc("hang")
    killed = []
    a, _ = adapter_with(proc, workdir=str(tmp_path / "w"), timeout=0.01, killer=lambda p: killed.append(p.pid))
    with pytest.raises(LLMError) as e:
        a.chat([Message(USER, "嗨")])
    assert "沒回" in str(e.value) and killed == [4321] and procs.snapshot() == []


def test_no_session_persistence_flag_is_sent():
    a = claude_code.ClaudeCodeAdapter("m1", which=lambda: "claude")
    argv = a.argv("claude")
    assert claude_code.NO_SESSION_FLAG in argv and argv[-2:] == ["--model", "m1"]


def test_old_claude_without_the_flag_is_retried_without_it(tmp_path):
    old = FakeProc(stdout="", stderr="error: unknown option '--no-session-persistence'")
    good = FakeProc()
    a, made = adapter_with([old, good], workdir=str(tmp_path / "w"))
    assert a.chat([Message(USER, "嗨")]).text == "好"
    assert claude_code.NO_SESSION_FLAG in made[0][0] and claude_code.NO_SESSION_FLAG not in made[1][0]
    assert a.no_session is False


def test_other_errors_are_not_retried(tmp_path):
    bad = FakeProc(stdout="", stderr="not logged in")
    a, made = adapter_with([bad], workdir=str(tmp_path / "w"))
    with pytest.raises(LLMError):
        a.chat([Message(USER, "嗨")])
    assert len(made) == 1 and a.no_session is True


def test_runner_path_also_drops_the_unknown_flag():
    seen = []

    def runner(argv, **kw):
        seen.append(argv)
        if claude_code.NO_SESSION_FLAG in argv:
            return SimpleNamespace(returncode=1, stdout="", stderr="error: unknown option '--no-session-persistence'")
        return SimpleNamespace(returncode=0, stdout=json.dumps({"result": "好", "usage": {}}), stderr="")
    a = claude_code.ClaudeCodeAdapter(which=lambda: "claude", runner=runner)
    assert a.chat([Message(USER, "嗨")]).text == "好" and len(seen) == 2


# ── 同時最多幾個 ─────────────────────────────────────────────────────

def test_parallel_cap_times_out_when_full(monkeypatch, tmp_path):
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(claude_code, "_SLOTS", slots)
    proc = FakeProc()
    a, made = adapter_with(proc, workdir=str(tmp_path / "w"), timeout=0.05)
    with pytest.raises(LLMError) as e:
        a.chat([Message(USER, "嗨")])
    assert "還沒輪到" in str(e.value) and made == []


def test_parallel_cap_wait_ends_on_force_stop(monkeypatch, tmp_path):
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(claude_code, "_SLOTS", slots)
    a, made = adapter_with(FakeProc(), workdir=str(tmp_path / "w"), timeout=30)
    flag, errors = CancelFlag(), []

    def run():
        token = ABORT.set(flag)
        try:
            a.chat([Message(USER, "嗨")])
        except LLMError as e:
            errors.append(e)
        finally:
            ABORT.reset(token)
    t = threading.Thread(target=run)
    t.start()
    for _ in range(200):
        if flag.killable:
            break
        t.join(0.02)
    flag.request("user", force=True)
    t.join(5)
    assert not t.is_alive() and errors and errors[0].kind == ABORTED and made == []


def test_slot_is_given_back_after_each_call(monkeypatch, tmp_path):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(claude_code, "_SLOTS", slots)
    a, _ = adapter_with([FakeProc(), FakeProc("hang")], workdir=str(tmp_path / "w"), timeout=0.01,
                        killer=lambda p: None)
    a.chat([Message(USER, "一")])
    with pytest.raises(LLMError):
        a.chat([Message(USER, "二")])
    assert slots.acquire(blocking=False)


# ── procs：開、收、帳本 ───────────────────────────────────────────────

def test_spawn_tree_refuses_a_shell_string():
    with pytest.raises(TypeError):
        procs.spawn_tree("claude -p")


def test_spawn_tree_with_injected_popen_uses_tree_flags():
    seen = []
    procs.spawn_tree(["x"], popen=lambda argv, **kw: seen.append(kw) or SimpleNamespace(pid=1))
    assert seen[0] == procs.tree_flags()


class FakeJob:
    def __init__(self):
        self.terminated = self.closed = 0

    def terminate(self):
        self.terminated += 1

    def close(self):
        self.closed += 1


def test_kill_tree_uses_the_job_when_there_is_one():
    job, state = FakeJob(), {"rc": None}
    proc = SimpleNamespace(pid=5, poll=lambda: state["rc"])
    setattr(proc, procs._JOB_ATTR, job)
    procs.kill_tree(proc)
    assert job.terminated == 1 and job.closed == 0
    state["rc"] = 1
    procs.release(proc)
    assert job.closed == 1
    procs.release(proc)                                   # 第二次：什麼都不做
    assert job.closed == 1


def test_kill_tree_on_a_finished_process_only_releases_the_job():
    job = FakeJob()
    proc = SimpleNamespace(pid=6, poll=lambda: 0)
    setattr(proc, procs._JOB_ATTR, job)
    procs.kill_tree(proc)
    assert job.terminated == 0 and job.closed == 1


def test_kill_all_stops_live_children_and_skips_finished_ones():
    killed = []
    live = SimpleNamespace(pid=1, poll=lambda: None)
    done = SimpleNamespace(pid=2, poll=lambda: 0)
    procs.track("claude_code", "a", live, kill=lambda: killed.append(1))
    procs.track("mcp", "b", done, kill=lambda: killed.append(2))
    assert procs.counts() == {"claude_code": 1}
    assert procs.kill_all("test") == 1 and killed == [1] and procs.snapshot() == []


def test_kill_all_keeps_going_when_one_kill_fails():
    killed = []

    def boom():
        raise OSError("nope")
    procs.track("x", "a", SimpleNamespace(pid=1, poll=lambda: None), kill=boom)
    procs.track("x", "b", SimpleNamespace(pid=2, poll=lambda: None), kill=lambda: killed.append(2))
    assert procs.kill_all() == 1 and killed == [2]


def test_tracked_context_manager_untracks():
    with procs.tracked("tunnel", "t", SimpleNamespace(pid=3, poll=lambda: None)):
        assert [c["kind"] for c in procs.snapshot()] == ["tunnel"]
    assert procs.snapshot() == []


def test_agent_install_kills_tracked_children_on_stop(make_bot):
    app = make_bot().app
    killed = []
    procs.track("claude_code", "a", SimpleNamespace(pid=1, poll=lambda: None), kill=lambda: killed.append(1))
    for fn in list(app.on_stop):
        fn(app)
    assert killed == [1]


# ── 要重開才放得掉的 ─────────────────────────────────────────────────

def test_restart_reasons_show_up_in_the_web_restart_status():
    from synox.web import restart
    web = SimpleNamespace(_channels_changed={"telegram"})
    assert restart.reasons_of(web) == [restart.TEXT["reason_telegram"]]
    procs.note_restart("python_packs", "舊的程式還在記憶體裡")
    assert restart.reasons_of(web)[-1] == "舊的程式還在記憶體裡"


def test_reloading_packs_notes_removed_or_upgraded_python_packs():
    from synox.packs import admin

    def pack(name, version, kind="python"):
        return SimpleNamespace(manifest=SimpleNamespace(name=name, version=version, kind=kind))
    admin._note_left_in_memory({"a": "1.0", "b": "1.0"}, [pack("a", "1.0"), pack("b", "1.0")])
    assert procs.restart_reasons() == []                   # 同一版重新載入：不算
    admin._note_left_in_memory({"a": "1.0", "b": "1.0"}, [pack("a", "1.1")])
    reasons = procs.restart_reasons()
    assert len(reasons) == 1 and "a、b" in reasons[0]
