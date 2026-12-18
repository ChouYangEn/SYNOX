"""AI 對話記憶存檔（docs/adr/0049，agent/memory_store.py）：重開 SYNOX 之後 AI 還記得上一段。

「重開」＝同一個資料夾、同一把保管箱金鑰再 build 一次（make_bot 再叫一次）。全部假資料、FakeAdapter 劇本、真的 Vault
（測試金鑰）；不連網、不開埠、不叫真的 AI。"""

import os
import threading

import pytest

from isdtelekit.testing import OWNER_ID, FakeChannel

from synox.agent import delimit
from synox.agent import memory_store as M
from synox.agent import prompt as prompt_mod
from synox.agent import wake as wake_mod
from synox.agent.loop import AgentLoop
from synox.agent.wake import CardOutcome
from synox.app import build
from synox.config import SynoxConfig, parse_agent
from synox.llm import vision
from synox.llm.base import ASSISTANT, SYSTEM, USER, Message, Reply, ToolCall
from synox.llm.fake import FakeAdapter
from synox.vault import Vault
from tests.conftest import SynoxBot, lock_all
from tests.test_web import Client, ui_of

pytestmark = pytest.mark.usefixtures("no_sockets")

KEY = b"k" * 32
OTHER = 555


def _data(tmp_path):
    return str(tmp_path / "data")


def _folder(tmp_path):
    return os.path.join(_data(tmp_path), M.FOLDER)


def _uvault(tmp_path, person=OWNER_ID):
    return Vault(KEY, _data(tmp_path)).for_user(person).at(_folder(tmp_path))


def _path(tmp_path, person=OWNER_ID):
    return _uvault(tmp_path, person).path(str(person))


def _file(tmp_path, person=OWNER_ID):
    """解開那個人的記憶檔（沒有檔＝None）。"""
    path = _path(tmp_path, person)
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return _uvault(tmp_path, person).decrypt(f.read())


def _raw(tmp_path, person=OWNER_ID):
    path = _path(tmp_path, person)
    with open(path, "rb") as f:
        return f.read()


def _write(tmp_path, data, person=OWNER_ID):
    os.makedirs(_folder(tmp_path), exist_ok=True)
    with open(_path(tmp_path, person), "wb") as f:
        f.write(_uvault(tmp_path, person).encrypt(data))


def _loop(bot):
    return bot.app.extras["synox_agent"]


def _user(bot, uid=OWNER_ID):
    return bot.app.users.get_or_create(uid)


def _sent(adapter, i=-1):
    messages, _tools = adapter.calls[i]
    return [(m.role, m.content) for m in messages if m.role != SYSTEM]


def mem(loop, key):
    return [(m.role, m.content) for m in loop.history.get(key, [])]


def _plain(data) -> str:
    import json
    return json.dumps(data, ensure_ascii=False)


# ── 1. 重開還記得 ────────────────────────────────────────────────────

def test_restart_remembers_the_last_exchange_word_for_word(make_bot, owner, tmp_path):
    bot = make_bot(["記住了，你喜歡藍色"])
    assert isinstance(_loop(bot).memory, M.MemoryStore)
    bot.talk(owner, "我最喜歡的顏色是藍色")
    saved = _file(tmp_path)
    assert saved["schema_version"] == 1 and saved["person"] == owner
    assert saved["keys"]["dm"]["messages"] == [{"role": "user", "content": "我最喜歡的顏色是藍色"},
                                               {"role": "assistant", "content": "記住了，你喜歡藍色"}]
    again = make_bot(["你喜歡藍色"])                                       # 重開
    again.talk(owner, "我喜歡什麼顏色？")
    assert _sent(_loop(again).adapter) == [(USER, "我最喜歡的顏色是藍色"), (ASSISTANT, "記住了，你喜歡藍色"),
                                           (USER, "我喜歡什麼顏色？")]   # 跟沒重開時送的一字不差
    assert _loop(again).latest_history(owner)[0].content == "我最喜歡的顏色是藍色"


def test_web_threads_and_dm_each_come_back_and_a_new_chat_is_empty(make_bot, owner, tmp_path):
    bot = make_bot(["好", "好", "好"])
    c = Client(ui_of(bot))
    c.login(owner)
    a = c.post("/api/chats")[1]["id"]
    b = c.post("/api/chats")[1]["id"]
    c.say(a, "甲段的事：買牛奶")
    c.say(b, "乙段的事：繳電費")
    bot.talk(owner, "私訊的事：約牙醫")
    assert set(_file(tmp_path)["keys"]) == {f"thread:{a}", f"thread:{b}", "dm"}

    again = make_bot(["甲", "乙", "私", "新"])
    loop = _loop(again)
    c2 = Client(ui_of(again))
    c2.login(owner)
    c2.say(a, "甲段說了什麼？")
    assert _sent(loop.adapter)[0] == (USER, "甲段的事：買牛奶") and len(_sent(loop.adapter)) == 3
    c2.say(b, "乙段說了什麼？")
    assert _sent(loop.adapter)[0] == (USER, "乙段的事：繳電費") and len(_sent(loop.adapter)) == 3
    again.talk(owner, "私訊說了什麼？")
    assert _sent(loop.adapter)[0] == (USER, "私訊的事：約牙醫")
    new = c2.post("/api/chats")[1]["id"]
    c2.say(new, "新的一段")
    assert _sent(loop.adapter) == [(USER, "新的一段")]                     # ＋新對話：從乾淨的記憶開始


