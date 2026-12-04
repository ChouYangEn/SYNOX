"""本地與分享來源一次能讀多長（docs/adr/0055）：偵測、猜值、從錯誤學、縮小再送、講人話。

不連網、不開埠：偵測用假函式／假 opener／假的 ntu_easy_llm adapter，時間用假時鐘。"""

import pytest

from synox.llm import context_window as cw
from synox.llm import kinds
from synox.llm.base import ASSISTANT, SYSTEM, TOOL, USER, Message, ToolCall, ToolSpec
from synox.llm.textproto import RESULT_PREFIX

pytestmark = pytest.mark.usefixtures("no_sockets")

SPEC = ToolSpec("money__add", "記一筆", {"type": "object", "properties": {"amount": {"type": "string"}}})
BANNED = ("context_size", "max_tokens", "/ai_reset", "num_ctx")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Detector:
    """假的偵測：照順序回 (確切值, 猜值)；記下被叫幾次。"""

    def __init__(self, *answers):
        self.answers = list(answers) or [(None, None)]
        self.calls = 0

    def __call__(self):
        self.calls += 1
        answer = self.answers[min(self.calls - 1, len(self.answers) - 1)]
        if isinstance(answer, BaseException):
            raise answer
        return answer


# ── 純函式 ───────────────────────────────────────────────────────────

def test_parse_limit_reads_the_number_each_server_writes():
    assert cw.parse_limit("This model's maximum context length is 4096 tokens. However, you requested 5000") == 4096
    assert cw.parse_limit("Trying to keep the first 6000 tokens when context length of only 4096 is loaded") == 4096
    assert cw.parse_limit('{"error":{"type":"exceed_context_size_error","n_prompt_tokens":9000,"n_ctx":8192}}') == 8192
    # LLOP 閘道把字換成固定的一句、沒有數字
    assert cw.parse_limit("對話內容超過模型的 context 長度，請縮短對話歷史後再試 (context_length_exceeded)") is None
    assert cw.parse_limit("") is None and cw.parse_limit(None) is None
    assert cw.parse_limit("maximum context length is 3 tokens") is None            # 不合理的數字不收


def test_tier_below_rounds_down_to_a_step():
    assert [cw.tier_below(n) for n in (100, 2048, 5000, 8192, 9000, 20000, 10 ** 9)] == \
        [2048, 2048, 4096, 8192, 8192, 16384, 262144]


def test_recommended_min_is_at_least_16384_and_on_a_step():
    assert cw.recommended_min(3000, 4096) == 16384
    assert cw.recommended_min(14000, 4096) == 32768                    # 14000+1536+4096 → 32768
    assert cw.recommended_min(200000, 4096) % 1024 == 0


def test_human_texts_never_show_internal_setting_names():
    own = cw.too_small_text("LM Studio", 4096, 16384)
    shared = cw.too_small_text("LLOP", 4096, 16384, shared=True)
    assert "約 4096" in own and "至少 16384" in own and "Context Length" in own
    assert "提供這個 AI 的人" in shared and "Context Length" not in shared
    for text in (own, shared, cw.thinking_text(16384), cw.thinking_text(16384, shared=True)):
        assert not any(word in text for word in BANNED), text
    assert "/ai_reset" in cw.history_text("X")                          # 真的是對話太長才叫人新開一段


def test_clamp_reply_keeps_room_for_the_prompt():
    assert cw.clamp_reply(4096, None, 9999) == 4096                    # 不知道上限：照要求
    assert cw.clamp_reply(4096, 8192, 3000) == 4096
    assert cw.clamp_reply(4096, 8192, 6000) == 8192 - 6000 - cw.REPLY_MARGIN
    assert cw.clamp_reply(4096, 4096, 4000) == cw.MIN_REPLY             # 最少 512
    assert cw.clamp_reply(64, 4096, 4000) == 64                          # 本來就要得少：不放大


