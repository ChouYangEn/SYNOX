"""本地與分享來源一次能讀多長（docs/adr/0055）：偵測、猜值、從錯誤學、縮小再送、講人話。

不連網、不開埠：偵測用假函式／假 opener／假的 ntu_easy_llm adapter，時間用假時鐘。"""

import pytest

from synox.llm import context_window as cw
from synox.llm import kinds
from synox.llm.base import ASSISTANT, SYSTEM, TOOL, USER, LLMError, Message, ToolCall, ToolSpec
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


# ── 每一種伺服器怎麼問（唯讀；假 opener，不開埠）──────────────────────────

import json
import urllib.error
from types import SimpleNamespace
from urllib.parse import urlsplit

from synox.llm.local import LocalAdapter

CHAT_PATHS = ("/api/chat", "/v1/chat/completions")


class _Resp:
    def __init__(self, body):
        self.body, self.status = body, 200

    def read(self):
        return json.dumps(self.body).encode("utf-8")

    def close(self):
        pass


class Opener:
    """GET 路徑 → JSON；沒登記的回 404。記下問了哪些路徑。"""

    def __init__(self, routes):
        self.routes, self.paths = dict(routes), []

    def __call__(self, request, timeout):
        path = urlsplit(request.full_url).path
        self.paths.append(path)
        assert timeout <= 15
        body = self.routes.get(path)
        if body is None:
            raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)
        if isinstance(body, BaseException):
            raise body
        return _Resp(body)


def _detect(server, routes, model="m", **kw):
    opener = Opener(routes)
    return LocalAdapter(model, server=server, opener=opener, **kw).detect_context(), opener


def test_lmstudio_reads_the_loaded_length_v1_then_v0_never_the_model_maximum():
    v1 = {"models": [{"key": "m", "max_context_length": 262144,
                      "loaded_instances": [{"id": "m", "config": {"context_length": 16384}}]}]}
    assert _detect("lmstudio", {"/api/v1/models": v1})[0] == (16384, None)
    v0 = {"data": [{"id": "m", "state": "loaded", "max_context_length": 262144, "loaded_context_length": 8192}]}
    found, opener = _detect("lmstudio", {"/api/v0/models": v0})
    assert found == (8192, None) and opener.paths == ["/api/v1/models", "/api/v0/models"]
    unloaded = {"data": [{"id": "m", "state": "not-loaded", "max_context_length": 262144}]}
    assert _detect("lmstudio", {"/api/v0/models": unloaded})[0] == (None, cw.GUESS_LMSTUDIO_UNLOADED)
    v1_unloaded = {"models": [{"key": "m", "max_context_length": 262144, "loaded_instances": []}]}
    assert _detect("lmstudio", {"/api/v1/models": v1_unloaded})[0] == (None, 4096)
    assert _detect("lmstudio", {})[0] == (None, cw.GUESS_UNKNOWN)


def test_vllm_reads_max_model_len():
    assert _detect("vllm", {"/v1/models": {"data": [{"id": "m", "max_model_len": 32768}]}})[0] == (32768, None)
    assert _detect("vllm", {"/v1/models": {"data": [{"id": "other", "max_model_len": 32768}]}})[0] == \
        (None, cw.GUESS_UNKNOWN)


def test_llamacpp_reads_props():
    routes = {"/v1/models": {"data": [{"id": "m"}]}, "/props": {"default_generation_settings": {"n_ctx": 8192}}}
    found, opener = _detect("other", routes)
    assert found == (8192, None) and "/props" in opener.paths
    assert _detect("other", {"/props": {"n_ctx": 4096}})[0] == (4096, None)
    assert _detect("other", {"/props": {"default_generation_settings": {}}})[0] == (None, cw.GUESS_UNKNOWN)