# ── 2. 忘的語意不變，檔裡也沒有那段字 ──────────────────────────────────

def test_ai_reset_removes_the_segment_and_its_card_results_from_the_file(make_bot, owner, tmp_path):
    bot = make_bot(["好"])
    loop = _loop(bot)
    c = Client(ui_of(bot))
    c.login(owner)
    keep = c.post("/api/chats")[1]["id"]
    c.say(keep, "留著的那段：週三開會")
    loop.note_card(owner, CardOutcome("/note_clear", True, True, result="私訊卡片結果-秘密字串-7781"), owner)
    assert bot.app.tasks.wait(10)
    saved = _file(tmp_path)
    assert "私訊卡片結果-秘密字串-7781" in saved["card_results"].values() and "dm" in saved["keys"]
    bot.talk(owner, "/ai_reset")
    assert bot.last(owner) == "🤖 好，忘掉這裡的對話紀錄了（1 輪）。"              # 回覆字照舊
    saved = _file(tmp_path)
    assert "dm" not in saved["keys"] and f"thread:{keep}" in saved["keys"]
    assert saved["card_results"] == {}
    blob = _plain(saved)
    assert "秘密字串-7781" not in blob and wake_mod.NOTE_SAID not in blob


def test_squeezed_out_and_deleted_chats_leave_nothing_in_the_file(make_bot, owner, tmp_path):
    from synox.web.chats import MAX_CHATS
    bot = make_bot(["好。"])
    c = Client(ui_of(bot))
    c.login(owner)
    gone = c.post("/api/chats")[1]["id"]
    c.say(gone, "會被刪掉的一段-阿爾法")
    squeezed = c.post("/api/chats")[1]["id"]
    c.say(squeezed, "會被擠掉的一段-貝塔")
    assert c.post(f"/api/chat/{gone}/archive")[0] == 200
    assert c.post(f"/api/chat/{gone}/delete")[0] == 200
    assert f"thread:{gone}" not in _file(tmp_path)["keys"]
    for _ in range(MAX_CHATS):
        c.post("/api/chats")
    assert ui_of(bot).chats.get(owner, squeezed) is None
    saved = _file(tmp_path)
    assert saved is None or "貝塔" not in _plain(saved) and "阿爾法" not in _plain(saved)


def test_existing_reset_bookkeeping_still_holds_with_the_store(make_bot, owner, tmp_path):
    bot = make_bot(["好"])
    loop = _loop(bot)
    key = loop.memory_key(owner, None, "c7")
    loop.remember(owner, "話-伽瑪", "答", thread="c7")
    assert bot.app.tasks.wait(10)
    assert "thread:c7" in _file(tmp_path)["keys"]
    loop._wakes[key] = 2
    assert loop.reset(owner, None, "c7") == 2
    assert key not in loop._touched and key not in loop._wakes and key not in loop.history
    assert loop.latest_history(owner) == []
    assert _file(tmp_path) is None                                          # 最後一段也忘了＝檔刪掉


# ── 3. 圖、附件、引用的內容不落檔 ──────────────────────────────────────

def test_image_attachment_and_quote_contents_never_reach_the_file(make_bot, owner, tmp_path, monkeypatch):
    from synox.agent.quote import MEMORY_MAX, Quote
    monkeypatch.setattr(vision, "pillow", lambda: None)
    from tests.test_vision import part
    ai = FakeAdapter(["看到了", "讀了附件", "知道你在回哪一則"], supports_vision=True)
    bot = make_bot(adapter=ai)
    loop, user = _loop(bot), _user(bot)
    img = part()
    loop.run_turn(bot.api, owner, user, "這張是什麼", images=[img])
    loop.run_turn(bot.api, owner, user, "看附件", files=[("清單.txt", "附件內文-只給這一輪-德爾塔")])
    quoted = "引用的開頭" + "很長的引用" * 20 + "引用尾巴-只給這一輪-艾普西隆"
    assert len(quoted) > MEMORY_MAX
    loop.run_turn(bot.api, owner, user, "這句是什麼意思", quote=Quote("bot", quoted))
    raw = _raw(tmp_path)
    assert img.data not in raw and img.b64().encode() not in raw
    saved = _file(tmp_path)
    blob = _plain(saved)
    assert "〔圖片 1〕" in blob and "images" not in blob and img.b64() not in blob
    assert "〔附件：清單.txt〕" in blob and "德爾塔" not in blob
    assert "引用的開頭" in blob and "艾普西隆" not in blob
    for m in saved["keys"]["dm"]["messages"]:
        assert set(m) == {"role", "content"}


# ── 4. 卡片結果的記號 ─────────────────────────────────────────────────

