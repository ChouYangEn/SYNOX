# -*- coding: utf-8 -*-
"""端到端：從外部 AI 的角度用 SYNOX 下載影片（ADR 0071 的驗收故事）。假工具（kind=cli 的假下載器，只寫假的位元組、不連網）、
假 AI（劇本）、真的收發資料夾（暫存資料夾裡）、SYNOX 那一端的 runtime 任務用一條測試執行緒代替。

外部 AI（這裡是測試程式，照 Claude Code 的做法講 MCP）：
1. 握手、看工具清單 → 2. 交辦「下載這兩支影片」→ 3. 等：要擁有者按核准卡（下載是寫入）→ 擁有者在網頁按 ✅ →
4. 任務做完、拿到 AI 的答案 → 5. 自己叫 video list 驗收：檔案真的在、大小對 → 6. 少一支就重抓（直接執行要卡，再按一次）。
"""
import json
import os
import sys
import threading
import time

import pytest

from isdtelekit.testing import OWNER_ID

from synox import hub
from synox.guard import origin as guard_origin
from synox.hub import client as client_mod, mcp_server

FAKE_DOWNLOADER = r'''
import hashlib, json, os, sys
cmd, opts = sys.argv[1], {}
for a in sys.argv[2:]:
    if a.startswith("--") and "=" in a:
        k, v = a[2:].split("=", 1)
        opts[k] = v
folder = os.path.join(opts["out"], "videos")
os.makedirs(folder, exist_ok=True)
if cmd == "download":
    files = []
    for url in opts.get("urls", "").split():
        path = os.path.join(folder, hashlib.sha256(url.encode()).hexdigest()[:8] + ".mp4")
        with open(path, "wb") as f:
            f.write(b"FAKE-MP4 " + url.encode())          # 假的影片：不連網
        files.append({"url": url, "file": path, "bytes": os.path.getsize(path)})
    print(json.dumps({"ok": True, "message": "下載好了 %d 支" % len(files), "data": {"files": files}}))
else:
    names = sorted(os.listdir(folder))
    files = [{"file": os.path.join(folder, n), "bytes": os.path.getsize(os.path.join(folder, n))} for n in names]
    print(json.dumps({"ok": True, "message": "共 %d 支" % len(files), "data": {"files": files}}))
'''

URLS = "https://example.invalid/a https://example.invalid/b"


