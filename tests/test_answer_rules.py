"""系統提示的答案要求兩句（docs/adr/0054，agent.answer_rules）：寫入一行一筆列出、不是工具查到的數字寫「估計」。
接在第 2 層承諾規則後面（多輪之間逐字相同）；關掉＝系統提示一字不差。全部假資料，不叫真的 AI。"""

import pytest

from synox.agent import prompt as prompt_mod
from synox.agent import tools as tools_mod

pytestmark = pytest.mark.usefixtures("no_sockets")


def test_the_two_lines_and_the_layer_limit():
    tools = [tools_mod.cannot_do_spec()]
    plain, ruled = prompt_mod.conduct(tools), prompt_mod.conduct(tools, answer_rules=True)
    assert ruled == plain + "\n" + "\n".join(prompt_mod.CONDUCT_ANSWER)
    assert "一行一筆" in ruled and "「估計」" in ruled and "一行一筆" not in plain
    assert len(ruled) <= prompt_mod.CONDUCT_MAX


def _system(bot, owner):
    bot.talk(owner, "嗨")
    return bot.app.extras["synox_agent"].adapter.calls[0][0][0].content


def test_on_by_default_in_a_real_install(make_bot, owner):
    system = _system(make_bot(["好"]), owner)
    assert all(line in system for line in prompt_mod.CONDUCT_ANSWER)
    head = system.split("\n\n## ")[1]                                        # 還在第 2 層（行為守則）裡
    assert head.startswith("行為守則") and prompt_mod.CONDUCT_ANSWER[-1] in head


def test_off_leaves_the_prompt_as_it_was(make_bot, owner):
    system = _system(make_bot(["好"], raw={"agent": {"answer_rules": False}}), owner)
    assert not any(line in system for line in prompt_mod.CONDUCT_ANSWER)
