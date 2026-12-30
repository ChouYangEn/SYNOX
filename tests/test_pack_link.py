# -*- coding: utf-8 -*-
"""連接的本機服務（packs/link.py；ADR 0039、ADR 0067 S1）：找宣告資料夾、路徑規則、收緊表、連接／取消／重新核准、
changed（宣告資料夾或綁定變了）、寫入權（policy.decide、AI 工具清單、排程）、DANGER 不排程、提權不載入、
只在這台電腦、packs.lock 2 版的遷移、命令列。

一律暫存資料夾、假的宣告（不是任何真的服務）；子程序換成假的 JsonCli.call（不執行任何外部程式）、不開埠、不連網。"""

import json
import os
import sys
import threading
import time

import pytest

from conftest import OWNER_ID

from isdtelekit.core.registry import AI, ROUTINE, SCHEDULE, TYPED

from synox import policy
from synox.datastore import core
from synox.guard import origin as guard_origin
from synox.packs import admin, link, loader, lock
from synox.packs.manifest import read

pytestmark = pytest.mark.usefixtures("no_sockets")

PUBLISHER = "example-dev"
RUN_PY = "import json\nprint(json.dumps({'ok': True}))\n"


@pytest.fixture(autouse=True)
def _not_elevated(monkeypatch):
    """測試機可能是 root（雲端容器）：連接的服務照一般權限算；要測提權的自己換。"""
    monkeypatch.setattr(link, "_probe", lambda: "")


@pytest.fixture
def calls(monkeypatch):
    """假的子程序：記下每一次呼叫（argv），回 {"ok": true}；不執行任何程式。"""
    from isdtelekit.jobs import cli as jobs_cli
    seen = []

    def fake_call(self, *args, timeout=None, stdin=None):
        seen.append(list(args))
        return jobs_cli.CliReply(0, {"ok": True, "message": "done " + " ".join(args)})
    monkeypatch.setattr(jobs_cli.JsonCli, "call", fake_call)
    return seen


def manifest(**over):
    raw = {"name": "ledger", "title": "記帳本（假）", "summary": "測試用的假服務", "version": "0.1.0", "kind": "cli",
           "publisher": PUBLISHER, "access": "owner", "surfaces": ["dm"], "data": "none",
           "capabilities": ["subprocess"], "skill": "SKILL.md",
           "cli": {"python": sys.executable, "argv": ["{python}", "./run.py"], "cwd": ".", "timeout": 60,
                   "commands": [
                       {"name": "month", "argv": ["month"], "effect": "READ", "summary": "這個月", "default": True},
                       {"name": "add", "argv": ["add", "--amount={amount}"], "effect": "WRITE", "summary": "記一筆",
                        "fields": [{"name": "amount", "ask": "多少", "kind": "number", "required": True}]},
                   ]}}
    raw.update(over)
    return raw


DANGER_CMD = {"name": "revert", "argv": ["revert", "--id={batch}"], "effect": "DANGER", "confirm": True,
              "summary": "撤銷一批", "fields": [{"name": "batch", "ask": "哪一批", "required": True}]}


def write_service(root, raw=None, *, where=("skills", "ledger"), skill="---\nname: ledger\ndescription: 測試\n---\n"):
    """<root>/skills/ledger/{pack.json, SKILL.md, run.py}；回宣告資料夾。"""
    folder = os.path.join(str(root), *where)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "pack.json"), "w", encoding="utf-8") as f:
        json.dump(raw or manifest(), f, ensure_ascii=False)
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(skill)
    with open(os.path.join(folder, "run.py"), "w", encoding="utf-8") as f:
        f.write(RUN_PY)
    return folder


def write_config(tmp_path, **extra):
    path = tmp_path / "config.json"
    raw = {"owner_id": OWNER_ID, "data_dir": str(tmp_path / "data"), "keep": {"a": [1, 2]},
           "packs": {"enabled": "all", "dirs": []}, **extra}
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def unlocked(**kw):
    base = {"readable": True, "enrolled": False, "protects": False, "unlocked": False}
    base.update(kw)
    return link.Unlock(**base)


def do_link(tmp_path, root, *, raw=None, u=None, publisher=PUBLISHER, **kw):
    folder = write_service(root, raw) if raw is not None or not os.path.isdir(os.path.join(root, "skills")) else \
        os.path.join(root, "skills", "ledger")
    cfg = write_config(tmp_path) if not (tmp_path / "config.json").exists() else str(tmp_path / "config.json")
    data = str(tmp_path / "data")
    done = link.confirm_link(folder, data, cfg, approved_by=OWNER_ID, via="console", publisher=publisher,
                             root=str(root), unlock=u or unlocked(), **kw)
    return folder, data, cfg, done


def owner_user(bot):
    return bot.app.dispatcher.user_manager.get_or_create(OWNER_ID)


def node(bot, path):
    return bot.app.registry.node(path)


def item(bot, name="ledger"):
    return next(i for i in bot.app.extras["synox_pack_report"].items if i.name == name)


# ── 1 找宣告資料夾 ───────────────────────────────────────────────────

