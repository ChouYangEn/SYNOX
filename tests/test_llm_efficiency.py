"""省 token、省記憶體的請求欄位（docs/adr/0063）：Anthropic 提示快取、Ollama keep_alive、本地 Qwen3 系列關思考、
伺服器不認得時拿掉再送一次。假的 opener／session，不連網、不叫真的 AI。"""

import json
import urllib.error

import pytest

from synox.config import SynoxConfig
from synox.llm import efficiency
from synox.llm.base import LLMError, Message, SYSTEM, USER
from synox.llm.factory import make_adapter

from isdtelekit.host.config import ConfigError
from test_local_llm import FakeResp, _Body, ndjson, ollama


# ── 純函式 ──────────────────────────────────────────────────────────

def test_parse_prompt_cache_and_where_it_applies():
    assert efficiency.parse_prompt_cache(None) == "auto" and efficiency.parse_prompt_cache("OFF") == "off"
    assert efficiency.parse_prompt_cache(True) == "on"
    with pytest.raises(ValueError):
        efficiency.parse_prompt_cache("maybe")
    assert efficiency.prompt_cache_on({}, "anthropic") and efficiency.prompt_cache_on({}, "remote/api_key/anthropic")
    assert not efficiency.prompt_cache_on({"prompt_cache": "off"}, "anthropic")
    assert not efficiency.prompt_cache_on({}, "openai") and not efficiency.prompt_cache_on({}, "local/ollama")


def test_parse_keep_alive():
    assert efficiency.parse_keep_alive(None) == "auto" and efficiency.parse_keep_alive("AUTO") == "auto"
    assert efficiency.parse_keep_alive("30m") == "30m" and efficiency.parse_keep_alive("0") == "0"
    assert efficiency.parse_keep_alive("-1") == "-1" and efficiency.parse_keep_alive(600) == 600
    for bad in ("forever", True, "5 minutes"):
        with pytest.raises(ValueError):
            efficiency.parse_keep_alive(bad)
    assert efficiency.keep_alive_value("auto") is None and efficiency.keep_alive_value("1h") == "1h"


def test_no_think_follows_the_qwen3_rule():
    assert efficiency.no_think("qwen3.5:9b") and efficiency.no_think("qwen/qwen3.5-9b")
    assert not efficiency.no_think("llama3.1:8b") and efficiency.no_think("llama3.1:8b", "qwen3")
    assert not efficiency.no_think("qwen3.5:9b", think=True) and not efficiency.no_think("qwen3.5:9b", "off")


def test_source_options_add_only_what_the_owner_did_not_write():
    out, added = efficiency.source_options("remote/api_key/anthropic", "claude-x", {}, {"timeout": 30})
    assert out == {"timeout": 30, "prompt_cache": True, "extra_body": {"cache_control": {"type": "ephemeral"}}}
    assert added == ["prompt_cache", "cache_control"]
    off, none = efficiency.source_options("remote/api_key/anthropic", "claude-x", {"prompt_cache": "off"}, {})
    assert off == {} and none == []
    lm, added = efficiency.source_options("local/lmstudio", "qwen/qwen3.5-9b", {}, {"extra_body": {"user": "u"}})
    assert lm["extra_body"] == {"user": "u", "chat_template_kwargs": {"enable_thinking": False}}
    assert efficiency.without(lm, added) == {"extra_body": {"user": "u"}}
    mine, added = efficiency.source_options("local/lmstudio", "qwen3", {},
                                            {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}})
    assert added == [] and mine["extra_body"]["chat_template_kwargs"] == {"enable_thinking": True}
    ol, added = efficiency.source_options("local/ollama", "qwen3.5:9b", {}, {})
    assert ol == {"think": False} and efficiency.without(ol, added) == {}
    assert efficiency.source_options("local/ollama", "qwen3.5:9b", {"think": True}, {}) == ({}, [])
    assert efficiency.source_options("local/ollama", "gemma3:4b", {}, {}) == ({}, [])
    assert efficiency.source_options("remote/api_key/llop", "qwen3.5:9b", {}, {}) == ({}, [])   # 分享的閘道不動


