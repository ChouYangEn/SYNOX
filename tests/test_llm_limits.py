"""每把金鑰的用量上限與被停用的金鑰：SYNOX 顯示的那一句（例如 LLOP 0.4 的閘道）。

- 429（tokens_limit_exceeded／rate_limit_exceeded，帶 Retry-After）→ 說要等多久再試
- 403 key_disabled → 「這把 API key 已被管理員停用，請聯絡管理員」（不是「金鑰打錯」）

只在 SYNOX 自己的層（llm/kinds.py、easy_llm.error_from、base.http_error、model_list）；不連網、不 import llmop。
假的例外只模仿 ntu_easy_llm 錯誤的屬性（kind、status、body、retry_after、headers）。"""

import email.message
import io
import urllib.error

import pytest

from synox.llm import kinds
from synox.llm.base import LLMError, http_error
from synox.llm.easy_llm import error_from

pytestmark = pytest.mark.usefixtures("no_sockets")


class FakeEasyError(Exception):
    """長得像 ntu_easy_llm 的 LLMHTTPError／LLMError（只有屬性）。"""

    def __init__(self, message="", *, kind=None, status=None, body="", retry_after=None, headers=None):
        super().__init__(message)
        if kind is not None:
            self.kind = kind
        if status is not None:
            self.status = status
        self.body = body
        self.retry_after = retry_after
        if headers is not None:
            self.headers = headers


def test_wait_text_rounds_up_and_ignores_nonsense():
    assert kinds.wait_text(0.2) == "約 1 秒"
    assert kinds.wait_text(42) == "約 42 秒"
    assert kinds.wait_text(61) == "約 2 分鐘"
    assert kinds.wait_text(3600) == "約 1 小時"
    assert kinds.wait_text(3601) == "約 2 小時"
    for bad in (None, "", "soon", -1, float("nan"), float("inf"), 8 * 86400):
        assert kinds.wait_text(bad) == ""