def test_card_marker_still_expands_after_restart_and_unreferenced_ones_are_not_written(make_bot, owner, tmp_path):
    bot = make_bot(["好"])
    loop = _loop(bot)
    loop._card_results["0123456789abcdef"] = "沒被任何記憶引用的結果"
    loop.note_card(owner, CardOutcome("/note_clear", True, True, result="清掉了 3 筆筆記"), owner)
    assert bot.app.tasks.wait(10)
    saved = _file(tmp_path)
    assert list(saved["card_results"].values()) == ["清掉了 3 筆筆記"]
    again = make_bot(["收到"])
    again.talk(owner, "剛剛那張卡怎樣了？")
    messages, _tools = _loop(again).adapter.calls[-1]
    nonce = messages[0].content.split("⟦SYNOX-TOOL-")[1].split("⟧")[0]
    assert delimit.wrap("清掉了 3 筆筆記", nonce) in messages[2].content     # 包在**這一輪**的分隔符裡


# ── 5. 壞檔、太新的檔 ─────────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["bytes", "not_json", "wrong_person", "keys_not_object"])
def test_a_bad_file_is_renamed_and_the_turn_still_answers(make_bot, owner, tmp_path, kind):
    os.makedirs(_folder(tmp_path), exist_ok=True)
    path = _path(tmp_path)
    if kind == "bytes":
        with open(path, "wb") as f:
            f.write(b"\x00\x01garbage\xff")
    elif kind == "not_json":
        with open(path, "wb") as f:
            f.write(_uvault(tmp_path).encrypt_bytes(b"this is not json {"))
    elif kind == "wrong_person":
        _write(tmp_path, {"schema_version": 1, "person": OTHER, "keys": {"dm": {
            "touched": 9e9, "messages": [{"role": "user", "content": "別人的記憶"},
                                         {"role": "assistant", "content": "x"}]}}, "card_results": {}})
    else:
        _write(tmp_path, {"schema_version": 1, "person": owner, "keys": ["x"], "card_results": {}})
    bot = make_bot(["照常回答"])
    bot.talk(owner, "嗨")
    assert bot.last(owner) == "照常回答"
    assert _sent(_loop(bot).adapter) == [(USER, "嗨")]                      # 從空的記憶開始
    assert any(n.startswith(os.path.basename(path) + ".corrupt-") for n in os.listdir(_folder(tmp_path)))
    assert _file(tmp_path)["keys"]["dm"]["messages"][0]["content"] == "嗨"   # 新的檔照常寫


def test_a_file_from_a_newer_synox_is_not_read_and_not_written(make_bot, owner, tmp_path):
    _write(tmp_path, {"schema_version": 99, "person": owner, "keys": {}, "future": True})
    before = _raw(tmp_path)
    bot = make_bot(["好"])
    bot.talk(owner, "嗨")
    assert bot.last(owner) == "好"
    assert _raw(tmp_path) == before                                         # 位元組一個都沒變
    assert _loop(bot).memory.frozen(owner)


# ── 6. 舊格式升級 ─────────────────────────────────────────────────────

def test_old_format_without_a_version_is_upgraded_with_a_backup(make_bot, owner, tmp_path):
    assert M.MEMORY.gaps() == []
    _write(tmp_path, {"person": owner, "keys": {"dm": {"touched": 9e9, "messages": [
        {"role": "user", "content": "舊版存的一句"}, {"role": "assistant", "content": "舊版的回答"}]}}})
    bot = make_bot(["新的回答"])
    bot.talk(owner, "接著說")
    assert _sent(_loop(bot).adapter)[:2] == [(USER, "舊版存的一句"), (ASSISTANT, "舊版的回答")]
    saved = _file(tmp_path)
    assert saved["schema_version"] == 1 and isinstance(saved["card_results"], dict)
    backups = os.listdir(os.path.join(_folder(tmp_path), "_migration_backups"))
    assert any(n.startswith(f"{owner}.json.enc.v0.") for n in backups)


def test_step_0_to_1_fills_in_bad_shapes():
    out = M.MEMORY.upgrade_data({"person": 1, "keys": "x", "card_results": []})
    assert out == {"person": 1, "keys": {}, "card_results": {}, "schema_version": 1}


# ── 7. 裁切 ───────────────────────────────────────────────────────────

def _rows(n, at):
    msgs = []
    for i in range(n):
        msgs += [{"role": "user", "content": f"問{i}"}, {"role": "assistant", "content": f"答{i}"}]
    return {"touched": at, "messages": msgs}