def test_find_packs_order_and_depth(tmp_path):
    direct = tmp_path / "direct"
    write_service(direct, where=())
    assert link.find_packs(str(direct)) == [str(direct)]

    two = tmp_path / "two"
    a = write_service(two, manifest(name="aaa"), where=("skills", "aaa"))
    b = write_service(two, manifest(name="bbb"), where=("skills", "bbb"))
    write_service(two, where=("synox-agent",))                    # skills/ 有了就不看後面
    assert link.find_packs(str(two)) == [a, b]

    agent = tmp_path / "agent"
    c = write_service(agent, where=("synox-agent",))
    write_service(agent, where=("synox-pack",))
    assert link.find_packs(str(agent)) == [c]

    old = tmp_path / "old"
    d = write_service(old, where=("synox-pack",))
    assert link.find_packs(str(old)) == [d]

    deep = tmp_path / "deep"
    write_service(deep, where=("x", "skills", "ledger"))          # 不往更深找
    assert link.find_packs(str(deep)) == []


# ── 2 路徑規則 ───────────────────────────────────────────────────────

def test_path_rules(tmp_path):
    synox_root = tmp_path / "synox"
    (synox_root / "data").mkdir(parents=True)
    (synox_root / "packs").mkdir()
    afile = tmp_path / "f.txt"
    afile.write_text("x")
    kw = {"synox_root": str(synox_root), "data_dir": str(synox_root / "data")}
    assert "不存在" in link.path_problem(str(tmp_path / "nope"), **kw)
    assert "不是資料夾" in link.path_problem(str(afile), **kw)
    assert "網路路徑" in link.path_problem(r"\\host\share\x", **kw)
    assert "網路路徑" in link.path_problem("//host/share/x", **kw)
    assert "網路路徑" in link.path_problem(r"\\?\C:\x", **kw)
    assert "太長" in link.path_problem("C:/" + "a" * 1100, **kw)
    assert "控制字元" in link.path_problem(str(tmp_path) + "\x00x", **kw)
    assert "控制字元" in link.path_problem(str(tmp_path) + "\nx", **kw)
    assert "完整路徑" in link.path_problem("relative/dir", **kw)
    assert "SYNOX" in link.path_problem(str(synox_root / "packs"), **kw)
    assert "SYNOX" in link.path_problem(str(synox_root), **kw)
    assert "SYNOX" in link.path_problem(str(synox_root / "data"), **kw)
    elsewhere = tmp_path / "datahome"
    elsewhere.mkdir()
    assert "data" in link.path_problem(str(elsewhere), synox_root=str(synox_root), data_dir=str(elsewhere))
    ok = tmp_path / "svc"
    ok.mkdir()
    assert link.path_problem(str(ok), **kw) == ""


