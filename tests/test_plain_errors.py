"""未知例外不把類別名與原文給使用者（docs/adr/0054，agent.plain_errors）：畫面只有固定一句（例外帶著 llm 層的錯誤種類
就照種類說人話），細節進 log；LLMError（llm 層寫好的人話）與延後工作那一行「⏰ 這句先排著…」照舊。
全部假資料、FakeAdapter，不連網、不叫真的 AI。"""

import logging

import pytest

from isdtelekit.testing import FakeChannel

from synox.agent import loop as loop_mod
from synox.llm.base import LLMError
from synox.llm.fake import FakeAdapter

pytestmark = pytest.mark.usefixtures("no_sockets")


def boom(error):
    def step(messages, tools):
        raise error
    return step


class Weird(Exception):
    pass


def _run(make_bot, owner, error, raw=None):
    bot = make_bot([boom(error)], raw=raw)
    loop = bot.app.extras["synox_agent"]
    api = FakeChannel()
    loop.run_turn(api, owner, bot.app.users.get_or_create(owner), "嗨")
    return api.texts(owner)


def test_unknown_exception_is_one_fixed_line_and_the_detail_is_in_the_log(make_bot, owner, caplog):
    before = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    try:
        with caplog.at_level(logging.ERROR):
            texts = _run(make_bot, owner, Weird("C:/secret/path token=abc 內部細節"))
    finally:
        logging.disable(before)
    assert texts == [loop_mod.CRASH_TEXT]
    assert "Weird" not in texts[0] and "內部細節" not in texts[0]
    assert "內部細節" in caplog.text and "Weird" in caplog.text


def test_an_exception_with_a_kind_is_said_in_plain_words(make_bot, owner):
    e = Weird("HTTP 429 raw body")
    e.kind = "rate_limited"
    (text,) = _run(make_bot, owner, e)
    assert text.startswith("⚠️ AI 沒有回應：") and "請求太頻繁" in text
    assert "Weird" not in text and "raw body" not in text


def test_unknown_kind_falls_back_to_the_fixed_line(make_bot, owner):
    e = Weird("x")
    e.kind = "unknown"
    assert _run(make_bot, owner, e) == [loop_mod.CRASH_TEXT]


def test_llm_errors_keep_their_words(make_bot, owner):
    assert _run(make_bot, owner, LLMError("連不到 AI 伺服器")) == ["⚠️ AI 沒有回應：連不到 AI 伺服器"]


def test_the_deferred_line_is_still_there(make_bot, owner):
    """ADR 0053：可以排的錯誤照舊接「⏰ 這句先排著…」那一行（plain_errors 不碰 LLMError 那條路）。"""
    class Tg(FakeChannel):
        channel_name = "telegram"
    bot = make_bot([boom(LLMError("服務：請求太頻繁。等一下再試。", kind="rate_limited", retry_after=30))])
    loop = bot.app.extras["synox_agent"]
    api = Tg()
    loop.run_turn(api, owner, bot.app.users.get_or_create(owner), "幫我查明天的天氣")
    (text,) = api.texts(owner)
    assert text.startswith("⚠️ AI 沒有回應：服務：請求太頻繁。") and "\n⏰ " in text


def test_off_is_the_old_text(make_bot, owner):
    assert _run(make_bot, owner, Weird("內部細節"), raw={"agent": {"plain_errors": False}}) == \
        ["⚠️ AI 出錯了：Weird: 內部細節"]


def test_vision_model_crash_hides_the_class_name(make_bot, owner):
    from test_vision import part
    bot = make_bot(["不該被叫到"], llm={"kind": "fake", "vision_model": {"kind": "fake"}})
    loop = bot.app.extras["synox_agent"]
    loop.vision_adapter = FakeAdapter([boom(Weird("內部細節"))], supports_vision=True)
    api = FakeChannel()
    loop.run_turn(api, owner, bot.app.users.get_or_create(owner), "這是什麼", images=[part()])
    assert api.texts(owner) == [loop_mod.VISION_CRASH]