def test_rejected_only_for_a_400_that_names_our_field():
    err = LLMError("請求被拒：模型名稱或參數不對。", kind="bad_request")
    err.detail_text = '{"error": {"message": "cache_control: Extra inputs are not permitted"}}'
    assert efficiency.rejected(err, ("cache_control",))
    assert not efficiency.rejected(err, ("chat_template_kwargs",)) and not efficiency.rejected(err, ())
    quota = LLMError("額度用完 cache_control", kind="quota_exhausted")
    assert not efficiency.rejected(quota, ("cache_control",))


# ── kind=local：keep_alive、關思考 ───────────────────────────────────────

def _ollama_done():
    return FakeResp(ndjson({"message": {"content": "好"}, "done": True, "prompt_eval_count": 3, "eval_count": 1}))


def test_ollama_keep_alive_is_sent_only_when_set():
    a, opener = ollama({("POST", "/api/chat"): _ollama_done}, context_size=8192)
    a.chat([Message(USER, "hi")])
    assert "keep_alive" not in opener.calls[0]["body"]                          # auto＝照 Ollama 的預設
    b, opener_b = ollama({("POST", "/api/chat"): _ollama_done}, context_size=8192, keep_alive="30m")
    b.chat([Message(USER, "hi")])
    assert opener_b.calls[0]["body"]["keep_alive"] == "30m"


def test_llm_think_true_keeps_ollama_thinking():
    a, opener = ollama({("POST", "/api/chat"): _ollama_done}, context_size=8192, think=True)
    a.chat([Message(USER, "hi")])
    assert "think" not in opener.calls[0]["body"]


def _chat_bodies(opener):
    return [c["body"] for c in opener.calls if c["path"] == "/v1/chat/completions"]


def _sse_done():
    return FakeResp(["data: " + json.dumps({"choices": [{"delta": {"content": "好"}, "finish_reason": "stop"}],
                                            "usage": {"prompt_tokens": 5, "completion_tokens": 1}}),
                     "data: [DONE]"])


def test_openai_compatible_qwen3_gets_thinking_off_and_others_do_not():
    a, opener = ollama({("POST", "/v1/chat/completions"): _sse_done}, model="qwen/qwen3.5-9b", server="lmstudio")
    a.chat([Message(USER, "hi")])
    assert _chat_bodies(opener)[-1]["chat_template_kwargs"] == {"enable_thinking": False}
    b, opener_b = ollama({("POST", "/v1/chat/completions"): _sse_done}, model="gemma-3-4b", server="lmstudio")
    b.chat([Message(USER, "hi")])
    assert "chat_template_kwargs" not in _chat_bodies(opener_b)[-1]
    c, opener_c = ollama({("POST", "/v1/chat/completions"): _sse_done}, model="qwen3-8b", server="vllm", think=True)
    c.chat([Message(USER, "hi")])
    assert "chat_template_kwargs" not in _chat_bodies(opener_c)[-1]


def test_chat_template_kwargs_are_dropped_once_when_rejected():
    calls = {"n": 0}

    def chat():
        calls["n"] += 1
        if calls["n"] == 1:
            return urllib.error.HTTPError("u", 400, "bad", {}, _Body(b'{"error":"unknown field chat_template_kwargs"}'))
        return _sse_done()
    a, opener = ollama({("POST", "/v1/chat/completions"): chat}, model="qwen3-8b", server="other")
    assert a.chat([Message(USER, "hi")]).text == "好"
    a.chat([Message(USER, "again")])
    sent = _chat_bodies(opener)
    assert "chat_template_kwargs" in sent[0] and all("chat_template_kwargs" not in b for b in sent[1:])


