# -*- coding: utf-8 -*-
"""工具協定（ADR 0068、docs/tool-protocol.md）的作者端：SDK 的 progress／heartbeat／cancelled／result／failure／notify，
與 `synox-sdk check --output／--exec` 的一致性檢查（判對、判錯）。子程序都是本機的 Python，不連網、不開埠。"""
import io
import json
import os
import sys

import pytest

from synox import sdk
from synox.sdk import author, notes, protocol


class Stream(io.StringIO):
    """記下每次 flush 時已經寫了多少（確認每一行印完馬上 flush）。"""

    def __init__(self):
        super().__init__()
        self.flushed_at = []

    def flush(self):
        self.flushed_at.append(len(self.getvalue()))
        super().flush()


# ── SDK：進度、心跳、取消 ───────────────────────────────────────────────

def test_progress_and_heartbeat_lines_are_flushed_one_by_one(monkeypatch):
    monkeypatch.delenv("SYNOX_CANCEL_FILE", raising=False)
    out = Stream()
    author.progress(1, 10, "轉第 1 段", out=out)
    author.heartbeat(out=out)
    author.progress(2.5, out=out)
    lines = out.getvalue().splitlines()
    assert [json.loads(x) for x in lines] == [
        {"synox": "progress", "progress": 1, "total": 10, "message": "轉第 1 段"},
        {"synox": "heartbeat"},
        {"synox": "progress", "progress": 2.5}]
    ends = [len("\n".join(lines[:i + 1])) + 1 for i in range(3)]
    assert out.flushed_at == ends                      # 每一行寫完就 flush，不等緩衝滿


def test_progress_rejects_bad_numbers_and_clips_message():
    out = io.StringIO()
    for bad in (-1, float("nan"), float("inf"), True, "3"):
        with pytest.raises(ValueError):
            author.progress(bad, out=out)
    with pytest.raises(ValueError):
        author.progress(1, total=-2, out=out)
    author.progress(1, message="字" * 500 + "\n第二行", out=out)
    msg = json.loads(out.getvalue().splitlines()[-1])["message"]
    assert len(msg) == author.EVENT_MESSAGE_MAX and "\n" not in msg


def test_cancel_file_stops_the_work(tmp_path, monkeypatch):
    flag = tmp_path / "cancel"
    monkeypatch.setenv("SYNOX_CANCEL_FILE", str(flag))
    out = io.StringIO()
    assert author.cancelled() is False
    author.heartbeat(out=out)
    flag.write_text("")
    assert author.cancelled() is True
    with pytest.raises(author.Cancelled) as e:
        author.progress(3, out=out)
    assert e.value.code == "cancelled"
    assert isinstance(e.value, author.ToolError)       # 沒接＝@tool 的失敗信封
    monkeypatch.delenv("SYNOX_CANCEL_FILE")
    assert author.cancelled() is False                  # 沒給＝永遠不會被叫停


def test_cancelled_inside_tool_becomes_a_failure_envelope(tmp_path, monkeypatch):
    flag = tmp_path / "cancel"
    flag.write_text("")
    monkeypatch.setenv("SYNOX_CANCEL_FILE", str(flag))

    @author.tool("WRITE")
    def work():
        """做事。"""
        author.heartbeat(out=io.StringIO())
        return "沒停"

    out = io.StringIO()
    assert author.run_cli(["work", "--json"], out=out, tools=[work]) == 1
    assert json.loads(out.getvalue().splitlines()[-1])["code"] == "cancelled"


def test_no_event_lines_in_mcp_mode(monkeypatch):
    out = io.StringIO()
    monkeypatch.setattr(author, "_MCP_CONFIRM", "")    # 正在處理一個 MCP tools/call：stdout 是 JSON-RPC
    author.progress(1, out=out)
    author.heartbeat(out=out)
    assert out.getvalue() == ""


