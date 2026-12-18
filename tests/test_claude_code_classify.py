"""Claude Code 的錯誤分類與內建重試（ADR 0053 §1、§3）＋「400 不一律永久」（§4）。
樣本都是假的（照文件與第三方描述寫）【待實測後換成實際輸出】；不開 claude、不連網。"""

import json
import subprocess
from datetime import datetime
from types import SimpleNamespace

import pytest

from synox.agent import aicall
from synox.llm import kinds
from synox.llm.base import LLMError
from synox.llm.claude_code import RETRIES_ENV, ClaudeCodeAdapter, classify
from synox.llm.router import claude_members, soonest_retry

pytestmark = pytest.mark.usefixtures("no_sockets")

NOW = datetime(2026, 12, 4, 14, 0, 0)


def err(text):
    return {"is_error": True, "result": text}


@pytest.mark.parametrize("data,stderr,kind", [
    (err("Invalid API key · Please run /login"), "", "auth_invalid"),
    (err("Not logged in"), "", "auth_invalid"),
    (err("Claude AI usage limit reached"), "", "quota_exhausted"),
    (err("5-hour limit reached ∙ resets 3pm"), "", "quota_exhausted"),
    (err("Your credit balance is too low"), "", "quota_exhausted"),
    (err('API Error: 429 {"type":"error","error":{"type":"rate_limit_error"}}'), "", "rate_limited"),
    (err("Rate limit reached for requests"), "", "rate_limited"),
    (err('API Error: 529 {"type":"error","error":{"type":"overloaded_error"}}'), "", "overloaded"),
    (err("API Error: 500 Internal server error"), "", "server_error"),
    ({}, "Error: API Error: 503 upstream", "server_error"),
    (err("something nobody has seen before"), "", "unknown"),
    ({}, "", "unknown"),
])
def test_text_samples_map_to_kinds(data, stderr, kind):
    assert classify(1, data, stderr, now=NOW)[0] == kind


def test_structured_status_comes_first():
    assert classify(1, {"is_error": True, "api_error_status": 429, "result": "x"}, "", now=NOW)[0] == "rate_limited"
    assert classify(1, {"is_error": True, "api_error_status": 400, "result": "spend limit exceeded"}, "",
                    now=NOW)[0] == "quota_exhausted"
    assert classify(1, {"is_error": True, "api_error_status": 400, "result": "invalid model"}, "",
                    now=NOW)[0] == "bad_request"
    assert classify(1, {"is_error": True, "api_error_status": True, "result": "Not logged in"}, "",
                    now=NOW)[0] == "auth_invalid"          # 布林不是狀態碼


def test_resets_time_becomes_seconds():
    kind, wait = classify(1, err("5-hour limit reached ∙ resets 3:45pm"), "", now=NOW)
    assert kind == "quota_exhausted" and wait == 105 * 60
    _kind, wait = classify(1, err("usage limit ∙ resets 3am"), "", now=datetime(2026, 12, 4, 23, 0))
    assert wait == 4 * 3600                               # 已經過了＝明天
    _kind, wait = classify(1, err("usage limit ∙ resets 15:30"), "", now=NOW)
    assert wait == 90 * 60
    _kind, wait = classify(1, err("usage limit ∙ resets 13pm"), "", now=NOW)
    assert wait is None                                   # 解析不了＝None
    epoch = NOW.timestamp() + 600
    _kind, wait = classify(1, err(f"Claude AI usage limit reached|{int(epoch)}"), "", now=NOW)
    assert wait == pytest.approx(600, abs=1)