def test_load_trims_turns_days_and_keys(tmp_path):
    now = 1_800_000_000.0
    keys = {"dm": _rows(10, now), "thread:old": _rows(1, now - 31 * 86400)}
    keys.update({f"thread:c{i}": _rows(1, now - i) for i in range(70)})
    _write(tmp_path, {"schema_version": 1, "person": OWNER_ID, "keys": keys, "card_results": {}})
    store = M.MemoryStore(_data(tmp_path), Vault(KEY, _data(tmp_path)), history_turns=6, days=30, clock=lambda: now)
    history, touched, cards = store.load(OWNER_ID)
    assert [m.content for m in history[OWNER_ID]][:2] == ["問4", "答4"] and len(history[OWNER_ID]) == 12
    assert (OWNER_ID, "thread:old") not in history                         # 超過 memory_days
    assert len(history) == M.MAX_KEYS                                       # 最多 64 段，丟最久沒動的
    assert (OWNER_ID, "thread:c0") in history and (OWNER_ID, "thread:c69") not in history
    _write(tmp_path, {"schema_version": 1, "person": OWNER_ID, "card_results": {},
                      "keys": {"dm": _rows(1, now), "thread:old": _rows(1, now - 400 * 86400)}})
    forever = M.MemoryStore(_data(tmp_path), Vault(KEY, _data(tmp_path)), history_turns=6, days=0, clock=lambda: now)
    assert (OWNER_ID, "thread:old") in forever.load(OWNER_ID)[0]           # 0＝不丟


def test_messages_are_cleaned_to_complete_pairs():
    raw = [{"role": "assistant", "content": "孤兒"}, {"role": "tool", "content": "工具"},
           {"role": "user", "content": "問"}, {"role": "assistant", "content": "答", "images": ["x"]},
           {"role": "user", "content": 3}, {"role": "user", "content": "最後一題沒答"}]
    assert [(m.role, m.content) for m in M.clean_messages(raw, 6)] == [(USER, "問"), (ASSISTANT, "答")]
    assert M.clean_messages(raw, 0) == []


def test_key_names_round_trip_and_channels_are_never_saved():
    assert M.key_name(42, 42) == "dm" and M.key_of("dm", 42) == 42
    assert M.key_name((42, "thread:c3"), 42) == "thread:c3" and M.key_of("thread:c3", 42) == (42, "thread:c3")
    assert M.key_name((-1001, 42), 42) == "chat:-1001" and M.key_of("chat:-1001", 42) == (-1001, 42)
    assert M.person_of(-1001) is None and M.person_of((-1001, 42)) == 42 and M.person_of((42, "thread:c1")) == 42
    with pytest.raises(ValueError):
        M.key_name(-1001, 42)
    with pytest.raises(ValueError):
        M.key_name((7, "thread:c1"), 42)
    assert M.key_of("weird", 42) is None and M.key_of("chat:x", 42) is None


# ── 8. 沒有保管箱、關掉、頻道 AI、agent=None ───────────────────────────

def _build_without_vault(tmp_path, script, agent=None):
    data = tmp_path / "data"
    cfg = {"owner_id": OWNER_ID, "data_dir": str(data), "vault": {"mode": "file"}, "llm": {"kind": "fake"}}
    if agent is not None:
        cfg["agent"] = agent
    config = SynoxConfig.from_dict(cfg, require_token=False, root=str(tmp_path))
    lock_all(data, config.pack_dirs())
    api = FakeChannel()
    app = build(config, home=api, adapter=FakeAdapter(script), vault=None)
    return SynoxBot(app, api)


def test_no_vault_means_no_file_and_no_folder(tmp_path, owner):
    bot = _build_without_vault(tmp_path, ["好", "你說了嗨"])
    assert _loop(bot).memory is None
    bot.talk(owner, "嗨")
    bot.talk(owner, "我說了什麼")
    sent = [(role, text.split("\n\n" + prompt_mod.TURN_NOTE)[0]) for role, text in _sent(_loop(bot).adapter)]
    assert sent == [(USER, "嗨"), (ASSISTANT, "好"), (USER, "我說了什麼")]   # 記憶體照舊（這裡是產品預設：本輪資訊接在最後一則，0057）
    assert not os.path.exists(_folder(tmp_path))


def test_persist_memory_off_reads_and_writes_nothing_and_sends_the_same(make_bot, owner, tmp_path):
    def run(agent):
        bot = make_bot(["好", "你說了嗨"], raw={"agent": agent})
        bot.talk(owner, "嗨")
        bot.talk(owner, "我說了什麼")
        return bot, [_sent(_loop(bot).adapter, i) for i in (0, 1)], bot.api.texts(owner), mem(_loop(bot), owner)
    off, sent_off, texts_off, mem_off = run({"persist_memory": False})
    assert _loop(off).memory is None and not os.path.exists(_folder(tmp_path))
    on, sent_on, texts_on, mem_on = run({})
    assert (sent_off, texts_off, mem_off) == (sent_on, texts_on, mem_on)    # 同一次執行內：開或關送的一字不差
    assert os.path.exists(_folder(tmp_path))


def test_settings_page_toggle_keeps_the_file(make_bot, owner, tmp_path):
    from synox.agent import set_adapter
    bot = make_bot(["好"])
    bot.talk(owner, "存起來的一句")
    config = bot.app.config
    config.agent = dict(config.agent, persist_memory=False)
    set_adapter(bot.app, _loop(bot).adapter, config)
    assert _loop(bot).memory is None and _file(tmp_path) is not None       # 關掉＝不讀寫，檔不刪
    config.agent = dict(config.agent, persist_memory=True)
    set_adapter(bot.app, _loop(bot).adapter, config)
    assert isinstance(_loop(bot).memory, M.MemoryStore)