def test_result_and_failure_print_the_last_line_and_return_exit_codes():
    out = Stream()
    assert author.result({"n": 3}, "做好了", out=out) == 0
    assert author.failure("not_found", "找不到這個檔", retry_after=30, out=out) == 1
    ok, bad = [json.loads(x) for x in out.getvalue().splitlines()]
    assert ok == {"ok": True, "message": "做好了", "data": {"n": 3}}
    assert bad["ok"] is False and bad["code"] == "not_found" and bad["failure"]["v"] == 1
    assert bad["failure"]["retry"] == {"ok": True, "after_s": 30}
    assert len(out.flushed_at) == 2


def test_sdk_version_and_single_file_have_the_new_helpers():
    assert author.SDK_VERSION == "0.2.11"                # 0.2.9：回傳檔案（out_file）；0.2.10：聊天的摘要卡（card）；0.2.11：私人輸出（private）
    single = sdk.single_file_source()
    for name in ("def progress(", "def heartbeat(", "def cancelled(", "def result(", "def failure(", "def inbox_root("):
        assert name in single
    assert "def notify(" not in single            # 會寫檔：放進 pack 會讓第 2 關要求 filesystem 能力（在 synox/sdk/notes.py）


# ── SDK：丟紙條（原子改名） ─────────────────────────────────────────────

def _box(root, name="downloader"):
    for sub in ("new", "tmp"):
        (root / name / sub).mkdir(parents=True)
    return root / name


def test_notify_without_an_open_inbox_returns_false_and_creates_nothing(tmp_path):
    root = tmp_path / "inbox"
    assert notes.notify("下載好了", to="downloader", root=str(root)) is False
    assert not root.exists()


def test_notify_writes_tmp_then_renames_into_new(tmp_path, monkeypatch):
    root = tmp_path / "inbox"
    box = _box(root)
    seen = {}
    real_replace = os.replace

    def spy(src, dst):
        # os.replace 是整個 os 模組的：別的測試留下的背景執行緒（例如提醒存檔）這時也可能叫到。只記這個收件夾裡的
        if not os.path.abspath(str(src)).startswith(str(root)):
            return real_replace(src, dst)
        seen["src"], seen["dst"] = src, dst
        with open(src, "rb") as f:                     # 改名的那一刻，暫存檔已經完整寫好
            seen["blob"] = f.read()
        return real_replace(src, dst)

    monkeypatch.setattr(notes.os, "replace", spy)
    assert notes.notify("下載好了：lecture-03.mp4", to="downloader", level="warn", root=str(root)) is True
    assert os.path.dirname(seen["src"]) == str(box / "tmp")
    assert os.path.dirname(seen["dst"]) == str(box / "new")
    note = json.loads(seen["blob"].decode("utf-8"))
    assert note["v"] == 1 and note["text"] == "下載好了：lecture-03.mp4" and note["level"] == "warn" and note["at"]
    assert os.listdir(box / "tmp") == []
    [name] = os.listdir(box / "new")
    assert author.INBOX_FILE_RE.match(name)


def test_notify_cleans_up_tmp_when_the_rename_fails(tmp_path, monkeypatch):
    root = tmp_path / "inbox"
    box = _box(root)

    def boom(src, dst):
        raise OSError("disk")

    monkeypatch.setattr(notes.os, "replace", boom)
    with pytest.raises(OSError):
        notes.notify("x", to="downloader", root=str(root))
    assert os.listdir(box / "tmp") == [] and os.listdir(box / "new") == []


def test_notify_checks_its_arguments(tmp_path, monkeypatch):
    root = tmp_path / "inbox"
    _box(root)
    monkeypatch.delenv("SYNOX_PACK_NAME", raising=False)
    for kw in ({"to": ""}, {"to": "Bad Name"}, {"to": "../x"}, {"to": "downloader", "level": "alarm"}):
        with pytest.raises(ValueError):
            notes.notify("x", root=str(root), **kw)
    with pytest.raises(ValueError):
        notes.notify("   ", to="downloader", root=str(root))
    monkeypatch.setenv("SYNOX_PACK_NAME", "downloader")    # 從 SYNOX 叫的工具：沒給 to＝自己的名字
    assert notes.notify("字" * 900, root=str(root)) is True
    [name] = os.listdir(root / "downloader" / "new")
    note = json.loads((root / "downloader" / "new" / name).read_text(encoding="utf-8"))
    assert len(note["text"]) == author.NOTE_TEXT_MAX


