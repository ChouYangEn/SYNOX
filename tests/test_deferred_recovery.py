"""AI 恢復的時間點與看得到的狀態（docs/adr/0065）：重置時間的抖動上限、
排程跑的 /ai 也排得進去、網頁主控面板的 ai 狀態。全部假的：假時鐘、假 run、假通道；不執行任何外部程式、不連網。"""

import json

import pytest

from synox.agent import deferred
from synox.agent.deferred import AUTO, NOTIFY

from test_ai_deferred import T0, _add, rate_limited, boom, setup  # noqa: F401  (setup 是 fixture)

pytestmark = pytest.mark.usefixtures("no_sockets")


# ── 抖動上限 ─────────────────────────────────────────────────────────

def test_jitter_after_a_long_reset_is_at_most_two_minutes():
    assert deferred.jitter(5 * 3600, lambda: 1.0) == 5 * 3600 + deferred.JITTER_MAX_S
    assert deferred.jitter(30, lambda: 1.0) == 35                      # 短的：至少 5 秒
    assert deferred.jitter(600, lambda: 0.5) == 630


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
    assert v["next_check_at"] is not None and v["paused"] is None and v["quota"] is None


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