def test_symlink_inside_or_on_the_path_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    folder = tmp_path / "svc"
    folder.mkdir()
    try:
        os.symlink(str(real), str(folder / "link"), target_is_directory=True)
        os.symlink(str(real), str(tmp_path / "alias"), target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("這台不能建立符號連結（Windows 沒有開發人員模式或權限）：跳過這一個案例")
    assert "捷徑" in link.path_problem(str(folder))
    assert "捷徑" in link.path_problem(str(tmp_path / "alias"))


def test_name_and_group_collisions(tmp_path):
    other = write_service(tmp_path / "other", manifest(name="ledger"), where=())
    root = tmp_path / "svc"
    folder = write_service(root)
    taken = link.taken_names([other], exclude=folder)
    summary = link.stage_link(folder, str(tmp_path / "data"), root=str(root), taken=taken)
    assert not summary["scan"]["ok"] and any("ledger" in p for p in summary["scan"]["problems"])


# ── 3、4 stage 不寫；confirm 寫鎖＋存宣告＋packs.dirs；沒有複製 ─────────────────

def test_stage_writes_nothing_and_confirm_writes_three_things(tmp_path):
    root = tmp_path / "svc"
    folder = write_service(root)
    cfg = write_config(tmp_path)
    before_cfg = json.loads(open(cfg, encoding="utf-8").read())
    data = tmp_path / "data"
    summary = link.stage_link(folder, str(data), root=str(root))
    assert summary["scan"]["ok"], summary["scan"]
    assert not data.exists()                                       # stage：一個檔都沒寫
    assert summary["link"]["writer"] is False and summary["signature"]["status"] == "none"
    lines = "\n".join(link.format_link(summary))
    assert "不複製" in lines and "服務本體不在鎖裡" in lines and "寫入權" in lines

    done = link.confirm_link(folder, str(data), cfg, approved_by=OWNER_ID, via="console", publisher=PUBLISHER,
                             root=str(root), reviewed=summary["hashes"], unlock=unlocked())
    record = lock.entry(str(data), "ledger")
    assert done["name"] == "ledger" and lock.is_linked(record)
    assert record["link"]["source"] == folder and record["link"]["root"] == str(root)
    assert record["link"]["writer"]["on"] is False
    binding = record["link"]["binding"]
    assert binding["folder"] == os.path.normcase(os.path.realpath(folder)) and binding["python"]
    assert record["trusted_publisher"] == PUBLISHER and record["signature"] == {"status": "none"}
    assert lock.LINK_MARKER in record["files"] and lock.files_of(record).keys() == {"pack.json", "SKILL.md", "run.py"}
    assert os.path.isfile(data / "links" / "ledger" / "pack.json")
    after_cfg = json.loads(open(cfg, encoding="utf-8").read())
    assert after_cfg["packs"]["dirs"] == [folder]
    for key, value in before_cfg.items():                          # 其他欄位一個字不動
        if key != "packs":
            assert after_cfg[key] == value
    assert {k: v for k, v in after_cfg["packs"].items() if k != "dirs"} == {"enabled": "all"}
    assert lock.verify(str(data), "ledger", folder) == (lock.LOCKED, [])


def test_nothing_is_copied_into_synox(tmp_path, make_bot, calls):
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert item(bot).status == "loaded"
    assert node(bot, "ledger.month") is not None and node(bot, "ledger.add") is not None
    assert not os.path.exists(os.path.join(loader.PACK_DIRS[0], "ledger"))
    assert sorted(os.listdir(folder)) == ["SKILL.md", "pack.json", "run.py"]


def test_reviewed_hashes_must_still_match(tmp_path):
    root = tmp_path / "svc"
    folder = write_service(root)
    cfg = write_config(tmp_path)
    summary = link.stage_link(folder, str(tmp_path / "data"), root=str(root))
    with open(os.path.join(folder, "run.py"), "a", encoding="utf-8") as f:
        f.write("# changed after review\n")
    with pytest.raises(link.LinkError, match="看報告之後被改過"):
        link.confirm_link(folder, str(tmp_path / "data"), cfg, approved_by=OWNER_ID, via="console",
                          publisher=PUBLISHER, root=str(root), reviewed=summary["hashes"], unlock=unlocked())
    assert lock.entry(str(tmp_path / "data"), "ledger") is None


# ── 收緊表（ADR 0067 決定 2）、發行者、驗證器、只在這台電腦 ─────────────────

@pytest.mark.parametrize("over, words", [
    ({"access": "member"}, "access"),
    ({"surfaces": ["dm", "channel"]}, "surfaces"),
    ({"publisher": ""}, "publisher"),
    ({"runtime": {"python": "auto"}}, "auto"),
    ({"cli": {**manifest()["cli"], "timeout": 900}}, "600"),
])
def test_tightening_rules_refuse_link(tmp_path, over, words):
    root = tmp_path / "svc"
    raw = manifest(**over)
    if "runtime" in over:
        raw["cli"] = {k: v for k, v in raw["cli"].items() if k != "python"}
    folder = write_service(root, raw)
    summary = None
    try:
        summary = link.stage_link(folder, str(tmp_path / "data"), root=str(root))
    except link.LinkError as e:                                    # pack.json 本身不合（第 1 關）也算拒
        assert words in str(e)
    if summary is not None:
        assert not summary["scan"]["ok"]
        assert any(words in p for p in summary["scan"]["problems"]), summary["scan"]["problems"]
    with pytest.raises(link.LinkError):
        link.confirm_link(folder, str(tmp_path / "data"), write_config(tmp_path), approved_by=OWNER_ID,
                          via="console", publisher=PUBLISHER or "x", root=str(root), unlock=unlocked())
    assert lock.entry(str(tmp_path / "data"), "ledger") is None


def test_tightening_table_directly():
    from types import SimpleNamespace
    m = SimpleNamespace(kind="python", access="everyone", surfaces=["dm", "channel"], publisher="",
                        runtime={"node": "auto", "container": {}}, web={"app": {"files": []}},
                        cli={"timeout": 601}, commands=[{"name": "x", "timeout": 1000}])
    problems = "\n".join(link.tighten_problems(m))
    for word in ("kind=cli", "access", "surfaces", "publisher", "runtime.node", "container", "web.app",
                 "cli.timeout", "commands.x.timeout"):
        assert word in problems


def test_publisher_must_be_typed_exactly_every_time(tmp_path):
    root = tmp_path / "svc"
    write_service(root)
    for typed in (None, "", "someone-else"):
        with pytest.raises(link.LinkError, match="發行者|publisher"):
            do_link(tmp_path, root, publisher=typed)
    do_link(tmp_path, root, publisher=f"  {PUBLISHER} ")


def test_danger_service_needs_an_authenticator_and_unlock(tmp_path):
    root = tmp_path / "svc"
    raw = manifest()
    raw["cli"]["commands"].append(DANGER_CMD)
    write_service(root, raw)
    with pytest.raises(link.LinkError, match="手機驗證器"):
        do_link(tmp_path, root, u=unlocked(enrolled=False))
    with pytest.raises(link.LinkError, match="解鎖"):
        do_link(tmp_path, root, u=unlocked(enrolled=True, protects=True))
    with pytest.raises(link.LinkError, match="讀不到"):
        do_link(tmp_path, root, u=link.Unlock(readable=False))
    do_link(tmp_path, root, u=unlocked(enrolled=True, protects=True, unlocked=True))


@pytest.mark.parametrize("via", ["telegram", "web", "remote", "ai", ""])
def test_link_only_from_this_computer(tmp_path, via):
    root = tmp_path / "svc"
    write_service(root)
    with pytest.raises(link.LinkError, match="這台電腦"):
        link.confirm_link(os.path.join(str(root), "skills", "ledger"), str(tmp_path / "data"), write_config(tmp_path),
                          approved_by=OWNER_ID, via=via, publisher=PUBLISHER, root=str(root), unlock=unlocked())
    assert lock.entry(str(tmp_path / "data"), "ledger") is None


@pytest.mark.parametrize("kind", ["telegram", "discord", "remote", "ai", "schedule", "system"])
def test_console_via_is_refused_when_the_request_came_from_chat(tmp_path, kind):
    root = tmp_path / "svc"
    write_service(root)
    with guard_origin.using(guard_origin.Origin(kind, OWNER_ID)):
        with pytest.raises(link.LinkError, match="這台電腦"):
            do_link(tmp_path, root)
        assert link.here_problem("web-local")
    audit = (tmp_path / "data" / "security_audit.jsonl").read_text(encoding="utf-8")
    assert '"event":"link_confirm"' in audit and '"ok":false' in audit


# ── changed：宣告資料夾或綁定變了 ─────────────────────────────────────

def test_skill_change_is_changed_not_loaded_notified_once_then_reapprove(tmp_path, make_bot):
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    with open(os.path.join(folder, "SKILL.md"), "a", encoding="utf-8") as f:
        f.write("多一句說明\n")
    assert lock.verify(data, "ledger", folder)[0] == lock.CHANGED
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert item(bot).status == link.CHANGED and node(bot, "ledger.month") is None
    notices = [t for t in bot.texts(OWNER_ID) if "連接的本機服務改過了" in t]
    assert len(notices) == 1
    bot2 = make_bot(pack_dirs=(folder,), lock_packs=False)              # 同樣的改動第二次載入不再通知
    assert not [t for t in bot2.texts(OWNER_ID) if "連接的本機服務改過了" in t]
    r = link.changed_report("ledger", data)
    assert r["only_docs"] is True and r["alert"] is False and r["scan"]["ok"]
    assert any("SKILL.md" in f for f in r["files"])
    link.reapprove("ledger", data, approved_by=OWNER_ID, via="console", publisher=PUBLISHER, unlock=unlocked())
    bot3 = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert item(bot3).status == "loaded" and node(bot3, "ledger.month") is not None


def test_new_danger_command_is_red_and_only_exists_after_reapprove(tmp_path, make_bot):
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    raw = manifest()
    raw["cli"]["commands"].append(DANGER_CMD)
    write_service(root, raw)
    r = link.changed_report("ledger", data)
    assert r["alert"] is True and any(c["alert"] and "revert" in c["text"] for c in r["manifest"])
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert node(bot, "ledger.revert") is None
    with pytest.raises(link.LinkError, match="手機驗證器"):           # DANGER：沒設定驗證器不能重新核准
        link.reapprove("ledger", data, approved_by=OWNER_ID, via="console", publisher=PUBLISHER, unlock=unlocked())
    link.reapprove("ledger", data, approved_by=OWNER_ID, via="console", publisher=PUBLISHER,
                   unlock=unlocked(enrolled=True))
    bot2 = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert node(bot2, "ledger.revert") is not None


def test_changed_argv_is_red_and_reapprove_needs_publisher(tmp_path):
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    raw = manifest()
    raw["cli"]["argv"] = ["{python}", "./other.py"]
    write_service(root, raw)
    with open(os.path.join(folder, "other.py"), "w", encoding="utf-8") as f:
        f.write(RUN_PY)
    r = link.changed_report("ledger", data)
    assert r["alert"] is True and any(c["alert"] and c["kind"] == "runtime" for c in r["manifest"])
    for typed in (None, "wrong"):
        with pytest.raises(link.LinkError):
            link.reapprove("ledger", data, approved_by=OWNER_ID, via="console", publisher=typed, unlock=unlocked())
    assert lock.verify(data, "ledger", folder)[0] == lock.CHANGED   # 舊鎖沒動
    link.reapprove("ledger", data, approved_by=OWNER_ID, via="console", publisher=PUBLISHER, unlock=unlocked())
    assert lock.verify(data, "ledger", folder) == (lock.LOCKED, [])


def test_reapprove_refused_when_gate_one_fails_keeps_old_lock(tmp_path):
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    old = lock.entry(data, "ledger")
    raw = manifest()
    raw["access"] = "member"                                       # 收緊表不過
    write_service(root, raw)
    with pytest.raises(link.LinkError, match="舊的核准不動"):
        link.reapprove("ledger", data, approved_by=OWNER_ID, via="console", publisher=PUBLISHER, unlock=unlocked())
    assert lock.entry(data, "ledger") == old
    assert link.links(data)[0]["status"] in (link.CHANGED, link.INVALID)


def test_binding_change_blocks_load_and_the_next_call(tmp_path, make_bot, calls):
    env = tmp_path / "env"
    env.mkdir()
    fake_python = env / "python.exe"
    fake_python.write_bytes(b"not a real interpreter")
    raw = manifest()
    raw["cli"]["python"] = str(fake_python)
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root, raw=raw)
    assert lock.entry(data, "ledger")["link"]["binding"]["python"] == os.path.normcase(os.path.realpath(fake_python))
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert item(bot).status == "loaded"
    bot.say(OWNER_ID, "/ledger")
    bot.app.tasks.wait(5)
    assert calls == [["month"]], bot.texts(OWNER_ID)
    fake_python.unlink()                                           # 直譯器換掉了：宣告資料夾一個字沒變
    assert lock.verify(data, "ledger", folder) == (lock.LOCKED, [])
    bot.say(OWNER_ID, "/ledger")
    bot.app.tasks.wait(5)
    assert calls == [["month"]]                                    # 這一次沒有執行
    assert any("跟核准時不一樣" in t for t in bot.texts(OWNER_ID))
    assert item(bot).status == link.CHANGED
    bot2 = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert item(bot2).status == link.CHANGED and "直譯器" in item(bot2).detail
    assert link.links(data)[0]["status"] == link.CHANGED


