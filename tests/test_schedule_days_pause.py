# -*- coding: utf-8 -*-
"""排程指令的限定星期與連續失敗自動暫停（docs/adr/0076、docs/schedule.md）＋ schedule.json 的資料版本（ADR 0044）。

假時鐘（tick 直接給時間）、假通道（FakeChannel）、不開埠、不叫真的 AI、不開任何外部程式。
"""

import json
import os
from datetime import datetime, timedelta

import pytest

from synox.datastore.versioned import BACKUP_DIR, TooNewError
from synox.schedule import days as days_mod
from synox.schedule.runner import RESUME_PREFIX
from synox.schedule.store import SCHEDULE, ScheduleStore
from synox.vault import Vault

# 2027-01-04 是週一
MON = datetime(2027, 1, 4, 8, 0, 5)
SAT = datetime(2027, 1, 9, 8, 0, 5)


def _runner(bot):
    return bot.app.extras["synox_schedule_runner"]


def _store(bot):
    from synox.schedule.commands import store_for
    return store_for(bot.app)


# ── 解析與顯示 ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("spec,want", [
    ("平日", [0, 1, 2, 3, 4]), ("weekdays", [0, 1, 2, 3, 4]), ("週末", [5, 6]), ("weekend", [5, 6]),
    ("mon,wed,fri", [0, 2, 4]), ("一,三,五", [0, 2, 4]), ("週六", [5]), ("禮拜天", [6]), ("sun", [6]),
    ("fri,mon,mon", [0, 4]), ("每天", []), ("all", []),
])
def test_parse_days(spec, want):
    assert days_mod.parse_days(spec) == want


@pytest.mark.parametrize("bad", ["", "someday", "一,八", "mon,xyz", "8"])
def test_parse_days_rejects(bad):
    assert days_mod.parse_days(bad) is None
    assert days_mod.check_days(bad) == days_mod.DAYS_HELP


def test_when_text():
    assert days_mod.when_text({"time": "08:00"}) == "每天 08:00"
    assert days_mod.when_text({"time": "08:00", "days": [0, 1, 2, 3, 4]}) == "平日 08:00"
    assert days_mod.when_text({"time": "08:00", "days": [5, 6]}) == "週末 08:00"
    assert days_mod.when_text({"time": "08:00", "days": [0, 2, 4]}) == "每週一、三、五 08:00"
    assert days_mod.when_text({"time": "08:00", "days": list(range(7))}) == "每天 08:00"
    assert days_mod.when_text({"time": "08:00", "date": "2027-01-05"}) == "2027-01-05 08:00（一次）"


def test_next_at_skips_days_and_paused():
    it = {"time": "08:00", "days": [0]}                                    # 只有週一
    assert days_mod.next_at(it, SAT) == datetime(2027, 1, 11, 8, 0)
    assert days_mod.next_at(it, MON.replace(hour=7)) == datetime(2027, 1, 4, 8, 0)
    assert days_mod.next_at({**it, "last_run": "2027-01-04"}, MON) == datetime(2027, 1, 11, 8, 0)
    assert days_mod.next_at({**it, "paused": "denied"}, SAT) is None


# ── 資料版本（ADR 0044）─────────────────────────────────────────────────

OLD = [{"id": 1, "kind": "command", "time": "21:00", "date": "", "text": "", "command": "/money_month", "owner": 1,
        "last_run": "", "created": 1},
       {"id": 2, "kind": "remind", "v": 2, "repeat": "daily", "text": "吃藥", "status": "pending"}]


def test_migration_step_wraps_and_is_idempotent():
    assert SCHEDULE.gaps() == []
    one = SCHEDULE.upgrade_data({"items": json.loads(json.dumps(OLD))})
    assert one == {"schema_version": 1, "items": OLD}                     # 舊的項目一個字都不改
    assert SCHEDULE.upgrade_data(one) == one
    broken = {"items": [{**OLD[0], "days": [9, 0, 0, "x", True], "fails": -3, "paused": 5}]}
    fixed = SCHEDULE.upgrade_data(broken)["items"][0]
    assert fixed["days"] == [0] and fixed["fails"] == 0 and fixed["paused"] == ""
    assert SCHEDULE.upgrade_data({"items": "nope"})["items"] == []