def test_room_agent_never_saves(make_bot, owner, tmp_path):
    from types import SimpleNamespace

    from synox.agent.room import RoomAgent
    bot = make_bot(["頻道的回答"])
    spec = SimpleNamespace(name="r", ai_history_turns=6, pool_usd_month=1.0, ai_persona="")
    room = RoomAgent(bot.app, _loop(bot), spec)
    assert room.memory is None
    room.run_turn(bot.api, -100123, _user(bot), "頻道裡的一句")
    assert room.history.get(-100123)
    assert not os.path.exists(_folder(tmp_path))


def test_a_bare_loop_never_touches_the_disk(make_bot, owner, tmp_path):
    bot = make_bot(["好"])
    bare = AgentLoop(bot.app, FakeAdapter(["裸的回答"]), agent=None)
    assert bare.memory is None
    bare.run_turn(bot.api, owner, _user(bot), "嗨")
    assert not os.path.exists(_folder(tmp_path))


def test_config_parses_the_two_keys():
    out, problems = parse_agent({"persist_memory": False, "memory_days": 0})
    assert out["persist_memory"] is False and out["memory_days"] == 0 and problems == []
    out, problems = parse_agent({"persist_memory": "yes", "memory_days": -1})
    assert "persist_memory" not in out and "memory_days" not in out and len(problems) == 2
    assert M.days_of({}) == 30 and M.days_of({"memory_days": True}) == 30 and M.enabled({}) is False
    assert M.enabled({"trace": True}) is True and M.enabled({"persist_memory": False}) is False


# ── 9. 按鈕的執行緒不寫檔 ─────────────────────────────────────────────

def test_note_card_from_another_thread_saves_in_the_background(make_bot, owner, tmp_path):
    bot = make_bot(["好"])
    loop = _loop(bot)
    loop.memory.load(owner)
    where = []
    real = loop.memory.save

    def save(*a, **kw):
        where.append(threading.current_thread().name)
        return real(*a, **kw)
    loop.memory.save = save
    t = threading.Thread(target=lambda: loop.note_card(owner, CardOutcome("/x", True, True, result="按鈕的結果"),
                                                        owner), name="button-thread")
    t.start()
    t.join(5)
    assert bot.app.tasks.wait(10)
    assert where and "button-thread" not in where
    assert "按鈕的結果" in _file(tmp_path)["card_results"].values()


# ── 10. 這幾天新加的東西寫進記憶的，都要存得起來 ──────────────────────

def test_note_expired_line_is_saved(make_bot, owner, tmp_path):
    from synox.agent.loop import EXPIRED_NOTE
    bot = make_bot(["好"])
    loop = _loop(bot)
    loop.note_expired({"path": "note.clear", "argv": ["a=1"], "chat_id": owner, "thread": None}, _user(bot))
    assert bot.app.tasks.wait(10)
    blob = _plain(_file(tmp_path))
    assert EXPIRED_NOTE.split("：")[0] in blob


def test_keep_text_answer_is_saved_as_sent(make_bot, owner, tmp_path):
    from tests.test_keep_text import LONG
    bot = make_bot([Reply(text=LONG, tool_calls=[ToolCall("note__add", {"text": "36、42"}, id="c0")]), "記好了"])
    loop = _loop(bot)
    loop.run_turn(bot.api, owner, _user(bot), "算一下再記起來")
    assert _file(tmp_path)["keys"]["dm"]["messages"][1]["content"] == LONG + "\n\n記好了"


def test_steering_addition_is_saved_and_read_back(make_bot, owner, tmp_path):
    from synox.agent import steer
    from tests.test_steering import ADD, Gate
    g = Gate(ADD)
    bot = make_bot([g, "記好了"])
    bot.say(owner, "記一筆咖啡")
    assert g.entered.wait(5)
    bot.say(owner, "要記在公司的帳")
    g.release.set()
    assert bot.app.tasks.wait(10)
    said = "記一筆咖啡\n（途中補充）\n要記在公司的帳"
    assert _file(tmp_path)["keys"]["dm"]["messages"][0]["content"] == said
    again = make_bot(["是公司的帳"])
    again.talk(owner, "記在哪？")
    assert _sent(_loop(again).adapter)[0] == (USER, said)
    assert steer.ACK_FIRST                                                  # （補充的回覆字沒有進記憶）


def test_deferred_rerun_turn_is_saved(make_bot, owner, tmp_path):
    bot = make_bot(["重跑成功了"])
    _loop(bot).run_turn(bot.api, owner, _user(bot), "晚點再做的那句", rerun="job-1")
    assert _file(tmp_path)["keys"]["dm"]["messages"] == [{"role": "user", "content": "晚點再做的那句"},
                                                         {"role": "assistant", "content": "重跑成功了"}]


