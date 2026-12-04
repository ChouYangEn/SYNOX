"""網頁「＋新對話」＝AI 乾淨的起點；每一段對話各自一份記憶，切回舊的接得上，整段不見了記憶一起忘掉。"""
from synox.llm.base import SYSTEM, USER
from synox.web.chats import MAX_CHATS, ChatStore
from tests.test_web import Client, ui_of


def _sent(adapter):
    """AI 最後一次收到的對話（不含系統提示）：[(角色, 字)]。"""
    messages, _tools = adapter.calls[-1]
    return [(m.role, m.content or "") for m in messages if m.role != SYSTEM]


def _said(adapter):
    return [text for role, text in _sent(adapter) if role == USER]


def test_new_chat_starts_with_empty_ai_memory_and_old_chat_keeps_its_own(make_bot, owner):
    bot = make_bot(script=["記住了。", "嗯。", "你說過第一段的暗號。"])
    c = Client(ui_of(bot))
    c.login(owner)
    adapter = bot.app.extras["synox_agent"].adapter
    a = c.post("/api/chats")[1]["id"]
    c.say(a, "第一段的暗號是藍色鯨魚")
    b = c.post("/api/chats")[1]["id"]
    assert b != a
    c.say(b, "我剛剛說了什麼暗號？")
    assert _said(adapter) == ["我剛剛說了什麼暗號？"]                       # 新的一段：前文一句都沒有
    assert not any("藍色鯨魚" in text for _role, text in _sent(adapter))
    c.say(a, "我剛剛說了什麼暗號？")                                         # 切回第一段：接得上它自己的記憶
    said = _said(adapter)
    assert said[0] == "第一段的暗號是藍色鯨魚" and said[-1] == "我剛剛說了什麼暗號？"
    assert not any("嗯。" in text for _role, text in _sent(adapter))         # 第二段的回答不會跑進第一段


def test_new_chat_wipes_stale_memory_even_if_the_id_was_used_before(make_bot, owner):
    """防呆：記憶裡剛好有同一個段 id 的舊東西（例如對話檔被換掉、計數重來），＋新對話照樣從空的開始。"""
    bot = make_bot(script=["好。"])
    c = Client(ui_of(bot))
    c.login(owner)
    loop = bot.app.extras["synox_agent"]
    store = ui_of(bot).chats
    next_id = f"c{int(store._data(owner).get('next_chat', 1) or 1)}"
    loop.remember(owner, "殘留的舊話", "舊回答", thread=next_id)
    assert loop.history[loop.memory_key(owner, None, next_id)]
    new = c.post("/api/chats")[1]["id"]
    assert new == next_id
    assert not loop.history.get(loop.memory_key(owner, None, new))
    assert loop.memory_key(owner, None, new) not in loop._touched


def test_archive_keeps_memory_for_restore_and_blocks_buttons(make_bot, owner):
    bot = make_bot(script=["好。", "記得：綠色。"])
    c = Client(ui_of(bot))
    c.login(owner)
    loop = bot.app.extras["synox_agent"]
    a = c.post("/api/chats")[1]["id"]
    c.say(a, "顏色是綠色")
    assert c.post(f"/api/chat/{a}/archive")[0] == 200
    assert loop.history.get(loop.memory_key(owner, None, a))               # 封存不忘：放回來接著講
    status, data = c.post(f"/api/chat/{a}/press", {"message_id": 1, "data": "x"})
    assert status == 409 and "封存" in data["error"]                       # 封存的段按鈕也不能按（跟送訊息一樣）
    assert c.post(f"/api/chat/{a}/restore")[0] == 200
    c.say(a, "顏色是什麼？")
    assert _said(loop.adapter)[0] == "顏色是綠色"


def test_reset_clears_touch_and_wake_bookkeeping(make_bot, owner):
    bot = make_bot(script=["好。"])
    loop = bot.app.extras["synox_agent"]
    key = loop.memory_key(owner, None, "c7")
    loop.remember(owner, "話", "答", thread="c7")
    loop._wakes[key] = 2
    assert loop.reset(owner, None, "c7") == 2
    assert key not in loop._touched and key not in loop._wakes and key not in loop.history
    assert loop.latest_history(owner) == []                                 # 常駐助理也不會再撿到那段


def test_squeezed_out_chat_also_drops_ai_memory(make_bot, owner):
    bot = make_bot(script=["好。"])
    c = Client(ui_of(bot))
    c.login(owner)
    loop = bot.app.extras["synox_agent"]
    first = c.post("/api/chats")[1]["id"]
    c.say(first, "最舊的一段")
    assert loop.history.get(loop.memory_key(owner, None, first))
    for _ in range(MAX_CHATS):
        c.post("/api/chats")
    assert ui_of(bot).chats.get(owner, first) is None                      # 被擠掉了
    assert not loop.history.get(loop.memory_key(owner, None, first))        # AI 的記憶也一起忘掉


def test_chat_store_never_reuses_an_existing_id(tmp_path):
    store = ChatStore(str(tmp_path))
    data = store._data(1)
    data["chats"].append({"id": "c1", "title": "舊格式留下的", "created": 0, "updated": 0, "messages": []})
    data.pop("next_chat", None)                                             # 舊檔沒有計數
    made = store.new_chat(1)
    assert made["id"] != "c1" and len({c["id"] for c in store._data(1)["chats"]}) == 2


def _app_html():
    import os
    import synox.web
    with open(os.path.join(os.path.dirname(synox.web.__file__), "static", "app.html"), encoding="utf-8") as f:
        return f.read()


def test_archive_ui_guards_stay_in_place():
    """畫面上的保護（沒有瀏覽器可跑，至少確認原始碼還在）：徹底刪除要按兩次、封存目前這段會換到別段、
    觸控螢幕上「封存」不蓋住標題、空狀態不只寫滑鼠。"""
    html = _app_html()
    assert "再按一次：確定刪掉" in html and "armed = null;" in html
    assert 'if (current === id) { current = null; }' in html
    assert "#chat-list li.has-x { padding-right" in html and 'li.classList.add("has-x")' in html
    assert "手機上一直都在" in html


def test_chat_store_on_drop_called_for_delete_and_eviction(tmp_path):
    store = ChatStore(str(tmp_path))
    dropped = []
    store.on_drop = lambda tg, cid: dropped.append((tg, cid))
    a = store.new_chat(1)["id"]
    store.archive(1, a)
    assert store.delete_archived(1, a)
    assert dropped == [(1, a)]
    oldest = store.new_chat(1)["id"]
    for _ in range(MAX_CHATS):
        store.new_chat(1)
    assert (1, oldest) in dropped
    store.on_drop = lambda tg, cid: 1 / 0                                   # 通知壞掉也不影響刪除
    b = store.new_chat(1)["id"]
    store.archive(1, b)
    assert store.delete_archived(1, b) and store.get(1, b) is None
