# -*- coding: utf-8 -*-
"""pack.json 的 schedule／on（docs/adr/0061、docs/sdk.md「排程與自動化」）：宣告的檢查、排上 runtime loop、
到點經 policy.decide＋第 4 關、要確認卡的變成「等你處理」、沒核准的不跑、on 規則套用 activator 的防護、存檔的版本與遷移。

全部用假時鐘、同步執行、假通道；不連網、不開埠、不叫真的 AI。
"""

import json
import os
import shutil
from datetime import datetime, timedelta

import pytest

from synox import runtime
from synox.packs import automation as spec_mod
from synox.packs.manifest import ManifestError, validate
from synox.runtime import automation as auto_mod
from synox.runtime.automation import Automations, next_slot

from test_runtime import FIXTURES, Clock, rt_bot, sync   # noqa: F401（fixture）

PACK = "agendademo"


def cli_raw(**extra):
    raw = {"name": "cdemo", "title": "示範", "summary": "測試用", "version": "0.1.0", "kind": "cli",
           "access": "owner", "surfaces": ["dm"], "data": "none",
           "cli": {"argv": ["python", "tool.py"], "commands": [
               {"name": "summary", "summary": "摘要", "argv": ["summary", "{days}"], "effect": "READ",
                "fields": [{"name": "days", "ask": "幾天", "required": True}]},
               {"name": "tidy", "summary": "整理", "argv": ["tidy"], "effect": "WRITE"},
               {"name": "wipe", "summary": "全刪", "argv": ["wipe"], "effect": "DANGER"},
               {"name": "quiet", "summary": "不給排程", "argv": ["quiet"], "effect": "READ"}]},
           "callers": {"quiet": ["human"]}}
    raw.update(extra)
    return raw


def parse(raw):
    return spec_mod.parse(raw, raw.get("kind"), raw.get("cli") or {}, name=raw.get("name", ""))


@pytest.fixture
def demo(rt_bot, tmp_path):
    """agendademo（＋可選 diarydemo）裝在 tmp 的 packs 資料夾；回 (bot, rt, clock)。"""
    def factory(*, with_diary=False, lock_packs=True, raw=None):
        packs = tmp_path / "packs"
        shutil.copytree(os.path.join(FIXTURES, "agenda_pack"), packs / PACK)
        if with_diary:
            shutil.copytree(os.path.join(FIXTURES, "chain_pack"), packs / "diarydemo")
        return rt_bot(pack_dirs=(str(packs),), raw=raw)
    return factory


def calls(bot):
    return bot.app.extras.get("agendademo_calls", [])


# ── 宣告的檢查（純函式）──────────────────────────────────────────────

def test_schedule_validation_accepts_the_documented_shapes():
    raw = cli_raw(schedule=[
        {"id": "daily", "command": "summary", "at": "08:00", "every": "day", "args": {"days": 1}},
        {"id": "weekday", "command": "tidy", "at": "07:30", "every": "weekday", "jitter_min": 5},
        {"id": "weekly", "command": "tidy", "at": "21:00", "every": "sun"},
        {"id": "often", "command": "tidy", "every": "15 min"},
        {"id": "hours", "command": "tidy", "every": "6 h", "mode": "pending"}])
    spec, bad = parse(raw)
    assert bad == []
    by = {e["id"]: e for e in spec["schedule"]}
    assert by["daily"]["args"] == {"days": "1"} and by["daily"]["every"] == "每天 08:00"
    assert by["weekday"]["days"] == [0, 1, 2, 3, 4] and by["weekday"]["jitter_s"] == 300
    assert by["weekly"]["every"] == "每週日 21:00"
    assert by["often"]["interval_s"] == 900 and by["often"]["every"] == "每 15 分鐘"
    assert by["hours"]["every"] == "每 6 小時" and by["hours"]["mode"] == "pending"


