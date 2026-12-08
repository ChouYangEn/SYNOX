"""工具摘要卡（`web.glance`，ADR 0060）：宣告的檢查、格式與截斷、輸入欄、網頁 API、逾時與壞掉的工具隔開、每人一份、
動作（白名單、代號、輸入值的檢查、policy.decide、第 4 關、DANGER 的確認框、每人每分鐘上限、工具自己的確認卡）、釘選的分頁。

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
        return {"glance": 1, "title": "今天的待辦", "badge": str(len(items(user))),
                "actions": [{"label": "加一件", "command": "add",
                             "input": {"field": "text", "kind": "text", "label": "內容", "placeholder": "例如：買牛奶",
                                       "maxlen": 50}},
                            {"label": "全部刪掉", "command": "wipe"}],
                "items": [{"text": t, "sub": "今天", "actions": acts(t)} for t in items(user)],
                "empty": "今天沒有待辦"}

    kit.command(pack.group, "add", add, "記一件", default=True, effect=WRITE, fields=[Field("text", "內容", required=True)])
    kit.command(pack.group, "done", done, "完成一件", effect=WRITE, fields=[Field("text", "哪一件", required=True)])
    kit.command(pack.group, "show", show, "看全部", effect=READ)
    kit.command(pack.group, "wipe", wipe, "全部刪掉", effect=DANGER)
    pack.web_route("today", today)
'''

TODO_GLANCE = {"route": "today", "actions": ["add", "done", "show", "wipe"]}

CLI_PY = r'''
import json, sys
args = sys.argv[1:]
if "today" in args:
    print(json.dumps({"ok": True, "data": {"glance": 1, "title": "cli 的摘要",
                                          "items": [{"text": "第一件", "badge": "新"}]}}, ensure_ascii=False))
else:
    print(json.dumps({"ok": True, "message": "ok " + " ".join(args)}, ensure_ascii=False))
'''

# 記帳（cli）：金額＋備註兩格、分類是 choice 欄位（docs/sdk.md 的第二個例子）
MONEY_PY = r'''
import json, sys
args = [a for a in sys.argv[1:] if a != "--json"]
if args[:1] == ["today"]:
    print(json.dumps({"glance": 1, "title": "今天花的", "badge": "今天 120", "actions": [
        {"label": "記一筆", "command": "spend", "input": [
            {"field": "amount", "kind": "number", "label": "金額", "placeholder": "120", "min": 0, "max": 100000, "step": 1},
            {"field": "note", "kind": "text", "label": "備註", "maxlen": 40}]},
        {"label": "分類", "command": "spend", "args": {"amount": "1"},
         "input": {"field": "cat", "kind": "choice", "options": ["餐", "交通"]}},
        {"label": "撤銷", "command": "undo"}],
        "items": [{"text": "午餐 120", "actions": [
            {"label": "日期錯", "command": "spend", "input": {"field": "amount", "kind": "date"}},
            {"label": "選項錯", "command": "spend", "args": {"amount": "1"},
             "input": {"field": "cat", "kind": "choice", "options": ["餐", "娛樂"]}}]},
                  {"text": "晚餐", "actions": [{"label": "沒金額", "command": "spend",
                                                "input": {"field": "note", "kind": "text"}}]}]}, ensure_ascii=False))
else:
    print(json.dumps({"ok": True, "message": "記了 " + " ".join(args)}, ensure_ascii=False))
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


def todo_pack(root, name="todo", glance=None, access="member"):
    _write(os.path.join(root, name), {
        "name": name, "title": "✅ 待辦", "summary": "測試用", "version": "0.1.0", "kind": "python", "group": name,
        "access": access, "surfaces": ["dm"], "data": "user", "python": {"module": "pack"}, "skill": "SKILL.md",
        "storage": "vault", "web": {"glance": TODO_GLANCE if glance is None else glance}}, {"pack.py": TODO_PY})


def cli_pack(root, name="clip", command_effect="read", required=False, glance="today"):
    _write(os.path.join(root, name), {
        "name": name, "title": "🧾 cli 工具", "summary": "測試用", "version": "0.1.0", "kind": "cli",
        "access": "owner", "auth": "none", "capabilities": ["subprocess"], "skill": "SKILL.md",
        "cli": {"python": sys.executable, "argv": ["{python}", "{pack_dir}/tool.py"], "json_flag": "--json", "timeout": 30,
                "commands": [{"name": "today", "effect": command_effect, "summary": "今天", "argv": ["today"],
                              "fields": [{"name": "day", "ask": "哪天", "required": required}]},
                             {"name": "add", "effect": "write", "summary": "加", "argv": ["add", "--text={text}"],
                              "fields": [{"name": "text", "ask": "內容", "required": True}]}]},
        "web": {"glance": glance}}, {"tool.py": CLI_PY})


def money_pack(root):
    _write(os.path.join(root, "money"), {
        "name": "money", "title": "💰 記帳", "summary": "測試用", "version": "0.1.0", "kind": "cli",
        "access": "owner", "auth": "none", "capabilities": ["subprocess"], "skill": "SKILL.md",
        "cli": {"python": sys.executable, "argv": ["{python}", "{pack_dir}/tool.py"], "json_flag": "--json", "timeout": 30,
                "commands": [{"name": "today", "effect": "read", "summary": "今天", "argv": ["today"]},
                             {"name": "spend", "effect": "write", "summary": "記一筆",
                              "argv": ["spend", "--amount={amount}", "--note={note}", "--cat={cat}"],
                              "fields": [{"name": "amount", "ask": "金額", "required": True, "kind": "number"},
                                         {"name": "note", "ask": "備註"},
                                         {"name": "cat", "ask": "分類", "kind": "choice", "choices": ["餐", "交通"]}]},
                             {"name": "undo", "effect": "write", "summary": "撤銷", "argv": ["undo"], "confirm": True}]},
        "web": {"glance": {"route": "today", "actions": ["spend", "undo"]}}}, {"tool.py": MONEY_PY})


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


def pack_of(bot, name="todo"):
    return next(p for p in bot.app.extras["synox_packs"] if p.name == name)


def card_of(c, name="todo"):
    status, data = c.get("/api/glances")
    assert status == 200, data
    found = [card for card in data["cards"] if card["pack"] == name]
    return found[0] if found else None


def act(card, label, item=None):
    acts = card["actions"] if item is None else card["items"][item]["actions"]
    found = [a for a in acts if a["label"] == label]
    return found[0] if found else None


def press(c, action, values=None, pack="todo", **extra):
    body = {"action": action["action"], "command": action["command"], "values": values or {}}
    body.update(extra)
    return c.post(f"/api/glances/{pack}/do", body)


# ── 宣告（第 1 關） ───────────────────────────────────────────────────

def test_manifest_accepts_glance_and_declares_the_route(tmp_path):
    todo_pack(str(tmp_path))
    m = read(str(tmp_path / "todo"))
    assert m.web["glance"] == "today" and "today" in m.web["api"]
    assert m.web["glance_actions"] == ["add", "done", "show", "wipe"]
    todo_pack(str(tmp_path / "s"), glance="today")                       # 只寫 route：沒有按鈕
    m = read(str(tmp_path / "s" / "todo"))
    assert m.web["glance"] == "today" and m.web["glance_actions"] == []


@pytest.mark.parametrize("value, needle", [
    (["today"], "要是一個 route 名字"),
    ("To Day", "要是一個 route 名字"),
    ("../x", "要是一個 route 名字"),
    ({"route": "today", "extra": 1}, "web.glance 不認得 extra"),
    ({"route": "today", "actions": "add"}, "web.glance.actions 要是"),
    ({"route": "today", "actions": ["money.add"]}, "web.glance.actions 要是"),
    ({"route": "today", "actions": ["add", "add"]}, "web.glance.actions 要是"),
    ({"route": "today", "actions": [f"a{i}" for i in range(9)]}, "web.glance.actions 要是"),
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


def test_manifest_cli_glance_actions_must_be_its_own_commands(tmp_path):
    cli_pack(str(tmp_path / "a"), glance={"route": "today", "actions": ["add", "nope"]})
    with pytest.raises(ManifestError) as e:
        validate(json.load(open(tmp_path / "a" / "clip" / "pack.json", encoding="utf-8")), str(tmp_path / "a" / "clip"),
                 strict=True)
    assert "nope 不是這個工具的 command" in str(e.value)
    cli_pack(str(tmp_path / "b"), glance={"route": "today", "actions": ["add"]})
    assert read(str(tmp_path / "b" / "clip")).web["glance_actions"] == ["add"]


def test_manifest_glance_only_for_cli_and_python():
    assert pack_glance.parse_decl({"glance": "x"}, "mcp")[2]
    assert pack_glance.parse_decl({"glance": "x"}, "python") == ("x", [], [])
    assert pack_glance.parse_decl({"glance": {"route": "x", "actions": ["a"]}}, "python") == ("x", ["a"], [])
    assert pack_glance.parse_decl({}, "mcp") == ("", [], [])


def test_bad_glance_on_an_installed_pack_is_dropped_not_fatal(tmp_path):
    todo_pack(str(tmp_path), glance=42)
    raw = json.load(open(tmp_path / "todo" / "pack.json", encoding="utf-8"))
    m = validate(raw, str(tmp_path / "todo"), strict=False)            # 載入時：工具照樣載入，只是沒有摘要卡
    assert m.web["glance"] == "" and m.web["glance_actions"] == []


# ── 格式與截斷 ───────────────────────────────────────────────────────

def test_normalize_clamps_everything():
    raw = {"glance": 1, "title": "T" * 100,
           "actions": [{"label": f"卡{i}", "command": "add"} for i in range(5)],
           "items": [{"text": "x" * 200 + "\n第二行", "sub": "s" * 300, "badge": "b" * 50,
                      "actions": [{"label": "L" * 40, "command": "done", "args": {"id": 3}},
                                  {"label": "二", "command": "show"},
                                  {"label": "三", "command": "show"}]}] + [{"text": f"項目 {i}"} for i in range(20)],
           "empty": "e" * 200}
    out = pack_glance.normalize(raw)
    assert out["state"] == "ok"
    assert len(out["title"]) == 40 and out["title"].endswith("…")
    assert [a["label"] for a in out["actions"]] == ["卡0", "卡1", "卡2"]          # 卡片上最多 3 顆
    assert len(out["items"]) == 8 and out["more"] == "還有 13 項"
    first = out["items"][0]
    assert len(first["text"]) == 80 and "\n" not in first["text"]
    assert len(first["sub"]) == 120 and len(first["badge"]) == 12
    assert len(first["actions"]) == 2 and len(first["actions"][0]["label"]) == 12       # 每一項最多 2 顆
    assert first["actions"][0]["args"] == {"id": "3"} and first["actions"][0]["inputs"] == []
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


def test_normalize_inputs():
    good = pack_glance.normalize({"glance": 1, "actions": [{"label": "記", "command": "spend", "input": [
        {"field": "amount", "kind": "number", "label": "金額" * 10, "placeholder": "p" * 60, "min": 0, "max": 9, "step": 0.5},
        {"field": "when", "kind": "date"}]}]})["actions"][0]
    assert [s["field"] for s in good["inputs"]] == ["amount", "when"]
    amount = good["inputs"][0]
    assert amount == {"field": "amount", "kind": "number", "label": "金額金額金額金額金額金…", "placeholder": "p" * 39 + "…",
                      "min": 0.0, "max": 9.0, "step": 0.5}
    assert good["inputs"][1]["label"] == "when"                         # 沒寫 label＝欄位名
    one = pack_glance.normalize({"glance": 1, "actions": [{"label": "x", "command": "a",
                                                           "input": {"field": "t"}}]})["actions"][0]["inputs"]
    assert one == [{"field": "t", "kind": "text", "label": "t", "placeholder": "", "maxlen": 200}]
    for bad in ([{"field": "a"}, {"field": "b"}, {"field": "c"}],          # 最多 2 格
                [{"field": "a"}, {"field": "a"}],                          # 同一個欄位兩次
                {"field": "A"}, {"field": "a", "kind": "file"}, {"field": "a", "kind": "text", "maxlen": 201},
                {"field": "a", "kind": "text", "maxlen": True}, {"field": "a", "kind": "number", "min": -1},
                {"field": "a", "kind": "number", "step": 0}, {"field": "a", "kind": "number", "min": 5, "max": 1},
                {"field": "a", "kind": "choice", "options": []}, {"field": "a", "kind": "choice", "options": list("abcdefg")},
                {"field": "a", "kind": "choice", "options": ["x", "x"]}, {"field": "a", "kind": "choice", "options": [" x"]},
                {"field": "a", "kind": "choice", "options": ["x" * 21]}, "a"):
        out = pack_glance.normalize({"glance": 1, "actions": [{"label": "x", "command": "a", "input": bad}]})
        assert out["actions"] == [], bad
    both = pack_glance.normalize({"glance": 1, "actions": [{"label": "x", "command": "a", "args": {"t": "1"},
                                                            "input": {"field": "t"}}]})
    assert both["actions"] == []                                            # 又固定又要人填：不要


@pytest.mark.parametrize("spec, value, ok", [
    ({"field": "t", "kind": "text", "label": "內容", "maxlen": 5}, "12345", True),
    ({"field": "t", "kind": "text", "label": "內容", "maxlen": 5}, "123456", False),
    ({"field": "t", "kind": "text", "label": "內容", "maxlen": 5}, "  ", False),
    ({"field": "t", "kind": "text", "label": "內容", "maxlen": 5}, 5, False),
    ({"field": "n", "kind": "number", "label": "金額", "min": 1, "max": 100, "step": 1}, "42", True),
    ({"field": "n", "kind": "number", "label": "金額", "min": 1, "max": 100, "step": 1}, "0", False),
    ({"field": "n", "kind": "number", "label": "金額", "min": 1, "max": 100, "step": 1}, "101", False),
    ({"field": "n", "kind": "number", "label": "金額", "min": 1, "max": 100, "step": 1}, "4.5", False),
    ({"field": "n", "kind": "number", "label": "金額", "step": 0.5}, "4.5", True),
    ({"field": "n", "kind": "number", "label": "金額"}, "-3", False),
    ({"field": "n", "kind": "number", "label": "金額"}, "1e9", False),
    ({"field": "n", "kind": "number", "label": "金額"}, "abc", False),
    ({"field": "c", "kind": "choice", "label": "分類", "options": ["餐", "交通"]}, "交通", True),
    ({"field": "c", "kind": "choice", "label": "分類", "options": ["餐", "交通"]}, "娛樂", False),
    ({"field": "d", "kind": "date", "label": "日期"}, "2026-12-08", True),
    ({"field": "d", "kind": "date", "label": "日期"}, "12/08", False),
    ({"field": "h", "kind": "time", "label": "時間"}, "08:30", True),
    ({"field": "h", "kind": "time", "label": "時間"}, "24:00", False),
])
def test_input_problem(spec, value, ok):
    assert (pack_glance.input_problem(spec, value) == "") is ok


def test_arg_problem():
    names = ["text", "force"]
    assert pack_glance.arg_problem("買牛奶 兩瓶", names) == ""
    assert pack_glance.arg_problem("x force=true", names) == "field"
    assert pack_glance.arg_problem("/money_wipe", names) == "prefix"
    assert pack_glance.arg_problem("-rf", names) == "prefix"
    assert pack_glance.arg_problem("a\nb", names) == "control"
    assert pack_glance.arg_problem("", names) == "empty"


# ── 網頁 API：讀 ─────────────────────────────────────────────────────

def test_api_renders_a_valid_glance(todo):
    bot, c = todo()
    c.say("tools", "/todo 繳電話費")
    card = card_of(c)
    assert card["state"] == "ok" and card["tool"] == "✅ 待辦" and card["title"] == "今天的待辦" and card["badge"] == "1"
    assert card["items"][0]["text"] == "繳電話費" and card["items"][0]["sub"] == "今天"
    acts = card["items"][0]["actions"]
    assert [a["label"] for a in acts] == ["完成", "看全部"]
    assert acts[0]["command"] == "done" and acts[0]["write"] is True and acts[0]["confirm"] is False
    assert acts[1]["write"] is False and acts[1]["inputs"] == []
    assert all("args" not in a and "text" not in a for a in acts)           # 固定的值留在伺服器
    assert acts[0]["action"] != acts[1]["action"] and len(acts[0]["action"]) >= 16
    add = act(card, "加一件")
    assert add["inputs"] == [{"field": "text", "kind": "text", "label": "內容", "placeholder": "例如：買牛奶", "maxlen": 50}]
    wipe = act(card, "全部刪掉")
    assert wipe["confirm"] is True                                          # DANGER：先出確認框
    assert card_of(c, "money") is None                                      # 沒宣告 glance 的工具沒有卡


def test_api_needs_login(todo):
    bot, c = todo()
    assert ui_of(bot).handle("GET", "/api/glances", {"Host": c.host})[0] == 401


def test_cli_glance_runs_with_a_timeout(make_bot, tmp_path, owner, monkeypatch):
    root = str(tmp_path / "packs")
    cli_pack(root)
    bot = make_bot(pack_dirs=(root,))
    c = Client(ui_of(bot))
    c.login(owner)
    pack = pack_of(bot, "clip")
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
    # 別人的代號拿來按：不行（代號綁按的人）
    mine = act(card_of(me), "完成", item=0)
    status, data = press(other, mine)
    assert status == 409
    assert [i["text"] for i in card_of(me)["items"]] == ["擁有者的秘密"]


def test_pack_not_visible_to_this_user_shows_nothing(make_bot, tmp_path, owner):
    root = str(tmp_path / "packs")
    todo_pack(root, access="owner")
    bot = make_bot(raw={"mode": "server"}, pack_dirs=(root,))
    bot.make(OTHER_ID, BasicRoles.MEMBER)
    other = Client(ui_of(bot))
    other.login(OTHER_ID)
    assert card_of(other) is None
    assert other.post("/api/glances/todo/do", {"action": "x", "command": "show"})[0] == 404


def test_unapproved_pack_shows_nothing(make_bot, tmp_path, owner):
    root = str(tmp_path / "packs")
    todo_pack(root)
    bot = make_bot(pack_dirs=(root,), lock_packs=False)          # 沒經過安裝頁：沒有鎖 → 不載入
    c = Client(ui_of(bot))
    c.login(owner)
    assert card_of(c) is None


def test_tampered_pack_shows_unavailable_and_does_not_run(todo):
    bot, c = todo()
    c.say("tools", "/todo 一件")
    show = act(card_of(c), "看全部", item=0)
    pack = pack_of(bot)
    pack.tampered_since_load = lambda: ["pack.py"]
    gate = gate_of(bot)
    gate["mode"] = "boom"                                         # 叫到就會壞：確定根本沒叫
    called = []
    orig = pack.web_routes["today"]
    pack.web_routes["today"] = lambda user: called.append(1) or orig(user)
    assert card_of(c)["state"] == "unavailable" and called == []
    assert press(c, show)[0] == 409


# ── 動作 ─────────────────────────────────────────────────────────────

def test_action_runs_the_users_own_command_through_the_dispatcher(todo, monkeypatch):
    bot, c = todo()
    c.say("tools", "/todo 繳電話費")
    done = act(card_of(c), "完成", item=0)
    from synox import policy
    calls = []
    real = policy.decide

    def spy(app, user, node, **kw):
        calls.append((node.path, kw.get("via")))
        return real(app, user, node, **kw)
    monkeypatch.setattr(policy, "decide", spy)
    status, data = press(c, done)
    assert status == 200 and data["ok"] is True and data["text"] == "/todo_done text=繳電話費"
    bot.app.tasks.wait(10)
    assert calls.count(("todo.done", "typed")) >= 2                # glance 自己問了一次，dispatcher 的 authorize 也問
    events = c.get(f"/api/chat/tools/events?since={data['since']}")[1]
    texts = [m["text"] for m in events["messages"]]
    assert "/todo_done text=繳電話費" in texts and "完成：繳電話費" in texts
    assert card_of(c)["items"] == []


def test_card_action_with_an_input(todo):
    bot, c = todo()
    add = act(card_of(c), "加一件")
    status, data = press(c, add, {"text": "  買牛奶 兩瓶 "})
    assert status == 200 and data["text"] == "/todo text=買牛奶 兩瓶"            # add 是預設指令
    bot.app.tasks.wait(10)
    card = card_of(c)
    assert [i["text"] for i in card["items"]] == ["買牛奶 兩瓶"] and card["badge"] == "1"


@pytest.mark.parametrize("values, status, needle", [
    ({}, 400, "輸入的欄位不對"),
    ({"text": "a", "extra": "b"}, 400, "輸入的欄位不對"),
    ({"text": ""}, 400, "內容 要填"),
    ({"text": "x" * 51}, 400, "內容 最多 50 字"),
    ({"text": "a\n/money_wipe"}, 400, "不能有換行"),
    ({"text": "/money_wipe"}, 400, "不能以 / 或 - 開頭"),
    ({"text": "--rm"}, 400, "不能以 / 或 - 開頭"),
    ({"text": "a text=b"}, 400, "欄位="),
    ({"text": 3}, 400, "內容 要填字"),
    ("text", 400, "輸入的欄位不對"),
])
def test_input_values_are_checked_on_the_server(todo, values, status, needle):
    bot, c = todo()
    add = act(card_of(c), "加一件")
    body = {"action": add["action"], "command": "add", "values": values}
    got, data = c.post("/api/glances/todo/do", body)
    assert got == status and needle in data["error"], data
    bot.app.tasks.wait(5)
    assert card_of(c)["items"] == []


def test_token_is_bound_to_the_pack_and_the_command(make_bot, tmp_path, owner):
    root = str(tmp_path / "packs")
    todo_pack(root)
    todo_pack(root, name="todo2")
    bot = make_bot(pack_dirs=(root,))
    c = Client(ui_of(bot))
    c.login(owner)
    add = act(card_of(c), "加一件")
    assert press(c, add, {"text": "x"}, pack="todo2")[0] == 409           # 拿 todo 的代號按 todo2
    assert c.post("/api/glances/todo/do", {"action": add["action"], "command": "done",
                                           "values": {"text": "x"}})[0] == 400        # 代號對、指令名換掉
    assert c.post("/api/glances/todo/do", {"action": "made-up", "command": "add",
                                           "values": {"text": "x"}})[0] == 409
    assert c.post("/api/glances/todo/do", {"command": "add", "args": {"text": "x"}})[0] == 409   # 舊的寫法：不收
    bot.app.tasks.wait(5)
    assert card_of(c)["items"] == [] and card_of(c, "todo2")["items"] == []


def test_token_expires(todo, monkeypatch):
    bot, c = todo()
    add = act(card_of(c), "加一件")
    from synox.web import glance as web_glance
    import time as real_time
    later = real_time.monotonic() + web_glance.TOKEN_TTL + 5
    monkeypatch.setattr(web_glance.time, "monotonic", lambda: later)
    assert press(c, add, {"text": "x"})[0] == 409


def test_command_not_declared_in_pack_json_is_not_offered_or_run(todo):
    bot, c = todo()
    c.say("tools", "/todo 一件")
    card = card_of(c)
    done = act(card, "完成", item=0)
    pack = pack_of(bot)
    pack.manifest.web["glance_actions"] = ["add", "show"]       # pack.json 現在的宣告拿掉 done（例如更新後）
    assert press(c, done)[0] == 400                             # 舊卡片上的按鈕：伺服器照現在的宣告擋
    assert act(card_of(c), "完成", item=0) is None and act(card_of(c), "看全部", item=0) is not None
    bot.app.tasks.wait(5)
    assert [i["text"] for i in card_of(c)["items"]] == ["一件"]


def test_danger_action_needs_the_confirm_box_first(todo):
    bot, c = todo()
    c.say("tools", "/todo 一件")
    wipe = act(card_of(c), "全部刪掉")
    status, data = press(c, wipe)
    assert status == 200 and data["ok"] is False and "確定要執行「全部刪掉」" in data["confirm"] and "危險" in data["confirm"]
    assert data["text"] == "/todo_wipe"
    bot.app.tasks.wait(5)
    assert [i["text"] for i in card_of(c)["items"]] == ["一件"]            # 沒有自己跑
    wipe = act(card_of(c), "全部刪掉")
    assert press(c, wipe, confirm="yes")[1].get("confirm")                  # 只有 true 算
    status, data = press(c, wipe, confirm=True)
    assert status == 200 and data["ok"] is True
    bot.app.tasks.wait(10)
    assert card_of(c)["items"] == []


def test_action_denied_by_policy_is_not_offered_and_refused(todo, monkeypatch):
    bot, c = todo()
    c.say("tools", "/todo 一件")
    done = act(card_of(c), "完成", item=0)
    from synox import policy
    real = policy.decide

    def deny_done(app, user, node, **kw):
        if node.path == "todo.done":
            return policy.Decision(False, "role")
        return real(app, user, node, **kw)
    monkeypatch.setattr(policy, "decide", deny_done)
    assert [a["command"] for a in card_of(c)["items"][0]["actions"]] == ["show"]
    status, data = press(c, done)                                # 畫的時候還可以、按的時候不行了
    assert status == 403 and "權限" in data["error"]


def test_gate4_runs_on_the_filled_values(todo, monkeypatch):
    bot, c = todo()
    add = act(card_of(c), "加一件")
    from synox.agent import validate
    seen = []

    def no(app, node, args, user, tool=""):
        seen.append((node.path, dict(args)))
        return f"沒有執行 {tool}：欄位 text 是測試擋的。改好再呼叫一次。"
    monkeypatch.setattr(validate, "check_call", no)
    status, data = press(c, add, {"text": "買牛奶"})
    assert status == 400 and data["error"] == "欄位 text 是測試擋的。"
    assert seen == [("todo.add", {"text": "買牛奶"})]
    bot.app.tasks.wait(5)
    assert card_of(c)["items"] == []


def test_presses_are_rate_limited_per_user(todo, monkeypatch):
    from synox.web import glance as web_glance
    monkeypatch.setattr(web_glance, "PRESS_LIMIT", 3)
    bot, c = todo()
    c.say("tools", "/todo 一件")
    show = act(card_of(c), "看全部", item=0)
    assert [press(c, show)[0] for _ in range(3)] == [200, 200, 200]
    status, data = press(c, show)
    assert status == 429 and "太快" in data["error"]


def test_cli_inputs_must_fit_the_command_fields(make_bot, tmp_path, owner):
    root = str(tmp_path / "packs")
    money_pack(root)
    bot = make_bot(pack_dirs=(root,))
    c = Client(ui_of(bot))
    c.login(owner)
    card = card_of(c, "money")
    assert card["badge"] == "今天 120"
    assert [a["label"] for a in card["actions"]] == ["記一筆", "分類", "撤銷"]
    assert card["items"][0]["actions"] == []          # date 對 number 欄位、選項不在欄位的 choices 裡：不給
    assert card["items"][1]["actions"] == []          # 必填的 amount 沒人填：不給
    assert act(card, "撤銷")["confirm"] is True       # commands[].confirm：先出確認框
    spend = act(card, "記一筆")
    assert [s["kind"] for s in spend["inputs"]] == ["number", "text"]
    assert press(c, spend, {"amount": "1.5", "note": "x"}, pack="money")[0] == 400      # step 1
    assert press(c, spend, {"amount": "200000", "note": "x"}, pack="money")[0] == 400   # max
    status, data = press(c, spend, {"amount": "120", "note": "id_rsa"}, pack="money")   # 欄位檢查／第 4 關：像金鑰檔
    assert status == 400
    status, data = press(c, spend, {"amount": "120", "note": "午餐"}, pack="money")
    assert status == 200 and data["text"] == "/money_spend amount=120 note=午餐"
    bot.app.tasks.wait(20)
    texts = [m["text"] for m in c.get(f"/api/chat/tools/events?since={data['since']}")[1]["messages"]]
    assert any("--amount=120" in t and "--note=午餐" in t for t in texts)
    cat = act(card_of(c, "money"), "分類")
    assert press(c, cat, {"cat": "娛樂"}, pack="money")[0] == 400
    assert press(c, cat, {"cat": "交通"}, pack="money")[0] == 200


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
        "web": {"glance": {"route": "today", "actions": ["purge"]}}}, {"tool.py": confirm_py})
    bot = make_bot(pack_dirs=(root,))
    c = Client(ui_of(bot))
    c.login(owner)
    purge = card_of(c, "conf")["items"][0]["actions"][0]
    assert purge["command"] == "purge" and purge["write"] is True
    status, data = press(c, purge, pack="conf")
    assert status == 200 and data["ok"] is True
    bot.app.tasks.wait(20)
    events = c.get(f"/api/chat/tools/events?since={data['since']}")[1]
    cards = [m for m in events["messages"] if m.get("buttons")]
    assert cards and "要清掉 1 件" in cards[-1]["text"]
    assert not any("清掉了" in m["text"] for m in events["messages"])          # 還沒按 ✅：沒有做


def test_pack_cannot_target_another_pack_or_a_core_command(todo):
    bot, c = todo()
    c.say("tools", "/todo 一件")
    pack_of(bot).manifest.web["glance_actions"] = ["add", "done", "show", "wipe", "money", "remind_add", "help"]
    gate = gate_of(bot)
    gate["mode"] = "raw"
    gate["raw"] = {"glance": 1, "items": [{"text": "x", "actions": [
        {"label": "記帳", "command": "money"}, {"label": "提醒", "command": "remind_add", "args": {"text": "x"}},
        {"label": "求助", "command": "help"}, {"label": "點", "command": "money.add"},
        {"label": "塞參數", "command": "done", "args": {"text": "a text=b"}},
        {"label": "斜線", "command": "done", "args": {"text": "/money_wipe"}},
        {"label": "沒宣告", "command": "done", "args": {"nope": "1"}},
        {"label": "沒填", "command": "done"}]}]}
    assert card_of(c)["items"][0]["actions"] == []
    assert c.post("/api/glances/money/do", {"action": "x", "command": "add"})[0] == 404    # money 沒有宣告 glance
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
    show = act(card_of(c), "看全部", item=0)
    press(c, show)
    bot.app.tasks.wait(5)
    assert len(adapter.calls) == calls                                       # 按了也只是使用者自己下指令


# ── SDK 的小幫手 ─────────────────────────────────────────────────────

def test_sdk_helpers_build_a_valid_payload():
    from synox.sdk import author
    g = author.glance([author.glance_item("繳電話費", sub="今天", badge="急",
                                          actions=[author.glance_action("完成", "done", id=12)])],
                      title="今天的待辦", badge="1", empty="沒有",
                      actions=[author.glance_action("記一筆", "spend", input=[
                          author.glance_input("amount", "number", label="金額", min=0, step=1),
                          author.glance_input("note", label="備註", placeholder="午餐", maxlen=40)])])
    assert g["glance"] == 1 and g["badge"] == "1"
    assert g["items"][0]["actions"][0] == {"label": "完成", "command": "done", "args": {"id": "12"}}
    assert g["actions"][0]["input"][0] == {"field": "amount", "kind": "number", "label": "金額", "min": 0, "step": 1}
    assert pack_glance.problems(g, ["done", "spend"], ["done", "spend"]) == []
    shown = pack_glance.normalize(g)
    assert shown["items"][0]["text"] == "繳電話費" and len(shown["actions"][0]["inputs"]) == 2
    many = author.glance([author.glance_item(str(i)) for i in range(20)])
    assert len(many["items"]) == 8 and many["more"] == "還有 12 項"
    one = author.glance_action("打卡", "checkin", input=author.glance_input("mood", "choice", options=["好", "普通"]))
    assert one["input"] == {"field": "mood", "kind": "choice", "options": ["好", "普通"]}
    for bad in (lambda: author.glance_action("x", "other.pack"), lambda: author.glance_item(""),
                lambda: author.glance_action("", "a"), lambda: author.glance_action("x", "a", t="/x"),
                lambda: author.glance_action("x", "a", input=[author.glance_input("a")] * 2),
                lambda: author.glance_action("x", "a", t="1", input=author.glance_input("t")),
                lambda: author.glance_input("a", "file"), lambda: author.glance_input("a", maxlen=201),
                lambda: author.glance_input("a", "number", min=-1), lambda: author.glance_input("a", "choice"),
                lambda: author.glance_input("a", "choice", options=list("abcdefg")),
                lambda: author.glance([], actions=[author.glance_action("x", "a")] * 4)):
        with pytest.raises(ValueError):
            bad()


def test_sdk_single_file_matches_the_package():
    """sdk/synox_sdk.py 是 author.py 產生的（scripts/build_synox_sdk.py）：摘要卡的小幫手也要在裡面。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "sdk", "synox_sdk.py"), encoding="utf-8") as f:
        single = f.read()
    for name in ("def glance(", "def glance_item(", "def glance_action(", "def glance_input("):
        assert name in single, name