def test_ollama_running_length_or_the_default_guess():
    ps = {"/api/ps": {"models": [{"name": "m:latest", "context_length": 8192}]}}
    assert _detect("ollama", ps)[0] == (8192, 4096)
    assert _detect("ollama", {"/api/ps": {"models": []}})[0] == (None, 4096)
    assert _detect("ollama", {}, context_size=16384)[0] == (16384, None)          # SYNOX 送的 num_ctx 就是確切值


def test_detection_never_raises_even_when_the_server_breaks():
    for server in ("lmstudio", "vllm", "other", "ollama"):
        found, _ = _detect(server, {"/api/v1/models": OSError("x"), "/api/v0/models": ValueError("y"),
                                    "/v1/models": OSError("z"), "/props": OSError("w"), "/api/ps": OSError("v")})
        assert found[0] is None and found[1] in (4096, 8192)


# ── LLOP：模型清單帶的 context ───────────────────────────────────────────

class _Inner:
    def __init__(self, models, error=None):
        self.models, self.error, self.calls = models, error, 0

    def list_models(self, timeout=15.0):
        self.calls += 1
        assert timeout <= 3
        if self.error:
            raise self.error
        return [SimpleNamespace(id=i, context=c) for i, c in self.models]


def test_llop_takes_the_smallest_reported_length_or_guesses():
    from synox.llm.easy_llm import llop_context
    inner = _Inner([("a", 16384), ("b", 8192), ("c", None)])
    assert llop_context(inner, "any") == (8192, None) and llop_context(inner, "") == (8192, None)
    assert llop_context(inner, "a") == (16384, None)
    assert llop_context(inner, "c") == (None, None)                     # 沒載入：閘道不帶 → 猜
    assert llop_context(_Inner([("a", True), ("b", 0)]), "any") == (None, None)


def test_llop_window_caches_the_model_list_for_ten_minutes():
    from synox.llm.easy_llm import context_for
    clock = Clock()
    inner = _Inner([("a", 16384)])
    w = context_for("remote/api_key/llop", "any", inner=inner, clock=clock)
    assert w.detected() == 16384 and w.detected() == 16384 and inner.calls == 1
    clock.t += cw.DETECT_TTL + 1
    assert w.detected() == 16384 and inner.calls == 1
    clock.t += cw.LIST_TTL
    w.detected()
    assert inner.calls == 2
    broken = context_for("remote/api_key/llop", "any", inner=_Inner([], error=RuntimeError("down")), clock=Clock())
    assert broken.detected() is None and broken.effective() == cw.GUESS_UNKNOWN


def test_cloud_sources_have_no_window():
    from synox.llm.easy_llm import context_for
    for source in ("remote/api_key/openai", "remote/api_key/anthropic", "remote/subscription/claude_code"):
        assert context_for(source, "x", inner=_Inner([])) is None


# ── SourceAdapter 回報給 loop ──────────────────────────────────────────

class FakeInner:
    """假的 ntu_easy_llm adapter：照劇本回話或丟錯；記下每次收到的訊息與 max_tokens。"""

    def __init__(self, script=(), *, source="local/lmstudio", model="m", models=()):
        self.profile = SimpleNamespace(source=source, model=model, base_url=None)
        self.script, self.calls, self.models = list(script), [], list(models)

    def capabilities(self):
        return SimpleNamespace(tools=True, stop=False, vision=False)

    def list_models(self, timeout=15.0):
        return [SimpleNamespace(id=i, context=c) for i, c in self.models]

    def chat(self, messages, tools=None, *, max_tokens=None, temperature=None, stop=(), timeout=None):
        self.calls.append({"messages": list(messages), "tools": list(tools or []), "max_tokens": max_tokens})
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def _source(inner, window=None, **kw):
    from synox.llm.easy_llm import SourceAdapter
    kw.setdefault("max_tokens", 4096)
    return SourceAdapter(inner, context=window, **kw)


