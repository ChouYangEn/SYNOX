"""
錯誤種類 → 一句中文（docs/adr/0046）。

ntu_easy_llm 0.6 的錯誤都帶 `.kind`（ErrorKind，字串值固定）：SYNOX 照種類說人話，不再靠狀態碼猜。
這裡只用字串，不 import ntu_easy_llm（沒裝它也能用；它的 ErrorKind 是 StrEnum，str() 就是這些值）。

    message_for("quota_exhausted", "OpenAI")        → 「OpenAI：額度用完了……」
    message_for("connection", "http://127.0.0.1:1234/v1")
"""

from __future__ import annotations

from typing import Optional

# 種類 → (短標籤, 下一步怎麼做)。{where} 換成來源的名字或網址。
HINTS = {
    "quota_exhausted": ("額度用完", "等額度重置，或到設定改用別的來源。"),
    "auth_invalid": ("金鑰不對或已失效", "到設定重新填金鑰（只在這台電腦的網頁填）。"),
    "rate_limited": ("請求太頻繁", "等一下再試。"),
    "permission": ("沒有權限", "這把金鑰不能用這個模型或功能。"),
    "overloaded": ("服務忙碌", "等一下再試。"),
    "context_too_long": ("對話太長", "超過模型收得下的長度：用 /ai_reset 清掉對話紀錄，或換 context 比較大的模型。"),
    "model_not_found": ("找不到模型", "檢查模型名稱（設定頁可以「列出模型」）。"),
    "tools_unsupported": ("不支援工具呼叫", "到設定把「工具呼叫」關掉（改用文字協定），或換一個模型。"),
    "bad_request": ("請求被拒", "模型名稱或參數不對。"),
    "timeout": ("等太久沒有回應", "模型可能還在載入或太忙；等一下再試，或把逾時調長。"),
    "connection": ("連不到 {where}", "檢查網址、網路，或伺服器有沒有開。"),
    "link_changed": ("API 連結已更換", "請向服務提供者拿新連結，在這台的終端機換掉。"),
    "trust": ("加密或金鑰核對失敗", "為了安全不會自動換來源；請檢查這個來源的設定。"),
    "server_error": ("伺服器出錯", "等一下再試。"),
    "bad_response": ("回的格式看不懂", "是不是網址填錯了？"),
    "unknown": ("出錯了", ""),
}


def label_of(kind) -> str:
    """種類的短標籤（「額度用完」…）；不認得＝「出錯了」。"""
    return HINTS.get(str(kind or "unknown"), HINTS["unknown"])[0].replace("{where}", "服務")


def message_for(kind, where: str, detail: str = "", status: Optional[int] = None, *,
                retry_after=None, codes: str = "") -> str:
    """一句給人看的錯誤：「<來源>：<標籤>（狀態碼）。<下一步>」＋（有的話）伺服器說的話（最多 160 字、壓成一行）。
    detail 不可以放金鑰；呼叫端只傳伺服器回的內文。

    retry_after：伺服器的 Retry-After（秒）；額度用完、太頻繁、忙碌（或狀態 429）時下一步改說「請等約 N 秒再試」。
    codes：拿來認錯誤碼的字（沒給＝detail）。認得 key_disabled（金鑰被管理員停用，403）、
    tokens_limit_exceeded／rate_limit_exceeded（每把金鑰的用量上限，429；例如 LLOP 0.4 的閘道）。"""
    key = str(kind or "unknown")
    found = (codes or detail or "").lower()
    code = f"（{int(status)}）" if status else ""
    if KEY_DISABLED in found:
        text = f"{where}：{KEY_DISABLED_TEXT}{code}。{KEY_DISABLED_HINT}"
    else:
        label, hint = HINTS.get(key, HINTS["unknown"])
        if "tokens_limit_exceeded" in found:
            label = "這把金鑰的 token 用量到上限"
        elif "rate_limit_exceeded" in found:
            label = HINTS["rate_limited"][0]
        wait = wait_text(retry_after)
        if wait and (key in WAIT_KINDS or status == 429):
            hint = f"請等{wait}再試" + ("，或到設定改用別的來源。" if key == "quota_exhausted" else "。")
        if "{where}" in label:
            text = label.format(where=where) + code + "。"
        else:
            text = f"{where}：{label}{code}。"
        if hint:
            text += hint
    snippet = " ".join((detail or "").split())[:160]
    return text + (f"\n伺服器說：{snippet}" if snippet else "")