@pytest.mark.parametrize("entry, words", [
    ({"id": "a", "command": "tidy", "every": "10 min"}, "最短 15 分鐘"),
    ({"id": "a", "command": "wipe", "every": "1 h"}, "DANGER"),
    ({"id": "a", "command": "nope", "every": "1 h"}, "不是 cli.commands"),
    ({"id": "a", "command": "quiet", "every": "1 h"}, "callers 沒有 schedule"),
    ({"id": "a", "command": "summary", "every": "1 h"}, "必填欄位：days"),
    ({"id": "a", "command": "tidy", "every": "1 h", "args": {"x": "1"}}, "沒宣告的欄位"),
    ({"id": "a", "command": "tidy", "every": "day"}, "at 要是 HH:MM"),
    ({"id": "a", "command": "tidy", "every": "1 h", "at": "08:00"}, "不要寫 at"),
    ({"id": "a", "command": "tidy", "every": "fortnight"}, "不認得"),
    ({"id": "a", "command": "tidy", "every": "1 h", "jitter_min": 60}, "jitter_min"),
    ({"id": "a", "command": "tidy", "every": "1 h", "mode": "later"}, "mode"),
    ({"id": "A b", "command": "tidy", "every": "1 h"}, ".id"),
    ({"id": "a", "command": "tidy", "every": "1 h", "args": {"days": "-rf"}}, "不能用 - 開頭"),
    ({"id": "a", "command": "tidy", "every": "1 h", "extra": 1}, "不認得 extra"),
])
def test_schedule_validation_rejects(entry, words):
    _spec, bad = parse(cli_raw(schedule=[entry]))
    assert bad and words in "；".join(bad)


def test_on_validation_and_cycles():
    ok = cli_raw(on=[{"id": "after", "when": {"task": "pack.other", "state": ["ok", "failed"], "tag": "done"},
                      "command": "tidy", "mode": "pending", "cooldown_s": 60}])
    spec, bad = parse(ok)
    assert bad == [] and spec["on"][0]["states"] == ["ok", "failed"] and spec["on"][0]["cooldown_s"] == 60
    assert spec["on"][0]["max_per_hour"] == 30
    for entry, words in [
        ({"id": "x", "when": {"task": "Bad Task"}, "command": "tidy"}, "when.task"),
        ({"id": "x", "when": {"task": "pack.a", "state": "done"}, "command": "tidy"}, "state"),
        ({"id": "x", "when": {"task": "pack.a", "who": 1}, "command": "tidy"}, ".when"),
        ({"id": "x", "when": {"task": "pack.a"}, "command": "wipe"}, "DANGER"),
        ({"id": "x", "when": {"task": "pack.a"}, "command": "tidy", "max_per_hour": 0}, "max_per_hour"),
    ]:
        _spec, bad = parse(cli_raw(on=[entry]))
        assert bad and words in "；".join(bad), entry
    # 聽自己的任務、沒寫 emits＝一定繞回自己：拒
    loop = cli_raw(on=[{"id": "self", "when": {"task": "pack.cdemo"}, "command": "tidy"}])
    spec, bad = parse(loop)
    assert spec["on"] == [] and "繞回自己" in "；".join(bad)
    # 寫清楚 emits、而且跟 when.tag 不一樣＝收
    fine = cli_raw(on=[{"id": "self", "when": {"task": "pack.cdemo", "tag": "a"}, "command": "tidy", "emits": ["b"]}])
    assert parse(fine)[1] == []
    # id 在 schedule 與 on 之間不能重複
    dup = cli_raw(schedule=[{"id": "x", "command": "tidy", "every": "1 h"}],
                  on=[{"id": "x", "when": {"task": "pack.a"}, "command": "tidy"}])
    assert "重複" in "；".join(parse(dup)[1])


def test_only_cli_and_python_kinds_and_strictness(tmp_path):
    raw = cli_raw(schedule=[{"id": "x", "command": "tidy", "every": "1 h"}])
    raw_mcp = dict(raw, kind="mcp")
    _spec, bad = spec_mod.parse(raw_mcp, "mcp", raw["cli"], name="cdemo")
    assert bad and "kind=cli、kind=python" in bad[0]
    folder = tmp_path / "cdemo"
    folder.mkdir()
    (folder / "tool.py").write_text("print('{}')\n", encoding="utf-8")
    (folder / "SKILL.md").write_text("# 示範\n\n測試用。\n", encoding="utf-8")
    broken = cli_raw(schedule=[{"id": "x", "command": "wipe", "every": "1 h"},
                               {"id": "y", "command": "tidy", "every": "1 h"}])
    with pytest.raises(ManifestError) as e:            # 安裝時（strict）：拒裝
        validate(broken, str(folder), strict=True)
    assert "DANGER" in str(e.value)
    m = validate(broken, str(folder))                  # 載入時：壞的那一條不排、其他照排
    assert [x["id"] for x in m.automation["schedule"]] == ["y"]
    assert validate(cli_raw(), str(folder)).automation == {"schedule": [], "on": []}


