# -*- coding: utf-8 -*-
"""排程與自動化的總表（GET /api/agenda、POST /api/agenda/<id>/<action>；docs/adr/0061、docs/runtime-api.md）：
每個來源都聚得進來、每個人只看到自己的、動作轉交本來的 API（同一套權限與解鎖）。

全部用假時鐘、同步執行、假通道；直接呼叫 WebUI.handle，不開埠、不叫真的 AI。
"""

import os
import shutil
from datetime import datetime
from types import SimpleNamespace

import pytest

from synox.guard.testing import code_for
from synox.runtime import agenda
from synox.runtime.activator import Rule
from synox.runtime.heartbeat import TASK_ID as HB

from conftest import OTHER_ID
from test_runtime import FIXTURES, Clock, api, rt_bot, sync   # noqa: F401（fixture）
from test_stepup_web import setup_web
from test_web import Client, ui_of

pytestmark = pytest.mark.usefixtures("no_sockets")
KEYS = {"id", "kind", "source", "title", "next_at", "every", "trigger", "state", "last_at", "last_result", "owner",
        "actions", "detail"}


def items(client):
    status, data = client.get("/api/agenda")
    assert status == 200, data
    assert data["agenda"] == agenda.AGENDA_VERSION
    for it in data["items"]:
        assert set(it) == KEYS
        assert it["kind"] in agenda.KINDS and it["state"] in agenda.STATES
        assert it["trigger"]["type"] in agenda.TRIGGERS and set(it["actions"]) <= set(agenda.ACTIONS)
    return data


def by_id(data):
    return {it["id"]: it for it in data["items"]}


def member(bot):
    bot.say(bot.app.owner_id, f"/user_role {OTHER_ID} member")
    bot.say(OTHER_ID, "/start")
    c = Client(ui_of(bot))
    c.login(OTHER_ID)
    return c


# ── 聚合 ─────────────────────────────────────────────────────────────

def test_owner_sees_runtime_sources(api):
    bot, rt, clock, client = api()
    data = items(client)
    got = by_id(data)
    hb = got["heartbeat"]
    assert hb["kind"] == "heartbeat" and hb["state"] == "active" and hb["actions"] == ["run_now", "pause"]
    assert hb["every"].startswith("每 ") and hb["next_at"]
    assert "task:system.schedule" in got and got["task:system.schedule"]["source"] == "core"
    assert f"task:{HB}" not in got                                       # 心跳只出現一次
    assert not any(i.startswith("task:pack.") for i in got)               # 只有回報狀態的 pack 任務不是「會觸發的事」


def test_alarms_commands_and_next(api):
    bot, rt, clock, client = api()
    owner = bot.app.owner_id
    bot.say(owner, "/remind_add 08:00 吃藥")
    bot.say(owner, "/schedule_add 21:00 /remind_list")
    data = items(client)
    alarms = [it for it in data["items"] if it["kind"] == "alarm"]
    assert len(alarms) == 1 and alarms[0]["title"] == "吃藥" and alarms[0]["owner"] == owner
    assert alarms[0]["actions"] == ["delete"] and alarms[0]["trigger"]["type"] == "time"
    cmds = [it for it in data["items"] if it["id"].startswith("command:")]
    assert len(cmds) == 1 and cmds[0]["title"] == "/remind_list" and cmds[0]["every"] == "每天 21:00"
    assert data["next"]["kind"] in ("alarm", "task") and data["next"]["next_at"]
    ats = [datetime.fromisoformat(it["next_at"]).timestamp() for it in data["items"] if it["next_at"]]
    assert ats == sorted(ats)                                             # 依下一次排


def test_server_mode_each_person_sees_only_their_own(api):
    bot, rt, clock, client = api(raw={"mode": "server"})
    owner = bot.app.owner_id
    other = member(bot)
    bot.say(owner, "/remind_add 08:00 老闆的")
    bot.say(OTHER_ID, "/remind_add 07:00 成員的")
    mine = [it["title"] for it in items(client)["items"] if it["kind"] == "alarm"]
    theirs = items(other)
    assert mine == ["老闆的"]
    assert [it["title"] for it in theirs["items"] if it["kind"] == "alarm"] == ["成員的"]
    assert not any(it["kind"] in ("heartbeat", "rule", "pending", "pack_schedule") or it["id"].startswith("task:")
                   for it in theirs["items"])                             # runtime 的只有擁有者
    owner_alarm = next(it for it in items(client)["items"] if it["kind"] == "alarm")
    other.post(f"/api/agenda/{owner_alarm['id']}/delete")               # 編號每人一份：只會動到自己那一份
    assert [it["title"] for it in items(client)["items"] if it["kind"] == "alarm"] == ["老闆的"]
    assert other.post("/api/agenda/heartbeat/pause")[0] == 403
    assert other.post("/api/agenda/rule:system.x/reset")[0] == 403
    assert rt.heartbeat.enabled