def test_inbox_root_follows_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNOX_INBOX_DIR", str(tmp_path / "box"))
    assert author.inbox_root() == str(tmp_path / "box")
    monkeypatch.delenv("SYNOX_INBOX_DIR")
    assert author.inbox_root().replace("\\", "/").lower().endswith("synox/inbox")


def test_synox_sdk_notify_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SYNOX_INBOX_DIR", str(tmp_path / "inbox"))
    assert sdk.main(["notify", "--to", "downloader", "好了"]) == 1        # 還沒開
    assert "inbox allow downloader" in capsys.readouterr().out
    _box(tmp_path / "inbox")
    assert sdk.main(["notify", "--to", "downloader", "好了"]) == 0
    assert len(os.listdir(tmp_path / "inbox" / "downloader" / "new")) == 1


# ── synox-sdk check：判對、判錯 ─────────────────────────────────────────

GOOD_L2 = "\n".join([
    "開始了",
    json.dumps({"synox": "progress", "progress": 1, "total": 3, "message": "第 1 段"}),
    json.dumps({"synox": "heartbeat"}),
    json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 2, "total": 3}}),
    json.dumps({"ok": True, "message": "筆記好了", "data": {"path": "notes/a.md"}}),
])


def test_check_accepts_a_good_long_job():
    rep = protocol.check_output(GOOD_L2, 0)
    assert rep.ok and rep.level == "L2" and rep.events == 3
    assert rep.result["message"] == "筆記好了"


def test_check_finds_the_problems():
    bad = "\n".join([
        json.dumps({"synox": "progress", "progress": 2}),
        json.dumps({"synox": "progress", "progress": 2}),          # 沒有變大
        json.dumps({"synox": "progress", "progress": "三"}),        # 不是數字
        json.dumps({"ok": False, "message": "壞了"}),                # 失敗卻沒有 error、結束碼 0
    ])
    rep = protocol.check_output(bad, 0)
    assert not rep.ok and rep.level == "L0"
    text = rep.format()
    assert "沒有比上一次大" in text and "0 以上的數字" in text and "\"error\"" in text and "結束碼卻是 0" in text


def test_check_levels_l0_l1_l3():
    assert protocol.check_output("hello\nworld\n", 0).level == "L0"
    rep = protocol.check_output(json.dumps({"message": "好"}), 0)
    assert rep.ok and rep.level == "L1"                            # 沒有 ok＝看結束碼（只提醒）
    rep = protocol.check_output(json.dumps({"ok": True, "job_id": "j-1", "status": "working"}), 0)
    assert rep.ok and rep.level == "L3"
    rep = protocol.check_output(json.dumps({"ok": True, "job_id": "j-1", "status": "running"}), 0)
    assert not rep.ok                                              # 狀態名要用 MCP Tasks 的


def test_check_an_event_is_never_the_result():
    # 被停掉的長工作：最後一行是進度，不能被當成結果
    rep = protocol.check_output(json.dumps({"ok": True}) + "\n" + json.dumps({"synox": "progress", "progress": 1}), 0)
    assert rep.result == {"ok": True}
    # 有 synox 鍵但不認得的種類排在最後：要改
    rep = protocol.check_output(json.dumps({"ok": True}) + "\n" + json.dumps({"synox": "later"}), 0)
    assert not rep.ok and rep.result == {"ok": True}
    rpc = json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}})
    rep = protocol.check_output(rpc + "\n" + json.dumps({"ok": True}), 0)
    assert rep.ok and rep.result == {"ok": True}                  # JSON-RPC 通知也是事件，不是結果
    rep = protocol.check_output(json.dumps({"ok": True, "synox": "progress"}), 0)
    assert rep.result is None                                     # 帶 synox 鍵的永遠不是結果