def test_lock_without_binding_is_changed(tmp_path, make_bot):
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    raw = lock.load(data)
    del raw["packs"]["ledger"]["link"]["binding"]                 # 舊版的核准（遷移步驟不補綁定）
    lock._save(data, raw)
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert item(bot).status == link.CHANGED and "舊版的核准" in item(bot).detail


# ── 寫入權（ADR 0067 決定 4） ─────────────────────────────────────────

def test_writer_off_blocks_write_for_people_ai_and_schedules(tmp_path, make_bot, calls):
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    user = owner_user(bot)
    add, month = node(bot, "ledger.add"), node(bot, "ledger.month")
    d = policy.decide(bot.app, user, add, via=TYPED)
    assert not d.allowed and d.reason == "link_writer" and "只能讀" in d.message
    for via in (AI, SCHEDULE, ROUTINE):
        assert not policy.decide(bot.app, user, add, via=via).allowed
    assert policy.decide(bot.app, user, month, via=AI).allowed
    from synox.agent.loop import ai_decision
    assert ai_decision(bot.app, user, add) is None and ai_decision(bot.app, user, month) is not None
    from synox.agent import tools as agent_tools
    names = [t.name for t in agent_tools.build(bot.app.registry, lambda n: ai_decision(bot.app, user, n), bot.app)]
    assert agent_tools.tool_name(month) in names and agent_tools.tool_name(add) not in names
    bot.say(OWNER_ID, "/ledger_add 120")
    bot.app.tasks.wait(5)
    assert calls == [] and any("只能讀" in t for t in bot.texts(OWNER_ID))

    with pytest.raises(link.LinkError, match="這台電腦"):           # 不是這台電腦：開不了
        link.set_writer(data, "ledger", True, by=OWNER_ID, via="telegram", unlock=unlocked())
    link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())
    assert policy.decide(bot.app, user, add, via=TYPED).allowed     # 馬上生效（每次讀鎖）
    assert policy.decide(bot.app, user, add, via=SCHEDULE).allowed
    bot.say(OWNER_ID, "/ledger_add 120")
    bot.app.tasks.wait(5)
    assert calls == [["add", "--amount=120"]]

    link.set_writer(data, "ledger", False, by=OWNER_ID, via="console")
    assert not policy.decide(bot.app, user, add, via=TYPED).allowed

    link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())
    link.reapprove("ledger", data, approved_by=OWNER_ID, via="console", publisher=PUBLISHER, unlock=unlocked())
    assert link.writer_on(data, "ledger") is False                 # 重新核准＝退回關
    audit = (tmp_path / "data" / "security_audit.jsonl").read_text(encoding="utf-8")
    for event in ("link_confirm", "link_writer_on", "link_writer_off", "link_reapprove"):
        assert f'"event":"{event}"' in audit
    assert folder not in audit and str(tmp_path) not in audit      # 安全紀錄沒有路徑