def test_next_slot_local_time():
    t0 = datetime(2026, 11, 12, 14, 0)                 # 星期四
    daily = {"at": "08:00", "days": list(range(7))}
    assert datetime.fromtimestamp(next_slot(daily, t0.timestamp())) == datetime(2026, 11, 13, 8, 0)
    sunday = {"at": "21:00", "days": [6]}
    assert datetime.fromtimestamp(next_slot(sunday, t0.timestamp())) == datetime(2026, 11, 15, 21, 0)
    weekday = {"at": "07:30", "days": [0, 1, 2, 3, 4]}
    fri = datetime(2026, 11, 13, 9, 0)
    assert datetime.fromtimestamp(next_slot(weekday, fri.timestamp())) == datetime(2026, 11, 16, 7, 30)
    later_today = {"at": "18:00", "days": list(range(7))}
    assert datetime.fromtimestamp(next_slot(later_today, t0.timestamp())) == datetime(2026, 11, 12, 18, 0)
    every = {"interval_s": 1800}
    assert next_slot(every, 1000.0) == 2800.0
    assert next_slot(every, 1000.0, last_at=900.0) == 2700.0          # 上一次＋間隔（還沒過）
    assert next_slot(every, 1000.0, last_at=-5000.0) == 2800.0        # 已經過了＝現在＋間隔
    assert next_slot(every, 1000.0, jitter=30.0) == 2830.0


# ── 排上 loop、到點怎麼跑 ─────────────────────────────────────────────

def test_schedules_register_as_runtime_tasks(demo):
    bot, rt, clock = demo()
    tasks = {t["id"]: t for t in rt.loop.views()}
    assert tasks["pack.agendademo.morning"]["schedule"] == "每天 08:00"
    assert tasks["pack.agendademo.morning"]["owner"] == PACK
    assert "pack.agendademo.nuke" not in tasks                     # DANGER：不排
    view = rt.automations.view()
    by = {s["id"]: s for s in view["schedules"]}
    assert "危險" in by["nuke"]["blocked"]
    assert datetime.fromisoformat(by["morning"]["next_at"]).timestamp() == datetime(2026, 11, 13, 8, 0).timestamp()
    task = rt.loop.task("pack.agendademo.morning")
    assert datetime.fromtimestamp(task.next_due) == datetime(2026, 11, 13, 8, 0)


def test_due_schedule_runs_through_policy_as_owner(demo, monkeypatch):
    bot, rt, clock = demo()
    seen = []
    from synox import policy
    real = policy.decide

    def spy(app, user, node, *, via, **kw):
        seen.append((node.path, via, user.tg_id))
        return real(app, user, node, via=via, **kw)
    monkeypatch.setattr(policy, "decide", spy)
    clock.advance(hours=18, minutes=1)                             # 隔天 08:01
    started = rt.loop.tick()
    assert "pack.agendademo.morning" in started
    assert ("summary", ["1"]) in calls(bot)
    assert ("agendademo.summary", "routine", bot.app.owner_id) in seen
    assert any("摘要：1" in t for t in bot.texts())                # 輸出送到擁有者的對話
    task = rt.loop.task("pack.agendademo.morning")
    assert task.state == "ok"
    assert datetime.fromtimestamp(task.next_due) == datetime(2026, 11, 14, 8, 0)    # 下一個時段
    row = {s["id"]: s for s in rt.automations.view()["schedules"]}["morning"]
    assert row["last_result"] == "ok"


