# -*- coding: utf-8 -*-
"""網頁：連接的本機服務（packs/link_web.py；ADR 0039 §5 測試 17–22、ADR 0067 S1）。

直接呼叫 WebUI.handle（不開埠、不連網）；服務是暫存資料夾裡的假宣告（不是任何真的服務），子程序不執行。
- 17 擁有者＋這台電腦：stage → confirm → 清單；連接之後不用重開就載入
- 18 不是擁有者、沒有 CSRF、不是這台電腦（對外網址、代理標頭、對方不是 loopback）＝每個動作都拒
- 19 開著驗證器保護、沒解鎖＝拒（code stepup）；解鎖後過；開寫入權有設定驗證器就要解鎖
- 20 路徑有控制字元、太長、網路路徑＝在碰檔案之前就拒
- 21 回的 summary 跟安裝報告同一個形狀；頁面的字都走 textContent
- 22 每一次（含被拒的）都在安全紀錄裡留一筆
另外：寫入權在 changed 時開不了、重新核准、取消連接、token 綁這個登入、看完報告之後被改過＝拒。"""

import json
import os
import re
import sys

import pytest

from isdtelekit.users.roles import BasicRoles

from conftest import OTHER_ID, OWNER_ID

from synox import guard
from synox.guard.testing import Clock, code_for, enroll, use_clock
from synox.packs import admin, link, link_web, lock

from test_pack_link import DANGER_CMD, PUBLISHER, manifest, write_service
from test_web import Client

pytestmark = pytest.mark.usefixtures("no_sockets")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC = "synox.example.com"
POSTS = ("stage", "confirm", "reapprove", "unlink", "writer", "output_alive")


@pytest.fixture(autouse=True)
def _not_elevated(monkeypatch):
    monkeypatch.setattr(link, "_probe", lambda: "")


@pytest.fixture
def env(make_bot, tmp_path, tmp_path_factory, no_subprocess):
    """SYNOX（tmp_path）＋一個在 SYNOX 資料夾外面的假服務；config.json 寫好。回 (bot, ui, client, 服務根目錄)。"""
    (tmp_path / "config.json").write_text(json.dumps({"owner_id": OWNER_ID, "keep": {"a": 1},
                                                      "packs": {"enabled": "all", "dirs": []}}), encoding="utf-8")
    root = tmp_path_factory.mktemp("svc")
    write_service(root)
    bot = make_bot()
    ui = bot.app.extras["synox_web"]
    c = Client(ui)
    c.login(OWNER_ID)
    return bot, ui, c, str(root)


def folder_of(root):
    return os.path.join(root, "skills", "ledger")