def test_writer_on_needs_unlock_when_an_authenticator_is_set(tmp_path):
    root = tmp_path / "svc"
    _folder, data, _cfg, _ = do_link(tmp_path, root)
    with pytest.raises(link.LinkError, match="解鎖"):
        link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked(enrolled=True))
    with pytest.raises(link.LinkError, match="讀不到"):
        link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=None)
    link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked(enrolled=True, unlocked=True))
    assert link.writer_on(data, "ledger") is True


def test_writer_cannot_be_turned_on_while_changed(tmp_path):
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    with open(os.path.join(folder, "run.py"), "a", encoding="utf-8") as f:
        f.write("# edit\n")
    with pytest.raises(link.LinkError, match="changed"):
        link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())


def test_danger_is_not_schedulable_unless_callers_say_schedule(tmp_path, make_bot):
    root = tmp_path / "svc"
    raw = manifest()
    raw["cli"]["commands"].append(DANGER_CMD)
    folder, data, _cfg, _ = do_link(tmp_path, root, raw=raw, u=unlocked(enrolled=True))
    link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked(enrolled=True, unlocked=True))
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    user = owner_user(bot)
    revert = node(bot, "ledger.revert")
    for via in (SCHEDULE, ROUTINE):
        d = policy.decide(bot.app, user, revert, via=via)
        assert not d.allowed and d.reason == "link_schedule"
    assert policy.decide(bot.app, user, node(bot, "ledger.add"), via=SCHEDULE).allowed

    raw["callers"] = {"revert": ["human", "schedule"]}             # 明寫了才可以（宣告在鎖裡、要重新核准）
    write_service(root, raw)
    link.reapprove("ledger", data, approved_by=OWNER_ID, via="console", publisher=PUBLISHER,
                   unlock=unlocked(enrolled=True))
    link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked(enrolled=True, unlocked=True))
    bot2 = make_bot(pack_dirs=(folder,), lock_packs=False)
    d = policy.decide(bot2.app, owner_user(bot2), node(bot2, "ledger.revert"), via=SCHEDULE)
    assert d.reason != "link_schedule"