def test_confirm_needing_command_becomes_pending_not_run(demo):
    bot, rt, clock = demo()
    before = len(calls(bot))
    assert rt.loop.run_now("pack.agendademo.wipe", manual=False)
    assert ("wipe", []) not in calls(bot)[before:]
    pend = rt.automations.pending()
    assert len(pend) == 1 and pend[0]["ref"] == "wipe" and pend[0]["why"] == "confirm"
    assert any("等你處理" in t for t in bot.texts())                # 通知擁有者一次
    n = len(bot.texts())
    rt.loop.run_now("pack.agendademo.wipe", manual=False)          # 再到點：同一件更新時間，不再通知
    assert len(rt.automations.pending()) == 1 and len(bot.texts()) == n
    mode = rt.loop.run_now("pack.agendademo.ask", manual=False)   # mode=pending：不跑，直接等你按
    assert mode and ("tidy", []) not in calls(bot)
    whys = sorted(p["why"] for p in rt.automations.pending())
    assert whys == ["confirm", "mode"]


def test_human_runs_pending_with_button(demo, monkeypatch):
    bot, rt, clock = demo()
    rt.loop.run_now("pack.agendademo.ask", manual=False)
    pid = rt.automations.pending()[0]["id"]
    seen = []
    from synox import policy
    real = policy.decide

    def spy(app, user, node, *, via, **kw):
        seen.append(via)
        return real(app, user, node, via=via, **kw)
    monkeypatch.setattr(policy, "decide", spy)
    result, text = rt.automations.run_pending(pid)
    assert result == "ok" and ("tidy", []) in calls(bot) and seen == ["button"]
    assert rt.automations.pending() == []
    assert rt.automations.run_pending(pid) is None


def test_failure_waits_for_next_slot_not_backoff(demo):
    bot, rt, clock = demo()
    ent = rt.automations._entries["agendademo/morning"][2]
    ent["command"] = "gone"                                         # 指令不見了（模擬）：blocked＝失敗
    clock.advance(hours=18, minutes=1)
    rt.loop.tick()
    task = rt.loop.task("pack.agendademo.morning")
    assert task.state == "failed" and "沒有 gone" in task.last_message
    assert datetime.fromtimestamp(task.next_due) == datetime(2026, 11, 14, 8, 0)    # 不是 60 秒後


def test_pause_and_resume(demo):
    bot, rt, clock = demo()
    auto = rt.automations
    assert auto.set_paused("agendademo/morning", True)
    task = rt.loop.task("pack.agendademo.morning")
    assert task.next_due is None and "暫停中" in task.schedule
    assert {s["id"]: s for s in auto.view()["schedules"]}["morning"]["next_at"] is None
    assert not auto.set_paused("agendademo/morning", True)
    assert auto.set_paused("agendademo/morning", False)
    assert datetime.fromtimestamp(rt.loop.task("pack.agendademo.morning").next_due) == datetime(2026, 11, 13, 8, 0)


def test_unapproved_pack_does_not_run_but_is_listed(rt_bot, tmp_path, make_bot):
    packs = tmp_path / "packs"
    shutil.copytree(os.path.join(FIXTURES, "agenda_pack"), packs / PACK)
    bot = make_bot(pack_dirs=(str(packs),), lock_packs=False)
    rt = runtime.of(bot.app)
    assert not any(t["id"].startswith("pack.agendademo.") for t in rt.loop.views())
    declared = rt.automations.view()["declared"]
    ids = {d["id"] for d in declared}
    assert {"morning", "after-image"} <= ids
    assert all("核准" in d["reason"] for d in declared)
    assert bot.app.extras.get("agendademo_calls") is None


def test_disabled_after_load_is_blocked(demo):
    bot, rt, clock = demo()
    config = bot.app.extras.get("synox_config") or bot.app.config
    config.packs["disabled"] = [PACK]
    result, text = rt.automations.fire("agendademo/morning")
    assert result == "blocked" and "停用" in text
    assert ("summary", ["1"]) not in calls(bot)


