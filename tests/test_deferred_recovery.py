"""AI 恢復的時間點與看得到的狀態（docs/adr/0059）：重置時間的抖動上限、選用的 Claude 用量工具、
排程跑的 /ai 也排得進去、網頁主控面板的 ai 狀態。全部假的：假時鐘、假 run、假通道；不執行任何外部程式、不連網。"""

import json
import subprocess
from types import SimpleNamespace

import pytest

from synox.agent import deferred
from synox.agent.deferred import AUTO, NOTIFY
from synox.llm import claude_usage
from synox.llm.claude_usage import UsageTool, parse

from test_ai_deferred import T0, _add, rate_limited, boom, setup  # noqa: F401  (setup 是 fixture)

pytestmark = pytest.mark.usefixtures("no_sockets")


def usage_json(five=None, week=None, *, ok=True):
    def window(pct, left):
        return None if pct is None else {"percent": pct, "resets_at": "2026-12-18T10:00:00+00:00",
                                         "resets_local": "x", "seconds_left": left}
    return json.dumps({"ok": ok, "window_open": True,
                       "windows": {"five_hour": window(*(five or (None, None))),
                                   "seven_day": window(*(week or (None, None)))}})


# ── 抖動上限 ─────────────────────────────────────────────────────────

def test_jitter_after_a_long_reset_is_at_most_two_minutes():
    assert deferred.jitter(5 * 3600, lambda: 1.0) == 5 * 3600 + deferred.JITTER_MAX_S
    assert deferred.jitter(30, lambda: 1.0) == 35                      # 短的：至少 5 秒
    assert deferred.jitter(600, lambda: 0.5) == 630


# ── 用量工具：只讀它印的 JSON ─────────────────────────────────────────

def test_parse_usage_output():
    assert parse("") is None and parse("not json") is None and parse(usage_json(ok=False)) is None
    u = parse("some log line\n" + usage_json(five=(100, 3600), week=(40, 86400)))
    assert u.limited and u.wait == 3600 and u.percent == 100
    u = parse(usage_json(five=(100, 600), week=(100, 7200)))
    assert u.limited and u.wait == 7200                                  # 兩個都用完：等晚的那個
    u = parse(usage_json(five=(62, 3600), week=(10, 9000)))
    assert not u.limited and u.wait is None and u.percent == 62
    u = parse(usage_json(five=(100, None)))
    assert u.limited and u.wait is None                                  # 用完了但不知道幾點：照退避


def test_usage_tool_runs_its_own_python_without_a_shell(tmp_path):
    calls = []

    def run(argv, **kw):
        calls.append((argv, kw))
        return SimpleNamespace(returncode=0, stdout=usage_json(five=(100, 1800)))
    tool = UsageTool(str(tmp_path), run=run, exists=lambda p: True, clock=lambda: T0)
    u = tool.check()
    assert u.limited and u.wait == 1800 and tool.last_at == T0
    (argv, kw), = calls
    assert argv[0] == claude_usage.python_in(str(tmp_path)) and argv[1:] == ["-m", claude_usage.MODULE, "--json"]
    assert kw["cwd"] == str(tmp_path) and "shell" not in kw and kw["timeout"] == claude_usage.TIMEOUT


@pytest.mark.parametrize("run,exists,problem", [
    (None, False, ".venv"),
    (lambda argv, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(argv, 1)), True, "逾時"),
    (lambda argv, **kw: (_ for _ in ()).throw(FileNotFoundError()), True, "叫不起來"),
    (lambda argv, **kw: SimpleNamespace(returncode=3, stdout='{"ok": false, "reason": "x"}'), True, "結束碼 3"),
])
def test_usage_tool_problems_are_none_not_errors(tmp_path, run, exists, problem):
    tool = UsageTool(str(tmp_path), run=run or (lambda *a, **k: pytest.fail("不該執行")), exists=lambda p: exists)
    assert tool.check() is None and problem in tool.problem