def test_writes_to_one_service_run_one_at_a_time(tmp_path, make_bot, monkeypatch):
    from isdtelekit.jobs import cli as jobs_cli
    state = {"now": 0, "max": 0, "calls": 0}
    mu = threading.Lock()

    def slow_call(self, *args, timeout=None, stdin=None):
        with mu:
            state["now"] += 1
            state["calls"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.15)
        with mu:
            state["now"] -= 1
        return jobs_cli.CliReply(0, {"ok": True})
    monkeypatch.setattr(jobs_cli.JsonCli, "call", slow_call)
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    link.set_writer(data, "ledger", True, by=OWNER_ID, via="console", unlock=unlocked())
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    for n in (1, 2, 3):
        bot.say(OWNER_ID, f"/ledger_add {n}")
    bot.app.tasks.wait(10)
    assert state["calls"] == 3 and state["max"] == 1


# ── 提權（ADR 0067 決定 5） ───────────────────────────────────────────

def test_elevated_synox_does_not_load_linked_services(tmp_path, make_bot, monkeypatch, capsys):
    root = tmp_path / "svc"
    folder, data, cfg, _ = do_link(tmp_path, root)
    monkeypatch.setattr(link, "_probe", lambda: "admin")
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert item(bot).status == link.ELEVATED and node(bot, "ledger.month") is None
    audit = (tmp_path / "data" / "security_audit.jsonl").read_text(encoding="utf-8")
    assert '"event":"link_blocked"' in audit and "elevated-admin" in audit
    lines = "\n".join(link.doctor_lines(data))
    assert "系統管理員" in lines
    assert link.links(data)[0]["status"] == link.ELEVATED


def test_elevation_probe_failure_fails_closed(monkeypatch):
    def boom():
        raise OSError("nope")
    monkeypatch.setattr(link, "_probe", boom)
    assert link.elevated() == "unknown"


def test_doctor_lists_linked_services(tmp_path, monkeypatch):
    from synox import doctor
    root = tmp_path / "svc"
    folder, data, cfg, _ = do_link(tmp_path, root)
    out = []
    doctor.run(offline=True, config_path=cfg, out=out.append)
    text = "\n".join(out)
    assert "連接的本機服務：1 個" in text and "ledger" in text and "只能讀" in text


# ── 取消連接 ─────────────────────────────────────────────────────────

def test_unlink_cleans_everything_but_touches_no_service_file(tmp_path):
    root = tmp_path / "svc"
    folder, data, cfg, _ = do_link(tmp_path, root)
    tool_data = os.path.join(data, "ledger.json")
    with open(tool_data, "w", encoding="utf-8") as f:
        f.write("{}")
    before = sorted(os.listdir(folder))
    with pytest.raises(link.LinkError, match="這台電腦"):
        link.unlink("ledger", data, cfg, by=OWNER_ID, via="telegram", unlock=unlocked())
    with pytest.raises(link.LinkError, match="解鎖"):
        link.unlink("ledger", data, cfg, by=OWNER_ID, via="console", unlock=unlocked(enrolled=True, protects=True))
    link.unlink("ledger", data, cfg, by=OWNER_ID, via="console", unlock=unlocked())
    assert lock.entry(data, "ledger") is None
    assert not os.path.exists(os.path.join(data, "links", "ledger"))
    assert json.loads(open(cfg, encoding="utf-8").read())["packs"]["dirs"] == []
    assert sorted(os.listdir(folder)) == before and os.path.isfile(tool_data)
    assert link.links(data) == []


def test_missing_folder_is_reported_and_synox_still_starts(tmp_path, make_bot):
    import shutil
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    shutil.rmtree(str(root))
    assert link.links(data)[0]["status"] == link.MISSING
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    assert bot.app.extras["synox_pack_report"].items == []


# ── 不留半套、不被一般核准蓋掉、舊版 SYNOX 不載入 ─────────────────────────