def test_retry_jobs_are_listed_and_cancelled(api, monkeypatch):
    bot, rt, clock, client = api()
    owner = bot.app.owner_id
    from synox.agent import deferred
    job = SimpleNamespace(id="d0123abcd", text="幫我查明天的天氣", mode=deferred.AUTO, state=deferred.WAITING,
                          due=clock() + 600, created=clock() - 60)
    jobs = {owner: [job]}

    class FakeStore:
        def jobs(self, person):
            return list(jobs.get(person, []))

        def cancel(self, job_id, person):
            found = next((j for j in jobs.get(person, []) if j.id == job_id), None)
            if found is not None:
                jobs[person].remove(found)
            return found
    monkeypatch.setattr(deferred, "store_of", lambda app: FakeStore())
    got = by_id(items(client))["retry:d0123abcd"]
    assert got["kind"] == "retry" and got["trigger"]["event"] == "AI 恢復了" and got["actions"] == ["delete"]
    assert client.post("/api/agenda/retry:d0123abcd/delete")[0] == 200
    assert "retry:d0123abcd" not in by_id(items(client))
    assert client.post("/api/agenda/retry:d0123abcd/delete")[0] == 404


# ── 動作：轉交本來的 API ──────────────────────────────────────────────

def test_heartbeat_actions_delegate(api):
    bot, rt, clock, client = api()
    status, data = client.post("/api/agenda/heartbeat/pause")
    assert status == 200 and data["enabled"] is False and not rt.heartbeat.enabled
    assert by_id(items(client))["heartbeat"]["state"] == "paused"
    status, data = client.post("/api/agenda/heartbeat/resume")
    assert status == 200 and rt.heartbeat.enabled
    status, data = client.post("/api/agenda/heartbeat/run_now")
    assert status == 200 and data["ok"] is True
    assert rt.loop.task(HB).last_run_at is not None


def test_alarm_and_command_delete(api):
    bot, rt, clock, client = api()
    owner = bot.app.owner_id
    bot.say(owner, "/remind_add 08:00 吃藥")
    bot.say(owner, "/schedule_add 21:00 /remind_list")
    got = items(client)["items"]
    alarm = next(it for it in got if it["kind"] == "alarm")
    cmd = next(it for it in got if it["id"].startswith("command:"))
    assert client.post(f"/api/agenda/{alarm['id']}/delete")[0] == 200
    assert client.post(f"/api/agenda/{cmd['id']}/delete")[0] == 200
    from synox.schedule.commands import store_for
    assert store_for(bot.app).of(owner).items("remind") == [] and store_for(bot.app).of(owner).items("command") == []
    assert client.post(f"/api/agenda/{alarm['id']}/delete")[0] == 404


def test_bad_ids_and_actions(api):
    bot, rt, clock, client = api()
    assert client.post("/api/agenda/heartbeat/delete")[0] == 400          # 心跳不能刪
    assert client.post("/api/agenda/alarm:1/reset")[0] == 400
    assert client.post("/api/agenda/nothing:1/delete")[0] == 404
    assert client.post("/api/agenda/heartbeat:1/pause")[0] == 404
    assert client.post("/api/agenda/rule:pack.nope.x/reset")[0] == 404     # 轉交的 API 說沒有這條
    assert client.get("/api/agenda/x")[0] == 404
    assert client.raw("PUT", "/api/agenda", b"{}")[0] == 405


def test_activator_rules_pending_and_pause(api):
    bot, rt, clock, client = api()
    rt.activator.add(Rule(id="system.later", on="pack.demo", notify="demo 好了", timing="heartbeat", owner="system",
                          name="留給心跳"))
    bot.app.extras["synox_runtime"].loop.report("pack.demo", "ok", "x")
    got = by_id(items(client))
    rule = got["rule:system.later"]
    assert rule["kind"] == "rule" and rule["trigger"]["type"] == "event" and "pack.demo" in rule["trigger"]["event"]
    pend = [it for it in got.values() if it["id"].startswith("pending:")]
    assert len(pend) == 1 and pend[0]["state"] == "waiting" and pend[0]["actions"] == ["run_now", "dismiss"]
    assert client.post(f"/api/agenda/{pend[0]['id']}/dismiss")[0] == 200
    assert rt.activator.pending == []
    # 斷路器跳了：reset；全部暫停：resume（都轉交 /api/runtime/activator/…）
    rt.activator._trip(rt.activator.rules["system.later"], "測試", clock())
    rt.activator.paused = {"reason": "測試", "at": clock()}
    got = by_id(items(client))
    assert got["rule:system.later"]["state"] == "blocked" and got["rule:system.later"]["actions"] == ["reset"]
    assert got["activator"]["actions"] == ["resume"]
    assert client.post("/api/agenda/rule:system.later/reset")[0] == 200
    assert client.post("/api/agenda/activator/resume")[0] == 200
    got = by_id(items(client))
    assert got["rule:system.later"]["state"] == "active" and "activator" not in got