def test_source_adapter_reports_exact_values_as_loaded_and_guesses_as_server_context():
    exact = _source(FakeInner(), cw.ContextWindow(Detector((16384, None)), clock=Clock()))
    assert exact.loaded_context() == 16384 and exact.server_context() == 16384
    guess = _source(FakeInner(), cw.ContextWindow(Detector((None, None)), clock=Clock()))
    assert guess.loaded_context() is None and guess.server_context() == cw.GUESS_UNKNOWN
    cloud = _source(FakeInner(source="remote/api_key/openai"))
    assert cloud.loaded_context() is None and cloud.server_context() is None


def test_loaded_context_never_raises():
    class Boom:
        def detected(self):
            raise RuntimeError("x")

        def effective(self):
            raise RuntimeError("y")
    a = _source(FakeInner(), Boom())
    assert a.loaded_context() is None and a.server_context() is None


def test_make_adapter_gives_local_sources_a_window():
    pytest.importorskip("ntu_easy_llm.adapters", reason="要 ntu_easy_llm 0.6")
    from synox.llm.factory import make_adapter
    opener = Opener({"/api/v1/models": {"models": [{"key": "qwen", "max_context_length": 262144,
                                                    "loaded_instances": [{"config": {"context_length": 8192}}]}]}})
    a = make_adapter({"llm": {"kind": "source", "source": "local/lmstudio", "model": "qwen"}}, opener=opener)
    assert a.context is not None and a.loaded_context() == 8192
    assert not set(opener.paths) & set(CHAT_PATHS)
    fake = make_adapter({"llm": {"kind": "source", "source": "local/fake", "model": "f",
                                 "source_options": {"script": ["好"]}}})
    assert fake.context is None and fake.server_context() is None


# ── 太長了：學、縮、再送一次；還是不行才講人話（A3）────────────────────────

class Overflow(Exception):
    """假的 ntu_easy_llm 錯誤：帶 kind 與伺服器原文。"""

    def __init__(self, body="context_length_exceeded", kind="context_too_long"):
        super().__init__(body)
        self.kind, self.body, self.status = kind, body, 400


def ok(text="好", usage=(100, 10), finish=""):
    return SimpleNamespace(text=text, tool_calls=[], warnings=[], finish=finish,
                           usage=SimpleNamespace(input_tokens=usage[0], output_tokens=usage[1]))


def needs_easy():
    pytest.importorskip("ntu_easy_llm.types", reason="要 ntu_easy_llm（訊息格式互轉）")


def _talk(turns=20, system=500):
    msgs = [Message(SYSTEM, "規" * system)]
    for i in range(turns):
        msgs += [Message(USER, f"問{i}" + "字" * 600), Message(ASSISTANT, f"答{i}" + "字" * 600)]
    return msgs + [Message(USER, "現在這一句")]


def test_overflow_is_learned_and_resent_once_with_a_shorter_prompt():
    needs_easy()
    inner = FakeInner([Overflow(), ok("答案")], source="remote/api_key/llop", model="any")
    a = _source(inner, cw.ContextWindow(Detector((None, None)), clock=Clock()), where="LLOP")
    reply = a.chat(_talk(), [SPEC])
    assert reply.text == "答案" and len(inner.calls) == 2
    assert len(inner.calls[1]["messages"]) < len(inner.calls[0]["messages"])
    assert inner.calls[1]["messages"][-1].content == "現在這一句"
    assert a.context.known() == 8192 and a.server_context() == 8192                   # 伺服器回過太長：之後夾回覆、事先擋


def test_second_overflow_says_how_long_it_needs_in_plain_words():
    needs_easy()
    big_system = "規" * 12000                                                         # 約 4800 tokens 的固定提示
    msgs = [Message(SYSTEM, big_system)] + _talk(turns=6)[1:]
    inner = FakeInner([Overflow("This model's maximum context length is 8192 tokens", "bad_request"),
                       Overflow("This model's maximum context length is 4096 tokens")])
    a = _source(inner, cw.ContextWindow(Detector((None, None)), clock=Clock()), where="LM Studio")
    with pytest.raises(LLMError) as e:
        a.chat(msgs, [SPEC])
    err = e.value
    assert getattr(err, "kind", "") == "context_too_long" and len(inner.calls) == 2
    text = str(err)
    assert "約 4096" in text and "至少需要約 16384" in text and "Context Length" in text
    assert not any(word in text for word in BANNED), text
    assert a.loaded_context() == 4096                                                  # 下一輪直接照 4096