def test_lock_blocks_when_a_new_glance_is_added_after_install(make_bot, tmp_path, owner):
    """裝好之後才在 pack.json 改 glance（例如多列一個可以按的指令）＝檔案對不上鎖，整個工具不載入（就沒有卡）。"""
    root = str(tmp_path / "packs")
    todo_pack(root)
    data = tmp_path / "data"
    lock.approve(str(data), read(os.path.join(root, "todo")), None, owner, via="test", folder=os.path.join(root, "todo"))
    with open(os.path.join(root, "todo", "pack.json"), encoding="utf-8") as f:
        raw = json.load(f)
    raw["web"]["glance"] = {"route": "today", "actions": ["add", "done", "show", "wipe", "nuke"]}
    with open(os.path.join(root, "todo", "pack.json"), "w", encoding="utf-8") as f:
        json.dump(raw, f)
    bot = make_bot(pack_dirs=(root,), lock_packs=False)
    c = Client(ui_of(bot))
    c.login(owner)
    assert card_of(c) is None


# ── 釘選的分頁＋側欄小標籤（ADR 0060 §3）────────────────────────────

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
    assert status == 200 and t["pins"] == [] and t["max_tabs"] == 4 and t["max_chips"] == 6     # 不會自己釘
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
    assert m.web["glance"] == "today" and m.web["routes"]["today"] == "today" and m.web["glance_actions"] == ["echo"]
    assert sdk.main(["check", folder]) == 0
    out = capsys.readouterr().out
    assert "web.glance = today" in out and "卡片上可以按的指令：echo" in out and "▶" not in out   # check 平常不執行任何程式
    assert sdk.main(["check", folder, "--run-glance"]) == 0
    out = capsys.readouterr().out
    assert "✅ 摘要卡的格式沒問題" in out and "分頁：〔✅ 試試 0〕" in out and "側欄小標籤：〔✅ 0〕" in out
    assert "[要說什麼：text（例如：早安）] 〔說一句〕→ echo" in out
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
    with open(os.path.join(folder, "tool.py"), "w", encoding="utf-8") as f:     # 按鈕指到沒列在 actions 的指令
        f.write('import json\nprint(json.dumps({"glance": 1, "actions": [{"label": "x", "command": "summary"}]}))\n')
    assert sdk.main(["run", "today", "--pack", folder]) == 0
    assert "沒有列在 pack.json 的 web.glance.actions" in capsys.readouterr().out
    assert sdk.main(["check", folder, "--run-glance"]) == 1