def test_old_list_file_is_upgraded_with_a_backup(tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps(OLD, ensure_ascii=False), encoding="utf-8")
    store = ScheduleStore(str(tmp_path))
    assert [it["id"] for it in store.items("command")] == [1]
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1 and data["items"] == OLD
    backups = os.listdir(tmp_path / BACKUP_DIR)
    assert len(backups) == 1 and backups[0].startswith("schedule.json.v0.")
    store.add("command", "07:00", 1, command="/x", days=[4, 0])          # 寫的一律是 1 版
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1 and data["items"][-1]["days"] == [0, 4]


def test_old_encrypted_file_is_upgraded(tmp_path):
    vault = Vault(b"k" * 32, str(tmp_path))
    vault.save_json("schedule", OLD)                                      # 以前：保管箱裡直接一個清單
    store = ScheduleStore(str(tmp_path), vault)
    assert len(store.raw_items()) == 2
    assert vault.load_json("schedule") == {"schema_version": 1, "items": OLD}
    assert os.listdir(tmp_path / BACKUP_DIR)


def test_list_written_by_an_older_program_is_still_read(tmp_path):
    """升級後舊版程式（例如退回舊版）又寫回清單：照 0 版在記憶體裡升著讀，下次寫回 1 版。"""
    store = ScheduleStore(str(tmp_path))
    store.add("command", "07:00", 1, command="/x")
    (tmp_path / "schedule.json").write_text(json.dumps(OLD, ensure_ascii=False), encoding="utf-8")
    assert [it["id"] for it in store.raw_items()] == [1, 2]
    store.mark_run(1, "2027-01-04")
    assert json.loads((tmp_path / "schedule.json").read_text(encoding="utf-8"))["schema_version"] == 1


def test_too_new_file_is_not_read_or_written(tmp_path):
    path = tmp_path / "schedule.json"
    newer = {"schema_version": 99, "items": [{"id": 1, "kind": "command", "time": "08:00", "command": "/x"}]}
    path.write_text(json.dumps(newer), encoding="utf-8")
    before = path.read_bytes()
    store = ScheduleStore(str(tmp_path))
    with pytest.raises(TooNewError):
        store.items("command")
    with pytest.raises(TooNewError):
        store.add("command", "09:00", 1, command="/y")
    assert path.read_bytes() == before and not (tmp_path / BACKUP_DIR).exists()


# ── 限定星期 ─────────────────────────────────────────────────────────────

def test_schedule_add_with_weekdays_runs_only_on_those_days(make_bot, owner):
    bot = make_bot()
    bot.say(owner, "/money 50 早餐")
    bot.say(owner, "/schedule_add 08:00 /money_month days=平日")
    assert "平日 08:00 替你執行：/money_month" in bot.last(owner)
    bot.say(owner, "/schedule_list")
    assert "1. 平日 08:00  /money_month" in bot.last(owner)
    runner = _runner(bot)
    n = len(bot.texts(owner))
    assert runner.tick(SAT) == []                                         # 週六：不跑
    assert runner.tick(SAT + timedelta(hours=3)) == []                    # 也不算錯過（不說「沒有跑到」）
    assert len(bot.texts(owner)) == n
    assert runner.next_wake(SAT).replace(tzinfo=None) == datetime(2027, 1, 11, 8, 0)
    assert len(runner.tick(datetime(2027, 1, 11, 8, 0, 5))) == 1          # 週一：跑
    assert "共 50 元" in bot.last(owner)


def test_schedule_add_days_validation(make_bot, owner):
    bot = make_bot()
    bot.say(owner, "/schedule_add 08:00 /money_month days=someday")
    assert days_mod.DAYS_HELP in bot.last(owner)
    day = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
    bot.say(owner, f"/schedule_add 08:00 /money_month days=平日 date={day}")
    assert "只能選一個" in bot.last(owner)
    assert _store(bot).items("command") == []


# ── 連續失敗自動暫停 ─────────────────────────────────────────────────────

def _broken(bot, owner):
    """一筆每次都跑不成的排程（指令不存在：建立後工具被拿掉的情形）。"""
    return _store(bot).of(owner).add("command", "08:00", owner, command="/gone_away")