def test_reload_removes_schedules_of_removed_pack(demo):
    bot, rt, clock = demo()
    bot.app.extras["synox_packs"] = [p for p in bot.app.extras["synox_packs"] if p.name != PACK]
    runtime.sync_automations(bot.app)
    assert rt.loop.task("pack.agendademo.morning") is None
    assert "pack.agendademo.after-image" not in {r["id"] for r in rt.activator.view()["rules"]}


# ── on：套在 activator 上 ──────────────────────────────────────────────

def test_on_rule_fires_on_event_and_keeps_activator_protections(demo):
    bot, rt, clock = demo(with_diary=True)
    rules = {r["id"]: r for r in rt.activator.view()["rules"]}
    rule = rules["pack.agendademo.after-image"]
    assert rule["owner"] == PACK and rule["on"] == "pack.diarydemo"
    owner = bot.app.owner_id
    bot.say(owner, "/diarydemo_image")
    assert ("checkin", []) in calls(bot)
    task = rt.loop.task("pack.agendademo")
    assert task.state == "ok" and any("#checked-in" in line for line in task.log)
    # 同一條規則一小時的上限：超過＝暫停（activator 的斷路器照樣作用）
    rt.activator.rules["pack.agendademo.after-image"].max_per_hour = 2
    bot.say(owner, "/diarydemo_image")
    bot.say(owner, "/diarydemo_image")
    view = {r["id"]: r for r in rt.activator.view()["rules"]}["pack.agendademo.after-image"]
    assert view["status"] == "tripped" and "一小時" in view["reason"]
    n = sum(1 for c in calls(bot) if c[0] == "checkin")
    bot.say(owner, "/diarydemo_image")
    assert sum(1 for c in calls(bot) if c[0] == "checkin") == n


def test_on_rule_failures_trip_the_rule(demo):
    bot, rt, clock = demo(with_diary=True)
    rt.automations._entries["agendademo/after-image"][2]["command"] = "gone"
    rt.activator.rules["pack.agendademo.after-image"].max_per_hour = 600
    owner = bot.app.owner_id
    for _ in range(5):
        bot.say(owner, "/diarydemo_image")
    view = {r["id"]: r for r in rt.activator.view()["rules"]}["pack.agendademo.after-image"]
    assert view["status"] == "tripped" and "連續失敗" in view["reason"]


def test_on_rule_cycle_with_other_rules_is_rejected(demo):
    """跨 pack 的循環（宣告的規則 ＋ 別的規則）：activator 登記時就擋，主控看得到原因。"""
    bot, rt, clock = demo(with_diary=True)
    from synox.runtime.activator import Rule
    rt.activator.add(Rule(id="pack.diarydemo.loop", on="pack.agendademo", tag="checked-in", do=lambda ev: None,
                          emits=("pack.diarydemo#diary-image",), owner="diarydemo"), strict=False)
    assert "pack.diarydemo.loop" in rt.activator.rejected


# ── 存檔：版本與遷移 ──────────────────────────────────────────────────

def test_state_file_versioned_and_migrated(demo, tmp_path):
    bot, rt, clock = demo()
    rt.loop.run_now("pack.agendademo.ask", manual=False)
    path = rt.automations.path
    data = json.loads(open(path, encoding="utf-8").read())
    assert data["schema_version"] == auto_mod.STATE.current == 1
    assert data["pending"][0]["ref"] == "ask" and "摘要" not in json.dumps(data, ensure_ascii=False)
    # 舊格式（沒有版本號、欄位不齊）：讀時升級
    legacy = {"schedules": {"agendademo/morning": {"paused": True, "last_at": 1.0, "last_result": "ok"}},
              "pending": "broken"}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(legacy, f)
    fresh = Automations(bot.app, rt.loop, rt.activator)
    assert fresh._data["schedules"]["agendademo/morning"]["paused"] is True
    assert fresh._data["pending"] == [] and fresh._data["on"] == {}
    upgraded = json.loads(open(path, encoding="utf-8").read())
    assert upgraded["schema_version"] == 1
    # 太新：不讀不寫
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"schema_version": 99, "schedules": {}}, f)
    newer = Automations(bot.app, rt.loop, rt.activator)
    assert newer._frozen
    newer._save()
    assert json.loads(open(path, encoding="utf-8").read())["schema_version"] == 99
    # 壞檔：改名 .corrupt-…，從空的開始
    with open(path, "w", encoding="utf-8") as f:
        f.write("{not json")
    broken = Automations(bot.app, rt.loop, rt.activator)
    assert broken._data["pending"] == []
    assert any(n.startswith("automation.json.corrupt-") for n in os.listdir(os.path.dirname(path)))


