# -*- coding: utf-8 -*-
"""外部入口的命令列與 MCP 伺服器（ADR 0071 決定 1、12）：短指令的形狀、--json 信封、exit code、找不到 SYNOX 時怎麼說、
`synox hub off` 只能關、SKILL.md、MCP 新舊兩代的握手與工具。命令列的請求直接交給 HubService.handle（收發資料夾另外測）。"""
import argparse
import io
import json

import pytest

from isdtelekit.testing import OWNER_ID

from synox import hub
from synox.hub import cli, client as client_mod, mcp_server, protocol as P, skill
from synox.hub.client import Connection


class LocalConn:
    """假的連線：請求直接交給 service.handle（跳過收發資料夾），非同步的事等 app.tasks 做完。"""
    ok = True

    def __init__(self, bot, service):
        self.bot, self.service = bot, service
        self.sent = []

    def request(self, op, args=None, *, client="cli", timeout=30.0):
        self.sent.append((op, dict(args or {}), client))
        out = self.service.handle(op, dict(args or {}), client)
        self.bot.app.tasks.wait(10)
        return out


@pytest.fixture
def conn(make_bot):
    def factory(script=None, *, write=False):
        bot = make_bot(script)
        service = hub.of(bot.app)
        service._elevated = (lambda: False)
        service.settings.enable(days=30, write=write, by=OWNER_ID, via="test")
        service.on_change()
        return LocalConn(bot, service)
    return factory


def _ns(**kw):
    base = {"json": False, "client": "", "start": False, "config": ""}
    base.update(kw)
    return argparse.Namespace(**base)


def _run(fn, conn_obj, capsys, **kw):
    code = fn(_ns(**kw), connect=lambda *_a, **_k: conn_obj)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_split_words():
    assert cli.split_words([]) == ("", "", {}, [])
    assert cli.split_words(["note"]) == ("note", "", {}, [])
    assert cli.split_words(["Note", "Add", "text=買 牛奶", "多的"]) == ("note", "add", {"text": "買 牛奶"}, ["多的"])
    assert cli.split_words(["note__add", "text=x"]) == ("note__add", "", {"text": "x"}, [])
    assert cli.split_words(["note", "text=x"]) == ("note", "", {"text": "x"}, [])


def test_call_lists_tools_then_one_tool_then_runs(conn, capsys):
    c = conn()
    code, out, _ = _run(cli.cmd_call, c, capsys, words=[], wait=10)
    assert code == 0 and "note" in out and "synox call <工具>" in out
    code, out, _ = _run(cli.cmd_call, c, capsys, words=["note"], wait=10)
    assert code == 0 and "text=…" in out and "必填" in out
    code, out, _ = _run(cli.cmd_call, c, capsys, words=["note", "list"], wait=10)
    assert code == 0 and "還沒有筆記" in out


def test_call_json_envelope_and_exit_codes(conn, capsys):
    c = conn()
    code, out, _ = _run(cli.cmd_call, c, capsys, words=["note", "add", "text=x"], wait=10, json=True)
    env = json.loads(out)
    assert code == 5 and env["status"] == "input_required" and env["task"].startswith("t-")
    assert env[P.KEY] == 1 and "error" in env
    code, out, err = _run(cli.cmd_call, c, capsys, words=["nope", "x"], wait=10)
    assert code == 4 and "沒有這個工具" in err and out == ""
    code, out, _ = _run(cli.cmd_call, c, capsys, words=["note", "rm", "n=abc"], wait=10, json=True)
    assert code == 4 and json.loads(out)["error"]["code"] == "gate4"


def test_not_running_and_hub_off_messages(capsys, tmp_path):
    down = Connection(False, error=P.error("not_running"))
    code = cli.cmd_call(_ns(words=["note", "list"], wait=5), connect=lambda *a, **k: down)
    assert code == 3 and "--start" in capsys.readouterr().err
    off = Connection(False, error=P.error("hub_off"))
    code = cli.cmd_do(_ns(text="x", title="", wait=None, json=True), connect=lambda *a, **k: off)
    assert code == 3 and json.loads(capsys.readouterr().out)["error"]["code"] == "hub_off"


def test_connect_tells_not_running_from_hub_off(tmp_path):
    data = str(tmp_path / "data")
    out = client_mod.connect(data_dir=data, running=lambda d: False)
    assert not out.ok and out.error["error"]["code"] == "not_running"
    out = client_mod.connect(data_dir=data, running=lambda d: True)
    assert not out.ok and out.error["error"]["code"] == "hub_off"
    started = []
    t = [0.0]
    out = client_mod.connect(data_dir=data, start=True, running=lambda d: bool(started), starter=started.append,
                             sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0], wait=30)
    assert started and not out.ok and out.error["error"]["code"] == "hub_off"   # 開起來了，但外部入口沒開