def test_weekly_reset_with_a_date_becomes_seconds():
    """週額度：「resets Dec 22, 9am」帶日期（docs/adr/0065 §1）；已經過了的日期＝明年；不合理的日期＝None。"""
    kind, wait = classify(1, err("Weekly limit reached ∙ resets Dec 6, 9am"), "", now=NOW)
    assert kind == "quota_exhausted"
    assert wait == pytest.approx((datetime(2026, 12, 6, 9, 0) - NOW).total_seconds())
    _kind, wait = classify(1, err("weekly limit ∙ resets Dec 5 at 9:30pm"), "", now=NOW)
    assert wait == pytest.approx((datetime(2026, 12, 5, 21, 30) - NOW).total_seconds())
    _kind, wait = classify(1, err("weekly limit ∙ resets Feb 30, 9am"), "", now=NOW)
    assert wait is None
    _kind, wait = classify(1, err("weekly limit ∙ resets Dec 1, 9am"), "", now=NOW)
    assert wait is None                                   # 那是明年＝超過一週，當成不知道


def test_reset_time_zone_in_brackets_is_used():
    pytest.importorskip("zoneinfo")
    from datetime import timezone
    from zoneinfo import ZoneInfo
    try:
        ZoneInfo("Asia/Taipei")
    except Exception:
        pytest.skip("這台沒有時區資料")
    now = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)          # 台北 14:00
    _kind, wait = classify(1, err("You've hit your limit · resets 3pm (Asia/Taipei)"), "", now=now)
    assert wait == pytest.approx(3600)
    _kind, wait = classify(1, err("You've hit your limit · resets 3pm (Nowhere/Atlantis)"), "",
                           now=datetime(2026, 12, 4, 14, 0))
    assert wait == pytest.approx(3600)                    # 不認得的時區＝當本機時間


# ── adapter：字一個都不改，只多種類 ──────────────────────────────────

class Done:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def adapter(runner, classify_errors=True):
    a = ClaudeCodeAdapter(runner=runner, which=lambda: "claude")
    a.classify_errors = classify_errors          # agent.deferred 開著時 set_adapter 設的
    return a


def test_errors_carry_kind_and_keep_the_words():
    out = json.dumps({"is_error": True, "result": "API Error: 529 overloaded"})
    with pytest.raises(LLMError) as e:
        adapter(lambda *a, **k: Done(1, out)).chat([])
    assert str(e.value) == "Claude Code 回了錯誤：API Error: 529 overloaded。是不是還沒登入？"
    assert e.value.kind == "overloaded" and e.value.retry_after is None

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("claude", 180)
    with pytest.raises(LLMError) as e:
        adapter(slow).chat([])
    assert str(e.value) == "Claude Code 超過 180 秒沒回。" and e.value.kind == "timeout"

    def broken(*a, **k):
        raise OSError("壞了")
    with pytest.raises(LLMError) as e:
        adapter(broken).chat([])
    assert str(e.value) == "叫不起 claude：壞了" and e.value.kind == "unknown"

    missing = ClaudeCodeAdapter(runner=lambda *a, **k: None, which=lambda: None)
    missing.classify_errors = True
    with pytest.raises(LLMError) as e:
        missing.chat([])
    assert e.value.kind == "unknown"


def test_off_errors_have_no_kind_like_before():
    """agent.deferred 關著：Claude Code 的錯誤照舊沒有種類（備援照舊當 unknown），字也一樣。"""
    out = json.dumps({"is_error": True, "result": "Claude AI usage limit reached"})
    with pytest.raises(LLMError) as e:
        adapter(lambda *a, **k: Done(1, out), classify_errors=False).chat([])
    assert str(e.value) == "Claude Code 回了錯誤：Claude AI usage limit reached。是不是還沒登入？"
    assert e.value.kind == "" and e.value.retry_after is None

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("claude", 180)
    with pytest.raises(LLMError) as e:
        adapter(slow, classify_errors=False).chat([])
    assert e.value.kind == "" and str(e.value) == "Claude Code 超過 180 秒沒回。"
    assert ClaudeCodeAdapter(which=lambda: "claude").classify_errors is False


@pytest.mark.parametrize("text,kind", [
    ("request id 14290 failed", "unknown"), ("trace 52901 broke", "unknown"), ("API Error: 529", "overloaded"),
    ("error (429)", "rate_limited"), ("API Error: 503 upstream", "server_error"), ("API Error: 5000", "unknown")])