def test_sub_turns_write_nothing_into_the_file(make_bot, owner, tmp_path):
    bot = make_bot([{"tool": "system__delegate", "args": {"task": "查-子任務字串"}}, {"tool": "note__list", "args": {}},
                    "子輪的話-不該存", "父輪的答案"], raw={"agent": {"subagents": True}})
    _loop(bot).run_turn(bot.api, owner, _user(bot), "幫我查")
    saved = _file(tmp_path)
    assert saved["keys"]["dm"]["messages"] == [{"role": "user", "content": "幫我查"},
                                               {"role": "assistant", "content": "父輪的答案"}]
    assert "子輪的話" not in _plain(saved)


def test_another_persons_file_is_separate(make_bot, owner, tmp_path):
    bot = make_bot(["好"])
    loop = _loop(bot)
    loop.remember(OTHER, "別人的話", "別人的答", OTHER)
    loop.remember(owner, "我的話", "我的答", owner)
    assert bot.app.tasks.wait(10)
    assert set(_file(tmp_path, OTHER)["keys"]) == {"dm"} and "我的話" not in _plain(_file(tmp_path, OTHER))
    assert "別人的話" not in _plain(_file(tmp_path))


# ── 11. 審核修正：關掉時忘掉也刪檔、過期清理、照實說、每人各自的卡片上限、鎖忙不改名 ─────────

def test_off_then_reset_then_on_never_brings_the_segment_back(make_bot, owner, tmp_path):
    first = make_bot(["記住了"])
    first.talk(owner, "要被忘掉的一句-澤塔")
    assert "澤塔" in _plain(_file(tmp_path))
    off = make_bot(["好"], raw={"agent": {"persist_memory": False}})          # 關著重開
    assert _loop(off).memory is None and _loop(off)._scrub is not None
    off.talk(owner, "/ai_reset")
    assert off.last(owner) == "🤖 好，忘掉這裡的對話紀錄了（0 輪）。"
    saved = _file(tmp_path)
    assert saved is None or "澤塔" not in _plain(saved)                      # 關著也從檔裡刪掉
    on = make_bot(["不知道"])                                                 # 再打開
    on.talk(owner, "我剛剛說了什麼？")
    assert _sent(_loop(on).adapter) == [(USER, "我剛剛說了什麼？")]


def test_off_in_the_same_run_reset_also_scrubs_the_file(make_bot, owner, tmp_path):
    from synox.agent import set_adapter
    bot = make_bot(["好"])
    c = Client(ui_of(bot))
    c.login(owner)
    keep = c.post("/api/chats")[1]["id"]
    c.say(keep, "留著的那段")
    bot.talk(owner, "私訊裡要忘的-伊塔")
    config = bot.app.config
    config.agent = dict(config.agent, persist_memory=False)
    set_adapter(bot.app, _loop(bot).adapter, config)
    bot.talk(owner, "/ai_reset")
    saved = _file(tmp_path)
    assert "伊塔" not in _plain(saved) and f"thread:{keep}" in saved["keys"]    # 別段不動
    config.agent = dict(config.agent, persist_memory=True)
    set_adapter(bot.app, _loop(bot).adapter, config)
    assert not _loop(bot).history.get(owner)


def test_reset_says_so_when_the_file_is_from_a_newer_synox(make_bot, owner, tmp_path):
    from synox.agent.loop import RESET_FROZEN
    _write(tmp_path, {"schema_version": 99, "person": owner, "keys": {}})
    bot = make_bot(["好"])
    bot.talk(owner, "嗨")
    bot.talk(owner, "/ai_reset")
    assert bot.last(owner) == "🤖 好，忘掉這裡的對話紀錄了（1 輪）。\n" + RESET_FROZEN


def test_reset_retries_in_the_background_when_the_write_fails(make_bot, owner, tmp_path):
    from synox.agent.loop import RESET_RETRY
    bot = make_bot(["好"])
    loop = _loop(bot)
    c = Client(ui_of(bot))
    c.login(owner)
    keep = c.post("/api/chats")[1]["id"]
    c.say(keep, "留著的")
    bot.talk(owner, "要忘的-西塔")
    real, calls = loop.memory.save, []

    def flaky(*a, **kw):
        calls.append(1)
        return False if len(calls) == 1 else real(*a, **kw)
    loop.memory.save = flaky
    bot.talk(owner, "/ai_reset")
    assert bot.last(owner) == "🤖 好，忘掉這裡的對話紀錄了（1 輪）。\n" + RESET_RETRY
    assert bot.app.tasks.wait(10) and len(calls) >= 2
    assert "西塔" not in _plain(_file(tmp_path))