def test_confirm_rolls_back_when_config_cannot_be_written(tmp_path, monkeypatch):
    from synox.wizard import logic
    root = tmp_path / "svc"
    write_service(root)

    def refuse(path, cfg):
        raise PermissionError("read-only")
    monkeypatch.setattr(logic, "write_config", refuse)
    with pytest.raises(link.LinkError, match="已經還原"):
        do_link(tmp_path, root)
    data = str(tmp_path / "data")
    assert lock.entry(data, "ledger") is None and not os.path.exists(os.path.join(data, "links", "ledger"))


def test_plain_approve_cannot_overwrite_a_linked_record(tmp_path):
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    record = lock.entry(data, "ledger")
    _m, _r, problems = admin.approve_installed(folder, data, approved_by=OWNER_ID, trust_publisher=PUBLISHER)
    assert problems and "連接的本機服務" in problems[0]
    assert lock.entry(data, "ledger") == record


def test_old_synox_sees_a_linked_record_as_tampered(tmp_path):
    """舊版不認得 linked：它對 files 原樣比，一定少了那個記號＝當作被改過、不載入（不會繞過寫入權）。"""
    root = tmp_path / "svc"
    folder, data, _cfg, _ = do_link(tmp_path, root)
    record = lock.entry(data, "ledger")
    assert any(lock.LINK_MARKER in c for c in lock.diff(record["files"], lock.hash_files(folder)))


# ── packs.lock 2 版（ADR 0044） ─────────────────────────────────────────

def test_lock_v1_to_v2_migration(tmp_path):
    data = tmp_path / "data"
    v1 = {"version": 1, "packs": {
        "plain": {"name": "plain", "files": {"pack.json": "0" * 64}},
        "svc": {"name": "svc", "files": {"pack.json": "1" * 64}, "linked": True,
                "link": {"source": "/x/svc", "root": "/x"}},
        "svc2": {"name": "svc2", "files": {}, "linked": True, "link": {"writer": {"on": True}}}}}
    data.mkdir()
    (data / "packs.lock").write_text(json.dumps(v1), encoding="utf-8")
    out = {o.kind: o for o in core.upgrade_data_dir(str(data))}
    assert out[core.LOCK.label].action == "upgraded" and (out[core.LOCK.label].before, out[core.LOCK.label].after) == (1, 3)
    after = json.loads((data / "packs.lock").read_text(encoding="utf-8"))
    assert after["version"] == 3
    assert after["packs"]["plain"] == v1["packs"]["plain"]                       # 沒連接的一個字都不動
    assert after["packs"]["svc"]["link"]["writer"]["on"] is False                # 沒寫＝關
    assert "binding" not in after["packs"]["svc"]["link"]                         # 綁定不補：載入時 changed
    assert after["packs"]["svc2"]["link"]["writer"] == {"on": True}             # 已經有的不改
    again = core.LOCK.steps[1](json.loads(json.dumps(after)))
    assert again == after                                                         # 重跑一次一樣
    assert core.LOCK.gaps() == []
    assert link.writer_on(str(data), "svc") is False


def test_lock_v2_to_v3_adds_output_alive_off(tmp_path):
    """3 版（擁有者 2026-12-29 決定、暫定）：連接的那一筆多 link.output_alive，舊的＝關；沒連接的一個字都不動。"""
    data = tmp_path / "data"
    v2 = {"version": 2, "packs": {
        "plain": {"name": "plain", "files": {"pack.json": "0" * 64}},
        "svc": {"name": "svc", "files": {}, "linked": True, "link": {"source": "/x/svc", "writer": {"on": True}}},
        "svc2": {"name": "svc2", "files": {}, "linked": True, "link": {"output_alive": {"on": True}}}}}
    data.mkdir()
    (data / "packs.lock").write_text(json.dumps(v2), encoding="utf-8")
    out = {o.kind: o for o in core.upgrade_data_dir(str(data))}
    assert (out[core.LOCK.label].before, out[core.LOCK.label].after) == (2, 3)
    after = json.loads((data / "packs.lock").read_text(encoding="utf-8"))
    assert after["version"] == 3 and after["packs"]["plain"] == v2["packs"]["plain"]
    assert after["packs"]["svc"]["link"]["output_alive"]["on"] is False
    assert after["packs"]["svc"]["link"]["writer"] == {"on": True}               # 寫入權不動
    assert after["packs"]["svc2"]["link"]["output_alive"] == {"on": True}       # 已經有的不改
    assert core.LOCK.steps[2](json.loads(json.dumps(after))) == after
    assert link.output_alive_on(str(data), "svc") is False and link.output_alive_on(str(data), "svc2") is True
    assert link.output_alive_on(str(data), "plain") is False and link.output_alive_on(str(data), "nope") is False


# ── 命令列 ───────────────────────────────────────────────────────────

class FakeConsole:
    def __init__(self, answers=(), unlock=None, good_code="123456"):
        self.answers, self.lines = list(answers), []
        self._unlock, self.good = unlock or unlocked(), good_code
        self.asked = []

    def ask(self, prompt):
        self.asked.append(prompt)
        return self.answers.pop(0) if self.answers else ""

    def out(self, text):
        self.lines.append(str(text))

    def console(self, config):
        from synox.packs import link_cli
        return link_cli.Console(config, ask=self.ask, out=self.out,
                                unlock_of=lambda _c: link.Unlock(**{k: getattr(self._unlock, k) for k in
                                                                     ("readable", "enrolled", "protects", "unlocked")}),
                                verify=lambda _u, code: code == self.good)