def audit_rows(ui):
    path = os.path.join(ui.config.data_dir, "security_audit.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def stage(c, root, **kw):
    return c.post("/api/packs/link/stage", {"path": root}, **kw)


def link_it(c, root, publisher=PUBLISHER):
    status, d = stage(c, root)
    assert status == 200, d
    token = d["found"][0]["token"]
    assert token
    status, done = c.post("/api/packs/link/confirm", {"token": token, "publisher": publisher})
    assert status == 200, done
    return done


def hub_of(bot):
    return guard.of(bot.app).stepup


# ── 17 擁有者＋這台電腦：stage → confirm → 清單 ───────────────────────────

def test_stage_confirm_list_and_loaded_without_restart(env):
    bot, ui, c, root = env
    status, d = stage(c, root)
    assert status == 200, d
    [found] = d["found"]
    assert found["ok"] and found["name"] == "ledger" and found["publisher"] == PUBLISHER and found["token"]
    text = "\n".join(found["report"])
    assert "🔗 連接本機服務（不複製檔案）" in text and "服務本體不在鎖裡" in text and "寫入權" in text
    assert lock.entry(ui.config.data_dir, "ledger") is None             # stage 不寫鎖
    assert bot.app.registry.node("ledger.month") is None

    status, done = c.post("/api/packs/link/confirm", {"token": found["token"], "publisher": PUBLISHER})
    assert status == 200, done
    assert done["ok"] and done["name"] == "ledger" and done["writer"] is False
    assert done["reloaded"] is True and done["status"] == "loaded"     # 不用重開：記憶體的 packs.dirs 跟著改＋reload
    assert bot.app.registry.node("ledger.month") is not None
    record = lock.entry(ui.config.data_dir, "ledger")
    assert lock.is_linked(record) and record["link"]["via"] == "web-local" and record["link"]["writer"]["on"] is False
    cfg = json.loads((open(ui.config_path, encoding="utf-8")).read())
    assert cfg["packs"]["dirs"] == [folder_of(root)] and cfg["keep"] == {"a": 1}
    assert any(link._key(p) == link._key(folder_of(root)) for p in ui.pack_dirs)

    status, listed = c.get("/api/packs/link")
    assert status == 200 and listed["here"] is True
    [item] = listed["items"]
    assert item["name"] == "ledger" and item["status"] == link.OK and item["writer"] is False
    assert item["source"] == folder_of(root) and item["in_dirs"] is True
    assert listed["unlock"]["readable"] is True


def test_token_is_single_use_and_bound_to_this_login(env):
    bot, ui, c, root = env
    _s, d = stage(c, root)
    token = d["found"][0]["token"]
    other = Client(ui)
    other.login(OWNER_ID)                                               # 擁有者的另一個登入（另一個瀏覽器）
    status, r = other.post("/api/packs/link/confirm", {"token": token, "publisher": PUBLISHER})
    assert status == 400 and r["code"] == "expired"
    status, r = c.post("/api/packs/link/confirm", {"token": "x" * 24, "publisher": PUBLISHER})
    assert status == 400 and r["code"] == "expired"
    assert c.post("/api/packs/link/confirm", {"token": token, "publisher": PUBLISHER})[0] == 200
    status, r = c.post("/api/packs/link/confirm", {"token": token, "publisher": PUBLISHER})
    assert status == 400 and r["code"] == "expired"


def test_token_expires(env, monkeypatch):
    _bot, ui, c, root = env
    _s, d = stage(c, root)
    real = link_web.time.time
    monkeypatch.setattr(link_web.time, "time", lambda: real() + link_web.STAGE_TTL_S + 5)
    status, r = c.post("/api/packs/link/confirm", {"token": d["found"][0]["token"], "publisher": PUBLISHER})
    assert status == 400 and r["code"] == "expired"


def test_publisher_must_be_typed_exactly_and_a_wrong_one_can_be_retried(env):
    _bot, ui, c, root = env
    _s, d = stage(c, root)
    token = d["found"][0]["token"]
    for typed in ("", "Example-Dev", "someone-else"):
        status, r = c.post("/api/packs/link/confirm", {"token": token, "publisher": typed})
        assert status == 400 and "發行者" in r["error"], typed
        assert lock.entry(ui.config.data_dir, "ledger") is None
    assert c.post("/api/packs/link/confirm", {"token": token, "publisher": PUBLISHER})[0] == 200


def test_folder_changed_after_the_report_is_refused(env):
    _bot, ui, c, root = env
    _s, d = stage(c, root)
    with open(os.path.join(folder_of(root), "SKILL.md"), "a", encoding="utf-8") as f:
        f.write("看完報告之後才加的一句\n")
    status, r = c.post("/api/packs/link/confirm", {"token": d["found"][0]["token"], "publisher": PUBLISHER})
    assert status == 400 and "看報告之後被改過" in r["error"]
    assert lock.entry(ui.config.data_dir, "ledger") is None


def test_stage_refuses_a_folder_without_pack_and_a_failing_pack_has_no_token(env, tmp_path_factory):
    _bot, _ui, c, _root = env
    empty = tmp_path_factory.mktemp("empty")
    status, r = stage(c, str(empty))
    assert status == 400 and r["code"] == "no_pack"
    bad = tmp_path_factory.mktemp("bad")
    write_service(bad, manifest(access="everyone"))                   # 收緊表：連接的服務只能 owner
    status, d = stage(c, str(bad))
    assert status == 200
    [found] = d["found"]
    assert found["ok"] is False and found["token"] == "" and found["problems"]


def test_stage_refuses_synox_own_folder(env):
    _bot, ui, c, _root = env
    status, r = stage(c, ui.config.root)
    assert status == 400 and r["code"] == "bad_path" and "SYNOX" in r["error"]


# ── 18 不是擁有者、沒有 CSRF、不是這台電腦＝每個動作都拒 ───────────────────

def test_non_owner_is_refused_for_list_and_every_action(env):
    bot, ui, _c, root = env
    bot.make(OTHER_ID, BasicRoles.ADMIN)
    m = Client(ui)
    m.login(OTHER_ID)
    assert m.get("/api/packs/link")[0] == 403
    for action in POSTS:
        status, r = m.post(f"/api/packs/link/{action}", {"path": root, "name": "ledger", "on": True})
        assert status == 403, action
    rows = [r for r in audit_rows(ui) if r["event"] == "link_web_refused"]
    assert len(rows) == len(POSTS) and all(r["code"] == "not_owner" and r["by"] == OTHER_ID for r in rows)


def test_missing_or_wrong_csrf_is_refused(env):
    _bot, ui, c, root = env
    for action in POSTS:
        body = json.dumps({"path": root, "name": "ledger", "on": True}).encode()
        for bad in ({"X-SYNOX-CSRF": ""}, {"X-SYNOX-CSRF": "nope"}, {"Origin": "http://evil.example"}):
            status, _h, _b = c.raw("POST", f"/api/packs/link/{action}", body, headers=bad)
            assert status == 403, (action, bad)
        status, _h, _b = c.raw("POST", f"/api/packs/link/{action}", body, headers={"Sec-Fetch-Site": "cross-site"})
        assert status == 403
    assert lock.entry(ui.config.data_dir, "ledger") is None


REMOTE_WAYS = [
    ("forwarded-for", {"X-Forwarded-For": "203.0.113.9"}, "127.0.0.1"),
    ("forwarded", {"Forwarded": "for=203.0.113.9"}, "127.0.0.1"),
    ("via", {"Via": "1.1 relay"}, "127.0.0.1"),
    ("peer", {}, "203.0.113.7"),
]


@pytest.mark.parametrize("way,headers,peer", REMOTE_WAYS, ids=[w[0] for w in REMOTE_WAYS])
def test_relay_or_proxy_requests_are_refused_for_every_action(env, way, headers, peer):
    _bot, ui, c, root = env
    link_it(c, root)                                                   # 先在這台電腦連好（之後的動作才有對象）
    data_dir = ui.config.data_dir
    before = json.dumps(lock.entry(data_dir, "ledger"), sort_keys=True)
    for action in POSTS:
        body = json.dumps({"path": root, "name": "ledger", "on": True, "publisher": PUBLISHER}).encode()
        h = {"Host": c.host, "Cookie": c.cookie, "X-SYNOX-CSRF": c.csrf, **headers}
        status, _h, raw = ui.handle("POST", f"/api/packs/link/{action}", h, body, peer=peer)
        assert status == 403 and json.loads(raw)["code"] == "not_here", (way, action)
    assert json.dumps(lock.entry(data_dir, "ledger"), sort_keys=True) == before   # 寫入權沒開、沒取消、沒重新核准
    assert link.writer_on(data_dir, "ledger") is False
    rows = [r for r in audit_rows(ui) if r["event"] == "link_web_refused" and r["code"] == "not_here"]
    assert [r["target"] for r in rows] == list(POSTS)


def test_public_url_or_other_host_is_not_this_computer(make_bot, tmp_path, tmp_path_factory, no_subprocess):
    (tmp_path / "config.json").write_text(json.dumps({"owner_id": OWNER_ID}), encoding="utf-8")
    root = str(tmp_path_factory.mktemp("svc"))
    write_service(root)
    bot = make_bot(raw={"web": {"public_url": "https://" + PUBLIC}})
    ui = bot.app.extras["synox_web"]
    for host in ("127.0.0.1:8830", PUBLIC):
        c = Client(ui, host=host)
        c.login(OWNER_ID)
        status, r = stage(c, root)
        assert status == 403 and r["code"] == "not_here", host


def test_remote_sees_the_list_read_only_without_paths(env):
    _bot, ui, c, root = env
    link_it(c, root)
    h = {"Host": c.host, "Cookie": c.cookie, "X-Forwarded-For": "203.0.113.9"}
    status, _h, raw = ui.handle("GET", "/api/packs/link", h)
    d = json.loads(raw)
    assert status == 200 and d["here"] is False and "這台電腦" in d["why_not"]
    [item] = d["items"]
    assert set(item) == {"name", "status", "status_text", "writer", "writer_text", "linked_at"}
    assert item["name"] == "ledger" and item["status"] == link.OK
    assert root not in raw.decode("utf-8") and "unlock" not in d


# ── 19 開著驗證器保護：沒解鎖＝拒；解鎖後過 ───────────────────────────────

def test_protection_on_without_unlock_is_refused_then_unlock_passes(env):
    bot, ui, c, root = env
    clock = Clock()
    secret = enroll(guard.of(bot.app), OWNER_ID, clock, protect=True)
    for action in POSTS:
        status, r = c.post(f"/api/packs/link/{action}", {"path": root, "name": "ledger", "on": False})
        assert status == 403 and r["code"] == "stepup", action
    assert {r["target"] for r in audit_rows(ui) if r["code"] == "stepup" and r["event"] == "link_web_refused"} == set(POSTS)
    status, d = c.post("/api/stepup/unlock", {"code": code_for(secret, clock)})
    assert status == 200 and d["ok"]
    link_it(c, root)
    status, listed = c.get("/api/packs/link")
    assert listed["unlock"] == {"readable": True, "enrolled": True, "protects": True, "unlocked": True}


def test_writer_on_needs_unlock_when_an_authenticator_is_set_even_without_protection(env):
    bot, ui, c, root = env
    link_it(c, root)
    clock = Clock()
    secret = enroll(guard.of(bot.app), OWNER_ID, clock, protect=False)
    status, r = c.post("/api/packs/link/writer", {"name": "ledger", "on": True})
    assert status == 403 and r["code"] == "stepup"
    assert link.writer_on(ui.config.data_dir, "ledger") is False
    assert c.post("/api/stepup/unlock", {"code": code_for(secret, clock)})[0] == 200
    status, r = c.post("/api/packs/link/writer", {"name": "ledger", "on": True})
    assert status == 200 and r["writer"] is True and link.writer_on(ui.config.data_dir, "ledger") is True
    status, r = c.post("/api/packs/link/writer", {"name": "ledger", "on": False})
    assert status == 200 and r["writer"] is False and link.writer_on(ui.config.data_dir, "ledger") is False


def test_unlock_in_one_browser_does_not_unlock_another(env):
    bot, ui, c, root = env
    clock = Clock()
    secret = enroll(guard.of(bot.app), OWNER_ID, clock, protect=True)
    assert c.post("/api/stepup/unlock", {"code": code_for(secret, clock)})[0] == 200
    other = Client(ui)
    other.login(OWNER_ID)
    status, r = stage(other, root)
    assert status == 403 and r["code"] == "stepup"


def test_danger_service_needs_an_authenticator(env, tmp_path_factory):
    _bot, ui, c, _root = env
    root = str(tmp_path_factory.mktemp("danger"))
    raw = manifest()
    raw["cli"]["commands"].append(DANGER_CMD)
    write_service(root, raw)
    status, d = stage(c, root)
    found = d["found"][0]
    assert status == 200 and found["danger"] == ["revert"] and found["token"]
    status, r = c.post("/api/packs/link/confirm", {"token": found["token"], "publisher": PUBLISHER})
    assert status == 403 and r["code"] == "need_enroll"
    assert lock.entry(ui.config.data_dir, "ledger") is None


def test_unreadable_authenticator_refuses_everything(env, monkeypatch):
    bot, ui, c, root = env
    _s, d = stage(c, root)
    monkeypatch.setattr(hub_of(bot), "unreadable", lambda uid: True)
    status, r = c.post("/api/packs/link/confirm", {"token": d["found"][0]["token"], "publisher": PUBLISHER})
    assert status == 403 and r["code"] in ("unreadable", "stepup")
    assert lock.entry(ui.config.data_dir, "ledger") is None


# ── 20 路徑的字：在碰檔案之前就拒 ──────────────────────────────────────

@pytest.mark.parametrize("path,words", [
    ("C:\\svc\x00\\x", "控制字元"), ("/tmp/svc\n/x", "控制字元"), ("a" * (link.MAX_PATH + 1), "太長"),
    ("", "完整路徑"), (12, "完整路徑"), ("\\\\host\\share\\svc", "網路路徑"), ("//host/share/svc", "網路路徑"),
    ("relative\\svc", "完整路徑"), ("C:svc", "完整路徑"),
])
def test_bad_path_text_is_refused_before_touching_files(env, monkeypatch, path, words):
    _bot, ui, c, _root = env
    monkeypatch.setattr(link, "find_packs", lambda *_a: pytest.fail("不該找檔案"))
    status, r = c.post("/api/packs/link/stage", {"path": path})
    if r.get("code") == "bad_body":                                    # 空位元組：門禁核心的 JSON 檢查就先拒了
        assert status == 400 and "\x00" in path
        return
    assert status == 400 and r["code"] == "bad_path" and words in r["error"], path
    assert [x for x in audit_rows(ui) if x["event"] == "link_stage" and x["code"] == "bad_path"]


def test_body_must_be_a_small_json_object(env):
    _bot, _ui, c, _root = env
    status, _h, _b = c.raw("POST", "/api/packs/link/stage", b"[1, 2]")
    assert status == 400
    status, _h, _b = c.raw("POST", "/api/packs/link/stage", json.dumps({"path": "x" * 20000}).encode())
    assert status == 400
    status, r = c.post("/api/packs/link/writer", {"name": "ledger", "on": "yes"})
    assert status == 400
    status, r = c.post("/api/packs/link/unlink", {"name": "../etc"})
    assert status == 400


# ── 21 報告的形狀、頁面的字 ────────────────────────────────────────────

def test_summary_has_the_install_report_shape_plus_link(env):
    _bot, _ui, c, root = env
    _s, d = stage(c, root)
    found = d["found"][0]
    from synox.packs.manifest import read
    m = read(folder_of(root))
    install_shape = admin.summary_of(m, admin.run_gates(folder_of(root))[1], {}, [], signature=link._no_signature())
    assert set(install_shape) <= set(found["summary"])
    assert "hashes" not in found["summary"]                            # 雜湊留在伺服器（確認時對）
    assert found["summary"]["signature"]["status"] == "none" and found["summary"]["link"]["writer"] is False
    assert found["link"]["source"] == folder_of(root)
    assert found["report"] == link.format_link(found["summary"]) + admin.format_summary(found["summary"]).splitlines()


def test_link_panel_js_uses_text_content_only():
    with open(os.path.join(ROOT, "src", "synox", "web", "static", "links.js"), encoding="utf-8") as f:
        js = f.read()
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "eval(" not in js and "outerHTML" not in js
    assert "textContent" in js
    for path in ("/api/packs/link", "/api/packs/link/stage", "/api/packs/link/confirm", "/api/packs/link/reapprove",
                 "/api/packs/link/unlink", "/api/packs/link/writer"):
        assert '"' + path + '"' in js, path
    with open(os.path.join(ROOT, "src", "synox", "web", "static", "app.html"), encoding="utf-8") as f:
        html = f.read()
    assert 'id="set-links"' in html and "/*{{INCLUDE:links.js}}*/" in html


def test_link_panel_js_with_node():
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("這台沒有 node：tests/js/test_links.js 沒跑")
    proc = subprocess.run([node, os.path.join(ROOT, "tests", "js", "test_links.js")], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ── 22 安全紀錄 ──────────────────────────────────────────────────────

def test_every_action_leaves_a_security_log_line(env):
    bot, ui, c, root = env
    link_it(c, root)
    clock = Clock()
    secret = enroll(guard.of(bot.app), OWNER_ID, clock, protect=False)
    assert c.post("/api/stepup/unlock", {"code": code_for(secret, clock)})[0] == 200
    assert c.post("/api/packs/link/writer", {"name": "ledger", "on": True})[0] == 200
    assert c.post("/api/packs/link/writer", {"name": "ledger", "on": False})[0] == 200
    with open(os.path.join(folder_of(root), "SKILL.md"), "a", encoding="utf-8") as f:
        f.write("改一句\n")
    assert c.post("/api/packs/link/reapprove", {"name": "ledger", "publisher": PUBLISHER})[0] == 200
    assert c.post("/api/packs/link/unlink", {"name": "ledger"})[0] == 200
    events = [(r["event"], r["ok"]) for r in audit_rows(ui) if r["event"].startswith("link_")]
    for want in ("link_stage", "link_confirm", "link_writer_on", "link_writer_off", "link_reapprove", "link_unlink"):
        assert (want, True) in events, want
    web_rows = [r for r in audit_rows(ui) if r["event"].startswith("link_") and r["event"] != "link_web_refused"]
    assert all(r["origin"] == "web-local" and r["by"] == OWNER_ID for r in web_rows)
    text = open(os.path.join(ui.config.data_dir, "security_audit.jsonl"), encoding="utf-8").read()
    assert root not in text and "skills" not in text                   # 沒有路徑


# ── 寫入權、changed、重新核准、取消連接 ─────────────────────────────────

def test_writer_toggle_is_blocked_while_changed_and_reapprove_fixes_it(env):
    bot, ui, c, root = env
    link_it(c, root)
    with open(os.path.join(folder_of(root), "run.py"), "a", encoding="utf-8") as f:
        f.write("# edit\n")
    status, listed = c.get("/api/packs/link")
    [item] = listed["items"]
    assert item["status"] == link.CHANGED and item["changed"]["alert"] is True
    assert any("run.py" in f for f in item["changed"]["files"])
    status, r = c.post("/api/packs/link/writer", {"name": "ledger", "on": True})
    assert status == 400 and "changed" in r["error"]
    assert link.writer_on(ui.config.data_dir, "ledger") is False
    rows = [x for x in audit_rows(ui) if x["event"] == "link_writer_on"]
    assert rows and rows[-1]["ok"] is False

    status, r = c.post("/api/packs/link/reapprove", {"name": "ledger", "publisher": "wrong"})
    assert status == 400 and "發行者" in r["error"]
    status, r = c.post("/api/packs/link/reapprove", {"name": "ledger", "publisher": PUBLISHER})
    assert status == 200 and r["ok"] and r["writer"] is False and r["status"] == "loaded"
    assert bot.app.registry.node("ledger.month") is not None
    assert c.get("/api/packs/link")[1]["items"][0]["status"] == link.OK
    assert c.post("/api/packs/link/writer", {"name": "ledger", "on": True})[0] == 200


def test_unlink_removes_it_from_the_running_synox_and_touches_no_service_file(env):
    bot, ui, c, root = env
    link_it(c, root)
    before = sorted(os.listdir(folder_of(root)))
    status, r = c.post("/api/packs/link/unlink", {"name": "ledger"})
    assert status == 200 and r["ok"] and r["reloaded"] is True
    assert bot.app.registry.node("ledger.month") is None
    assert lock.entry(ui.config.data_dir, "ledger") is None
    assert not any(link._key(p) == link._key(folder_of(root)) for p in ui.pack_dirs)
    cfg = json.loads(open(ui.config_path, encoding="utf-8").read())
    assert cfg["packs"]["dirs"] == []
    assert sorted(os.listdir(folder_of(root))) == before
    assert c.get("/api/packs/link")[1]["items"] == []
    status, r = c.post("/api/packs/link/unlink", {"name": "ledger"})
    assert status == 400


def test_unknown_action_and_wrong_method(env):
    _bot, _ui, c, _root = env
    assert c.post("/api/packs/link", {})[0] == 405
    status, _h, _b = c.raw("GET", "/api/packs/link/stage")
    assert status in (404, 405)


def test_reload_all_picks_up_a_service_linked_in_the_terminal(env):
    """終端機 `python -m synox link` 連好（config.json 有了）、SYNOX 開著：網頁「全部重新讀一次」就載入，不用重開。"""
    bot, ui, c, root = env
    link.confirm_link(folder_of(root), ui.config.data_dir, ui.config_path, approved_by=OWNER_ID, via="console",
                      publisher=PUBLISHER, root=root, unlock=link.Unlock(readable=True))
    assert bot.app.registry.node("ledger.month") is None
    status, d = c.post("/api/packs/reload")
    assert status == 200 and any(p["name"] == "ledger" and p["status"] == "loaded" for p in d["packs"])
    assert bot.app.registry.node("ledger.month") is not None


def test_reload_all_does_not_add_folders_that_are_not_linked(env, tmp_path_factory):
    _bot, ui, c, _root = env
    other = str(tmp_path_factory.mktemp("other"))
    write_service(other, manifest(name="other", title="別的（假）"), where=("skills", "other"))
    cfg = json.loads(open(ui.config_path, encoding="utf-8").read())
    cfg["packs"]["dirs"] = [os.path.join(other, "skills", "other")]           # 手寫進 config.json、沒有核准
    open(ui.config_path, "w", encoding="utf-8").write(json.dumps(cfg))
    before = tuple(ui.pack_dirs)
    assert c.post("/api/packs/reload")[0] == 200
    assert tuple(ui.pack_dirs) == before