def test_runtime_actions_need_unlock_like_the_original_api(api):
    bot, rt, clock, client = api(raw={"mode": "server"})
    owner = bot.app.owner_id
    bot.say(owner, "/remind_add 08:00 吃藥")
    secret, _rec, sclock = setup_web(bot, client)
    status, data = client.post("/api/agenda/heartbeat/pause")
    assert status == 403 and data["code"] == "stepup" and rt.heartbeat.enabled
    alarm = next(it for it in items(client)["items"] if it["kind"] == "alarm")
    assert client.post(f"/api/agenda/{alarm['id']}/delete")[0] == 200     # 鬧鐘本來就不用解鎖
    client.post("/api/stepup/unlock", {"code": code_for(secret, sclock)})
    assert client.post("/api/agenda/heartbeat/pause")[0] == 200 and not rt.heartbeat.enabled


# ── pack 的排程與自動化 ────────────────────────────────────────────────

@pytest.fixture
def pack_api(api, tmp_path):
    def factory(**kw):
        packs = tmp_path / "packs"
        shutil.copytree(os.path.join(FIXTURES, "agenda_pack"), packs / "agendademo")
        shutil.copytree(os.path.join(FIXTURES, "chain_pack"), packs / "diarydemo")
        return api(pack_dirs=(str(packs),), **kw)
    return factory


def test_pack_items_and_actions(pack_api):
    bot, rt, clock, client = pack_api()
    got = by_id(items(client))
    morning = got["sched:agendademo.morning"]
    assert morning["kind"] == "pack_schedule" and morning["source"] == "pack:agendademo"
    assert morning["every"] == "每天 08:00" and morning["actions"] == ["run_now", "pause"]
    assert got["sched:agendademo.nuke"]["state"] == "blocked" and got["sched:agendademo.nuke"]["actions"] == []
    assert got["sched:agendademo.ask"]["detail"].startswith("到點時先排進")
    rule = got["rule:pack.agendademo.after-image"]
    assert rule["source"] == "pack:agendademo" and "pack.diarydemo#diary-image" in rule["trigger"]["event"]
    assert "task:pack.agendademo.morning" not in got                     # 不重複列成背景任務
    # 現在執行
    status, data = client.post("/api/agenda/sched:agendademo.morning/run_now")
    assert status == 200 and data["ok"]
    assert ("summary", ["1"]) in bot.app.extras["agendademo_calls"]
    assert by_id(items(client))["sched:agendademo.morning"]["last_result"] == "ok"
    # 暫停／恢復
    assert client.post("/api/agenda/sched:agendademo.morning/pause")[0] == 200
    paused = by_id(items(client))["sched:agendademo.morning"]
    assert paused["state"] == "paused" and paused["next_at"] is None and paused["actions"] == ["run_now", "resume"]
    assert client.post("/api/agenda/sched:agendademo.morning/resume")[0] == 200
    assert client.post("/api/agenda/sched:agendademo.nope/pause")[0] == 404
    assert client.post("/api/agenda/sched:agendademo.morning/delete")[0] == 400


def test_pack_pending_run_and_dismiss(pack_api):
    bot, rt, clock, client = pack_api()
    rt.loop.run_now("pack.agendademo.ask", manual=False)
    rt.loop.run_now("pack.agendademo.wipe", manual=False)
    pend = {it["title"]: it for it in items(client)["items"] if it["id"].startswith("auto:")}
    assert set(pend) == {"整理前先問我", "要解鎖的清除"} and all(p["state"] == "waiting" for p in pend.values())
    status, data = client.post(f"/api/agenda/{pend['整理前先問我']['id']}/run_now")
    assert status == 200 and data["result"] == "ok"
    assert ("tidy", []) in bot.app.extras["agendademo_calls"]
    assert client.post(f"/api/agenda/{pend['要解鎖的清除']['id']}/dismiss")[0] == 200
    assert not any(it["id"].startswith("auto:") for it in items(client)["items"])
    assert ("wipe", []) not in bot.app.extras["agendademo_calls"]


def test_pack_pending_run_still_checks_policy(pack_api, monkeypatch):
    """人按「現在執行」也要過 policy.decide（BUTTON）：不給＝不跑，那一件留著。"""
    bot, rt, clock, client = pack_api()
    rt.loop.run_now("pack.agendademo.ask", manual=False)
    pid = next(it["id"] for it in items(client)["items"] if it["id"].startswith("auto:"))
    from isdtelekit.core.registry import Decision
    from synox import policy
    monkeypatch.setattr(policy, "decide", lambda *a, **k: Decision(False, "role"))
    status, data = client.post(f"/api/agenda/{pid}/run_now")
    assert status == 200 and data["result"] == "blocked" and not data["ok"]
    assert ("tidy", []) not in bot.app.extras.get("agendademo_calls", [])
    assert any(it["id"] == pid for it in items(client)["items"])


def test_member_cannot_touch_pack_automation(pack_api):
    bot, rt, clock, client = pack_api(raw={"mode": "server"})
    other = member(bot)
    assert other.post("/api/agenda/sched:agendademo.morning/run_now")[0] == 403
    assert not any(it["source"].startswith("pack:") for it in items(other)["items"])


def test_one_broken_source_does_not_hide_the_rest(api, monkeypatch):
    bot, rt, clock, client = api()
    monkeypatch.setattr(agenda, "_tasks", lambda *a: 1 / 0)
    got = by_id(items(client))
    assert "heartbeat" in got and not any(i.startswith("task:") for i in got)