def test_startup_sweep_drops_expired_segments_evidence_and_backups(make_bot, owner, tmp_path):
    import time as _time
    now = _time.time()
    _write(tmp_path, {"schema_version": 1, "person": owner, "card_results": {}, "keys": {
        "dm": _rows(1, now), "thread:old": _rows(1, now - 40 * 86400)}})
    _write(tmp_path, {"schema_version": 1, "person": OTHER, "card_results": {}, "keys": {
        "dm": _rows(1, now - 40 * 86400)}}, person=OTHER)
    folder = _folder(tmp_path)
    old_evidence = os.path.join(folder, f"{owner}.json.enc.corrupt-20200101-000000")
    new_evidence = os.path.join(folder, f"{owner}.json.enc.corrupt-20991231-000000")
    backups = os.path.join(folder, "_migration_backups")
    os.makedirs(backups)
    old_backup = os.path.join(backups, f"{owner}.json.enc.v0.20200101-000000.bak")
    for path in (old_evidence, new_evidence, old_backup):
        with open(path, "wb") as f:
            f.write(b"x")
    for path in (old_evidence, old_backup):
        os.utime(path, (now - 40 * 86400, now - 40 * 86400))
    bot = make_bot(["好"])
    assert bot.app.tasks.wait(10)
    assert set(_file(tmp_path)["keys"]) == {"dm"}
    assert _file(tmp_path, OTHER) is None                                   # 全部過期＝刪檔
    assert not os.path.exists(old_evidence) and os.path.exists(new_evidence)
    assert not os.path.exists(old_backup)


def test_card_results_are_capped_per_person(make_bot, owner, tmp_path, monkeypatch):
    monkeypatch.setattr(wake_mod, "KEEP_RESULTS", 2)
    a1, a2 = "a" * 16, "b" * 16
    _write(tmp_path, {"schema_version": 1, "person": owner, "keys": {"dm": {"touched": 9e9, "messages": [
        {"role": "user", "content": wake_mod.NOTE_SAID}, {"role": "assistant", "content": f"〔卡片結果 {a1}〕〔卡片結果 {a2}〕"}]}},
        "card_results": {a1: "A 的一", a2: "A 的二"}})
    bot = make_bot(["好"])
    loop = _loop(bot)
    for i in range(2):
        loop.note_card(OTHER, CardOutcome("/x", True, True, result=f"B 的{i}"), OTHER)
    assert bot.app.tasks.wait(10)
    loop._ensure(person=owner)
    values = set(loop._card_results.values())
    assert {"B 的0", "B 的1", "A 的一", "A 的二"} <= values                    # 讀進 A 的不擠掉 B 的


def test_a_busy_lock_skips_without_renaming_and_reads_later(make_bot, owner, tmp_path, monkeypatch):
    from synox.datastore.migrate import FAILED, Outcome
    _write(tmp_path, {"person": owner, "keys": {"dm": {"touched": 9e9, "messages": [      # 舊版：要升級、要拿鎖
        {"role": "user", "content": "舊的一句"}, {"role": "assistant", "content": "舊的回答"}]}}})
    before = _raw(tmp_path)
    monkeypatch.setattr(M, "upgrade_file", lambda path, chain, codec: Outcome(path, chain.label, FAILED,
                                                                             message="busy"))
    bot = make_bot(["好", "接上了"])
    bot.talk(owner, "嗨")
    assert not any(".corrupt-" in n for n in os.listdir(_folder(tmp_path)))  # 不當壞檔
    assert _raw(tmp_path) == before                                         # 沒讀到就不寫
    monkeypatch.undo()
    bot.talk(owner, "還在嗎")
    assert _sent(_loop(bot).adapter)[:4] == [(USER, "舊的一句"), (ASSISTANT, "舊的回答"), (USER, "嗨"), (ASSISTANT, "好")]


def test_web_chat_store_rebuilt_new_c1_does_not_pick_up_old_memory(make_bot, owner, tmp_path):
    _write(tmp_path, {"schema_version": 1, "person": owner, "card_results": {}, "keys": {
        "thread:c1": {"touched": 9e9, "messages": [{"role": "user", "content": "舊 c1 的話-卡帕"},
                                                   {"role": "assistant", "content": "x"}]}}})
    bot = make_bot(["新的"])
    c = Client(ui_of(bot))
    c.login(owner)
    new = c.post("/api/chats")[1]["id"]
    assert new == "c1"
    c.say(new, "新的一段")
    assert _sent(_loop(bot).adapter) == [(USER, "新的一段")]
    assert "卡帕" not in _plain(_file(tmp_path))


def test_room_agent_refuses_a_store_and_reserved_dirs():
    from synox.agent.room import RoomAgent
    from synox.datastore.packdata import RESERVED_DIRS
    room = RoomAgent.__new__(RoomAgent)
    room.set_memory(object())
    room.set_scrubber(object())
    assert room.memory is None and getattr(room, "_scrub", None) is None
    assert {"agent_memory", "agent_deferred", "agent_trace"} <= RESERVED_DIRS


# ── 12. 複查修正：讀不到檔時忘掉的段，之後讀得到也不能回來 ──────────────────────

def _busy_old_file(tmp_path, monkeypatch, owner):
    from synox.datastore.migrate import FAILED, Outcome
    _write(tmp_path, {"person": owner, "keys": {"dm": {"touched": 9e9, "messages": [      # 舊版：要升級、要拿鎖
        {"role": "user", "content": "SECRET-OLD"}, {"role": "assistant", "content": "ans"}]}}})
    monkeypatch.setattr(M, "upgrade_file", lambda path, chain, codec: Outcome(path, chain.label, FAILED,
                                                                             message="busy"))


