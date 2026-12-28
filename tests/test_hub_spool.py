# -*- coding: utf-8 -*-
"""外部入口（ADR 0071）的底層：收發資料夾（先改名再檢查、連結／硬連結／太大／過期丟掉）、開關（預設關、到期、版本）、
exit code、提權判斷。全部在暫存資料夾，不開埠、不連網。"""
import json
import os
import time

import pytest

from synox.hub import paths, protocol as P
from synox.hub.settings import HUB_SETTINGS, HubSettings
from synox.hub.spool import Client, Spool


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _spool(tmp_path, clock=None):
    root = str(tmp_path / "root")
    sp = Spool(root, clock or time.time)
    assert sp.prepare() == ""
    return root, sp


def _write_request(root, rid, req):
    path = os.path.join(root, "in", "new", f"{rid}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(req, f)
    return path


def _req(rid, op="ping", at=None, **kw):
    return {"synox_hub": 1, "id": rid, "op": op, "client": "cli", "at": time.time() if at is None else at,
            "args": {}, **kw}


RID = "a" * 32


def test_location_is_per_user_and_per_install(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path / "local")} if os.name == "nt" else {"XDG_DATA_HOME": str(tmp_path / "xdg")}
    base = paths.base_dir(env)
    assert base.startswith(str(tmp_path))
    a = paths.root_for(str(tmp_path / "one" / "data"), env)
    b = paths.root_for(str(tmp_path / "two" / "data"), env)
    assert a != b and os.path.dirname(a) == base
    assert paths.base_dir({"SYNOX_HUB_DIR": str(tmp_path / "x")}) == str(tmp_path / "x")


def test_prepare_builds_folders_and_refuses_a_linked_root(tmp_path):
    root, _sp = _spool(tmp_path)
    for sub in paths.SUBDIRS:
        assert os.path.isdir(os.path.join(root, sub))
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = tmp_path / "linked"
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("這台不能建符號連結")
    assert Spool(str(link)).prepare() == "link"


def test_claim_reads_a_good_request_and_removes_it(tmp_path):
    root, sp = _spool(tmp_path)
    _write_request(root, RID, _req(RID))
    got = sp.claim()
    assert len(got) == 1 and got[0][0] == RID and got[0][1]["op"] == "ping" and got[0][2] == ""
    assert os.listdir(os.path.join(root, "in", "new")) == [] and os.listdir(os.path.join(root, "work")) == []


def test_other_names_are_never_touched(tmp_path):
    root, sp = _spool(tmp_path)
    for name in ("evil.json", "notes.txt", "A" * 32 + ".json"):
        with open(os.path.join(root, "in", "new", name), "w") as f:
            f.write("{}")
    assert sp.claim() == []
    assert sorted(os.listdir(os.path.join(root, "in", "new"))) == sorted(["evil.json", "notes.txt", "A" * 32 + ".json"])
    sp.clear()
    assert len(os.listdir(os.path.join(root, "in", "new"))) == 3          # 關掉時也只刪自己的檔名


def test_a_swapped_subfolder_is_not_scanned(tmp_path, monkeypatch):
    root, sp = _spool(tmp_path)
    _write_request(root, RID, _req(RID))
    from synox.hub import paths as hub_paths
    real = hub_paths.unsafe_reason
    monkeypatch.setattr(hub_paths, "unsafe_reason", lambda p: "link" if p.endswith(os.path.join("in", "new")) else real(p))
    assert sp.claim() == []                                   # in/new 被換成連結（假的）＝不碰
    sp.clear()
    assert os.listdir(os.path.join(root, "in", "new")) == [f"{RID}.json"]


def test_too_large_bad_json_and_bad_shape_are_answered_as_problems(tmp_path):
    root, sp = _spool(tmp_path)
    big, bad, shape = "b" * 32, "c" * 32, "d" * 32
    with open(os.path.join(root, "in", "new", f"{big}.json"), "wb") as f:
        f.write(b"{" + b" " * (P.MAX_REQUEST_BYTES + 10) + b"}")
    with open(os.path.join(root, "in", "new", f"{bad}.json"), "w") as f:
        f.write("{not json")
    _write_request(root, shape, {"synox_hub": 1, "id": shape, "op": "rm -rf", "at": time.time()})
    got = {rid: problem for rid, _req_, problem in sp.claim()}
    assert got[big] == "too_large" and got[bad] == "json" and got[shape] == "op 不認得"


def test_expired_requests_are_dropped_silently(tmp_path):
    root, sp = _spool(tmp_path)
    _write_request(root, RID, _req(RID, at=time.time() - P.PICKUP_S - 5))
    assert sp.claim() == []                                  # 命令列早就放棄了：不執行、不回
    path = _write_request(root, "e" * 32, _req("e" * 32))
    old = time.time() - P.PICKUP_S - 5
    os.utime(path, (old, old))                               # 檔案很舊（SYNOX 關著時寫的）也一樣
    assert sp.claim() == []