def _video_pack(folder):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "fake_dl.py"), "w", encoding="utf-8") as f:
        f.write(FAKE_DOWNLOADER)
    manifest = {
        "name": "video", "title": "🎬 影片", "summary": "下載影片（測試用的假下載器）", "version": "0.1.0", "kind": "cli",
        "access": "owner", "auth": "none", "capabilities": ["subprocess"], "skill": "SKILL.md",
        "surfaces": ["dm"], "data": "user",
        "cli": {"python": sys.executable, "argv": ["{python}", "{pack_dir}/fake_dl.py"], "timeout": 60,
                "commands": [
                    {"name": "download", "effect": "write", "summary": "下載影片（網址用空白分開）",
                     "argv": ["download", "--urls={urls}", "--out={user_data_dir}"],
                     "fields": [{"name": "urls", "ask": "影片網址", "required": True}]},
                    {"name": "list", "effect": "read", "summary": "列出下載好的影片",
                     "argv": ["list", "--out={user_data_dir}"]},
                ]},
    }
    with open(os.path.join(folder, "pack.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False)
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: video\ndescription: 下載影片\n---\n")


class SynoxSide:
    """SYNOX 那一端：runtime 任務 system.hub 每 0.05 秒看一次收發資料夾（正式是每秒一次）。"""

    def __init__(self, service):
        self.service = service
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                self.service.tick()
            except Exception:
                pass
            time.sleep(0.05)

    def __enter__(self):
        self._thread.start()
        deadline = time.time() + 10
        while not self.service._prepared and time.time() < deadline:     # 正式環境裡 SYNOX 早就開著了
            time.sleep(0.02)
        assert self.service._prepared, self.service.status()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(5)


class ExternalAI:
    """外部 AI 的 MCP 客戶端（stdio 換成直接叫 Server.handle；送的 JSON 跟真的一樣）。"""

    def __init__(self, server):
        self.server = server
        self.n = 0

    def rpc(self, method, params=None):
        self.n += 1
        reply = self.server.handle({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        assert "error" not in reply, reply
        return reply["result"]

    def tool(self, name, **arguments):
        res = self.rpc("tools/call", {"name": name, "arguments": arguments})
        assert json.loads(res["content"][0]["text"]) == res["structuredContent"]
        return res["structuredContent"], res["isError"]


def _owner_presses(bot, chat_id, label="✅"):
    ui = bot.app.extras["synox_web"]
    chat = ui.chats.get(OWNER_ID, chat_id)
    msg = next(m for m in reversed(chat["messages"]) if m.get("buttons"))
    data = next(b["data"] for row in msg["buttons"] for b in row if b["text"].startswith(label))
    owner = bot.app.users.get_or_create(OWNER_ID)
    with guard_origin.using(guard_origin.Origin("web", OWNER_ID, surface="web")):
        ui.press(owner, chat_id, {"message_id": msg["id"], "data": data})


def _poll(ai, tid, want, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        env, _err = ai.tool("synox_task", id=tid)
        if env.get("status") in want:
            return env
        time.sleep(0.1)
    raise AssertionError(f"任務 {tid} 沒有變成 {want}：{env}")


@pytest.fixture
def video_bot(make_bot, tmp_path):
    from tests.conftest import FIXTURE_PACKS
    _video_pack(str(tmp_path / "extra" / "video"))
    # 出卡那一輪停在卡上（出口 carded）；按 ✅ 之後的叫醒輪才說「下載好了」
    script = [{"tool": "video__download", "args": {"urls": URLS}}, "兩支影片都下載好了，放在你的影片資料夾。"]
    bot = make_bot(script, pack_dirs=(FIXTURE_PACKS, str(tmp_path / "extra")))
    assert any(i.name == "video" and i.status == "loaded" for i in bot.app.extras["synox_pack_report"].items)
    service = hub.of(bot.app)
    service._elevated = (lambda: False)
    service.settings.enable(days=30, write=False, by=OWNER_ID, via="test")      # 擁有者在網頁打開（預設不能直接寫）
    service.on_change()
    return bot, service


def test_external_ai_downloads_videos_through_synox_and_verifies(video_bot):
    bot, service = video_bot
    data_dir = bot.app.extras["synox_config"].data_dir
    server = mcp_server.Server(lambda: client_mod.connect(data_dir=data_dir), sleep=lambda s: time.sleep(0.05))
    ai = ExternalAI(server)
    with SynoxSide(service):
        # 1. 握手（舊版客戶端的做法）、工具清單
        init = ai.rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "Claude Code"}})
        assert init["serverInfo"]["name"] == "synox"
        assert "synox_do" in [t["name"] for t in ai.rpc("tools/list")["tools"]]
        listed, _ = ai.tool("synox_tools", tool="video")
        assert listed.get("ok") is not False, listed
        actions = {a["name"]: a for a in listed["tools"][0]["actions"]}
        assert actions["download"]["effect"] == "write" and actions["list"]["effect"] == "read"

        # 2. 交辦
        started, is_error = ai.tool("synox_do", task=f"幫我下載這兩支影片：{URLS}")
        assert not is_error and started["status"] == "working"
        tid = started["task"]

        # 3. 下載是寫入：外部交辦的那一輪要擁有者按卡
        waiting = _poll(ai, tid, ("input_required", "completed", "failed"))
        assert waiting["status"] == "input_required", waiting
        assert not os.path.exists(os.path.join(data_dir, "users"))   # 還沒按，什麼都沒下載
        _owner_presses(bot, waiting["chat"])

        # 4. 做完了，拿到答案與用過的工具
        done = _poll(ai, tid, ("completed", "failed"))
        assert done["status"] == "completed", done
        assert "下載好了" in done["answer"]
        assert any(t["tool"] == "video__download" for t in done["tools"])

        # 5. 自己驗收：直接叫清單（讀，不用卡），檔案真的在
        files, is_error = ai.tool("synox_call", tool="video", action="list")
        assert not is_error and files["status"] == "completed"
        rows = files["data"]["files"]
        assert len(rows) == 2
        for row in rows:
            assert os.path.isfile(row["file"]) and os.path.getsize(row["file"]) == row["bytes"] > 0

        # 6. 少一支就重抓：直接執行的下載是寫入＝卡；擁有者按了之後任務完成、檔案回來
        os.remove(rows[0]["file"])
        again, _ = ai.tool("synox_call", tool="video", action="download", args={"urls": "https://example.invalid/a"})
        assert again["status"] == "input_required" and again["task"].startswith("t-")
        _owner_presses(bot, again["chat"])
        redo = _poll(ai, again["task"], ("completed", "failed", "cancelled"))
        assert redo["status"] == "completed", redo
        files, _ = ai.tool("synox_call", tool="video", action="list")
        assert len(files["data"]["files"]) == 2

    audit = open(os.path.join(data_dir, "security_audit.jsonl"), encoding="utf-8").read()
    assert "mcp:claude-code" in audit and "example.invalid" not in audit          # 紀錄有誰，沒有參數值


def test_same_story_with_the_new_mcp_era_and_the_write_switch(video_bot):
    bot, service = video_bot
    service.settings.enable(days=7, write=True, by=OWNER_ID, via="test")         # 擁有者打開「可以直接寫入」
    service.on_change()
    data_dir = bot.app.extras["synox_config"].data_dir
    server = mcp_server.Server(lambda: client_mod.connect(data_dir=data_dir), sleep=lambda s: time.sleep(0.05))
    meta = {"_meta": {mcp_server.META_VERSION: "2026-07-28", mcp_server.META_CLIENT: {"name": "Codex"}}}
    with SynoxSide(service):
        disc = server.handle({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": meta})["result"]
        assert disc["supportedVersions"] == ["2026-07-28"]
        out = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                             "params": {**meta, "name": "synox_call",
                                        "arguments": {"tool": "video", "action": "download", "args": {"urls": URLS}}}})
        env = out["result"]["structuredContent"]
        assert out["result"]["resultType"] == "complete" and env["status"] == "completed", env
        assert len(env["data"]["files"]) == 2 and all(os.path.isfile(f["file"]) for f in env["data"]["files"])
