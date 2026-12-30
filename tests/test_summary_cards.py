"""聊天裡的摘要卡（ADR 0077，`synox/cards.py`＋`packs/cards.py`）：一事一卡、原地改、改不動的退路、按鈕只能是宣告過的指令、
按下去走跟打字一樣的權限（再驗一次）、DANGER 先出 SYNOX 的確認、別人的按鈕、只在私訊、不給 AI、不存內容、cards.json 的版本與遷移、
SDK 的小幫手與 `synox-sdk check`。

cli pack 是一支本機的 Python 小程式（經 JobRunner 跑，只看 argv、不讀寫檔）；通道用假的（FakeChannel 改名成 telegram，
另有一支改不動訊息的）。網頁用 WebUI.handle（不開埠）。不連網、不叫真的 AI。
"""

import json
import os
import sys

import pytest

from isdtelekit.testing import FakeChannel

from synox import cards as cards_mod
from synox.packs import cards as pack_cards
from synox.packs.manifest import ManifestError, read, validate

from conftest import OTHER_ID, OWNER_ID

pytestmark = pytest.mark.usefixtures("no_sockets")

TOOL_PY = r'''
import json, sys
args = [a for a in sys.argv[1:] if a != "--json"]
cmd = args[0] if args else ""
kv = dict(a[2:].split("=", 1) for a in args[1:] if a.startswith("--") and "=" in a)


def card(lines, done=False):
    c = {"card": 1, "key": "lunch-1", "title": "午餐記了嗎？", "lines": lines,
         "buttons": [{"label": "記 100", "command": "log", "args": {"amount": "100"}},
                     {"label": "沒吃", "command": "skip"},
                     {"label": "全部刪掉", "command": "wipe"},
                     {"label": "沒宣告", "command": "other"},
                     {"label": "塞參數", "command": "log", "args": {"amount": "1 amount=2"}},
                     {"label": "斜線", "command": "log", "args": {"amount": "/money_wipe"}}]}
    if done:
        c["done"] = True
    return c


out = {"ok": True}
if cmd == "today":
    out["card"] = card(["今天還沒記午餐", "上次：便當"])
elif cmd == "log":
    out = {"ok": True, "message": "記了 " + kv.get("amount", ""), "card": card(["已記 " + kv.get("amount", "")], done=True)}
elif cmd == "skip":
    out = {"ok": True, "card": card(["今天不記"], done=True)}
elif cmd == "wipe":
    out = {"ok": True, "message": "全部刪掉了"}
elif cmd == "other":
    out = {"ok": True, "message": "other 跑了"}
elif cmd == "plain":
    out = {"ok": True, "card": {"card": 1, "key": "x", "title": "沒宣告的卡"}}
elif cmd == "bad":
    out = {"ok": True, "card": {"card": 1, "key": "../x", "title": "壞的"}}
elif cmd == "newer":
    out = {"ok": True, "card": {"card": 9, "key": "x", "title": "新的"}}
print(json.dumps(out, ensure_ascii=False))
'''


def _cmd(name, effect="write", card=True, fields=None, **extra):
    c = {"name": name, "effect": effect, "summary": name, "argv": [name] + [f"--{f['name']}={{{f['name']}}}"
                                                                            for f in (fields or [])]}
    if card:
        c["card"] = True
    if fields:
        c["fields"] = fields
    c.update(extra)
    return c