def test_connect_uses_state_json_when_listening(tmp_path):
    from synox.hub import paths
    from synox.hub.spool import Spool
    data = str(tmp_path / "data")
    sp = Spool(paths.root_for(data))
    sp.prepare()
    sp.write_state({"pid": 4242, "enabled": True})
    assert client_mod.connect(data_dir=data, alive=lambda pid: pid == 4242).ok
    assert not client_mod.connect(data_dir=data, alive=lambda pid: False, running=lambda d: False).ok


def test_do_and_task_commands(conn, capsys):
    c = conn(["好的，做完了。"])
    code, out, _ = _run(cli.cmd_do, c, capsys, text="幫我說好", title="", wait=None)
    assert code == 0 and "t-" in out and "synox task" in out
    tid = c.sent[-1] and c.service.tasks.recent(1)[0]["id"]
    code, out, _ = _run(cli.cmd_task, c, capsys, id=tid, wait=None, cancel=False, json=True)
    env = json.loads(out)
    assert code == 0 and env["status"] == "completed" and "做完了" in env["answer"]
    code, out, _ = _run(cli.cmd_task, c, capsys, id="", wait=None, cancel=False)
    assert tid in out and "好的，做完了" not in out                  # 清單只列狀態，不列答案
    code, _out, _err = _run(cli.cmd_task, c, capsys, id="bad", wait=None, cancel=False)
    assert code == P.EXIT_USAGE


def test_do_wait_returns_the_answer(conn, capsys):
    c = conn(["影片都下載好了。"])
    code, out, _ = _run(cli.cmd_do, c, capsys, text="下載影片", title="", wait=5.0, json=True)
    env = json.loads(out)
    assert code == 0 and env["status"] == "completed" and "下載好了" in env["answer"]


def test_wait_times_out_as_working():
    class Slow:
        ok = True

        def request(self, op, args=None, **kw):
            return {**P.ok(task="t-12345678"), "status": "working"}
    t = [0.0]
    out = cli._wait_task(Slow(), "t-12345678", 5, "cli", sleep=lambda s: t.__setitem__(0, t[0] + s),
                         clock=lambda: t[0])
    assert out["error"]["code"] == "timeout" and P.exit_code(out) == P.EXIT_WORKING


def test_hub_off_from_the_terminal_and_status(make_bot, capsys, monkeypatch):
    bot = make_bot()
    service = hub.of(bot.app)
    service._elevated = (lambda: False)
    service.settings.enable(days=30, write=False, by=OWNER_ID, via="test")
    service.on_change()
    service.tick()                                              # SYNOX 那一端：寫 state.json
    monkeypatch.setattr(client_mod, "load_config", lambda path="": bot.app.extras["synox_config"])
    assert cli.cmd_hub(argparse.Namespace(hub_cmd="status", generic=False, json=True, config="")) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["enabled"] is True and st["listening"] is True and st["write"] is False
    assert cli.cmd_hub(argparse.Namespace(hub_cmd="off", generic=False, json=False, config="")) == 0
    assert "關掉了" in capsys.readouterr().out
    assert service.tick() == "關著"                             # SYNOX 下一次看到記號就關
    assert service.settings.read()["enabled"] is False and service.settings.read()["via"] == "cli"
    assert cli.cmd_hub(argparse.Namespace(hub_cmd="status", generic=False, json=True, config="")) == 0
    assert json.loads(capsys.readouterr().out)["enabled"] is False
    with pytest.raises(SystemExit):                             # 終端機沒有「打開」
        from synox.__main__ import main
        main(["hub", "on"])


def test_skill_file_is_valid_agent_skills_frontmatter(capsys):
    text = skill.text(generic=True)
    head = text.split("---")[1]
    fields = dict(line.split(": ", 1) for line in head.strip().splitlines())
    assert fields["name"] == "synox" and len(fields["description"]) <= 160
    assert ": " not in fields["description"]                     # 純 YAML 值，不用引號
    assert "<SYNOX>" in text and "input_required" in text and "驗證碼" in text
    assert cli.cmd_hub(argparse.Namespace(hub_cmd="skill", generic=True, json=False, config="")) == 0
    assert capsys.readouterr().out.startswith("---\nname: synox")


def test_main_routes_the_new_commands(monkeypatch):
    from synox import __main__ as entry
    seen = []
    monkeypatch.setitem(cli.HANDLERS, "call", lambda args: seen.append(args.words) or 0)
    assert entry.main(["call", "note", "list", "--json"]) == 0
    assert seen == [["note", "list"]]


# ── MCP ──

def _rpc(server, method, params=None, mid=1):
    return server.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


