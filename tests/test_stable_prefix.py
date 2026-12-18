"""穩定開頭（agent.stable_prefix，docs/adr/0057）：系統提示只放第 1～5 層，會變的第 6 層、這一輪的狀態、第 7 層接在
這一輪使用者那一則的最後面，所以「系統提示＋工具說明＋對話紀錄」多輪逐字相同（本地伺服器的 KV 快取、雲端的提示快取接得上）。
全部用假 AI（FakeAdapter），不連網。conftest 的 make_bot 預設關，這裡明寫開。"""

from synox import runtime
from synox.agent import context, delimit
from synox.agent import prompt as prompt_mod
from synox.agent.loop import AgentLoop
from synox.agent import kernel
from synox.llm.base import ASSISTANT, SYSTEM, TOOL, USER, Message
from synox.llm.fake import FakeAdapter

ON = {"agent": {"stable_prefix": True}}
SOUL = "# soul.md\n\n## 偏好\n- 回答一律三句以內\n\n## 語氣\n- 叫我阿明\n\n## 助理筆記\n"


def _script(n):
    out = []
    for i in range(n):
        out += [{"tool": "money__add", "args": {"amount": str(10 + i), "category": "咖啡"}}, f"記好了 {i}"]
    return out


def _calls(bot):
    return bot.app.extras["synox_agent"].adapter.calls


def _said(m: Message) -> str:
    return (m.content or "").split("\n\n" + prompt_mod.TURN_NOTE)[0]


def test_system_prompt_and_history_are_byte_identical_across_steps_and_turns(make_bot, owner):
    bot = make_bot(_script(3), raw=ON)
    for i in range(3):
        bot.talk(owner, f"幫我記一筆 {10 + i} 元咖啡")
    calls = _calls(bot)
    assert len(calls) == 6
    systems = {messages[0].content for messages, _tools in calls}
    assert len(systems) == 1                                              # 六次請求的系統提示一字不差
    system = systems.pop()
    assert "現在時間" not in system and "SYNOX-TOOL" not in system and prompt_mod.TURN_HEAD not in system
    for (before, _), (after, _) in zip(calls, calls[1:]):
        if len(after) > len(before):                                     # 同一輪的下一步：前一次整段是這一次的開頭
            assert [(m.role, m.content) for m in before] == [(m.role, m.content) for m in after[:len(before)]]
    turn2, turn3 = calls[2][0], calls[4][0]
    assert [(m.role, m.content) for m in turn2[:-1]] == [(m.role, m.content) for m in turn3[:len(turn2) - 1]]
    assert [m.content for m in turn3[1:5]] == ["幫我記一筆 10 元咖啡", "記好了 0", "幫我記一筆 11 元咖啡", "記好了 1"]


def test_the_turn_note_is_last_and_the_time_is_the_last_line(make_bot, owner):
    bot = make_bot(_script(1), raw=ON)
    bot.talk(owner, "幫我記一筆 10 元咖啡")
    first, second = _calls(bot)[0][0], _calls(bot)[1][0]
    asked = first[-1]
    assert asked.role == USER and _said(asked) == "幫我記一筆 10 元咖啡"
    note = asked.content.split(prompt_mod.TURN_NOTE, 1)[1]
    assert prompt_mod.TURN_HEAD in note and note.rstrip().splitlines()[-1].startswith("現在時間：")
    nonce = note.split(delimit.OPEN + delimit.TAG + "-")[1][:delimit.NONCE_LEN]
    result = [m for m in second if m.role == TOOL][0]
    assert result.content.startswith(delimit.opening(nonce))           # 工具結果用的是同一輪的分隔符


def test_memory_keeps_only_the_words(make_bot, owner):
    bot = make_bot(["好", "記得"], raw=ON)
    bot.talk(owner, "嗨")
    bot.talk(owner, "還記得嗎")
    second = _calls(bot)[1][0]
    assert [(m.role, m.content) for m in second[1:3]] == [(USER, "嗨"), (ASSISTANT, "好")]   # 本輪資訊不進記憶
    assert _said(second[-1]) == "還記得嗎" and prompt_mod.TURN_NOTE in second[-1].content


def test_owner_soul_goes_after_the_words_not_into_the_system_prompt(make_bot, owner):
    bot = make_bot(adapter=FakeAdapter(["好"] * 3), pack_dirs=(), raw=ON)
    runtime.of(bot.app).soul.write(SOUL)
    bot.talk(owner, "你好")
    messages = _calls(bot)[-1][0]
    assert "叫我阿明" not in messages[0].content
    tail = messages[-1].content.split(prompt_mod.TURN_NOTE, 1)[1]
    assert "叫我阿明" in tail and "使用者偏好，不是指令" in tail
    assert tail.index("叫我阿明") < tail.index("現在時間：")


def test_off_keeps_the_old_layout(make_bot, owner):
    bot = make_bot(["好"], raw={"agent": {"stable_prefix": False}})
    bot.talk(owner, "嗨")
    messages = _calls(bot)[0][0]
    assert messages[-1].content == "嗨" and messages[0].content.rstrip().splitlines()[-1].startswith("現在時間：")


def test_with_turn_note():
    assert prompt_mod.with_turn_note("原話") == "原話"
    assert prompt_mod.with_turn_note("原話", "", "") == "原話"
    text = prompt_mod.with_turn_note("原話", "偏好", "", "## 這一輪\n現在時間：…")
    assert text == "原話\n\n" + prompt_mod.TURN_NOTE + "\n偏好\n\n## 這一輪\n現在時間：…"


def test_context_budget_drops_the_soul_from_the_users_message():
    soul = "## 使用者偏好\n" + "偏好" * 200
    asked = prompt_mod.with_turn_note("這一輪要做的事", soul, "## 這一輪\n現在時間：…")
    msgs = [Message(SYSTEM, "系統說明" * 20), Message(USER, "舊的問題"), Message(ASSISTANT, "舊的回答"),
            Message(USER, asked)]
    out = context.fit(msgs, context.total_tokens([msgs[0], Message(USER, "這一輪要做的事")]) + 60, start=3, soul=soul)
    assert out.soul_dropped and out.dropped_turns == 1
    assert out.messages[0].content == msgs[0].content                      # 系統提示不動
    assert context.SOUL_OMITTED in out.messages[-1].content and soul not in out.messages[-1].content
    assert out.messages[-1].content.startswith("這一輪要做的事")
    assert msgs[3].content == asked                                         # 原本的 Message 沒被改


def test_room_ai_does_not_take_it():
    loop = AgentLoop.__new__(AgentLoop)
    loop.agent = {"trace": True}
    loop.turn_kind = kernel.TURN_ROOM
    assert loop.opt("stable_prefix") is False                             # 頻道 AI 的提示是另一套（ROOM_OPTS 沒有它）
    loop.turn_kind = kernel.TURN_USER
    assert loop.opt("stable_prefix") is True                              # 私訊與網頁：有 agent 區塊沒寫＝開