def _history(turns, size=400):
    msgs = [Message(SYSTEM, "系統" * 200)]
    for i in range(turns):
        msgs += [Message(USER, f"問{i}" + "字" * size), Message(ASSISTANT, f"答{i}" + "字" * size)]
    return msgs


def test_shrink_drops_the_oldest_turns_first_and_keeps_the_system_prompt_and_this_turn():
    msgs = _history(10) + [Message(USER, "現在這一句")]
    before = cw.prompt_tokens(msgs)
    out = cw.shrink(msgs, window=2000, reserve=200)
    assert cw.prompt_tokens(out) <= 1800 < before
    assert out[0] is msgs[0] and out[-1] is msgs[-1]
    assert out[1].role == USER                                           # 從使用者的話開始
    assert "問9" in out[-3].content and "問0" not in " ".join(m.content for m in out)
    assert len(msgs) == 22                                               # 原本的 list 沒被改


def test_shrink_cuts_the_longest_tool_result_head_and_tail():
    long = "頭" * 3000 + "中" * 3000 + "尾" * 3000
    msgs = [Message(SYSTEM, "s"), Message(USER, "查一下"),
            Message(ASSISTANT, "", tool_calls=[ToolCall("x__get", {}, "c1")]),
            Message(TOOL, long, tool_call_id="c1", name="x__get"),
            Message(USER, RESULT_PREFIX + "短的結果")]
    out = cw.shrink(msgs, window=2000, reserve=100)
    assert cw.prompt_tokens(out) <= 1900
    cut = out[3].content
    assert cut.startswith("頭") and cut.endswith("尾") and "中間省略" in cut and len(cut) < len(long)
    assert out[1].content == "查一下" and out[4].content.endswith("短的結果")
    assert msgs[3].content == long


def test_shrink_drops_orphan_tool_results_at_the_front():
    msgs = [Message(SYSTEM, "s"), Message(ASSISTANT, "", tool_calls=[ToolCall("a", {}, "1")]),
            Message(TOOL, "r" * 4000, tool_call_id="1"), Message(USER, "舊" * 2000), Message(ASSISTANT, "舊答"),
            Message(USER, "現在")]
    out = cw.shrink(msgs, window=1200, reserve=0)
    assert [m.role for m in out][:2] == [SYSTEM, USER] and out[-1].content == "現在"


def test_fixed_tokens_counts_system_tools_and_this_turn_only():
    msgs = _history(5) + [Message(USER, "這一句")]
    fixed = cw.fixed_tokens(msgs, [SPEC])
    assert fixed == cw.message_tokens(msgs[0]) + cw.message_tokens(msgs[-1]) + cw.tools_tokens([SPEC])
    assert fixed < cw.prompt_tokens(msgs, [SPEC])


# ── 偵測與學習 ─────────────────────────────────────────────────────────

def test_guess_when_nothing_is_detected():
    w = cw.ContextWindow(Detector((None, None)), clock=Clock())
    assert w.detected() is None and w.effective() == cw.GUESS_UNKNOWN == 8192 and w.known() is None
    lms = cw.ContextWindow(Detector((None, cw.GUESS_LMSTUDIO_UNLOADED)), clock=Clock())
    assert lms.effective() == 4096
    assert cw.ContextWindow(Detector((None, 10 ** 6)), clock=Clock()).effective() == cw.MAX_ASSUMED


def test_detected_value_wins_and_is_cached_for_the_ttl():
    clock = Clock()
    det = Detector((8192, None), (16384, None))
    w = cw.ContextWindow(det, clock=clock)
    assert w.detected() == 8192 and w.effective() == 8192 and w.known() == 8192
    assert det.calls == 1
    clock.t += cw.DETECT_TTL - 1
    assert w.detected() == 8192 and det.calls == 1
    clock.t += 2
    assert w.detected() == 16384 and det.calls == 2


def test_detection_failure_never_raises():
    w = cw.ContextWindow(Detector(RuntimeError("boom")), clock=Clock())
    assert w.detected() is None and w.effective() == cw.GUESS_UNKNOWN