def test_mcp_legacy_handshake_and_tools(conn):
    c = conn()
    server = mcp_server.Server(lambda: c)
    out = _rpc(server, "initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "Claude Code"},
                                      "capabilities": {}})
    assert out["result"]["protocolVersion"] == "2025-06-18" and out["result"]["serverInfo"]["name"] == "synox"
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = _rpc(server, "tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == ["synox_tools", "synox_call", "synox_do", "synox_task", "synox_cancel"]
    res = _rpc(server, "tools/call", {"name": "synox_call", "arguments": {"tool": "note", "action": "list"}})["result"]
    assert res["isError"] is False and "還沒有筆記" in res["structuredContent"]["text"]
    assert json.loads(res["content"][0]["text"])["status"] == "completed"
    assert c.sent[-1][2] == "mcp:claude-code"                     # 客戶端名字＝自稱，進紀錄
    unknown = _rpc(server, "tools/call", {"name": "rm_rf", "arguments": {}})
    assert unknown["error"]["code"] == -32602
    assert _rpc(server, "resources/list")["error"]["code"] == -32601
    old = _rpc(server, "initialize", {"protocolVersion": "1999-01-01"})
    assert old["result"]["protocolVersion"] == mcp_server.LEGACY_VERSIONS[0]


def test_mcp_new_era_discover_meta_and_bad_version(conn):
    c = conn()
    server = mcp_server.Server(lambda: c)
    meta = {"_meta": {mcp_server.META_VERSION: "2026-07-28", mcp_server.META_CLIENT: {"name": "Codex"}}}
    disc = _rpc(server, "server/discover", meta)["result"]
    assert disc["resultType"] == "complete" and disc["supportedVersions"] == ["2026-07-28"]
    assert disc["ttlMs"] > 0 and disc["cacheScope"] == "private" and "tools" in disc["capabilities"]
    assert disc["_meta"][mcp_server.META_SERVER]["name"] == "synox"
    listed = _rpc(server, "tools/list", meta)["result"]
    assert listed["resultType"] == "complete" and listed["ttlMs"] > 0
    res = _rpc(server, "tools/call", {**meta, "name": "synox_tools", "arguments": {"tool": "note"}})["result"]
    assert res["resultType"] == "complete" and res["structuredContent"]["tools"][0]["name"] == "note"
    assert c.sent[-1][2] == "mcp:codex"
    bad = _rpc(server, "tools/list", {"_meta": {mcp_server.META_VERSION: "2030-01-01"}})
    assert bad["error"]["code"] == -32022 and bad["error"]["data"]["supported"] == ["2026-07-28"]


def test_mcp_task_flow_and_errors(conn):
    c = conn(["做完了。"])
    server = mcp_server.Server(lambda: c, sleep=lambda s: None)
    started = _rpc(server, "tools/call", {"name": "synox_do", "arguments": {"task": "說做完了"}})["result"]
    tid = started["structuredContent"]["task"]
    got = _rpc(server, "tools/call", {"name": "synox_task", "arguments": {"id": tid, "wait_seconds": 5}})["result"]
    assert got["structuredContent"]["status"] == "completed" and got["isError"] is False
    listed = _rpc(server, "tools/call", {"name": "synox_task", "arguments": {}})["result"]
    assert listed["structuredContent"]["tasks"][0]["task"] == tid
    refused = _rpc(server, "tools/call", {"name": "synox_call", "arguments": {"tool": "nope"}})["result"]
    assert refused["isError"] is True and refused["structuredContent"]["error"]["code"] == "unknown_tool"


def test_mcp_reports_synox_not_running_as_a_tool_error():
    server = mcp_server.Server(lambda: Connection(False, error=P.error("not_running")))
    res = _rpc(server, "tools/call", {"name": "synox_tools", "arguments": {}})["result"]
    assert res["isError"] is True and res["structuredContent"]["error"]["code"] == "not_running"
    assert _rpc(server, "tools/list")["result"]["tools"]          # 清單不用 SYNOX 在跑


def test_mcp_stdio_loop_parses_lines_and_survives_garbage(conn):
    c = conn()
    server = mcp_server.Server(lambda: c)
    lines = [b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}}',
             b"not json", b"",
             b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
             b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}']
    out = io.BytesIO()
    assert mcp_server.run(server, io.BytesIO(b"\n".join(lines) + b"\n"), out) == 0
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r.get("id") for r in replies] == [1, None, 2]
    assert replies[1]["error"]["code"] == -32700


def test_mcp_drops_an_oversized_line_once(conn):
    c = conn()
    server = mcp_server.Server(lambda: c)
    big = b'{"jsonrpc":"2.0","id":9,"method":"tools/list","pad":"' + b"x" * (mcp_server.MAX_LINE + 10) + b'"}'
    lines = big + b"\n" + b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
    out = io.BytesIO()
    mcp_server.run(server, io.BytesIO(lines), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r.get("id") for r in replies] == [None, 2] and replies[0]["error"]["code"] == -32600