def test_sdk_init_glance_python_pack_loads_and_shows_a_card(make_bot, tmp_path, owner):
    from synox import sdk
    root = str(tmp_path / "packs")
    sdk.init_pack(os.path.join(root, "glp"), "python", "glp", "💰 試", glance=True)
    assert sdk.main(["check", os.path.join(root, "glp")]) == 0
    bot = make_bot(pack_dirs=(root,))
    c = Client(ui_of(bot))
    c.login(owner)
    add = act(card_of(c, "glp"), "記一筆")
    assert add["inputs"][0]["field"] == "text"
    status, data = press(c, add, {"text": "一筆"}, pack="glp")
    assert status == 200
    bot.app.tasks.wait(10)
    card = card_of(c, "glp")
    assert card["state"] == "ok" and card["badge"] == "1" and card["items"][0]["text"] == "一筆"


def test_problems_for_authors():
    assert pack_glance.problems({"glance": 1, "items": []}) == []
    found = pack_glance.problems({"glance": 1, "title": "t" * 50, "badge": "b" * 9, "extra": 1,
                                  "actions": [{"label": "記", "command": "done", "input": [{"field": "a", "kind": "file"}]},
                                              {"label": "x", "command": "done"}, {"label": "y", "command": "done"},
                                              {"label": "z", "command": "done"}],
                                  "items": [{"sub": "x"}, {"text": "a", "actions": [
                                      {"label": "完成", "command": "money.add"},
                                      {"label": "看", "command": "nope", "args": {"k": "-x"}}]}] + [{"text": "x"}] * 9},
                                 commands=["done"], declared=[])
    text = "\n".join(found)
    for needle in ("title 超過 40 字", "badge（工具列上的字）超過 8 字", "不認得的鍵 'extra'", "items[0] 沒有 text",
                   "只會顯示前 8 項", "money.add", "不是這個工具的指令", "不能以 / 或 - 開頭",
                   "actions 有 4 個，只會顯示前 3 個", "actions[0].input[0] 不對", "沒有列在 pack.json 的 web.glance.actions"):
        assert needle in text, needle
    assert pack_glance.problems({"x": 1})[0].startswith('沒有 "glance" 鍵')


# ── 網頁（static/glance.js）───────────────────────────────────────────

def test_glance_js_with_node():
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("這台沒有 node：tests/js/test_glance.js 沒跑")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    proc = subprocess.run([node, os.path.join(root, "tests", "js", "test_glance.js")], cwd=root,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_glance_js_is_included_and_never_uses_inner_html():
    from synox.web import server as web_server
    static = os.path.join(os.path.dirname(web_server.__file__), "static")
    with open(os.path.join(static, "glance.js"), encoding="utf-8") as f:
        js = f.read()
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "eval(" not in js
    with open(os.path.join(static, "app.html"), encoding="utf-8") as f:
        html = f.read()
    assert html.index("INCLUDE:glance.js") < html.index("INCLUDE:notify.js")


def test_app_page_serves_glance_js(todo):
    bot, c = todo()
    status, headers, body = c.raw("GET", "/")
    assert status == 200 and b"SynoxGlance" in body
