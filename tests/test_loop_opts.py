"""config 的 agent 區塊多的五個開關（docs/adr/0054）＋穩定開頭 stable_prefix（0063）：只有寫了才放進來、寫錯＝預設＋一句；AgentLoop.opt 的規則。"""

import pytest

from synox.agent import kernel
from synox.agent.loop import AgentLoop
from synox.config import AGENT_LOOP_DEFAULTS, DEFAULT_AGENT, parse_agent

pytestmark = pytest.mark.usefixtures("no_sockets")

KEYS = ("keep_text", "forged_marks", "plain_errors", "answer_rules", "note_expired", "ask_buttons",
        "stable_prefix", "trigger_pick")   # ask_buttons：docs/adr/0059；stable_prefix：docs/adr/0063；trigger_pick：0079


def test_the_keys_and_defaults():
    assert tuple(AGENT_LOOP_DEFAULTS) == KEYS and all(v is True for v in AGENT_LOOP_DEFAULTS.values())


def test_parse_only_adds_what_is_written():
    out, problems = parse_agent({})
    assert out == DEFAULT_AGENT and problems == []                  # 沒寫＝區塊跟以前一模一樣
    out, problems = parse_agent({"keep_text": False, "plain_errors": True})
    assert out["keep_text"] is False and out["plain_errors"] is True and problems == []
    out, problems = parse_agent({"forged_marks": "yes"})
    assert "forged_marks" not in out and len(problems) == 1 and "agent.forged_marks" in problems[0]


def _bare(agent, kind=kernel.TURN_USER):
    loop = AgentLoop.__new__(AgentLoop)
    loop.agent = agent
    loop.turn_kind = kind
    return loop


def test_opt_rules():
    for key in KEYS:
        assert _bare(None).opt(key) is False and _bare({}).opt(key) is False       # 測試、評測、臨時建的＝關
        assert _bare({"trace": True}).opt(key) is True                              # 有區塊沒寫＝開
        assert _bare({"trace": True, key: False}).opt(key) is False
    room = {"trace": True}
    assert _bare(room, kernel.TURN_ROOM).opt("plain_errors") is True
    assert not any(_bare(room, kernel.TURN_ROOM).opt(k) for k in KEYS if k != "plain_errors")