def test_status_codes_need_a_boundary(text, kind):
    assert classify(1, err(text), "", now=NOW)[0] == kind


def test_internal_retries_only_when_set():
    seen = []

    def runner(*a, **k):
        seen.append(k)
        return Done(0, json.dumps({"result": "好"}))
    a = adapter(runner)
    a.chat([])
    assert "env" not in seen[-1]                          # 沒設＝跟以前一字不差
    a.internal_retries = 2
    a.chat([])
    assert seen[-1]["env"][RETRIES_ENV] == "2"


def test_set_adapter_sets_retries_on_router_members(make_bot):
    from synox.agent import _deferred_adapter
    bot = make_bot(["好"])
    inner = ClaudeCodeAdapter(runner=lambda *a, **k: None, which=lambda: "claude")
    router = SimpleNamespace(members=[SimpleNamespace(inner=inner), SimpleNamespace(inner=object())])
    assert claude_members(router) == [inner]
    _deferred_adapter(bot.app, router, {"trace": True})               # agent 區塊沒寫＝開，預設 2
    assert inner.internal_retries == 2 and inner.classify_errors is True
    other = ClaudeCodeAdapter(runner=lambda *a, **k: None, which=lambda: "claude")
    _deferred_adapter(bot.app, other, {"deferred": False})
    assert other.internal_retries is None and other.classify_errors is False
    _deferred_adapter(bot.app, other, {"trace": True, "deferred_claude_retries": 0})
    assert other.internal_retries == 0


# ── 400 不一律永久（§4）───────────────────────────────────────────────

def test_spend_limit_on_400_is_quota_and_retryable():
    assert kinds.http_kind(400, '{"error":{"message":"You have reached your spend limit"}}') == "quota_exhausted"
    assert aicall.retryable(LLMError("x", kind="quota_exhausted", retry_after=30)) == (True, 30)
    assert kinds.http_kind(400, '{"error":{"message":"invalid model"}}') == "bad_request"
    assert aicall.retryable(LLMError("請求被拒（400）：invalid model", kind="bad_request")) == (False, None)
    assert aicall.retryable(LLMError("請求被拒：spending limit reached", kind="bad_request"))[0] is True
    assert kinds.http_kind(400, "max_tokens must be greater than thinking.budget_tokens") == "bad_request"


@pytest.mark.parametrize("kind", ["auth_invalid", "permission", "context_too_long", "model_not_found", "unknown",
                                  "aborted", "trust", ""])
def test_lasting_kinds_are_never_queued(kind):
    assert aicall.retryable(LLMError("x", kind=kind))[0] is False


def test_disabled_key_is_never_queued_even_if_kind_says_retry():
    assert aicall.retryable(LLMError("這把 API key 已被管理員停用（403）", kind="rate_limited"))[0] is False
    assert aicall.retryable(LLMError("key_disabled", kind="overloaded"))[0] is False


def test_retry_after_is_carried_through_the_layers():
    from synox.llm.easy_llm import error_from

    class FakeEasy(Exception):
        def __init__(self, kind=None, status=None, body="", retry_after=None):
            super().__init__("x")
            self.kind, self.status, self.body, self.retry_after = kind, status, body, retry_after
    assert error_from(FakeEasy("rate_limited", 429, "", 30), "X").retry_after == 30
    e = error_from(FakeEasy(None, 429, "", 12), "X")
    assert e.retry_after == 12 and e.kind == "rate_limited"
    assert LLMError("x", retry_after=-1).retry_after is None and LLMError("x", retry_after="nan").retry_after is None

    def wrapped(wait):
        inner = LLMError("y", kind="rate_limited", retry_after=wait)
        outer = Exception("easy")
        outer.__cause__ = inner
        return outer
    assert soonest_retry([wrapped(50), wrapped(20), wrapped(None)]) == 20
    assert soonest_retry([wrapped(None)]) is None