def meal_pack(root, *, cards=None, commands=None):
    folder = os.path.join(root, "meal")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "tool.py"), "w", encoding="utf-8") as f:
        f.write(TOOL_PY)
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: x\ndescription: 測試\n---\n")
    manifest = {
        "name": "meal", "title": "🍱 午餐", "summary": "測試用", "version": "0.1.0", "kind": "cli",
        "access": "owner", "auth": "none", "capabilities": ["subprocess"], "skill": "SKILL.md",
        "cli": {"python": sys.executable, "argv": ["{python}", "{pack_dir}/tool.py"], "json_flag": "--json", "timeout": 30,
                "commands": commands or [
                    _cmd("today", "read"),
                    _cmd("log", fields=[{"name": "amount", "ask": "金額", "required": True}]),
                    _cmd("skip"),
                    _cmd("wipe", "danger"),
                    _cmd("other", card=False),
                    _cmd("plain", "read", card=False),
                    _cmd("bad", "read"),
                    _cmd("newer", "read")]},
        "cards": {"actions": ["log", "skip", "wipe"]} if cards is None else cards}
    with open(os.path.join(folder, "pack.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False)
    return folder


class NoEdit(FakeChannel):
    """改不動訊息的通道（太舊、被刪了、不支援）：edit 一律回 ok False。"""
    channel_name = "telegram"

    def edit_message_text(self, chat_id, message_id, text, reply_markup=None, **kw):
        return {"ok": False, "description": "Bad Request: message can't be edited"}


@pytest.fixture
def meal(make_bot, tmp_path):
    root = str(tmp_path / "packs")
    meal_pack(root)

    def factory(**kw):
        bot = make_bot(pack_dirs=(root,), **kw)
        bot.api.channel_name = "telegram"        # 假的 Telegram（FakeChannel 本來叫 fake：摘要卡不畫在不認得的通道）
        return bot
    return factory


def run(bot, text, user=OWNER_ID, **kw):
    bot.say(user, text, **kw)
    assert bot.app.tasks.wait(30)


def press(bot, data, user=OWNER_ID, **kw):
    bot.press(user, data, **kw)
    assert bot.app.tasks.wait(30)


def card_messages(bot):
    return [m for m in bot.api.sent if "「🍱 午餐」的摘要卡" in m.current]


def labels(markup):
    return [b["text"] for row in (markup or {}).get("inline_keyboard", []) for b in row]


def data_of(markup, label):
    return next(b["callback_data"] for row in (markup or {}).get("inline_keyboard", []) for b in row if b["text"] == label)


# ── 合約（packs/cards.py） ─────────────────────────────────────────────

def test_normalize_cuts_cleans_and_keeps_only_good_buttons():
    raw = {"card": 1, "key": "k-1", "title": "標" * 60, "lines": ["一\u200b行\n第二", 3, "x" * 200] + ["y"] * 10,
           "buttons": [{"label": "好", "command": "ok"}, {"label": "", "command": "ok"}, {"label": "壞", "command": "A.b"},
                       {"label": "參數", "command": "ok", "args": {"n": "1\n2"}}, "x",
                       {"label": "二", "command": "ok2"}, {"label": "三", "command": "ok3"}, {"label": "四", "command": "ok4"},
                       {"label": "五", "command": "ok5"}]}
    card = pack_cards.normalize(raw)
    assert card["state"] == pack_cards.OK
    assert len(card["title"]) == pack_cards.LIMITS["title"] and card["title"].endswith("…")
    assert card["lines"][0] == "一行 第二" and len(card["lines"]) == pack_cards.MAX_LINES
    assert len(card["lines"][1]) == pack_cards.LIMITS["line"]
    assert [b["command"] for b in card["buttons"]] == ["ok", "ok2", "ok3", "ok4"]


@pytest.mark.parametrize("raw, state", [
    ({"card": 1, "key": "../x", "title": "t"}, pack_cards.BAD),
    ({"card": True, "key": "x", "title": "t"}, pack_cards.BAD),
    ({"card": 0, "key": "x", "title": "t"}, pack_cards.BAD),
    ({"card": 2, "key": "x", "title": "t"}, pack_cards.TOO_NEW),
    ({"card": 1, "key": "x"}, pack_cards.BAD),
    ("card", pack_cards.BAD),
])
def test_normalize_refuses_whole_card(raw, state):
    assert pack_cards.normalize(raw)["state"] == state


def test_done_card_has_no_buttons_and_text_has_synox_footer():
    card = pack_cards.normalize({"card": 1, "key": "x", "title": "結束了", "done": True,
                                 "buttons": [{"label": "a", "command": "a"}]})
    assert card["buttons"] == [] and card["done"] is True
    text = pack_cards.render_text(card, "🍱 午餐")
    assert text.splitlines()[0] == "🗂 ✔ 結束了" and text.splitlines()[-1] == "— 「🍱 午餐」的摘要卡"


def test_pop_takes_the_card_out_of_the_envelope():
    env = {"ok": True, "message": "m", "card": {"card": 1}}
    assert pack_cards.pop(env) == {"card": 1} and env == {"ok": True, "message": "m"}
    assert pack_cards.pop({"ok": True}) is None and pack_cards.pop("text") is None


def test_problems_explain_to_authors():
    found = pack_cards.problems({"card": 1, "key": "k", "title": "t",
                                 "buttons": [{"label": "a", "command": "nope"}, {"label": "b", "command": "log",
                                                                                 "args": {"x": "-rf"}}]},
                                declared=["log"], commands=["log"])
    assert any("nope 沒列在 pack.json 的 cards.actions" in p for p in found)
    assert any("args 不合" in p for p in found)
    assert pack_cards.problems({"card": 1, "key": "k", "title": "t"}, declared=[]) == []


# ── 宣告（第 1 關） ───────────────────────────────────────────────────

def test_manifest_reads_cards_and_card_flag(tmp_path):
    meal_pack(str(tmp_path))
    m = read(str(tmp_path / "meal"))
    assert m.cards == {"actions": ["log", "skip", "wipe"]}
    assert [c["name"] for c in m.commands if pack_cards.wants_card(c)] == ["today", "log", "skip", "wipe", "bad", "newer"]


@pytest.mark.parametrize("cards, needle", [
    ("log", "cards 要是"),
    ({"actions": ["log"], "x": 1}, "cards 不認得 x"),
    ({"actions": ["log", "log"]}, "cards.actions 要是"),
    ({"actions": ["meal.log"]}, "cards.actions 要是"),
    ({"actions": [f"a{i}" for i in range(9)]}, "cards.actions 要是"),
    ({"actions": ["ghost"]}, "cards.actions 的 ghost 不是這個工具的 command"),
])
def test_manifest_rejects_bad_cards_at_install_and_ignores_at_load(tmp_path, cards, needle):
    folder = meal_pack(str(tmp_path), cards=cards)
    raw = json.load(open(os.path.join(folder, "pack.json"), encoding="utf-8"))
    with pytest.raises(ManifestError) as e:
        validate(raw, folder, strict=True)
    assert needle in str(e.value)
    assert validate(raw, folder, strict=False).cards == {}              # 已裝的舊工具：卡上沒有按鈕，工具照樣載入


def test_manifest_card_flag_must_be_bool(tmp_path):
    bad = _cmd("today", "read", card=False)
    bad["card"] = "yes"
    folder = meal_pack(str(tmp_path), commands=[bad], cards={})
    raw = json.load(open(os.path.join(folder, "pack.json"), encoding="utf-8"))
    with pytest.raises(ManifestError) as e:
        validate(raw, folder, strict=True)
    assert "card 要是 true 或 false" in str(e.value)


def test_cards_only_for_cli(tmp_path):
    raw = {"cards": {"actions": []}}
    assert pack_cards.parse_decl(raw, "python")[1] == ["cards 只給 kind=cli 的工具（這個是 python）"]


# ── 送卡、一事一卡、原地改 ───────────────────────────────────────────

def test_card_is_drawn_with_only_declared_and_valid_buttons(meal):
    bot = meal()
    run(bot, "/meal_today")
    shown = card_messages(bot)
    assert len(shown) == 1
    msg = shown[0]
    assert msg.text.splitlines()[:3] == ["🗂 午餐記了嗎？", "今天還沒記午餐", "上次：便當"]
    assert labels(msg.reply_markup) == ["記 100", "沒吃", "全部刪掉"]          # 沒宣告、塞參數、斜線的不畫
    assert all(d.startswith(cards_mod.PREFIX + "p:") and len(d.encode()) <= 64
               for row in msg.reply_markup["inline_keyboard"] for d in [b["callback_data"] for b in row])
    assert not any('"card"' in t or "lunch-1" in t for t in bot.texts())       # 信封的 card 不變成給人看的字
    assert not any("（沒有內容）" in t for t in bot.texts())                    # 只回一張卡：不另說「沒有內容」


def test_same_key_updates_the_same_message(meal):
    bot = meal()
    run(bot, "/meal_today")
    run(bot, "/meal_today")
    shown = card_messages(bot)
    assert len(shown) == 1 and len(shown[0].edits) == 1
    first = shown[0]
    press(bot, data_of(first.reply_markup, "記 100"))
    assert len(card_messages(bot)) == 1                                       # 按了之後的結果：改同一張，不另發
    assert first.current.splitlines()[:2] == ["🗂 ✔ 午餐記了嗎？", "已記 100"]
    assert labels(first.reply_markup) == []                                    # done：按鈕拿掉
    assert "記了 100" in bot.texts()


def test_old_buttons_stop_working_after_the_card_changes(meal):
    bot = meal()
    run(bot, "/meal_today")
    old = data_of(card_messages(bot)[0].reply_markup, "沒吃")
    run(bot, "/meal_today")                                                   # 卡換新了：舊的代號作廢
    bot.api.answers.clear()
    press(bot, old)
    assert bot.api.answers == [cards_mod.TEXT["expired"]]
    assert "🗂 ✔ 午餐記了嗎？" not in card_messages(bot)[0].current


def test_channel_that_cannot_edit_falls_back_to_a_new_card(make_bot, tmp_path):
    root = str(tmp_path / "packs")
    meal_pack(root)
    bot = make_bot(pack_dirs=(root,))
    api = NoEdit()
    bot.api = api
    bot.app.dispatcher.handle(api, _typed("/meal_today"))
    bot.app.tasks.wait(30)
    bot.app.dispatcher.handle(api, _typed("/meal_today"))
    bot.app.tasks.wait(30)
    shown = [m for m in api.sent if "摘要卡" in m.text]
    assert len(shown) == 2
    assert (OWNER_ID, shown[0].message_id) in api.removed                     # 舊的那一則拿掉按鈕
    assert labels(shown[1].reply_markup) == ["記 100", "沒吃", "全部刪掉"]


def _typed(text, user=OWNER_ID, chat=None):
    import time
    from isdtelekit.core.channel import Inbound
    return Inbound("test", user, user if chat is None else chat, text, username="u", sent_at=time.time())


def test_card_moves_between_channels_and_clears_the_old_buttons(meal):
    bot = meal()
    run(bot, "/meal_today")
    tele = card_messages(bot)[0]
    other = FakeChannel()
    other.channel_name = "discord"
    bot.app.dispatcher.handle(other, _typed("/meal_today"))
    bot.app.tasks.wait(30)
    assert [m for m in other.sent if "摘要卡" in m.text]
    assert (OWNER_ID, tele.message_id) in bot.api.removed                     # Telegram 那張拿掉按鈕（同一件事只留一張能按的）


def test_unknown_surfaces_and_groups_do_not_show_cards(meal):
    bot = meal()
    run(bot, "/meal_today", chat_id=-100)
    assert not card_messages(bot)
    log = FakeChannel()                                       # channel_name "fake"：不認得的通道
    bot.app.dispatcher.handle(log, _typed("/meal_today"))
    bot.app.tasks.wait(30)
    assert cards_mod.TEXT["surface"] in log.texts() and not [m for m in log.sent if "」的摘要卡" in m.text]


def test_show_refuses_group_chats_directly(meal):
    bot = meal()
    pack = next(p for p in bot.app.extras["synox_packs"] if p.name == "meal")
    user = bot.app.users.get_or_create(OWNER_ID)
    assert cards_mod.show(bot.app, bot.api, -100, user, pack, {"card": 1, "key": "k", "title": "t"}) == [
        cards_mod.TEXT["group"]]
    assert not bot.api.sent


def test_not_modified_counts_as_updated(meal, monkeypatch):
    bot = meal()
    run(bot, "/meal_today")
    monkeypatch.setattr(type(bot.api), "edit_message_text",
                        lambda self, *a, **k: {"ok": False, "description": "Bad Request: message is not modified"})
    run(bot, "/meal_today")
    assert len(card_messages(bot)) == 1 and not bot.api.removed


def test_bad_or_newer_cards_say_one_line(meal):
    bot = meal()
    run(bot, "/meal_bad")
    run(bot, "/meal_newer")
    assert cards_mod.TEXT["bad"].format(tool="🍱 午餐") in bot.texts()
    assert cards_mod.TEXT["too_new"].format(tool="🍱 午餐") in bot.texts()
    assert not card_messages(bot)


def test_command_without_card_flag_is_untouched(meal):
    bot = meal()
    run(bot, "/meal_plain")
    assert not card_messages(bot)
    assert any("沒宣告的卡" in t for t in bot.texts())                       # 照舊當成一般的資料（不改既有工具的輸出）


# ── 按鈕 ─────────────────────────────────────────────────────────────

def test_danger_button_asks_synox_confirm_first(meal):
    bot = meal()
    run(bot, "/meal_today")
    press(bot, data_of(card_messages(bot)[0].reply_markup, "全部刪掉"))
    ask = bot.api.sent[-1]
    assert ask.text.startswith("⚠️ 確定要執行「全部刪掉」嗎？") and "會送出：/meal_wipe" in ask.text and "危險" in ask.text
    assert "全部刪掉了" not in bot.texts()                                     # 還沒按 ✅：沒有做
    yes = data_of(ask.reply_markup, cards_mod.TEXT["yes"])
    press(bot, yes)
    assert "全部刪掉了" in bot.texts()
    bot.api.answers.clear()
    press(bot, yes, message_id=ask.message_id)                                # 確認只能用一次
    assert bot.api.answers == [cards_mod.TEXT["expired"]]
    assert bot.texts().count("全部刪掉了") == 1


def test_confirm_can_be_cancelled(meal):
    bot = meal()
    run(bot, "/meal_today")
    press(bot, data_of(card_messages(bot)[0].reply_markup, "全部刪掉"))
    ask = bot.api.sent[-1]
    press(bot, data_of(ask.reply_markup, cards_mod.TEXT["no"]))
    assert cards_mod.TEXT["cancelled"] in bot.texts() and "全部刪掉了" not in bot.texts()


def test_someone_elses_button_does_nothing(meal):
    bot = meal()
    run(bot, "/meal_today")
    data = data_of(card_messages(bot)[0].reply_markup, "沒吃")
    bot.api.answers.clear()
    bot.press(OTHER_ID, data, chat_id=OWNER_ID)
    bot.app.tasks.wait(30)
    assert "今天不記" not in "\n".join(bot.texts())
    assert bot.api.answers[-1] == cards_mod.TEXT["not_yours"]
    assert labels(card_messages(bot)[0].reply_markup) == ["記 100", "沒吃", "全部刪掉"]


def test_press_rechecks_the_current_declaration(meal):
    bot = meal()
    run(bot, "/meal_today")
    data = data_of(card_messages(bot)[0].reply_markup, "沒吃")
    pack = next(p for p in bot.app.extras["synox_packs"] if p.name == "meal")
    pack.manifest.cards = {"actions": ["log"]}                                # 宣告改了（例如重新核准後拿掉）
    bot.api.answers.clear()
    press(bot, data)
    assert bot.api.answers == ["這個動作不是這個工具的指令。"]
    assert "今天不記" not in "\n".join(bot.texts())


def test_press_refuses_when_policy_refuses(meal, monkeypatch):
    bot = meal()
    run(bot, "/meal_today")
    data = data_of(card_messages(bot)[0].reply_markup, "沒吃")
    from synox.packs import actions

    class No:
        allowed, reason, message = False, "link_writer", "寫入權關著。"
    monkeypatch.setattr(actions, "decide", lambda *a, **k: No())
    bot.api.answers.clear()
    press(bot, data)
    assert bot.api.answers == ["寫入權關著。"]
    assert "今天不記" not in "\n".join(bot.texts())


def test_press_refuses_tampered_pack(meal, monkeypatch):
    bot = meal()
    run(bot, "/meal_today")
    data = data_of(card_messages(bot)[0].reply_markup, "沒吃")
    pack = next(p for p in bot.app.extras["synox_packs"] if p.name == "meal")
    monkeypatch.setattr(type(pack), "tampered_since_load", lambda self: True)
    bot.api.answers.clear()
    press(bot, data)
    assert bot.api.answers == [cards_mod.TEXT["tampered"]]


def test_press_is_rate_limited(meal, monkeypatch):
    bot = meal()
    run(bot, "/meal_today")
    monkeypatch.setattr(cards_mod, "PRESS_LIMIT", 1)
    bot.api.answers.clear()
    bot.press(OWNER_ID, cards_mod.PREFIX + "p:nope")
    bot.press(OWNER_ID, cards_mod.PREFIX + "p:nope")
    assert bot.api.answers[-1] == cards_mod.TEXT["too_fast"]


def test_forged_tokens_are_expired(meal):
    bot = meal()
    bot.api.answers.clear()
    bot.press(OWNER_ID, cards_mod.PREFIX + "p:" + "A" * 22)
    bot.press(OWNER_ID, cards_mod.PREFIX + "y:" + "A" * 22)
    assert bot.api.answers == [cards_mod.TEXT["expired"], cards_mod.TEXT["expired"]]


def test_button_press_runs_without_the_confirmed_flag(meal, monkeypatch):
    """按卡片的 ✅ 不是工具的確認：子程序照舊 SYNOX_CONFIRMED=0（packs/confirm.env_for(None)）。"""
    from synox.packs import confirm
    seen = []
    real = confirm.env_for

    def spy(token):
        seen.append(token)
        return real(token)
    monkeypatch.setattr(confirm, "env_for", spy)
    bot = meal()
    run(bot, "/meal_today")
    press(bot, data_of(card_messages(bot)[0].reply_markup, "全部刪掉"))
    press(bot, data_of(bot.api.sent[-1].reply_markup, cards_mod.TEXT["yes"]))
    assert "全部刪掉了" in bot.texts()
    assert seen and all(t is None for t in seen)


# ── 不給 AI、不留內容 ───────────────────────────────────────────────

def test_ai_only_gets_a_fixed_line(meal):
    from synox.agent.capture import CaptureApi
    bot = meal()
    pack = next(p for p in bot.app.extras["synox_packs"] if p.name == "meal")
    capture = CaptureApi(bot.api, OWNER_ID)
    user = bot.app.users.get_or_create(OWNER_ID)
    raw = {"card": 1, "key": "k", "title": "秘密的標題", "lines": ["秘密的內容"],
           "buttons": [{"label": "沒吃", "command": "skip"}]}
    assert cards_mod.show(bot.app, capture, OWNER_ID, user, pack, raw) == []
    seen_by_ai = capture.close()
    assert cards_mod.TEXT["ai_note"] in seen_by_ai and "秘密" not in seen_by_ai and "沒吃" not in seen_by_ai
    assert any("秘密的標題" in m.text for m in bot.api.sent)                    # 人看得到


def test_ai_turn_with_outbox_sends_the_card_at_turn_end(meal):
    """開著狀態卡（ADR 0050）的那一輪：卡跟 cli 工具的面板一樣排到輪結束、不響。"""
    from synox.agent.capture import CaptureApi
    from synox.agent.turnout import TurnOutbox
    bot = meal()
    pack = next(p for p in bot.app.extras["synox_packs"] if p.name == "meal")
    box = TurnOutbox()
    capture = CaptureApi(bot.api, OWNER_ID, outbox=box)
    user = bot.app.users.get_or_create(OWNER_ID)
    assert cards_mod.show(bot.app, capture, OWNER_ID, user, pack, {"card": 1, "key": "k", "title": "排著的卡"}) == []
    assert not bot.api.sent and len(box) == 1
    box.flush()
    assert [m.text.splitlines()[0] for m in bot.api.sent] == ["🗂 排著的卡"]


def test_cards_file_has_no_content_and_survives_a_restart(meal, tmp_path, caplog):
    import logging
    caplog.set_level(logging.INFO)
    bot = meal()
    run(bot, "/meal_today")
    path = tmp_path / "data" / "cards.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["schema_version"] == 1 and len(stored["places"]) == 1
    blob = path.read_text(encoding="utf-8")
    assert "午餐" not in blob and "lunch-1" not in blob and "meal" not in blob
    assert "午餐" not in caplog.text and "lunch-1" not in caplog.text            # log 也沒有卡的內容
    # 重開 SYNOX（新的 desk 讀同一個檔）：同一件事照樣改那一則
    msg = card_messages(bot)[0]
    desk = cards_mod.CardDesk(bot.app, str(tmp_path / "data"))
    bot.app.extras["synox_cards"] = desk
    run(bot, "/meal_today")
    assert len(card_messages(bot)) == 1 and len(msg.edits) == 1


def test_cards_file_migration_and_newer_files(tmp_path):
    from synox.datastore import core
    data = tmp_path / "data"
    data.mkdir()
    (data / "cards.json").write_text(json.dumps({"places": {"a" * 32: {"surface": "telegram", "chat": 1, "mid": 5,
                                                                         "at": 1e12}}}), encoding="utf-8")
    places = cards_mod.Places(str(data), clock=lambda: 1e12)                  # 0 版（沒有版本號）照樣讀得到
    assert places.get("a" * 32)["mid"] == 5
    assert core.CARDS.upgrade_data({})["places"] == {}
    assert "cards.json" in [name for name, _c, _k in core.DATA_FILES]
    (data / "cards.json").write_text(json.dumps({"schema_version": 99, "places": {}}), encoding="utf-8")
    newer = cards_mod.Places(str(data))
    newer.put("b" * 32, "telegram", 1, 2)                                     # 比這版新：不覆蓋
    assert json.loads((data / "cards.json").read_text(encoding="utf-8"))["schema_version"] == 99


def test_places_are_pruned(tmp_path):
    now = [1000.0]
    places = cards_mod.Places(str(tmp_path), clock=lambda: now[0])
    places.put("old", "web", 1, 1)
    now[0] += cards_mod.KEEP_S + 1
    places.put("new", "web", 1, 2)
    assert places.get("old") is None and places.get("new") is not None


# ── 網頁 ─────────────────────────────────────────────────────────────

def test_web_card_is_edited_in_place_and_buttons_work(meal):
    from test_web import Client, ui_of
    bot = meal()
    c = Client(ui_of(bot))
    c.login(OWNER_ID)
    c.say("tools", "/meal_today")
    bot.app.tasks.wait(30)
    msgs = [m for m in c.events("tools") if "摘要卡" in m["text"]]
    assert len(msgs) == 1
    card = msgs[0]
    data = next(b["data"] for row in card["buttons"] for b in row if b["text"] == "沒吃")
    status, out = c.post("/api/chat/tools/press", {"message_id": card["id"], "data": data})
    assert status == 200, out
    bot.app.tasks.wait(30)
    msgs = [m for m in c.events("tools") if "摘要卡" in m["text"]]
    assert len(msgs) == 1 and msgs[0]["id"] == card["id"]
    assert msgs[0]["text"].splitlines()[:2] == ["🗂 ✔ 午餐記了嗎？", "今天不記"] and not msgs[0]["buttons"]


# ── SDK 與 synox-sdk check ───────────────────────────────────────────

def test_sdk_helpers_build_a_valid_card():
    from synox.sdk import author
    c = author.card("lunch-1", "午餐", lines=["還沒記"], buttons=[author.card_button("記 100", "log", amount=100)])
    assert pack_cards.normalize(c)["state"] == pack_cards.OK
    assert c["buttons"] == [{"label": "記 100", "command": "log", "args": {"amount": "100"}}]
    env = author.ok_envelope(None, "好", card=c)
    assert env["card"] is c
    assert "buttons" not in author.card("k", "t", buttons=[author.card_button("a", "a")], done=True)
    with pytest.raises(ValueError):
        author.card("../x", "t")
    with pytest.raises(ValueError):
        author.card("k")
    with pytest.raises(ValueError):
        author.card_button("a", "x", n="-rf")
    with pytest.raises(ValueError):
        author.card_button("a", "Bad.name")


def test_sdk_tool_card_flag_goes_into_pack_json():
    from synox.sdk import author

    @author.tool("READ", "今天", card=True)
    def today_card() -> author.Ok:
        return author.Ok("", card=author.card("k", "t"))
    try:
        cmd = next(c for c in author.commands_for([today_card]) if c["name"] == "today_card")
        assert cmd["card"] is True
        envelope, code = author._call_inner(author.tool_spec(today_card), {})
        assert code == 0 and envelope["card"]["key"] == "k"
    finally:
        author._REGISTRY.remove(today_card)


def test_sdk_result_prints_card():
    import io
    from synox.sdk import author
    out = io.StringIO()
    assert author.result(message="m", card=author.card("k", "t"), out=out) == 0
    assert json.loads(out.getvalue())["card"]["key"] == "k"


def test_protocol_check_reports_card_problems():
    from synox.sdk import protocol
    rep = protocol.check_output(json.dumps({"ok": True, "card": {"card": 1, "key": "../x", "title": "t"}}), 0)
    assert any(p.startswith("card：") for p in rep.problems)
    rep = protocol.check_output(json.dumps({"ok": True, "card": {"card": 1, "key": "k", "title": "t"}}), 0)
    assert not rep.problems and any("\"card\": true" in n for n in rep.notes)


def test_sdk_check_lines_and_run_preview(tmp_path):
    from synox import sdk
    folder = meal_pack(str(tmp_path))
    m = read(folder)
    lines = sdk.cards_check_lines(m)
    assert lines[0].startswith("🗂 摘要卡（聊天）：結果可以帶卡的指令：today、log")
    assert "log、skip、wipe" in lines[1]
    said = []
    reply = {"ok": True, "card": {"card": 1, "key": "k", "title": "t",
                                  "buttons": [{"label": "a", "command": "skip"}, {"label": "b", "command": "other"}]}}
    assert sdk.card_report(m, "today", reply, said.append) == 0
    assert "card" not in reply                                                 # 跟 SYNOX 一樣拿出來
    assert any("other 沒列在 pack.json 的 cards.actions" in s for s in said)
    assert any("〔a〕→ skip" in s for s in said) and not any("〔b〕" in s for s in said)
    assert sdk.card_report(m, "plain", {"ok": True, "card": {"card": 1, "key": "k", "title": "t"}}, said.append) == 1