def test_config_checks_keep_alive_and_prompt_cache(tmp_path):
    base = {"owner_id": 1, "data_dir": str(tmp_path / "d")}
    cfg = SynoxConfig.from_dict({**base, "llm": {"kind": "local", "model": "qwen3.5:9b", "keep_alive": "10m"}},
                                require_token=False)
    assert cfg.llm["keep_alive"] == "10m"
    plain = SynoxConfig.from_dict({**base, "llm": {"kind": "local", "model": "qwen3.5:9b"}}, require_token=False)
    assert "keep_alive" not in plain.llm                                       # 沒寫＝不出現
    with pytest.raises(ConfigError):
        SynoxConfig.from_dict({**base, "llm": {"kind": "local", "model": "m", "keep_alive": "forever"}},
                              require_token=False)
    cfg = SynoxConfig.from_dict({**base, "llm": {"kind": "anthropic", "model": "m", "prompt_cache": "off"}},
                                require_token=False)
    assert cfg.llm["prompt_cache"] == "off"
    with pytest.raises(ConfigError):
        SynoxConfig.from_dict({**base, "llm": {"kind": "anthropic", "model": "m", "prompt_cache": 3}},
                              require_token=False)


def test_factory_passes_keep_alive_and_think(tmp_path):
    cfg = SynoxConfig.from_dict({"owner_id": 1, "data_dir": str(tmp_path / "d"),
                                 "llm": {"kind": "local", "model": "qwen3.5:9b", "keep_alive": "0", "think": True}},
                                require_token=False)
    a = make_adapter(cfg)
    assert a.keep_alive == "0" and a._think is False and a._no_think_kwargs is False


# ── Anthropic（經 ntu_easy_llm；這台沒裝就跳過）──────────────────────────────

class _Resp:
    def __init__(self, data, status=200):
        self._data, self.status_code, self.text = data, status, json.dumps(data)

    def json(self):
        return self._data


class _Session:
    def __init__(self, *resps):
        self.resps = list(resps)
        self.sent = []

    def post(self, url, json=None, headers=None, timeout=None, **kw):
        self.sent.append(json)
        return self.resps.pop(0) if len(self.resps) > 1 else self.resps[0]


OK = {"content": [{"type": "text", "text": "好"}], "stop_reason": "end_turn",
      "usage": {"input_tokens": 20, "output_tokens": 2, "cache_read_input_tokens": 3000}}


def _anthropic(tmp_path, session, **llm):
    cfg = SynoxConfig.from_dict({"owner_id": 1, "data_dir": str(tmp_path / "d"),
                                 "llm": {"kind": "anthropic", "model": "claude-x", "api_key": "k", **llm}},
                                require_token=False)
    return make_adapter(cfg, session=session)


def test_anthropic_asks_for_prompt_caching_by_default(tmp_path):
    pytest.importorskip("ntu_easy_llm")
    s = _Session(_Resp(OK))
    reply = _anthropic(tmp_path, s).chat([Message(SYSTEM, "sys"), Message(USER, "hi")])
    body = s.sent[0]
    assert body["cache_control"] == {"type": "ephemeral"}                     # 對話尾端的自動快取點
    if isinstance(body["system"], list):                                     # 新版 ntu_easy_llm：系統提示也標快取點
        assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert reply.usage["input"] == 20 and reply.usage["cache_read"] == 3000


def test_anthropic_prompt_cache_off_sends_the_old_body(tmp_path):
    pytest.importorskip("ntu_easy_llm")
    s = _Session(_Resp(OK))
    _anthropic(tmp_path, s, prompt_cache="off").chat([Message(SYSTEM, "sys"), Message(USER, "hi")])
    assert "cache_control" not in s.sent[0] and s.sent[0]["system"] == "sys"


def test_anthropic_drops_caching_once_when_a_proxy_rejects_it(tmp_path):
    pytest.importorskip("ntu_easy_llm")
    bad = _Resp({"type": "error", "error": {"type": "invalid_request_error",
                                            "message": "cache_control: Extra inputs are not permitted"}}, status=400)
    s = _Session(bad, _Resp(OK))
    a = _anthropic(tmp_path, s)
    native = a.native()
    if native is None or native.fallback is None:
        pytest.skip("這台的 ntu_easy_llm 沒有新路的 adapter（舊路沒有重送）")
    assert a.chat([Message(SYSTEM, "sys"), Message(USER, "hi")]).text == "好"
    assert "cache_control" in s.sent[0] and "cache_control" not in s.sent[1] and s.sent[1]["system"] == "sys"