def test_usage_tool_default_run_goes_through_the_process_book(monkeypatch, tmp_path):
    """沒注入 run＝經 synox/procs.py（docs/adr/0058）：登記在帳本、逾時殺整棵樹、結束後拿掉並放掉 Job。假的程序，不真的執行。"""
    from synox import procs
    seen, killed, released = [], [], []

    class Proc:
        pid, returncode = 4321, None

        def __init__(self, hang):
            self.hang = hang

        def poll(self):
            return self.returncode

        def communicate(self, input=None, timeout=None):
            seen.append(procs.counts().get("claude_usage", 0))
            if self.hang and not killed:
                raise subprocess.TimeoutExpired("x", timeout)
            self.returncode = 0
            return usage_json(five=(100, 600)), ""

    hang = [False]
    monkeypatch.setattr(procs, "spawn_tree", lambda argv, **kw: Proc(hang[0]))
    monkeypatch.setattr(procs, "kill_tree", lambda p: killed.append(p))
    monkeypatch.setattr(procs, "release", lambda p: released.append(p))
    tool = UsageTool(str(tmp_path), exists=lambda p: True, clock=lambda: T0)
    assert tool.check().wait == 600 and seen == [1] and procs.counts() == {} and len(released) == 1
    hang[0] = True
    assert tool.check() is None and tool.problem == "逾時"
    assert len(killed) == 1 and procs.counts() == {} and len(released) == 2


def test_usage_tool_off_by_default():
    tool = UsageTool("", run=lambda *a, **k: pytest.fail("不該執行"))
    assert not tool.enabled and tool.check() is None


# ── 接進探測：用完了＝等到重置、不花一次 AI 呼叫；沒用完／問不到＝照常探測 ─────────

def _with_usage(s, answer):
    runs = []

    def run(argv, **kw):
        runs.append(argv)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(returncode=0, stdout=answer)
    s.rel.usage = UsageTool("/fake/ClaudeTimerResetter", run=run, exists=lambda p: True, clock=lambda: s.now[0])
    s.rel.is_claude = lambda adapter: True
    return runs


def test_usage_limited_waits_until_the_reset_without_probing(setup, owner):
    s = setup()
    _add(s, owner)
    probes = []
    s.loop.adapter.probe = lambda: probes.append(1) or None
    runs = _with_usage(s, usage_json(five=(100, 3 * 3600)))
    s.now[0] += 300
    assert s.rel.tick() == "usage-limited"
    assert probes == [] and len(runs) == 1                                # 免費問的，沒有叫 AI
    (job,) = s.rel.store.jobs(owner)
    assert job.due == pytest.approx(s.now[0] + 3 * 3600 + 60, abs=61)     # 重置之後最多再 2 分鐘
    assert s.rel.view(owner)["last_probe"]["result"] == "usage-limited"
    s.now[0] = job.due + 1
    runs[:] = []
    s.rel.usage._run = lambda argv, **kw: SimpleNamespace(returncode=0, stdout=usage_json(five=(3, 18000)))
    assert s.rel.tick() == "released" and probes == [1]                   # 沒用完：真的探測一次才放
    assert s.rel.store.jobs(owner) == []


@pytest.mark.parametrize("answer", ["garbage", OSError("nope")])
def test_usage_tool_trouble_falls_back_to_the_normal_probe(setup, owner, answer):
    s = setup()
    _add(s, owner)
    probes = []
    s.loop.adapter.probe = lambda: probes.append(1) or None
    _with_usage(s, answer)
    s.now[0] += 300
    assert s.rel.tick() == "released" and probes == [1]
    assert s.rel.view(owner)["usage_tool"]["problem"]


def test_usage_tool_is_not_asked_for_other_sources(setup, owner):
    s = setup()
    _add(s, owner)
    s.loop.adapter.probe = lambda: None
    runs = _with_usage(s, usage_json(five=(100, 3600)))
    s.rel.is_claude = deferred.Releaser.is_claude                         # 假 adapter 不是 Claude Code
    s.now[0] += 300
    assert s.rel.tick() == "released" and runs == []


def test_config_usage_tool_value_is_checked():
    from synox import config as cfg
    out, problems = cfg.parse_agent({"deferred_usage_tool": "  C:\\Tools\\ClaudeTimerResetter  "})
    assert out["deferred_usage_tool"] == "C:\\Tools\\ClaudeTimerResetter" and problems == []
    out, problems = cfg.parse_agent({"deferred_usage_tool": 3})
    assert "deferred_usage_tool" not in out and problems