def test_shared_source_asks_the_provider_and_fixed_prompt_too_big_is_not_sent_again():
    needs_easy()
    msgs = [Message(SYSTEM, "規" * 15000), Message(USER, "嗨")]                        # 約 6000 tokens
    inner = FakeInner([Overflow()], source="remote/api_key/llop", model="any")
    a = _source(inner, cw.ContextWindow(Detector((None, None)), clock=Clock()), where="LLOP")
    with pytest.raises(Exception) as e:
        a.chat(msgs)
    assert len(inner.calls) == 1 and "提供這個 AI 的人" in str(e.value)               # 固定提示放不下：不白送第二次
    assert not any(word in str(e.value) for word in BANNED)
    with pytest.raises(Exception):
        a.chat(msgs)
    assert len(inner.calls) == 1                                                       # 已經知道放不下：事先擋


def test_history_too_long_keeps_the_new_conversation_advice():
    needs_easy()
    inner = FakeInner([Overflow(), Overflow()], source="local/lmstudio")
    a = _source(inner, cw.ContextWindow(Detector((None, None)), clock=Clock()), where="LM Studio")
    with pytest.raises(Exception) as e:
        a.chat(_talk(turns=4, system=100))
    assert getattr(e.value, "kind", "") == "context_too_long" and "新開一段對話" in str(e.value)


def test_other_errors_and_cloud_sources_are_not_retried():
    needs_easy()
    inner = FakeInner([Overflow("server exploded", "server_error")])
    a = _source(inner, cw.ContextWindow(Detector((None, None)), clock=Clock()))
    with pytest.raises(Exception) as e:
        a.chat(_talk(turns=1))
    assert len(inner.calls) == 1 and getattr(e.value, "kind", "") == "server_error"
    cloud = FakeInner([Overflow()], source="remote/api_key/openai")
    with pytest.raises(Exception) as e:
        _source(cloud).chat(_talk(turns=1))
    assert len(cloud.calls) == 1 and getattr(e.value, "kind", "") == "context_too_long"


def test_reply_budget_is_clamped_only_when_the_limit_is_known():
    needs_easy()
    msgs = [Message(SYSTEM, "規" * 12000), Message(USER, "嗨")]
    prompt = cw.prompt_tokens(msgs)
    known = FakeInner([ok()])
    _source(known, cw.ContextWindow(Detector((8192, None)), clock=Clock())).chat(msgs)
    assert known.calls[0]["max_tokens"] == 8192 - prompt - cw.REPLY_MARGIN < 4096
    guessed = FakeInner([ok()])
    _source(guessed, cw.ContextWindow(Detector((None, None)), clock=Clock())).chat(msgs)
    assert guessed.calls[0]["max_tokens"] == 4096                                       # 猜的不夾


def test_clamped_reply_that_ran_out_while_thinking_says_the_length_is_too_small():
    needs_easy()
    msgs = [Message(SYSTEM, "規" * 12000), Message(USER, "嗨")]
    inner = FakeInner([ok("", finish="thinking")])
    reply = _source(inner, cw.ContextWindow(Detector((8192, None)), clock=Clock())).chat(msgs)
    assert reply.warnings and "思考的空間不夠" in reply.warnings[0]
    assert not any(word in reply.warnings[0] for word in BANNED)


def test_success_teaches_a_floor():
    needs_easy()
    a = _source(FakeInner([ok(usage=(20000, 500))]), cw.ContextWindow(Detector((None, None)), clock=Clock()))
    a.chat([Message(USER, "嗨")])
    assert a.server_context() == 20500 and a.loaded_context() is None