def test_check_flags_overlong_event_lines():
    line = json.dumps({"synox": "progress", "progress": 1, "message": "x" * 5000})
    rep = protocol.check_output(line + "\n" + json.dumps({"ok": True}), 0)
    assert not rep.ok and "4096" in rep.format()


def test_check_command_line_with_a_recorded_output(tmp_path, capsys):
    good = tmp_path / "good.txt"
    good.write_text(GOOD_L2, encoding="utf-8")
    assert sdk.main(["check", "--output", str(good), "--exit-code", "0"]) == 0
    assert "做到 L2" in capsys.readouterr().out
    bad = tmp_path / "bad.txt"
    bad.write_text(json.dumps({"ok": True}), encoding="utf-8")
    assert sdk.main(["check", "--output", str(bad), "--exit-code", "3"]) == 1
    assert "結束碼卻是 3" in capsys.readouterr().out
    assert sdk.main(["check"]) == 2                                # 沒給資料夾也沒給輸出


def test_check_exec_runs_a_fake_program(tmp_path, capsys):
    script = tmp_path / "long.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {os.path.dirname(os.path.dirname(author.__file__))!r})\n"
        "from synox.sdk import author as s\n"
        "s.progress(1, 2)\n"
        "print('雜訊', file=sys.stderr, flush=True)\n"
        "s.progress(2, 2)\n"
        "sys.exit(s.result(message='好了'))\n", encoding="utf-8")
    code = sdk.main(["check", "--exec", "--", sys.executable, str(script)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "做到 L2" in out


def test_check_exec_stops_a_program_that_runs_too_long(tmp_path):
    script = tmp_path / "slow.py"
    script.write_text("import time\nprint('{\"synox\": \"heartbeat\"}', flush=True)\ntime.sleep(30)\n", encoding="utf-8")
    rep = protocol.check_command([sys.executable, str(script)], timeout=1.5)
    assert not rep.ok and "被停掉" in rep.format()


# ── 文件與 schema 跟程式一致 ───────────────────────────────────────────

def test_schema_matches_the_constants():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "docs", "schema", "tool-protocol-v1.json"), encoding="utf-8") as f:
        schema = json.load(f)
    defs = schema["$defs"]
    assert defs["note_file_name"]["pattern"] == author.INBOX_FILE_RE.pattern
    assert defs["inbox_name"]["pattern"] == author.INBOX_NAME_RE.pattern
    assert defs["note"]["properties"]["level"]["enum"] == list(author.NOTE_LEVELS)
    assert defs["note"]["properties"]["v"]["const"] == author.NOTE_V
    assert defs["result"]["then"]["properties"]["status"]["enum"] == list(protocol.TASK_STATES)
    assert defs["progress"]["properties"]["synox"]["const"] == author.EVENT_PROGRESS
    with open(os.path.join(root, "docs", "tool-protocol.md"), encoding="utf-8") as f:
        doc = f.read()
    for word in ("SYNOX_CANCEL_FILE", "SYNOX_INBOX_DIR", "flush", "最後一個 JSON 行", "inbox allow"):
        assert word in doc


def test_doc_l3_is_the_service_own_background_process_with_three_quick_commands():
    """擁有者 2026-12-29 決定：跨過 SYNOX 重開的超長工作只能由服務自己的背景程序做，SYNOX 只叫秒回的 start／status／cancel。
    文件的建議做法與範例要在；範例的 status 值要是 MCP Tasks 的名字（跟 protocol.TASK_STATES 同一組）。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "docs", "tool-protocol.md"), encoding="utf-8") as f:
        doc = f.read()
    l3 = doc[doc.index("## L3"):doc.index("## 紙條")]
    for word in ("`start`", "`status --job=<id>`", "`cancel --job=<id>`", "秒回", "背景程序", "**這條不改。**",
                 "def serve()", '"events": true'):
        assert word in l3, word
    for state in ("working", "completed", "cancelled"):
        assert state in protocol.TASK_STATES and f'"{state}"' in l3