# 金鑰被管理員停用（LLOP 0.4：403 key_disabled）。跟「金鑰打錯」不同：重填沒用，要找發金鑰的人。
KEY_DISABLED = "key_disabled"
KEY_DISABLED_TEXT = "這把 API key 已被管理員停用"
KEY_DISABLED_HINT = "請聯絡管理員（給你 key 的服務提供者）。"
# 有 Retry-After 時要說「等多久」的種類
WAIT_KINDS = ("rate_limited", "quota_exhausted", "overloaded")
_MAX_WAIT = 7 * 86400          # 超過一週的 Retry-After 當成沒給（不合理的值不照抄給人看）


# 沒有 Retry-After 時看的重置時間標頭（docs/adr/0065 §1）：Anthropic 的 anthropic-ratelimit-*-reset（RFC 3339 或 epoch 秒）
RESET_HEADERS = ("anthropic-ratelimit-unified-reset", "anthropic-ratelimit-requests-reset",
                 "anthropic-ratelimit-tokens-reset", "anthropic-ratelimit-input-tokens-reset",
                 "anthropic-ratelimit-output-tokens-reset")


def _header(headers, name: str):
    if headers is None or not hasattr(headers, "get"):
        return None
    value = headers.get(name)
    if value is None:
        value = headers.get(name.lower()) if name != name.lower() else headers.get(name.title())
    return value


def _until(value, now: float) -> Optional[float]:
    """標頭的「到什麼時候」→ 還有幾秒：數字（秒數；很大的當 epoch）、HTTP 日期（Retry-After 的另一種寫法）、RFC 3339。"""
    if value is None:
        return None
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        number = None
    if number is not None:
        return number - now if number > 1e9 else number
    from datetime import datetime
    from email.utils import parsedate_to_datetime
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        when = None
    if when is None:
        try:
            when = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if when.tzinfo is None:
        return None
    return when.timestamp() - now


def retry_after_of(error, now: Optional[float] = None) -> Optional[float]:
    """例外帶的「多久之後再試」秒數：ntu_easy_llm 的 `.retry_after` → `.headers` 的 Retry-After（秒數或 HTTP 日期）→
    Anthropic 的 anthropic-ratelimit-*-reset（取最晚的那個：哪一種用完了不知道，等最晚的才確定都回來）。
    沒有或不合理（負的、超過一週、NaN）＝None。"""
    import time
    now = time.time() if now is None else float(now)
    value = getattr(error, "retry_after", None)
    headers = getattr(error, "headers", None)
    if value is None:
        value = _header(headers, "Retry-After")
    seconds = None
    if value is not None:
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            seconds = _until(value, now)
    if seconds is None:
        resets = [_until(_header(headers, name), now) for name in RESET_HEADERS]
        resets = [r for r in resets if r is not None and 0 <= r <= _MAX_WAIT]
        seconds = max(resets) if resets else None
    if seconds is None:
        return None
    return seconds if 0 <= seconds <= _MAX_WAIT else None       # NaN 比較都是 False → None