# ── 排程跑的 /ai（主動通知的管子 multi）也排得進去 ─────────────────────────

class Multi:
    channel_name = "multi"

    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_multi_channel_job_is_released_through_home(setup, owner):
    s = setup()
    s.bot.app.home = Multi(s.tg)
    job = s.rel.new_job(person=owner, key="dm", chat_id=owner, channel="multi", text="排程的那句", mode=NOTIFY,
                        kind="rate_limited", wait=None, done=[])
    assert deferred.reply_api(s.bot.app, job) is s.bot.app.home
    s.rel.store.add(job)
    s.loop.adapter.probe = lambda: None
    s.now[0] += 300
    assert s.rel.tick() == "released" and s.rel.store.jobs(owner) == []
    s.bot.app.home = s.tg                                                 # 沒有 multi 管子了：找不到地方送＝留著
    assert deferred.reply_api(s.bot.app, job) is None


# ── 網頁主控面板的 ai 狀態 ────────────────────────────────────────────

def test_view_counts_and_only_the_owners_own_sentences(setup, owner):
    s = setup()
    _add(s, owner, mode=AUTO, text="我自己的那句")
    _add(s, owner + 1, mode=AUTO, text="別人的那句")
    v = s.rel.view(owner)
    assert v["total"] == 2 and v["waiting"] == 2 and v["asked"] == 0 and v["running"] == 0
    assert [m["label"] for m in v["mine"]] == ["我自己的那句"]
    assert "別人的那句" not in json.dumps(v, ensure_ascii=False)
    assert v["next_check_at"] is not None and v["paused"] is None and v["usage_tool"] is None


# ── 心跳：AI 叫不動時跳過的那次，恢復後要補看 ─────────────────────────────

def test_heartbeat_skipped_while_ai_down_is_looked_at_after_recovery(setup):
    from synox import runtime
    from synox.agent import aicall
    from synox.runtime.heartbeat import R_AI_DOWN
    s = setup()
    rt = runtime.of(s.bot.app)
    rt.mother._clock = lambda: s.now[0]
    health = aicall.health_of(s.bot.app)
    health.failed(rate_limited(600))
    s.loop.adapter.script = ["QUIET"]
    first = rt.heartbeat.run()
    assert first.startswith(R_AI_DOWN[:10]) and s.loop.adapter.script == ["QUIET"]   # 沒叫 AI
    assert rt.heartbeat._last_hash == ""                                            # 沒記成「看過了」
    health.ok()
    rt.heartbeat.run()                                                              # 同樣的快照：恢復後照樣叫 AI
    assert s.loop.adapter.script == []


# ── 期限：知道要等很久（週額度）就延到恢復之後 ─────────────────────────────

def test_known_long_reset_extends_the_expiry(setup, owner):
    s = setup()
    hours = s.rel.hours
    short = _add(s, owner, wait=600)
    assert short.expires == T0 + hours * 3600                          # 一般的：照 deferred_hours
    week = _add(s, owner, wait=3 * 86400)
    assert week.expires >= week.due + deferred.KEEP_AFTER_RESET - 1    # 三天後才重置：期限延到那之後
    huge = _add(s, owner, wait=7 * 86400)
    assert huge.expires <= T0 + deferred.EXPIRES_MAX_H * 3600
    job = _add(s, owner)
    s.loop.adapter.probe = lambda: "額度用完"
    s.loop.adapter.probe_kind, s.loop.adapter.probe_retry_after = "quota_exhausted", 2 * 86400
    s.now[0] = job.due + 1
    s.rel.store.remove(short.id, owner), s.rel.store.remove(week.id, owner), s.rel.store.remove(huge.id, owner)
    assert s.rel.tick() == "probe-failed"
    (left,) = s.rel.store.jobs(owner)
    assert left.expires >= left.due + deferred.KEEP_AFTER_RESET - 1


def test_view_counts_ask_items_as_waiting_for_you(setup, owner):
    from synox.agent.deferred import ASK
    s = setup()
    _add(s, owner, mode=ASK, text="做到一半的")
    v = s.rel.view(owner)
    assert v["asked"] == 1 and v["waiting"] == 0 and v["mine"][0]["state"] == "asked"