def test_hardlinked_request_is_refused(tmp_path):
    root, sp = _spool(tmp_path)
    outside = tmp_path / "secret.json"
    outside.write_text(json.dumps(_req(RID)), encoding="utf-8")
    try:
        os.link(str(outside), os.path.join(root, "in", "new", f"{RID}.json"))
    except (OSError, NotImplementedError):
        pytest.skip("這台不能建硬連結")
    got = sp.claim()
    assert got == [(RID, None, "unsafe:hardlink")]
    assert outside.exists()                                  # 外面那一份沒有被刪


def test_symlinked_request_is_refused_and_target_untouched(tmp_path):
    root, sp = _spool(tmp_path)
    outside = tmp_path / "data.json"
    outside.write_text(json.dumps(_req(RID)), encoding="utf-8")
    try:
        os.symlink(str(outside), os.path.join(root, "in", "new", f"{RID}.json"))
    except (OSError, NotImplementedError):
        pytest.skip("這台不能建符號連結")
    got = sp.claim()
    assert got == [(RID, None, "unsafe:link")]
    assert outside.read_text(encoding="utf-8")               # 連結搬走、刪掉的是連結本身


def test_client_round_trip_and_no_response(tmp_path):
    root, sp = _spool(tmp_path)
    client = Client(root, poll=0.01)
    rid = client.send("ping", {}, client="Claude Code")
    (got_rid, req, problem), = sp.claim()
    assert got_rid == rid and req["client"] == "claude-code" and problem == ""
    sp.respond(rid, P.ok(pong=True))
    out = client.wait(rid, timeout=1)
    assert out["ok"] is True and out["pong"] is True and out["id"] == rid
    assert not os.path.exists(os.path.join(root, "out", f"{rid}.json"))     # 讀完就刪
    # 沒人拿：收回請求、回 no_response
    clock = Clock(1000.0)
    slow = Client(root, clock=clock, sleep=lambda s: setattr(clock, "t", clock.t + 1), poll=1)
    rid2 = slow.send("ping", {})
    out = slow.wait(rid2, timeout=60, no_pickup=3)
    assert out["error"]["code"] == "no_response" and P.exit_code(out) == P.EXIT_UNAVAILABLE
    assert not os.path.exists(os.path.join(root, "in", "new", f"{rid2}.json"))


def test_client_times_out_with_working(tmp_path):
    root, sp = _spool(tmp_path)
    clock = Clock(1000.0)
    client = Client(root, clock=clock, sleep=lambda s: setattr(clock, "t", clock.t + 1), poll=1)
    rid = client.send("call", {"tool": "x"})
    sp.claim()                                               # 拿走了但還沒回
    out = client.wait(rid, timeout=5)
    assert out["error"]["code"] == "timeout" and out["status"] == "working" and P.exit_code(out) == P.EXIT_WORKING


def test_sweep_and_clear(tmp_path):
    clock = Clock(time.time())
    root, sp = _spool(tmp_path, clock)
    sp.respond(RID, P.ok())
    sp.write_state({"pid": 1})
    clock.t += P.OUT_KEEP_S + 5
    sp.sweep()
    assert os.listdir(os.path.join(root, "out")) == []
    _write_request(root, RID, _req(RID))
    sp.clear()
    assert os.listdir(os.path.join(root, "in", "new")) == [] and not os.path.exists(os.path.join(root, "state.json"))


def test_state_file_is_read_by_the_client(tmp_path):
    root, sp = _spool(tmp_path)
    client = Client(root)
    assert client.state() is None
    sp.write_state({"pid": 42, "enabled": True})
    assert client.state()["pid"] == 42
    sp.remove_state()
    assert client.state() is None


# ── 開關 ──

def _settings(tmp_path, clock=None):
    from synox.vault import Vault
    data = str(tmp_path / "data")
    return HubSettings(data, Vault(b"k" * 32, data), clock or Clock()), data


def test_settings_default_off_enable_expire(tmp_path):
    clock = Clock()
    s, _data = _settings(tmp_path, clock)
    assert s.active() == (False, s.read())
    assert not os.path.exists(s.path)                        # 沒開過＝沒有檔
    with pytest.raises(ValueError):
        s.enable(days=3, write=False, by=1, via="web-local")
    s.enable(days=1, write=True, by=1, via="web-local")
    on, data = s.active()
    assert on and data["write"] is True and data["schema_version"] == HUB_SETTINGS.current
    assert b"enabled" not in open(s.path, "rb").read()       # 在保管箱裡（密文）
    clock.t += 86400 + 1
    on, data = s.active()
    assert not on and data["via"] == "expired"
    assert s.read()["enabled"] is False