def wait_text(seconds) -> str:
    """秒數 → 「約 N 秒」／「約 N 分鐘」／「約 N 小時」（無條件進位）；沒有或不合理＝""。"""
    try:
        s = float(seconds)
    except (TypeError, ValueError):
        return ""
    if not 0 <= s <= _MAX_WAIT:
        return ""
    whole = max(1, int(-(-s // 1)))
    if whole < 60:
        return f"約 {whole} 秒"
    if whole < 3600:
        return f"約 {-(-whole // 60)} 分鐘"
    return f"約 {-(-whole // 3600)} 小時"


# 額度用完的字樣。後面幾個是使用者自己設的花費上限（docs/adr/0053：Claude API 的組織／workspace 花費上限回 400 不是 429，
# 不能照「400＝請求寫錯」）【待實測：各 API 的實際內文】。不收單獨的 "budget"：「thinking.budget_tokens 太大」也是 400。
_QUOTA = ("insufficient_quota", "quota_exceeded", "key_exhausted", "exceeded your current quota", "credit balance",
          "spend limit", "spending limit", "usage limit", "budget limit", "budget exceeded", "exceeded your budget",
          "budget_exceeded")

# AI 延後工作（docs/adr/0053 §4）：暫時性、可以排起來等恢復的種類；NEVER＝照現在說、不排（金鑰、權限、對話太長…）。
# bad_request 不在兩邊：只有訊息裡有 _QUOTA 字樣（花費上限）才當額度用完（agent/aicall.retryable 判斷）。
RETRYABLE = ("rate_limited", "overloaded", "server_error", "connection", "timeout", "quota_exhausted")
NEVER = ("auth_invalid", "permission", "trust", "link_changed", "context_too_long", "model_not_found",
         "tools_unsupported", "bad_response", "unknown", "aborted")


def quota_words(text: str) -> bool:
    """這段字裡有額度用完／花費上限的字樣（小寫比對）。"""
    low = (text or "").lower()
    return any(m in low for m in _QUOTA)
_CONTEXT = ("context_length_exceeded", "maximum context length", "context size has been exceeded")
# 本地伺服器的溢位字樣（照 ntu_easy_llm 的 _LOCAL_CONTEXT；docs/adr/0055）：llama.cpp「exceeds the available context
# size」／exceed_context_size_error【推測】、LM Studio「… greater than the context length」「context length of only N」
# 【推測】。這幾個要**同時**有 exceed／greater than／maximum／only 其中之一才算（只有 "context" 一個字的 400 不是溢位）。
_CONTEXT_LOCAL = ("exceeds the available context size", "exceed_context_size_error", "greater than the context length",
                  "context length of only")
_CONTEXT_NEEDS = ("exceed", "greater than", "maximum", "only")
# 模型名稱打錯／伺服器上沒有：OpenAI 是 404＋model_not_found，相容伺服器常常是 400／404＋「model … not found／does not exist」
_MODEL = ("model_not_found", "no such model", "model not found", "does not exist", "not found")


def context_words(text: str) -> bool:
    """這段字是不是「提示超過模型一次能讀的長度」（小寫比對；規則見 _CONTEXT_LOCAL）。"""
    low = (text or "").lower()
    if any(m in low for m in _CONTEXT):
        return True
    return any(m in low for m in _CONTEXT_LOCAL) and any(w in low for w in _CONTEXT_NEEDS)


def http_kind(status: int, body: str = "") -> str:
    """HTTP 狀態碼＋內文 → 種類（SYNOX 自己打 HTTP 的 adapter 用，例如 llm/local.py；規則跟 ntu_easy_llm 0.6 的通用規則一致的子集）。"""
    low = (body or "").lower()
    status = int(status or 0)
    if 400 <= status < 500 and any(m in low for m in _QUOTA) or status == 402:
        return "quota_exhausted"
    if status == 401:
        return "auth_invalid"
    if status == 429:
        return "rate_limited"
    if status == 403:
        return "permission"
    if status in (408, 504, 524):
        return "timeout"
    if status == 413 or context_words(low):
        return "context_too_long"
    if status == 404 and "model" in low or status in (400, 404, 422) and "model" in low and \
            any(m in low for m in _MODEL):
        return "model_not_found"
    if status in (503, 529):
        return "overloaded"
    if 400 <= status < 500:
        return "bad_request"
    if status >= 500:
        return "server_error"
    return "unknown"


def kind_of(error) -> Optional[str]:
    """任何例外的種類字串（有 `.kind` 才有；沒有＝None）。"""
    value = getattr(error, "kind", None)
    if value is None or value == "":
        return None
    return str(value)