def test_slow_detection_does_not_block_and_the_late_answer_is_used_next_time():
    import threading
    gate = threading.Event()

    def slow():
        gate.wait(5)
        return 12288, None
    w = cw.ContextWindow(slow, clock=Clock(), wait=0.05)
    assert w.detected() is None                                          # 等不到：先用猜的
    gate.set()
    for _ in range(200):
        if w._server_exact:
            break
        threading.Event().wait(0.01)
    assert w.detected() == 12288


def test_overflow_with_a_number_becomes_the_exact_limit():
    w = cw.ContextWindow(Detector((None, None)), clock=Clock())
    assert w.learn_overflow(9000, "maximum context length is 4096 tokens") == 4096
    assert w.detected() == 4096 and w.effective() == 4096


def test_overflow_without_a_number_steps_down_and_expires_after_an_hour():
    clock = Clock()
    w = cw.ContextWindow(Detector((None, None)), clock=clock)
    assert w.learn_overflow(6000, "context_length_exceeded") == 4096     # 估 6000 → 往下取 4096
    assert w.detected() is None and w.effective() == 4096 and w.known() == 4096
    assert w.learn_overflow(5000, "") == 4096                             # 送的比上限長：縮到上限就好
    assert w.learn_overflow(3000, "") == 2048                             # 放不下 3000：往下取 2048
    assert w.learn_overflow(1000, "") == 2048                             # 最小的檔位：學不到更小的
    clock.t += cw.LEARNED_TTL + 1
    assert w.effective() == cw.GUESS_UNKNOWN                              # 一小時後忘掉（伺服器可能調大了）


def test_success_raises_the_floor_and_drops_a_wrong_ceiling():
    w = cw.ContextWindow(Detector((None, None)), clock=Clock())
    w.learn_success({"input": 20000, "output": 500})
    assert w.effective() == 20500                                         # 猜 8192，但真的放得下 20500
    assert w.learn_overflow(30000, "") == 20500                           # 放得下過的長度不會被降掉
    other = cw.ContextWindow(Detector((None, None)), clock=Clock())
    assert other.learn_overflow(9000, "") == 8192 and other.known() == 8192
    other.learn_success({"input": 10000, "output": 100})                  # 學到的上限比成功的小：上限不對
    assert other.effective() == 10100 and other.known() is None


def test_a_new_server_value_forgets_what_was_learned():
    clock = Clock()
    w = cw.ContextWindow(Detector((4096, None), (16384, None)), clock=clock)
    assert w.detected() == 4096
    w.learn_overflow(5000, "context length of only 4096")
    clock.t += cw.DETECT_TTL + 1
    assert w.detected() == 16384 and w.effective() == 16384               # 伺服器重新載入成 16384：馬上換


def test_reported_value_that_still_overflows_is_overridden_by_the_error():
    w = cw.ContextWindow(Detector((131072, None)), clock=Clock())          # 報的是「最多多長」，不是載入的
    assert w.detected() == 131072
    assert w.learn_overflow(6000, "context_length_exceeded") == 4096
    assert w.detected() == 4096


# ── 錯誤種類 ─────────────────────────────────────────────────────────

def test_local_overflow_wordings_are_context_too_long():
    for body in ('{"error":{"message":"the request exceeds the available context size, try increasing it",'
                 '"type":"exceed_context_size_error"}}',
                 "Trying to keep the first 5000 tokens when context the overflows. context length of only 4096",
                 "tokens to keep from the initial prompt is greater than the context length",
                 "This model's maximum context length is 8192 tokens",
                 "Context size has been exceeded."):
        assert kinds.http_kind(400, body) == "context_too_long", body
        assert kinds.context_words(body)
    assert kinds.http_kind(400, "invalid context parameter") == "bad_request"   # 只有 context 一個字不算
    assert kinds.http_kind(400, "context length of") == "bad_request"
    assert kinds.http_kind(413) == "context_too_long"