def _no_trace_of(tmp_path, owner, word):
    saved = _file(tmp_path)
    assert saved is None or word not in _plain(saved)
    backups = os.path.join(_folder(tmp_path), "_migration_backups")
    for name in os.listdir(backups) if os.path.isdir(backups) else ():
        with open(os.path.join(backups, name), "rb") as f:
            blob = f.read()
        if name.startswith(f"{owner}.json.enc."):
            assert word not in _uvault(tmp_path, owner).decrypt_bytes(blob).decode("utf-8"), name


def test_busy_then_reset_then_readable_never_brings_it_back(make_bot, owner, tmp_path, monkeypatch):
    from synox.agent.loop import RESET_RETRY
    _busy_old_file(tmp_path, monkeypatch, owner)
    bot = make_bot(["hi 的回答"])
    loop = _loop(bot)
    bot.talk(owner, "/ai_reset")
    assert bot.last(owner) == "🤖 好，忘掉這裡的對話紀錄了（0 輪）。\n" + RESET_RETRY
    assert bot.app.tasks.wait(10)
    monkeypatch.undo()                                                      # 讀得到了
    loop._ensure(person=owner)
    assert bot.app.tasks.wait(10)
    assert not any("SECRET-OLD" in m.content for m in loop.history.get(owner, []))
    bot.talk(owner, "hi")
    assert _sent(loop.adapter) == [(USER, "hi")]
    _no_trace_of(tmp_path, owner, "SECRET-OLD")
    assert not loop._tomb


def test_busy_then_reset_with_memory_off_is_retried_and_never_read_back(make_bot, owner, tmp_path, monkeypatch):
    from synox.agent import set_adapter
    from synox.agent.loop import RESET_RETRY
    _busy_old_file(tmp_path, monkeypatch, owner)
    bot = make_bot(["好", "不知道"], raw={"agent": {"persist_memory": False}})
    loop = _loop(bot)
    bot.talk(owner, "/ai_reset")
    assert bot.last(owner) == "🤖 好，忘掉這裡的對話紀錄了（0 輪）。\n" + RESET_RETRY
    assert bot.app.tasks.wait(10)
    assert owner in loop._tomb                                              # 沒刪成：名單留著，不是試一次就放棄
    monkeypatch.undo()
    bot.talk(owner, "隨便一句")                                              # 每輪收尾再刪一次
    _no_trace_of(tmp_path, owner, "SECRET-OLD")
    assert not loop._tomb
    config = bot.app.config
    config.agent = dict(config.agent, persist_memory=True)                   # 再打開：讀不回來
    set_adapter(bot.app, loop.adapter, config)
    bot.talk(owner, "我說過什麼")
    assert not any("SECRET-OLD" in text for _role, text in _sent(loop.adapter))


def test_tomb_survives_turning_memory_on_while_the_file_is_still_busy(make_bot, owner, tmp_path, monkeypatch):
    from synox.agent import set_adapter
    _busy_old_file(tmp_path, monkeypatch, owner)
    bot = make_bot(["好", "不知道"], raw={"agent": {"persist_memory": False}})
    loop = _loop(bot)
    bot.talk(owner, "/ai_reset")
    assert bot.app.tasks.wait(10)
    config = bot.app.config
    config.agent = dict(config.agent, persist_memory=True)                   # 還讀不到時就打開
    set_adapter(bot.app, loop.adapter, config)
    monkeypatch.undo()
    bot.talk(owner, "我說過什麼")
    assert not any("SECRET-OLD" in text for _role, text in _sent(loop.adapter))
    assert bot.app.tasks.wait(10)
    _no_trace_of(tmp_path, owner, "SECRET-OLD")


def test_late_merge_does_not_duplicate_an_overlap():
    from synox.llm.base import Message as Msg
    file_part = [Msg(USER, "a"), Msg(ASSISTANT, "b")]
    memory_part = [Msg(USER, "a"), Msg(ASSISTANT, "b"), Msg(USER, "c"), Msg(ASSISTANT, "d")]
    assert [m.content for m in M.join_messages(file_part, memory_part)] == ["a", "b", "c", "d"]
    assert [m.content for m in M.join_messages(file_part, [Msg(USER, "c"), Msg(ASSISTANT, "d")])] == ["a", "b", "c", "d"]


def test_scrubber_cleans_old_evidence_when_memory_is_off(make_bot, owner, tmp_path):
    import time as _time
    os.makedirs(_folder(tmp_path), exist_ok=True)
    old = os.path.join(_folder(tmp_path), f"{owner}.json.enc.corrupt-20200101-000000")
    with open(old, "wb") as f:
        f.write(b"x")
    then = _time.time() - 40 * 86400
    os.utime(old, (then, then))
    bot = make_bot(["好"], raw={"agent": {"persist_memory": False}})
    assert bot.app.tasks.wait(10)
    assert not os.path.exists(old)