def run_cli(argv, tmp_path, fake):
    """照 __main__ 的參數形狀造 Namespace，叫 cmd_link／cmd_unlink／cmd_links（不開子程序）。"""
    import argparse
    from synox import __main__ as cli
    from synox.config import SynoxConfig
    cfg_path = str(tmp_path / "config.json")
    config = SynoxConfig.load(cfg_path, require_token=False)
    cmd, rest = argv[0], argv[1:]
    p = argparse.ArgumentParser()
    if cmd == "link":
        p.add_argument("folder")
        p.add_argument("--yes", action="store_true")
        p.add_argument("--trust", default=None)
        p.add_argument("--trust-publisher", default=None)
        p.add_argument("--accept-warning", action="append", default=None)
    elif cmd == "unlink":
        p.add_argument("name")
    else:
        p.add_argument("links_cmd", nargs="?", default="status")
        p.add_argument("name", nargs="?", default=None)
        p.add_argument("state", nargs="?", default=None)
        p.add_argument("--trust-publisher", default=None)
        p.add_argument("--accept-warning", action="append", default=None)
    args = p.parse_args(rest)
    args.config = cfg_path
    handler = {"link": cli.cmd_link, "unlink": cli.cmd_unlink, "links": cli.cmd_links}[cmd]
    return handler(args, console=fake.console(config))


def test_main_wires_the_links_command(tmp_path, capsys):
    from synox import __main__ as cli
    root = tmp_path / "svc"
    do_link(tmp_path, root)
    assert cli.main(["--config", str(tmp_path / "config.json"), "links"]) == 0
    assert "ledger" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["links", "writer", "ledger", "maybe"])           # on|off 以外 argparse 就拒


def test_cli_link_links_writer_unlink(tmp_path, tmp_path_factory):
    root = tmp_path_factory.mktemp("svc")                          # SYNOX 的資料夾（tmp_path）外面
    folder = write_service(root)
    write_config(tmp_path)
    fake = FakeConsole()
    code = run_cli(["link", str(root), "--yes", "--trust-publisher", PUBLISHER], tmp_path, fake)
    text = "\n".join(fake.lines)
    assert code == 0, text
    assert "🔗 連接本機服務" in text and "連接好了" in text and "寫入權：關" in text
    data = str(tmp_path / "data")
    assert lock.is_linked(lock.entry(data, "ledger"))

    fake = FakeConsole()
    assert run_cli(["links"], tmp_path, fake) == 0
    assert any("ledger" in line and "只能讀" in line for line in fake.lines)

    fake = FakeConsole(unlock=unlocked(enrolled=True), answers=["000000", "123456"])
    assert run_cli(["links", "writer", "ledger", "on"], tmp_path, fake) == 0
    assert link.writer_on(data, "ledger") is True and len(fake.asked) == 2

    fake = FakeConsole(unlock=unlocked(enrolled=True), answers=[""])
    assert run_cli(["links", "writer", "ledger", "off"], tmp_path, fake) == 0
    assert link.writer_on(data, "ledger") is False and fake.asked == []       # 關不用碼

    with open(os.path.join(folder, "SKILL.md"), "a", encoding="utf-8") as f:
        f.write("x\n")
    fake = FakeConsole()
    assert run_cli(["links", "show", "ledger"], tmp_path, fake) == 0
    assert any("只有說明" in line for line in fake.lines)
    fake = FakeConsole(answers=[PUBLISHER])                         # 沒給 --trust-publisher：問一次
    assert run_cli(["links", "reapprove", "ledger"], tmp_path, fake) == 0

    fake = FakeConsole()
    assert run_cli(["unlink", "ledger"], tmp_path, fake) == 0
    assert lock.entry(data, "ledger") is None


def test_cli_link_without_yes_asks_and_no_means_no(tmp_path, tmp_path_factory):
    root = tmp_path_factory.mktemp("svc")
    write_service(root)
    write_config(tmp_path)
    fake = FakeConsole(answers=["n"])
    assert run_cli(["link", str(root), "--trust-publisher", PUBLISHER], tmp_path, fake) == 1
    assert lock.entry(str(tmp_path / "data"), "ledger") is None


def test_cli_link_refuses_service_inside_synox(tmp_path):
    root = tmp_path / "svc"                                        # 在 SYNOX 的資料夾（config.json 所在）裡面
    write_service(root)
    write_config(tmp_path)
    fake = FakeConsole()
    assert run_cli(["link", str(root), "--yes", "--trust-publisher", PUBLISHER], tmp_path, fake) == 2
    assert any("SYNOX 自己的資料夾" in line for line in fake.lines)


def test_cli_link_refuses_folder_without_pack(tmp_path):
    (tmp_path / "empty").mkdir()
    write_config(tmp_path)
    fake = FakeConsole()
    assert run_cli(["link", str(tmp_path / "empty"), "--yes"], tmp_path, fake) == 2
    assert any("沒有 pack.json" in line for line in fake.lines)
