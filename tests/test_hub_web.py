# -*- coding: utf-8 -*-
"""網頁的外部入口開關與任務清單（ADR 0071 決定 9；hub/web.py、static/hub.js）：只有擁有者、打開只收這台電腦的請求、
開了「危險的動作要先解鎖」就要先解鎖、關掉哪裡都可以、每次都記安全紀錄。直接呼叫 WebUI.handle，不開埠。"""
import json
import os
import shutil
import subprocess

import pytest

from synox import guard, hub
from synox.guard.testing import Clock, code_for, use_clock

from conftest import OTHER_ID
from test_web import Client

pytestmark = pytest.mark.usefixtures("no_sockets")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def web(bot, host="127.0.0.1:8830", who=None):
    ui = bot.app.extras["synox_web"]
    c = Client(ui, host=host)
    c.login(who if who is not None else bot.app.config.owner_id)
    return ui, c


def test_needs_login_and_owner(make_bot):
    bot = make_bot(raw={"mode": "server"})
    ui = bot.app.extras["synox_web"]
    assert ui.handle("GET", "/api/hub", {"Host": "127.0.0.1:8830"})[0] == 401
    bot.app.users.get_or_create(OTHER_ID)
    _ui, member = web(bot, who=OTHER_ID)
    status, data = member.get("/api/hub")
    assert status == 403 and data["code"] == "owner"


def test_status_then_turn_on_here_and_off(make_bot):
    bot = make_bot()
    service = hub.of(bot.app)
    service._elevated = (lambda: False)
    _ui, c = web(bot)
    status, d = c.get("/api/hub")
    assert status == 200 and d["enabled"] is False and d["here"] is True and d["days"] == [1, 7, 30, 90]
    status, d = c.post("/api/hub/settings", {"enabled": True, "days": 7, "write": False})
    assert status == 200 and d["enabled"] is True and d["write"] is False
    task = bot.app.extras["synox_runtime"].loop.tasks[hub.service.TASK_ID]
    assert task.interval == hub.service.INTERVAL                 # 打開＝每秒排
    status, d = c.post("/api/hub/settings", {"enabled": True, "days": 3})
    assert status == 400                                         # 只能選 1／7／30／90
    status, d = c.post("/api/hub/settings", {"enabled": False})
    assert status == 200 and d["enabled"] is False
    audit = open(os.path.join(bot.app.extras["synox_config"].data_dir, "security_audit.jsonl"), encoding="utf-8").read()
    assert "hub_settings" in audit and "on" in audit and "off" in audit


def test_turning_on_is_refused_when_not_this_computer(make_bot):
    bot = make_bot()
    _ui, c = web(bot)
    status, _h, body = c.raw("POST", "/api/hub/settings", json.dumps({"enabled": True, "days": 30}).encode(),
                             headers={"X-Forwarded-For": "203.0.113.9"})
    assert status == 403 and json.loads(body)["code"] == "not_here"
    assert hub.of(bot.app).settings.active()[0] is False
    hub.of(bot.app).settings.enable(days=30, write=False, by=bot.app.config.owner_id, via="test")
    status, _h, body = c.raw("POST", "/api/hub/settings", json.dumps({"write": True}).encode(),
                             headers={"X-Forwarded-For": "203.0.113.9"})
    assert status == 403                                         # 放寬（直接寫入）也一樣
    status, _h, body = c.raw("POST", "/api/hub/settings", json.dumps({"enabled": False}).encode(),
                             headers={"X-Forwarded-For": "203.0.113.9"})
    assert status == 200 and json.loads(body)["enabled"] is False     # 關掉哪裡都可以


def test_turning_on_asks_for_unlock_when_danger_is_protected(make_bot):
    bot = make_bot()
    _ui, c = web(bot)
    clock = Clock()
    use_clock(guard.of(bot.app).stepup, clock)
    status, data = c.post("/api/stepup/begin")
    secret = data["secret"].replace(" ", "")
    status, _done = c.post("/api/stepup/confirm", {"code": code_for(secret, clock), "protect": True})
    assert status == 200
    c.post("/api/stepup/lock")
    status, d = c.post("/api/hub/settings", {"enabled": True, "days": 30})
    assert status == 403 and d["code"] == "stepup"
    assert hub.of(bot.app).settings.active()[0] is False


def test_task_list_and_cancel(make_bot):
    bot = make_bot(["好"])
    service = hub.of(bot.app)
    service._elevated = (lambda: False)
    service.settings.enable(days=30, write=False, by=bot.app.config.owner_id, via="test")
    service._ai_slots.acquire()
    try:
        started = service.handle("task.start", {"text": "排隊的那件"}, "claude-code")
        _ui, c = web(bot)
        status, d = c.get("/api/hub")
        row = d["tasks"][0]
        assert row["task"] == started["task"] and row["client"] == "claude-code" and "answer" not in row
        status, out = c.post("/api/hub/cancel", {"id": started["task"]})
        assert status == 200 and out["task"]["status"] == "cancelled"
        assert c.post("/api/hub/cancel", {"id": "nope"})[0] == 400
    finally:
        service._ai_slots.release()
    bot.app.tasks.wait(10)


def test_page_has_the_card_and_safe_js():
    with open(os.path.join(ROOT, "src", "synox", "web", "static", "app.html"), encoding="utf-8") as f:
        html = f.read()
    assert 'id="set-hub"' in html and "INCLUDE:hub.js" in html and "SynoxHub.init" in html
    with open(os.path.join(ROOT, "src", "synox", "web", "static", "hub.js"), encoding="utf-8") as f:
        js = f.read()
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert bad not in js, bad


def test_hub_js_with_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("這台沒有 node：tests/js/test_hub.js 沒跑")
    proc = subprocess.run([node, os.path.join(ROOT, "tests", "js", "test_hub.js")], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