def test_three_failures_pause_and_notify_with_a_resume_button(make_bot, owner):
    bot = make_bot()
    item = _broken(bot, owner)
    runner = _runner(bot)
    for d in range(days_mod.PAUSE_AFTER):
        runner.tick(MON + timedelta(days=d))
    [it] = _store(bot).items("command")
    assert it["fails"] == days_mod.PAUSE_AFTER and it["paused"]
    text = bot.last(owner)
    assert "連續 3 次跑不成" in text and "/schedule_resume 1" in text and "/gone_away" in text
    assert bot.buttons(owner) == [f"{RESUME_PREFIX}{item['id']}"]
    n = len(bot.texts(owner))
    assert runner.tick(MON + timedelta(days=3)) == []                     # 暫停中：不跑、不說錯過
    assert runner.tick(MON + timedelta(days=4, hours=3)) == []
    assert len(bot.texts(owner)) == n
    assert runner.next_wake(MON + timedelta(days=3)) is None or \
        runner.next_wake(MON + timedelta(days=3)).replace(tzinfo=None) != datetime(2027, 1, 8, 8, 0)
    bot.say(owner, "/schedule_list")
    assert "⏸ 暫停中（連續 3 次跑不成）" in bot.last(owner)


def test_resume_by_command(make_bot, owner):
    bot = make_bot()
    _broken(bot, owner)
    runner = _runner(bot)
    for d in range(3):
        runner.tick(MON + timedelta(days=d))
    bot.say(owner, "/schedule_resume 1")
    assert "恢復了" in bot.last(owner)
    [it] = _store(bot).items("command")
    assert not it.get("paused") and it["fails"] == 0
    bot.say(owner, "/schedule_resume 1")
    assert "本來就沒有暫停" in bot.last(owner)
    bot.say(owner, "/schedule_resume 9")
    assert "沒有第 9 個" in bot.last(owner)


def test_resume_by_button_only_for_the_owner_of_the_schedule(make_bot, owner):
    from conftest import OTHER_ID
    bot = make_bot()
    item = _broken(bot, owner)
    runner = _runner(bot)
    for d in range(3):
        runner.tick(MON + timedelta(days=d))
    data = f"{RESUME_PREFIX}{item['id']}"
    bot.press(OTHER_ID, data, chat_id=owner)                              # 別人按：dispatcher 先擋（個人版只有擁有者）
    assert _store(bot).items("command")[0]["paused"]
    bot.press(owner, data)
    assert "恢復了" in bot.last(owner)
    assert not _store(bot).items("command")[0].get("paused")


def test_success_resets_the_failure_count(make_bot, owner):
    bot = make_bot()
    bot.say(owner, "/schedule_add 08:00 /money_month")
    store = _store(bot)
    [it] = store.items("command")
    store.update_command(it["id"], lambda x: {**x, "fails": 2})
    _runner(bot).tick(MON)
    assert store.items("command")[0]["fails"] == 0 and not store.items("command")[0].get("paused")


def test_record_outcome_counts_and_pauses_once(tmp_path):
    store = ScheduleStore(str(tmp_path))
    it = store.add("command", "08:00", 1, command="/x")
    assert store.record_outcome(it["id"], True, 3, "denied") is None
    assert store.record_outcome(it["id"], True, 3, "denied") is None
    paused = store.record_outcome(it["id"], True, 3, "denied", now=123)
    assert paused["paused"] == "denied" and paused["paused_at"] == 123 and paused["fails"] == 3
    assert store.record_outcome(it["id"], True, 3, "denied") is None       # 已經暫停：不再通知
    assert store.resume(it["id"])["fails"] == 0


# ── 網頁總表（ADR 0061）────────────────────────────────────────────────

def test_agenda_shows_paused_and_resume_goes_through_the_original_check(make_bot, owner):
    from test_web import Client, ui_of
    bot = make_bot()
    _broken(bot, owner)
    for d in range(3):
        _runner(bot).tick(MON + timedelta(days=d))
    c = Client(ui_of(bot))
    c.login(owner)
    status, data = c.get("/api/agenda")
    got = {it["id"]: it for it in data["items"]}
    row = next(v for k, v in got.items() if k.startswith("command:"))
    assert row["state"] == "paused" and row["actions"] == ["resume", "delete"] and "暫停" in row["detail"]
    assert row["last_result"] == "failed" and row["next_at"] is None
    status, r = c.post(f"/api/agenda/{row['id']}/resume")
    assert status == 200 and "恢復了" in r["message"]
    assert not _store(bot).items("command")[0].get("paused")
    status, r = c.post(f"/api/agenda/{row['id']}/resume")
    assert status == 200 and "本來就沒有暫停" in r["message"]


def test_pack_declared_schedules_keep_the_15_minute_floor():
    """工具宣告的排程（ADR 0061）不在這次的改變裡：最短 15 分鐘照舊。"""
    from synox.packs import automation
    assert automation.MIN_INTERVAL_MIN == 15