def test_a_plain_file_cannot_turn_it_on(tmp_path):
    s, data = _settings(tmp_path)
    os.makedirs(os.path.join(data, "hub"), exist_ok=True)
    with open(os.path.join(data, "hub", "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"schema_version": 1, "enabled": True, "write": True, "expires_at": 9e12}, f)
    assert s.active()[0] is False                            # 外部的 AI 寫一個 JSON 打不開
    with open(s.path, "w", encoding="utf-8") as f:
        f.write('{"synox_vault": 1}\nnot-a-token\n')        # 假的密文：解不開＝關、改名留著
    assert s.active()[0] is False
    assert any(n.startswith("settings.json.enc.corrupt-") for n in os.listdir(os.path.join(data, "hub")))
    s.enable(days=7, write=False, by=1, via="web-local")     # 擁有者在網頁重新打開照常
    assert s.active()[0] is True


def test_no_vault_means_always_off(tmp_path):
    s = HubSettings(str(tmp_path / "data"))
    with pytest.raises(RuntimeError):
        s.enable(days=7, write=False, by=1, via="web-local")
    assert s.active()[0] is False


def test_expiry_too_far_in_the_future_is_refused(tmp_path):
    s, _data = _settings(tmp_path)
    s._write({"schema_version": 1, "enabled": True, "write": False, "expires_at": s._clock() + 400 * 86400,
              "changed_at": s._clock(), "changed_by": 1, "via": "web-local"})
    assert s.active()[0] is False                            # 最長 90 天：不是 SYNOX 自己寫的就當作到期


def test_the_off_mark_turns_it_off_and_is_removed(tmp_path):
    from synox.hub.settings import request_off
    s, data = _settings(tmp_path)
    s.enable(days=30, write=True, by=1, via="web-local")
    assert request_off(data) and request_off(data)           # 第二次＝已經有了，不動
    on, got = s.active()
    assert not on and got["via"] == "cli" and not os.path.exists(s.off_path)
    assert s.read()["enabled"] is False
    request_off(data)
    s.enable(days=7, write=False, by=1, via="web-local")     # 網頁打開＝拿掉記號
    assert not os.path.exists(s.off_path) and s.active()[0] is True


def test_settings_unversioned_file_is_upgraded_and_newer_is_left_alone(tmp_path):
    s, data = _settings(tmp_path)
    s._vault.save_json("settings", {"enabled": True, "write": "yes", "expires_at": s._clock() + 3600,
                                    "changed_at": s._clock()})
    got = s.read()
    assert got["schema_version"] == 1 and got["enabled"] is True and got["write"] is False   # 看不懂的當作關
    s._vault.save_json("settings", {"schema_version": 99, "enabled": True})
    s2, _d = _settings(tmp_path)
    assert s2.active()[0] is False
    with pytest.raises(Exception):
        s2.enable(days=30, write=False, by=1, via="web-local")
    assert s2._vault.load_json("settings")["schema_version"] == 99       # 沒有被舊格式蓋掉


# ── 其他 ──

def test_exit_codes():
    assert P.exit_code(P.ok()) == 0
    assert P.exit_code(P.error("tool_failed")) == 1
    assert P.exit_code(P.error("hub_off")) == 3
    assert P.exit_code(P.error("denied")) == 4
    assert P.exit_code({**P.ok(), "status": "input_required"}) == 5
    assert P.exit_code({**P.ok(), "status": "cancelled"}) == 7
    assert P.exit_code({**P.ok(), "status": "failed"}) == 1


def test_client_names_are_cleaned():
    assert P.clean_client("Claude Code") == "claude-code"
    assert P.clean_client("mcp:Codex CLI") == "mcp:codex-cli"
    assert "/" not in P.clean_client("../../etc")
    assert P.clean_client("") == "cli" and P.clean_client("！！") == "cli"


def test_elevation_probe_and_fail_closed(monkeypatch):
    assert paths.is_elevated(lambda: True) is True
    assert paths.is_elevated(lambda: False) is False
    if os.name == "nt":
        import ctypes

        class Broken:
            @property
            def shell32(self):
                raise OSError("no")
        monkeypatch.setattr(ctypes, "windll", Broken(), raising=False)
        assert paths.is_elevated() is True                   # 問不到＝當作是（外部入口不收）


def test_a_folder_named_like_a_request_is_left_alone(tmp_path):
    root, sp = _spool(tmp_path)
    os.makedirs(os.path.join(root, "in", "new", f"{RID}.json"))
    assert sp.claim() == []
    assert os.path.isdir(os.path.join(root, "in", "new", f"{RID}.json"))
    assert os.listdir(os.path.join(root, "work")) == []


def test_pickup_race_keeps_waiting_for_the_reply(tmp_path, monkeypatch):
    root, sp = _spool(tmp_path)
    clock = Clock(1000.0)
    client = Client(root, clock=clock, sleep=lambda s: setattr(clock, "t", clock.t + 1), poll=1)
    rid = client.send("ping", {})
    real_remove = os.remove

    def racing_remove(path):
        if path.endswith(os.path.join("in", "new", f"{rid}.json")):
            sp.claim()                                       # SYNOX 剛好在這一刻拿走了
            sp.respond(rid, P.ok(pong=True))
            raise FileNotFoundError(path)
        return real_remove(path)
    monkeypatch.setattr(os, "remove", racing_remove)
    out = client.wait(rid, timeout=30, no_pickup=3)
    assert out["ok"] is True and out["pong"] is True         # 不能說「沒執行」
