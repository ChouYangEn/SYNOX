"""工具摘要卡（`web.glance`，ADR 0060）：宣告的檢查、格式與截斷、網頁 API、逾時與壞掉的工具隔開、每人一份、動作的權限與確認卡。

pack 都是測試自己寫在 tmp 裡的（python pack 在 SYNOX 程序裡跑；cli pack 是一支本機的 Python 小程式，經 JobRunner 跑）。
不連網、不開埠、不叫真的 AI。網頁怎麼畫在 tests/js/test_glance.js。
"""

import json
import os
import sys
import threading

import pytest

from isdtelekit.users.roles import BasicRoles

from synox.packs import glance as pack_glance
from synox.packs import lock
from synox.packs.manifest import ManifestError, read, validate

from conftest import OTHER_ID
from test_web import Client, ui_of

pytestmark = pytest.mark.usefixtures("no_sockets")

TODO_PY = '''
from isdtelekit.core.registry import DANGER, READ, WRITE, Field
from synox.packs import kit

GATE = {}


def install(app, pack):
    def items(user):
        return pack.store.of(user).load({"items": []})["items"]

    def add(api, chat_id, user, values):
        pack.store.of(user).update(lambda d: d.setdefault("items", []).append(values["text"]), {"items": []})
        api.send_message(chat_id, "記下了")

    def done(api, chat_id, user, values):
        pack.store.of(user).update(lambda d: d["items"].remove(values["text"]) if values["text"] in d["items"] else None,
                                   {"items": []})
        api.send_message(chat_id, "完成：" + values["text"])

    def show(api, chat_id, user, values):
        api.send_message(chat_id, "清單：" + "、".join(items(user)))

    def wipe(api, chat_id, user, values):
        pack.store.of(user).save({"items": []})
        api.send_message(chat_id, "全部刪掉了")

    def today(user):
        mode = GATE.get("mode")
        if mode == "boom":
            raise RuntimeError("secret user data in the error")
        if mode == "hang":
            GATE["event"].wait(30)
        if mode == "raw":
            return GATE["raw"]
        acts = lambda t: [{"label": "完成", "command": "done", "args": {"text": t}},
                          {"label": "看全部", "command": "show"}]
        return {"glance": 1, "title": "今天的待辦",
                "items": [{"text": t, "sub": "今天", "actions": acts(t)} for t in items(user)],
                "empty": "今天沒有待辦"}

    kit.command(pack.group, "add", add, "記一件", default=True, effect=WRITE, fields=[Field("text", "內容", required=True)])
    kit.command(pack.group, "done", done, "完成一件", effect=WRITE, fields=[Field("text", "哪一件", required=True)])
    kit.command(pack.group, "show", show, "看全部", effect=READ)
    kit.command(pack.group, "wipe", wipe, "全部刪掉", effect=DANGER)
    pack.web_route("today", today)
'''

CLI_PY = r'''
import json, sys
args = sys.argv[1:]
if "today" in args:
    print(json.dumps({"ok": True, "data": {"glance": 1, "title": "cli 的摘要",
                                          "items": [{"text": "第一件", "badge": "新"}]}}, ensure_ascii=False))
else:
    print(json.dumps({"ok": True, "message": "ok " + " ".join(args)}, ensure_ascii=False))
'''