def test_retry_after_from_attribute_or_header():
    assert kinds.retry_after_of(FakeEasyError(retry_after=12.0)) == 12.0
    assert kinds.retry_after_of(FakeEasyError(headers={"Retry-After": "30"})) == 30.0
    assert kinds.retry_after_of(FakeEasyError(headers={"retry-after": "7"})) == 7.0
    assert kinds.retry_after_of(FakeEasyError(headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"})) is None
    assert kinds.retry_after_of(FakeEasyError(retry_after=-3)) is None
    assert kinds.retry_after_of(Exception("plain")) is None


def test_retry_after_http_date_and_reset_headers():
    """Retry-After 的 HTTP 日期寫法、Anthropic 的 anthropic-ratelimit-*-reset（docs/adr/0059 §1）。"""
    from datetime import datetime, timezone
    now = datetime(2026, 10, 21, 7, 0, tzinfo=timezone.utc).timestamp()
    assert kinds.retry_after_of(FakeEasyError(headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
                                now=now) == 28 * 60
    reset = {"anthropic-ratelimit-requests-reset": "2026-10-21T07:00:30Z",
             "anthropic-ratelimit-tokens-reset": "2026-10-21T07:01:00Z"}
    assert kinds.retry_after_of(FakeEasyError(headers=reset), now=now) == 60      # 取最晚的
    assert kinds.retry_after_of(FakeEasyError(headers={"anthropic-ratelimit-unified-reset": str(int(now) + 3600)}),
                                now=now) == 3600                                  # epoch 秒
    assert kinds.retry_after_of(FakeEasyError(headers={"Retry-After": "5", **reset}), now=now) == 5   # Retry-After 優先
    assert kinds.retry_after_of(FakeEasyError(headers={"anthropic-ratelimit-tokens-reset": "not a time"}),
                                now=now) is None
    assert kinds.retry_after_of(FakeEasyError(headers={"anthropic-ratelimit-tokens-reset": "2026-10-20T07:00:00Z"}),
                                now=now) is None                                  # 已經過了


def test_rate_limit_429_says_how_long_to_wait():
    body = '{"error":{"code":"rate_limit_exceeded","message":"Too many requests per minute for this key; retry in 30 s."}}'
    err = error_from(FakeEasyError("llop HTTP 429", kind="rate_limited", status=429, body=body, retry_after=30), "LLOP")
    text = str(err)
    assert isinstance(err, LLMError) and err.kind == "rate_limited"          # 種類不變（備援照它判斷）
    assert text.startswith("LLOP：請求太頻繁（429）。請等約 30 秒再試。")


def test_tokens_limit_429_names_the_token_limit_and_wait():
    body = "tokens_limit_exceeded: Output tokens limit reached for this key."
    err = error_from(FakeEasyError(kind="rate_limited", status=429, body=body, retry_after=125), "LLOP")
    assert str(err).startswith("LLOP：這把金鑰的 token 用量到上限（429）。請等約 3 分鐘再試。")
    assert err.kind == "rate_limited"


def test_quota_with_wait_keeps_the_switch_hint():
    err = error_from(FakeEasyError(kind="quota_exhausted", status=429, body="", retry_after=10), "X")
    assert str(err) == "X：額度用完（429）。請等約 10 秒再試，或到設定改用別的來源。"


def test_429_without_retry_after_keeps_the_old_sentence():
    err = error_from(FakeEasyError(kind="rate_limited", status=429, body=""), "X")
    assert str(err) == "X：請求太頻繁（429）。等一下再試。"


def test_key_disabled_403_tells_to_contact_the_admin():
    body = "key_disabled: This API key is disabled."
    for kind in ("permission", "bad_request", "auth_invalid"):            # ntu_easy_llm 怎麼分類都一樣說
        err = error_from(FakeEasyError(kind=kind, status=403, body=body), "LLOP")
        assert str(err).startswith("LLOP：這把 API key 已被管理員停用（403）。請聯絡管理員（給你 key 的服務提供者）。")
        assert "重新填金鑰" not in str(err)
        assert err.kind == kind


def test_key_disabled_found_in_the_message_when_there_is_no_body():
    err = error_from(FakeEasyError("llop: key_disabled: This API key is disabled.", kind="bad_request"), "LLOP")
    assert "這把 API key 已被管理員停用" in str(err) and "請聯絡管理員" in str(err)


def test_old_easy_llm_without_kind_uses_http_error():
    err = error_from(FakeEasyError(status=429, body="", retry_after=5), "X")
    assert str(err).startswith("用量超過上限或太頻繁（429），請等約 5 秒再試。")
    err = error_from(FakeEasyError(status=403, body='{"error":{"code":"key_disabled"}}'), "X")
    assert str(err).startswith("這把 API key 已被管理員停用（403）。請聯絡管理員")
    assert http_error(429).startswith("用量超過上限或太頻繁（429），等一下再試或檢查額度。")   # 沒給秒數：照舊


def test_model_list_429_reads_retry_after_header():
    from synox.llm import model_list
    headers = email.message.Message()
    headers["Retry-After"] = "90"

    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", headers,
                                     io.BytesIO(b'{"error":{"code":"rate_limit_exceeded"}}'))

    with pytest.raises(LLMError) as e:
        model_list.openai_style("https://api.example.test/abc/v1", "sk-test", opener=opener, where="LLOP")
    assert "請等約 2 分鐘再試" in str(e.value) and e.value.kind == "rate_limited"


def test_real_ntu_easy_llm_http_error_if_installed():
    agent = pytest.importorskip("ntu_easy_llm.agent")
    e = agent.LLMHTTPError(429, '{"error":{"code":"tokens_limit_exceeded","message":"limit"}}', "llop",
                           headers={"Retry-After": "20"})
    text = str(error_from(e, "LLOP"))
    assert "token 用量到上限" in text and "約 20 秒" in text
    e = agent.LLMHTTPError(403, '{"error":{"code":"key_disabled","message":"This API key is disabled."}}', "llop")
    assert "已被管理員停用" in str(error_from(e, "LLOP"))