# ── SDK：check、init --schedule、init --from 的 SCHEDULE／ON ───────────────────

def test_sdk_init_schedule_and_check(tmp_path):
    from synox import sdk
    for kind in ("cli", "python"):
        folder = tmp_path / kind
        written = sdk.init_pack(str(folder), kind, f"demo{kind}", "示範", schedule=True)
        assert "pack.json" in written
        raw = json.loads((folder / "pack.json").read_text(encoding="utf-8"))
        assert len(raw["schedule"]) == 1
        check = sdk.Pack.load(str(folder))
        assert check.manifest.automation["schedule"][0]["id"] in ("morning", "daily-note")
        text = "\n".join(check.trust_lines())
        assert "⏰ 排程與自動化" in text and ("平日（一到五）08:00" in text or "每天 08:00" in text)
        assert not any("schedule" in b for b in check.blockers)
    plain = tmp_path / "plain"
    sdk.init_pack(str(plain), "cli", "plain", "示範")
    assert "schedule" not in json.loads((plain / "pack.json").read_text(encoding="utf-8"))
    assert not any("排程與自動化" in line for line in sdk.Pack.load(str(plain)).trust_lines())


def test_sdk_check_rejects_bad_schedule(tmp_path):
    from synox import sdk
    folder = tmp_path / "bad"
    sdk.init_pack(str(folder), "cli", "bad", "示範")
    raw = json.loads((folder / "pack.json").read_text(encoding="utf-8"))
    raw["schedule"] = [{"id": "x", "command": "summary", "every": "5 min"}]
    (folder / "pack.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError) as e:
        sdk.Pack.load(str(folder))
    assert "最短 15 分鐘" in str(e.value)


def test_sdk_helpers_and_init_from(tmp_path):
    from synox.sdk import author
    entry = author.schedule("daily", "summary", every="day", at="08:00", args={"days": 1}, jitter_min=5)
    assert entry == {"id": "daily", "command": "summary", "args": {"days": 1}, "every": "day", "at": "08:00",
                     "jitter_min": 5}
    on = author.on_event("ask", "checkin", task="pack.diary", tag="diary-image", mode="pending", emits=["asked"])
    assert on["when"] == {"task": "pack.diary", "tag": "diary-image"} and on["mode"] == "pending"
    for bad in (lambda: author.schedule("A", "x", every="day"), lambda: author.schedule("a", "x", every="day", at="8:00"),
                lambda: author.on_event("a", "x", task="pack.a", emits=["Bad Tag"]),
                lambda: author.schedule("a", "x", every="day", at="08:00", mode="later")):
        with pytest.raises(author.SpecError):
            bad()
    tool = tmp_path / "tool.py"
    tool.write_text('"""示範工具。"""\nfrom synox.sdk import tool, serve, schedule, on_event\n\n\n'
                    '@tool("READ")\ndef summary(days: int = 1):\n    """看摘要。"""\n    return f"{days} 天"\n\n\n'
                    'SCHEDULE = [schedule("daily", "summary", every="day", at="08:00", args={"days": 1})]\n'
                    'ON = [on_event("after", "summary", task="pack.other", tag="done")]\n\n'
                    'if __name__ == "__main__":\n    serve()\n', encoding="utf-8")
    from synox import sdk
    result = sdk.init_from(str(tool), "fromdemo")
    raw = json.loads((tmp_path / "pack.json").read_text(encoding="utf-8"))
    assert raw["schedule"][0]["id"] == "daily" and raw["on"][0]["when"]["tag"] == "done"
    assert result.check is not None and result.check.manifest.automation["on"][0]["task"] == "pack.other"


# ── 擁有者裝之前、升級之前看得到（ADR 0061：到點以擁有者的身分跑）──────────────

def _pack_folder(tmp_path, raw, name="v"):
    folder = tmp_path / name / raw["name"]
    folder.mkdir(parents=True)
    (folder / "tool.py").write_text("print('{}')\n", encoding="utf-8")
    (folder / "SKILL.md").write_text("# 示範\n\n測試用。\n", encoding="utf-8")
    (folder / "pack.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return folder


def test_install_summary_lists_schedule_and_on(tmp_path):
    from synox.packs import admin
    raw = cli_raw(schedule=[{"id": "nightly", "command": "tidy", "at": "02:00", "every": "day"},
                            {"id": "ask", "command": "summary", "every": "6 h", "args": {"days": 2}, "mode": "pending"}],
                  on=[{"id": "after", "when": {"task": "system.heartbeat", "state": "ok"}, "command": "tidy"}])
    m, report, hashes, problems = admin.run_gates(str(_pack_folder(tmp_path, raw)))
    assert problems == []
    summary = admin.summary_of(m, report, hashes, problems)
    auto = summary["automation"]
    assert auto["count"] == 3 and "以你的身分" in auto["note"]
    assert auto["lines"][0] == "⏰ nightly：每天 02:00 跑指令 tidy"
    assert auto["lines"][1] == "⏰ ask：每 6 小時 跑指令 summary（days=2）（不自動跑，排進「等你處理」）"
    assert auto["lines"][2] == "🔗 after：system.heartbeat 變成 ok 時跑指令 tidy"
    text = admin.format_summary(summary)
    assert "⏰ 排程與自動化" in text and "nightly：每天 02:00 跑指令 tidy" in text
    # 沒寫 schedule／on：同一個形狀、終端機不多印
    m2, r2, h2, p2 = admin.run_gates(str(_pack_folder(tmp_path, cli_raw(), name="plain")))
    plain = admin.summary_of(m2, r2, h2, p2)
    assert plain["automation"] == {"lines": [], "count": 0, "note": ""}
    assert "排程與自動化" not in admin.format_summary(plain)


def test_upgrade_diff_flags_new_or_changed_automation(tmp_path):
    from synox.packs import upgrade
    old_raw = cli_raw(schedule=[{"id": "nightly", "command": "tidy", "at": "02:00", "every": "day"},
                                {"id": "same", "command": "tidy", "every": "6 h"},
                                {"id": "gone", "command": "tidy", "every": "1 h"},
                                {"id": "asks", "command": "tidy", "every": "2 h", "mode": "pending"}],
                      on=[{"id": "after", "when": {"task": "system.heartbeat", "state": "ok"}, "command": "tidy"}])
    new_raw = cli_raw(version="0.2.0",
                      schedule=[{"id": "nightly", "command": "summary", "at": "03:00", "every": "day",
                                 "args": {"days": 7}},
                                {"id": "same", "command": "tidy", "every": "6 h", "title": "換個名字"},
                                {"id": "asks", "command": "tidy", "every": "2 h"},
                                {"id": "fresh", "command": "tidy", "every": "15 min"}],
                      on=[{"id": "after", "when": {"task": "system.heartbeat", "state": ["ok", "failed"]},
                           "command": "tidy"}])
    old = validate(old_raw, str(_pack_folder(tmp_path, old_raw, "old")), strict=True)
    new = validate(new_raw, str(_pack_folder(tmp_path, new_raw, "new")), strict=True)
    got = {c["text"]: c["alert"] for c in upgrade.diff_manifests(old, new) if c["kind"].startswith("automation")}
    assert got == {
        "新增排程（會以你的身分自動跑）：⏰ fresh：每 15 分鐘 跑指令 tidy": True,
        "拿掉排程 gone": False,
        "排程 asks 改了：原本要等你按，新版到點自動跑": True,
        "排程 nightly 改了：指令 tidy → summary；參數 （沒有） → days=7；時間 每天 02:00 → 每天 03:00": True,
        "排程 same 的其他設定改了": False,
        "連動 after 改了：觸發 system.heartbeat 變成 ok → system.heartbeat 變成 ok／failed": True,
    }
    assert not [c for c in upgrade.diff_manifests(old, old) if c["kind"].startswith("automation")]