def _write(folder, manifest, files):
    os.makedirs(folder, exist_ok=True)
    for name, text in files.items():
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: x\ndescription: 測試\n---\n")
    with open(os.path.join(folder, "pack.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False)


def todo_pack(root, name="todo", glance="today", access="member"):
    _write(os.path.join(root, name), {
        "name": name, "title": "✅ 待辦", "summary": "測試用", "version": "0.1.0", "kind": "python", "group": name,
        "access": access, "surfaces": ["dm"], "data": "user", "python": {"module": "pack"}, "skill": "SKILL.md",
        "storage": "vault", "web": {"glance": glance}}, {"pack.py": TODO_PY})


def cli_pack(root, name="clip", command_effect="read", required=False):
    _write(os.path.join(root, name), {
        "name": name, "title": "🧾 cli 工具", "summary": "測試用", "version": "0.1.0", "kind": "cli",
        "access": "owner", "auth": "none", "capabilities": ["subprocess"], "skill": "SKILL.md",
        "cli": {"python": sys.executable, "argv": ["{python}", "{pack_dir}/tool.py"], "json_flag": "--json", "timeout": 30,
                "commands": [{"name": "today", "effect": command_effect, "summary": "今天", "argv": ["today"],
                              "fields": [{"name": "day", "ask": "哪天", "required": required}]},
                             {"name": "add", "effect": "write", "summary": "加", "argv": ["add", "--text={text}"],
                              "fields": [{"name": "text", "ask": "內容", "required": True}]}]},
        "web": {"glance": "today"}}, {"tool.py": CLI_PY})


@pytest.fixture
def todo(make_bot, tmp_path, owner):
    root = str(tmp_path / "packs")
    todo_pack(root)

    bots = []

    def factory(**kw):
        bot = make_bot(pack_dirs=(root,), **kw)
        bots.append(gate_of(bot))
        c = Client(ui_of(bot))
        c.login(owner)
        return bot, c
    yield factory
    for gate in bots:                    # 卡住的 today() 放掉（不然執行緒一直等）
        event = gate.get("event")
        if event is not None:
            event.set()


def gate_of(bot):
    pack = next(p for p in bot.app.extras["synox_packs"] if p.name == "todo")
    return pack.web_routes["today"].__globals__["GATE"]


def card_of(c, name="todo"):
    status, data = c.get("/api/glances")
    assert status == 200, data
    found = [card for card in data["cards"] if card["pack"] == name]
    return found[0] if found else None


# ── 宣告（第 1 關） ───────────────────────────────────────────────────

def test_manifest_accepts_glance_and_declares_the_route(tmp_path):
    todo_pack(str(tmp_path))
    m = read(str(tmp_path / "todo"))
    assert m.web["glance"] == "today" and "today" in m.web["api"]


@pytest.mark.parametrize("value, needle", [
    (["today"], "web.glance 要是一個 route 名字"),
    ("To Day", "web.glance 要是一個 route 名字"),
    ("../x", "web.glance 要是一個 route 名字"),
])
def test_manifest_rejects_a_bad_glance_with_a_clear_message(tmp_path, value, needle):
    todo_pack(str(tmp_path), glance=value)
    with pytest.raises(ManifestError) as e:
        validate(json.load(open(tmp_path / "todo" / "pack.json", encoding="utf-8")), str(tmp_path / "todo"), strict=True)
    assert needle in str(e.value)


def test_manifest_glance_on_a_cli_pack_needs_a_read_command_without_required_fields(tmp_path):
    cli_pack(str(tmp_path / "a"), command_effect="write")
    with pytest.raises(ManifestError) as e:
        validate(json.load(open(tmp_path / "a" / "clip" / "pack.json", encoding="utf-8")), str(tmp_path / "a" / "clip"),
                 strict=True)
    assert "web.glance" in str(e.value) and "READ" in str(e.value)
    cli_pack(str(tmp_path / "b"), required=True)
    with pytest.raises(ManifestError):
        validate(json.load(open(tmp_path / "b" / "clip" / "pack.json", encoding="utf-8")), str(tmp_path / "b" / "clip"),
                 strict=True)
    cli_pack(str(tmp_path / "c"))
    m = read(str(tmp_path / "c" / "clip"))
    assert m.web["glance"] == "today" and m.web["routes"] == {"today": "today"}


def test_manifest_glance_only_for_cli_and_python():
    assert pack_glance.parse_decl({"glance": "x"}, "mcp")[1]
    assert pack_glance.parse_decl({"glance": "x"}, "python") == ("x", [])
    assert pack_glance.parse_decl({}, "mcp") == ("", [])


def test_bad_glance_on_an_installed_pack_is_dropped_not_fatal(tmp_path):
    todo_pack(str(tmp_path), glance=42)
    raw = json.load(open(tmp_path / "todo" / "pack.json", encoding="utf-8"))
    m = validate(raw, str(tmp_path / "todo"), strict=False)            # 載入時：工具照樣載入，只是沒有摘要卡
    assert m.web["glance"] == ""


# ── 格式與截斷 ───────────────────────────────────────────────────────

def test_normalize_clamps_everything():
    raw = {"glance": 1, "title": "T" * 100,
           "items": [{"text": "x" * 200 + "\n第二行", "sub": "s" * 300, "badge": "b" * 50,
                      "actions": [{"label": "L" * 40, "command": "done", "args": {"id": 3}},
                                  {"label": "二", "command": "show"},
                                  {"label": "三", "command": "show"}]}] + [{"text": f"項目 {i}"} for i in range(20)],
           "empty": "e" * 200}
    out = pack_glance.normalize(raw)
    assert out["state"] == "ok"
    assert len(out["title"]) == 40 and out["title"].endswith("…")
    assert len(out["items"]) == 8 and out["more"] == "還有 13 項"
    first = out["items"][0]
    assert len(first["text"]) == 80 and "\n" not in first["text"]
    assert len(first["sub"]) == 120 and len(first["badge"]) == 12
    assert len(first["actions"]) == 2 and len(first["actions"][0]["label"]) == 12
    assert first["actions"][0]["args"] == {"id": "3"}
    assert len(out["empty"]) == 80


def test_normalize_strips_invisible_and_bidi_characters_and_keeps_links_as_text():
    out = pack_glance.normalize({"glance": 1, "items": [{"text": "a‮b​c <a href='https://x.example'>點</a>"}]})
    assert out["items"][0]["text"] == "abc <a href='https://x.example'>點</a>"      # 只是字；網頁用 textContent


def test_normalize_versions_and_envelopes():
    assert pack_glance.normalize({"ok": True, "data": {"glance": 1, "items": []}})["state"] == "ok"
    assert pack_glance.normalize({"glance": 2})["state"] == "too_new"
    for bad in (None, "x", [], {"title": "沒有 glance"}, {"glance": "1"}, {"glance": True}, {"glance": 0}):
        assert pack_glance.normalize(bad)["state"] == "unavailable"


def test_normalize_drops_actions_with_bad_shapes():
    out = pack_glance.normalize({"glance": 1, "items": [{"text": "x", "actions": [
        {"label": "a", "command": "money.add"}, {"label": "b", "command": "/money_add"},
        {"label": "c", "command": "ok", "args": {"A B": "1"}}, {"label": "d", "command": "ok", "args": [1]},
        {"label": "", "command": "ok"}, {"label": "e", "command": "ok", "args": {"k": "v" * 101}}]}]})
    assert out["items"][0]["actions"] == []


def test_arg_problem():
    names = ["text", "force"]
    assert pack_glance.arg_problem("買牛奶 兩瓶", names) == ""
    assert pack_glance.arg_problem("x force=true", names) == "field"
    assert pack_glance.arg_problem("/money_wipe", names) == "prefix"
    assert pack_glance.arg_problem("-rf", names) == "prefix"
    assert pack_glance.arg_problem("a\nb", names) == "control"
    assert pack_glance.arg_problem("", names) == "empty"


# ── 網頁 API ─────────────────────────────────────────────────────────

def test_api_renders_a_valid_glance(todo):
    bot, c = todo()
    c.say("tools", "/todo 繳電話費")
    card = card_of(c)
    assert card["state"] == "ok" and card["tool"] == "✅ 待辦" and card["title"] == "今天的待辦"
    assert card["items"][0]["text"] == "繳電話費" and card["items"][0]["sub"] == "今天"
    acts = card["items"][0]["actions"]
    assert [a["label"] for a in acts] == ["完成", "看全部"]
    assert acts[0]["text"] == "/todo_done text=繳電話費" and acts[0]["write"] is True
    assert acts[1]["text"] == "/todo_show" and acts[1]["write"] is False
    assert card_of(c, "money") is None                  # 沒宣告 glance 的工具沒有卡


def test_api_needs_login(todo):
    bot, c = todo()
    assert ui_of(bot).handle("GET", "/api/glances", {"Host": c.host})[0] == 401


def test_cli_glance_runs_with_a_timeout(make_bot, tmp_path, owner, monkeypatch):
    root = str(tmp_path / "packs")
    cli_pack(root)
    bot = make_bot(pack_dirs=(root,))
    c = Client(ui_of(bot))
    c.login(owner)
    pack = next(p for p in bot.app.extras["synox_packs"] if p.name == "clip")
    fn = pack.web_routes["today"]
    seen = {}
    orig = fn

    def spy(user, timeout=None):
        seen["timeout"] = timeout
        return orig(user, timeout=timeout)
    spy.synox_takes_timeout = True
    pack.web_routes["today"] = spy
    card = card_of(c, "clip")
    assert card["state"] == "ok" and card["items"][0]["text"] == "第一件" and card["items"][0]["badge"] == "新"
    assert seen["timeout"] == pytest.approx(4.0)


def test_broken_pack_is_isolated_and_its_error_is_not_shown(todo, caplog):
    bot, c = todo()
    gate = gate_of(bot)
    gate["mode"] = "boom"
    card = card_of(c)
    assert card["state"] == "unavailable" and "items" not in card
    assert "secret user data" not in json.dumps(c.get("/api/glances")[1], ensure_ascii=False)
    assert "secret user data" not in caplog.text
    gate["mode"] = "raw"
    gate["raw"] = {"no": "glance key"}
    assert card_of(c)["state"] == "unavailable"
    gate["raw"] = {"glance": 9}
    assert card_of(c)["state"] == "too_new"


def test_slow_pack_times_out_and_does_not_pile_up_threads(todo):
    bot, c = todo()
    ui_of(bot).glances.timeout = 0.2
    gate = gate_of(bot)
    gate["mode"] = "hang"
    gate["event"] = threading.Event()
    assert card_of(c)["state"] == "unavailable"
    started = bot.app.tasks.pending
    assert card_of(c)["state"] == "unavailable"           # 上一次還卡著：不再開新的
    assert bot.app.tasks.pending == started
    gate["event"].set()
    bot.app.tasks.wait(5)
    gate["mode"] = None
    assert card_of(c)["state"] == "ok"


def test_other_users_data_does_not_leak(make_bot, tmp_path, owner):
    root = str(tmp_path / "packs")
    todo_pack(root)
    lock_dir = tmp_path / "data"
    from conftest import trust_core
    trust_core(lock_dir, os.path.join(root, "todo"))          # 伺服器版給成員用：擁有者裝的時候選了 core
    bot = make_bot(raw={"mode": "server"}, pack_dirs=(root,))
    bot.make(OTHER_ID, BasicRoles.MEMBER)
    me, other = Client(ui_of(bot)), Client(ui_of(bot))
    me.login(owner)
    other.login(OTHER_ID)
    me.say("tools", "/todo 擁有者的秘密")
    other.say("tools", "/todo 成員自己的")
    assert [i["text"] for i in card_of(me)["items"]] == ["擁有者的秘密"]
    assert [i["text"] for i in card_of(other)["items"]] == ["成員自己的"]


def test_pack_not_visible_to_this_user_shows_nothing(make_bot, tmp_path, owner):
    root = str(tmp_path / "packs")
    todo_pack(root, access="owner")
    bot = make_bot(raw={"mode": "server"}, pack_dirs=(root,))
    bot.make(OTHER_ID, BasicRoles.MEMBER)
    other = Client(ui_of(bot))
    other.login(OTHER_ID)
    assert card_of(other) is None
    assert other.post("/api/glances/todo/do", {"command": "show"})[0] == 404


def test_unapproved_pack_shows_nothing(make_bot, tmp_path, owner):
    root = str(tmp_path / "packs")
    todo_pack(root)
    bot = make_bot(pack_dirs=(root,), lock_packs=False)          # 沒經過安裝頁：沒有鎖 → 不載入
    c = Client(ui_of(bot))
    c.login(owner)
    assert card_of(c) is None


def test_tampered_pack_shows_unavailable_and_does_not_run(todo, tmp_path):
    bot, c = todo()
    pack = next(p for p in bot.app.extras["synox_packs"] if p.name == "todo")
    pack.tampered_since_load = lambda: ["pack.py"]
    gate = gate_of(bot)
    gate["mode"] = "boom"                                         # 叫到就會壞：確定根本沒叫
    called = []
    orig = pack.web_routes["today"]
    pack.web_routes["today"] = lambda user: called.append(1) or orig(user)
    assert card_of(c)["state"] == "unavailable" and called == []
    assert c.post("/api/glances/todo/do", {"command": "show"})[0] == 409


# ── 動作 ─────────────────────────────────────────────────────────────

def test_action_runs_the_users_own_command_through_the_dispatcher(todo, monkeypatch):
    bot, c = todo()
    c.say("tools", "/todo 繳電話費")
    from synox import policy
    calls = []
    real = policy.decide

    def spy(app, user, node, **kw):
        calls.append((node.path, kw.get("via")))
        return real(app, user, node, **kw)
    monkeypatch.setattr(policy, "decide", spy)
    status, data = c.post("/api/glances/todo/do", {"command": "done", "args": {"text": "繳電話費"}})
    assert status == 200 and data["text"] == "/todo_done text=繳電話費"
    bot.app.tasks.wait(10)
    assert ("todo.done", "typed") in calls                         # glance 自己問了一次，dispatcher 的 authorize 也問
    events = c.get(f"/api/chat/tools/events?since={data['since']}")[1]
    texts = [m["text"] for m in events["messages"]]
    assert "/todo_done text=繳電話費" in texts and "完成：繳電話費" in texts
    assert card_of(c)["items"] == []


def test_action_denied_by_policy_is_not_offered_and_refused(todo, monkeypatch):
    bot, c = todo()
    c.say("tools", "/todo 一件")
    from synox import policy
    real = policy.decide

    def deny_done(app, user, node, **kw):
        if node.path == "todo.done":
            return policy.Decision(False, "role")
        return real(app, user, node, **kw)
    monkeypatch.setattr(policy, "decide", deny_done)
    acts = card_of(c)["items"][0]["actions"]
    assert [a["command"] for a in acts] == ["show"]
    status, data = c.post("/api/glances/todo/do", {"command": "done", "args": {"text": "一件"}})
    assert status == 400 and "不能用" in data["error"]


def test_action_that_needs_confirmation_shows_the_confirm_card(make_bot, tmp_path, owner):
    """工具回 needs_confirm：跟工具頁一樣在「🧰 工具頁」出確認卡（按 ✅ 才真的做）。"""
    root = str(tmp_path / "packs")
    confirm_py = r'''
import json, os, sys
args = sys.argv[1:]
if "today" in args:
    print(json.dumps({"glance": 1, "items": [{"text": "舊的", "actions": [{"label": "清掉", "command": "purge"}]}]}))
elif os.environ.get("SYNOX_CONFIRMED") == "1":
    print(json.dumps({"ok": True, "message": "清掉了"}))
else:
    print(json.dumps({"ok": True, "needs_confirm": True, "summary": "要清掉 1 件", "confirm_token": "t1"}))
'''
    _write(os.path.join(root, "conf"), {
        "name": "conf", "title": "確認測試", "summary": "測試用", "version": "0.1.0", "kind": "cli",
        "access": "owner", "auth": "none", "capabilities": ["subprocess"], "skill": "SKILL.md",
        "cli": {"python": sys.executable, "argv": ["{python}", "{pack_dir}/tool.py"], "json_flag": "--json", "timeout": 30,
                "commands": [{"name": "today", "effect": "read", "summary": "今天", "argv": ["today"]},
                             {"name": "purge", "effect": "write", "summary": "清掉", "argv": ["purge"]}]},
        "web": {"glance": "today"}}, {"tool.py": confirm_py})
    bot = make_bot(pack_dirs=(root,))
    c = Client(ui_of(bot))
    c.login(owner)
    act = card_of(c, "conf")["items"][0]["actions"][0]
    assert act["text"] == "/conf_purge" and act["write"] is True
    status, data = c.post("/api/glances/conf/do", {"command": "purge"})
    assert status == 200
    bot.app.tasks.wait(20)
    events = c.get(f"/api/chat/tools/events?since={data['since']}")[1]
    cards = [m for m in events["messages"] if m.get("buttons")]
    assert cards and "要清掉 1 件" in cards[-1]["text"]
    assert not any("清掉了" in m["text"] for m in events["messages"])          # 還沒按 ✅：沒有做


def test_pack_cannot_target_another_pack_or_a_core_command(todo):
    bot, c = todo()
    c.say("tools", "/todo 一件")
    gate = gate_of(bot)
    gate["mode"] = "raw"
    gate["raw"] = {"glance": 1, "items": [{"text": "x", "actions": [
        {"label": "記帳", "command": "money"}, {"label": "提醒", "command": "remind_add", "args": {"text": "x"}},
        {"label": "刪光", "command": "wipe"}, {"label": "塞參數", "command": "done", "args": {"text": "a text=b"}},
        {"label": "沒宣告", "command": "done", "args": {"nope": "1"}}]}]}
    assert card_of(c)["items"][0]["actions"] == []
    for body in ({"command": "money"}, {"command": "money.add"}, {"command": "/money_add 30"},
                 {"command": "remind_add", "args": {"text": "x"}}, {"command": "help"},
                 {"command": "wipe"},                                   # DANGER：這一版不給
                 {"command": "done", "args": {"text": "/money_wipe"}},
                 {"command": "done", "args": {"text": "x\n/money_wipe"}},
                 {"command": "done", "args": {"nope": "1"}}):
        status, data = c.post("/api/glances/todo/do", body)
        assert status == 400, body
    assert c.post("/api/glances/money/do", {"command": "add"})[0] == 404    # money 沒有宣告 glance
    texts = c.get("/api/chat/tools/events?since=0")[1]["messages"]
    assert not any("money" in m["text"] or "全部刪掉" in m["text"] for m in texts)


def test_action_needs_csrf(todo):
    bot, c = todo()
    status, _h, _b = c.raw("POST", "/api/glances/todo/do", b'{"command": "show"}', headers={"X-SYNOX-CSRF": ""})
    assert status == 403


def test_glance_never_reaches_the_ai_or_the_chat(todo):
    bot, c = todo()
    c.say("tools", "/todo 給摘要的字")
    adapter = bot.app.extras["synox_agent"].adapter
    calls = len(adapter.calls)
    before = c.get("/api/chat/tools/events?since=0")[1]["rev"]
    assert card_of(c)["items"][0]["text"] == "給摘要的字"
    bot.app.tasks.wait(5)
    assert c.get("/api/chat/tools/events?since=0")[1]["rev"] == before      # 讀摘要不寫任何對話
    assert len(adapter.calls) == calls                                       # 也不叫 AI


# ── SDK 的小幫手 ─────────────────────────────────────────────────────

def test_sdk_helpers_build_a_valid_payload():
    from synox.sdk import author
    g = author.glance([author.glance_item("繳電話費", sub="今天", badge="急",
                                          actions=[author.glance_action("完成", "done", id=12)])],
                      title="今天的待辦", empty="沒有", more="")
    assert g["glance"] == 1 and g["items"][0]["actions"][0] == {"label": "完成", "command": "done", "args": {"id": "12"}}
    assert pack_glance.normalize(g)["items"][0]["text"] == "繳電話費"
    many = author.glance([author.glance_item(str(i)) for i in range(20)])
    assert len(many["items"]) == 8 and many["more"] == "還有 12 項"
    with pytest.raises(ValueError):
        author.glance_action("x", "other.pack")
    with pytest.raises(ValueError):
        author.glance_item("")


def test_lock_blocks_when_a_new_glance_is_added_after_install(make_bot, tmp_path, owner):
    """裝好之後才在 pack.json 加 glance＝檔案對不上鎖，整個工具不載入（就沒有卡）。"""
    root = str(tmp_path / "packs")
    todo_pack(root)
    data = tmp_path / "data"
    lock.approve(str(data), read(os.path.join(root, "todo")), None, owner, via="test", folder=os.path.join(root, "todo"))
    with open(os.path.join(root, "todo", "pack.json"), encoding="utf-8") as f:
        raw = json.load(f)
    raw["web"]["glance"] = "today2"
    with open(os.path.join(root, "todo", "pack.json"), "w", encoding="utf-8") as f:
        json.dump(raw, f)
    bot = make_bot(pack_dirs=(root,), lock_packs=False)
    c = Client(ui_of(bot))
    c.login(owner)
    assert card_of(c) is None


# ── 工具列（ADR 0060 §3）────────────────────────────────────────────

def two_packs(make_bot, tmp_path, owner, **kw):
    root = str(tmp_path / "packs")
    todo_pack(root)
    todo_pack(root, name="todo2")
    bot = make_bot(pack_dirs=(root,), **kw)
    c = Client(ui_of(bot))
    c.login(owner)
    return bot, c


def test_badge_is_clamped_to_8():
    assert pack_glance.normalize({"glance": 1, "badge": "今天 4200000 元"})["badge"] == "今天 4200…"
    assert len(pack_glance.normalize({"glance": 1, "badge": "x" * 30})["badge"]) == 8


def test_toolbar_is_empty_by_default_and_offers_a_one_time_hint(make_bot, tmp_path, owner):
    bot, c = two_packs(make_bot, tmp_path, owner)
    status, t = c.get("/api/toolbar")
    assert status == 200 and t["pins"] == [] and t["max_chips"] == 6       # 不會自己釘
    assert [p["pack"] for p in t["packs"]] == ["todo", "todo2"] and t["packs"][0]["icon"] == "✅"
    assert t["hints"] == ["todo", "todo2"]
    tools = {p["name"]: p for p in c.get("/api/tools")[1]["packs"]}
    assert tools["todo"]["glance"] is True and tools["todo"]["glance_hint"] is True
    status, t = c.post("/api/toolbar/hint", {"pack": "todo", "pin": True})
    assert status == 200 and t["pins"] == ["todo"] and t["hints"] == ["todo2"]
    status, t = c.post("/api/toolbar/hint", {"pack": "todo2", "pin": False})
    assert t["pins"] == ["todo"] and t["hints"] == []                     # 按了「不用」：不釘、也不再問
    assert {p["name"]: p for p in c.get("/api/tools")[1]["packs"]}["todo2"]["glance_hint"] is False
    assert c.post("/api/toolbar/hint", {"pack": "money", "pin": True})[0] == 404


def test_toolbar_save_order_and_only_known_packs(make_bot, tmp_path, owner):
    bot, c = two_packs(make_bot, tmp_path, owner)
    status, t = c.post("/api/toolbar", {"pins": ["todo2", "money", "todo", "todo2", "nope"]})
    assert status == 200 and t["pins"] == ["todo2", "todo"]
    assert c.post("/api/toolbar", {"pins": "todo"})[0] == 400
    assert c.post("/api/toolbar", {"pins": [1]})[0] == 400
    assert c.get("/api/toolbar")[1]["pins"] == ["todo2", "todo"]


def test_toolbar_reads_only_the_pinned_packs(make_bot, tmp_path, owner):
    bot, c = two_packs(make_bot, tmp_path, owner)
    assert c.get("/api/glances?only=pinned")[1]["cards"] == []            # 沒釘：一個都不叫
    c.post("/api/toolbar", {"pins": ["todo2"]})
    cards = c.get("/api/glances?only=pinned")[1]["cards"]
    assert [x["pack"] for x in cards] == ["todo2"] and cards[0]["icon"] == "✅"
    assert [x["pack"] for x in c.get("/api/glances?only=todo")[1]["cards"]] == ["todo"]
    assert c.get("/api/glances?only=../x")[0] == 400


def test_toolbar_is_per_user_and_stored_with_a_version(make_bot, tmp_path, owner):
    root = str(tmp_path / "packs")
    todo_pack(root)
    from conftest import trust_core
    trust_core(tmp_path / "data", os.path.join(root, "todo"))
    bot = make_bot(raw={"mode": "server"}, pack_dirs=(root,))
    bot.make(OTHER_ID, BasicRoles.MEMBER)
    me, other = Client(ui_of(bot)), Client(ui_of(bot))
    me.login(owner)
    other.login(OTHER_ID)
    me.post("/api/toolbar", {"pins": ["todo"]})
    assert other.get("/api/toolbar")[1]["pins"] == []
    stored = ui_of(bot).prefs.get(owner, "toolbar")
    assert stored == {"schema_version": 1, "pins": ["todo"], "hinted": ["todo"]}


def test_toolbar_old_format_is_migrated_and_newer_is_not_overwritten(make_bot, tmp_path, owner):
    from synox.web import toolbar
    bot, c = two_packs(make_bot, tmp_path, owner)
    prefs = ui_of(bot).prefs
    prefs.set(owner, "toolbar", {"pins": ["todo", 3, "todo2"], "hinted": "x"})          # 0 版（沒有版本號）
    assert c.get("/api/toolbar")[1]["pins"] == ["todo", "todo2"]
    data, writable = toolbar.read(prefs, owner)
    assert writable and data == {"schema_version": 1, "pins": ["todo", "todo2"], "hinted": []}
    newer = {"schema_version": 9, "pins": ["todo2"], "future": True}
    prefs.set(owner, "toolbar", newer)
    t = c.get("/api/toolbar")[1]
    assert t["pins"] == ["todo2"] and t["writable"] is False
    assert c.post("/api/toolbar", {"pins": ["todo"]})[0] == 409
    assert c.post("/api/toolbar/hint", {"pack": "todo", "pin": True})[0] == 409
    assert prefs.get(owner, "toolbar") == newer                                         # 沒有被舊格式蓋掉


def test_toolbar_chain_has_no_gaps():
    from synox.web import toolbar
    assert toolbar.TOOLBAR.gaps() == []


def test_icon_of():
    from synox.web.toolbar import icon_of
    assert icon_of("✅ 待辦") == "✅" and icon_of("💰 記帳") == "💰"
    assert icon_of("記帳本") == "記" and icon_of("") == "•"


# ── synox-sdk：init --glance、run 的預覽、check ─────────────────────

def test_sdk_init_glance_cli_check_and_run_preview(tmp_path, capsys):
    from synox import sdk
    folder = str(tmp_path / "gl")
    sdk.init_pack(folder, "cli", "gl", "✅ 試試", glance=True)
    m = read(folder)
    assert m.web["glance"] == "today" and m.web["routes"]["today"] == "today"
    assert sdk.main(["check", folder]) == 0
    out = capsys.readouterr().out
    assert "web.glance = today" in out and "▶" not in out                      # check 平常不執行任何程式
    assert sdk.main(["check", folder, "--run-glance"]) == 0
    out = capsys.readouterr().out
    assert "✅ 摘要卡的格式沒問題" in out and "工具列：〔✅ 0〕" in out
    assert sdk.main(["run", "today", "--pack", folder]) == 0
    assert "┌ ✅ 試試" in capsys.readouterr().out


def test_sdk_run_reports_a_bad_glance(tmp_path, capsys):
    from synox import sdk
    folder = str(tmp_path / "gl")
    sdk.init_pack(folder, "cli", "gl", "✅ 試試", glance=True)
    with open(os.path.join(folder, "tool.py"), "w", encoding="utf-8") as f:
        f.write('import json\nprint(json.dumps({"glance": "1", "items": []}))\n')
    assert sdk.main(["run", "today", "--pack", folder]) == 1
    assert '"glance" 要是整數 1' in capsys.readouterr().out
    assert sdk.main(["check", folder, "--run-glance"]) == 1


def test_sdk_init_glance_python_pack_loads_and_shows_a_card(make_bot, tmp_path, owner):
    from synox import sdk
    root = str(tmp_path / "packs")
    sdk.init_pack(os.path.join(root, "glp"), "python", "glp", "💰 試", glance=True)
    assert sdk.main(["check", os.path.join(root, "glp")]) == 0
    bot = make_bot(pack_dirs=(root,))
    c = Client(ui_of(bot))
    c.login(owner)
    c.say("tools", "/glp 一筆")
    card = card_of(c, "glp")
    assert card["state"] == "ok" and card["badge"] == "1" and card["items"][0]["text"] == "一筆"


def test_problems_for_authors():
    assert pack_glance.problems({"glance": 1, "items": []}) == []
    found = pack_glance.problems({"glance": 1, "title": "t" * 50, "badge": "b" * 9, "extra": 1,
                                  "items": [{"sub": "x"}, {"text": "a", "actions": [
                                      {"label": "完成", "command": "money.add"},
                                      {"label": "看", "command": "nope", "args": {"k": "-x"}}]}] + [{"text": "x"}] * 9},
                                 commands=["done"])
    text = "\n".join(found)
    for needle in ("title 超過 40 字", "badge（工具列上的字）超過 8 字", "不認得的鍵 'extra'", "items[0] 沒有 text",
                   "只會顯示前 8 項", "money.add", "不是這個工具的指令", "不能以 / 或 - 開頭"):
        assert needle in text, needle
    assert pack_glance.problems({"x": 1})[0].startswith('沒有 "glance" 鍵')
