"""
送給 AI 的請求怎麼省 token、省記憶體（docs/adr/0063）：純函式＋設定檢查，各 adapter 自己叫。不 import agent（invariant 2）。

    parse_prompt_cache(v)           llm.prompt_cache：auto（預設）｜on｜off
    prompt_cache_on(llm, where)     這個來源要不要開 Anthropic 的提示快取（auto＝Anthropic API 的來源才開）
    CACHE_BODY                      top-level 自動快取（舊版 ntu_easy_llm 也送得出去：經 extra_body）
    parse_keep_alive(v)             llm.keep_alive（Ollama 模型閒置多久才卸載）：auto（不送＝Ollama 的預設 5 分鐘或
                                    OLLAMA_KEEP_ALIVE）｜"30m"／"1h"／"0"／"-1"／秒數
    no_think(model, sampling, think) 本地的 Qwen3 系列要不要關思考（沿用 0019：模型名有 qwen3、llm.sampling 不是 off、
                                    llm.think 不是 true）
    NO_THINK_BODY                   OpenAI 相容伺服器（llama.cpp、vLLM、LM Studio）的關思考：chat_template_kwargs
    source_options(source, model, llm, options) -> (options, 加了哪些)
                                    kind=source 時替 ntu_easy_llm 的 profile 補上面幾個（使用者自己寫了的不蓋）
    rejected(err, keys)             伺服器是不是因為我們補的欄位回 400（是＝拿掉再送一次）

誰負責什麼（白話，細節在 ADR 0063）：
- 雲端的提示快取（Anthropic 要客戶端標記；OpenAI 自動）與本地伺服器的 KV 前綴重用，都只省「重算」的時間與錢，
  **不會讓 context 變短**；context 一輪一輪變長是 agent 自己要管的（對話輪數上限、工具結果上限、context 預算）。
- 快取接不接得上看「開頭是不是逐字相同」：agent.stable_prefix 讓系統提示＋工具說明＋對話紀錄多輪不變。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Sequence, Tuple

PROMPT_CACHE = ("auto", "on", "off")
CACHE_CONTROL = {"type": "ephemeral"}
CACHE_BODY = {"cache_control": CACHE_CONTROL}
ANTHROPIC_SOURCES = ("remote/api_key/anthropic",)
NO_THINK_BODY = {"chat_template_kwargs": {"enable_thinking": False}}
_KEEP_ALIVE = re.compile(r"^-?\d+(\.\d+)?(ms|s|m|h)?$")
OPENAI_LOCAL_SOURCES = ("local/lmstudio", "local/llamacpp", "local/vllm", "local/openai_compatible")


def parse_prompt_cache(value) -> str:
    """llm.prompt_cache：沒寫＝auto；寫錯丟 ValueError（一句中文）。"""
    if value is None or value == "":
        return "auto"
    if isinstance(value, bool):
        return "on" if value else "off"
    text = str(value).strip().lower()
    if text not in PROMPT_CACHE:
        raise ValueError("llm.prompt_cache 只能是 auto、on 或 off。")
    return text


def prompt_cache_on(llm: Optional[dict], where: str) -> bool:
    """where：kind（anthropic…）或 kind=source 的來源路徑。只有 Anthropic API 的來源會開（別家不認這個欄位）。"""
    if where not in ("anthropic",) + ANTHROPIC_SOURCES:
        return False
    try:
        mode = parse_prompt_cache((llm or {}).get("prompt_cache"))
    except ValueError:
        mode = "auto"
    return mode != "off"


def parse_keep_alive(value):
    """llm.keep_alive：auto（不送）｜時間字串（"30m"、"1h"、"0"＝回完就卸載、"-1"＝一直留著）｜整數秒。寫錯丟 ValueError。"""
    if value is None or value == "" or (isinstance(value, str) and value.strip().lower() == "auto"):
        return "auto"
    if isinstance(value, bool):
        raise ValueError("llm.keep_alive 要是 auto、時間（例如 \"5m\"、\"30m\"、\"0\"）或秒數。")
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().lower()
    if not _KEEP_ALIVE.match(text):
        raise ValueError("llm.keep_alive 要是 auto、時間（例如 \"5m\"、\"30m\"、\"0\"）或秒數。")
    return text


def keep_alive_value(value) -> Optional[Any]:
    """要送給 Ollama 的值；auto／寫錯＝None（不送）。"""
    try:
        parsed = parse_keep_alive(value)
    except ValueError:
        return None
    return None if parsed == "auto" else parsed


def no_think(model: str, sampling: str = "auto", think=None) -> bool:
    """本地的 Qwen3 系列（含 qwen3.5）要不要關思考：llm.think 明寫 true＝不關；llm.sampling＝off＝不管；
    sampling＝qwen3＝關；auto＝模型名有 qwen3 才關（跟 0019 的取樣參數同一個判斷）。"""
    if think is True or sampling == "off":
        return False
    return sampling == "qwen3" or "qwen3" in str(model or "").lower()


def source_options(source: str, model: str, llm: Optional[dict], options: Dict[str, Any]) -> Tuple[dict, list]:
    """kind=source：替 ntu_easy_llm 的 profile 補省 token 的設定。回 (新的 options, 補了哪些欄位的名字)。
    使用者在 source_options 自己寫了的一律不蓋（think、extra_body 裡同名的鍵、prompt_cache）。"""
    out = dict(options or {})
    added: list = []
    llm = llm or {}
    given = out.get("extra_body")
    extra = dict(given) if isinstance(given, dict) else ({} if given is None else None)   # 不是物件＝不碰
    if prompt_cache_on(llm, source) and extra is not None:
        if "prompt_cache" not in out:
            out["prompt_cache"] = True                 # ntu_easy_llm 有這個選項的版本：系統提示也標快取點
            added.append("prompt_cache")
        if "cache_control" not in extra:
            extra["cache_control"] = dict(CACHE_CONTROL)  # 舊版也有效：top-level 自動快取
            added.append("cache_control")
    if source.startswith("local/") and no_think(model, "auto", llm.get("think")):
        if source == "local/ollama":
            if "think" not in out:
                out["think"] = False
                added.append("think")
        elif source in OPENAI_LOCAL_SOURCES and extra is not None and "chat_template_kwargs" not in extra:
            extra["chat_template_kwargs"] = dict(NO_THINK_BODY["chat_template_kwargs"])
            added.append("chat_template_kwargs")
    if extra is not None and (extra or "extra_body" in out):
        out["extra_body"] = extra
    return out, added


def without(options: Dict[str, Any], added: Sequence[str]) -> dict:
    """把 source_options 補的欄位拿掉（伺服器不認得時用）。"""
    out = dict(options or {})
    extra = dict(out.get("extra_body") or {}) if isinstance(out.get("extra_body"), dict) else {}
    for key in added:
        out.pop(key, None) if key in ("prompt_cache", "think") else extra.pop(key, None)
    if extra:
        out["extra_body"] = extra
    else:
        out.pop("extra_body", None)
    return out


def rejected(err: BaseException, keys: Sequence[str]) -> bool:
    """伺服器回 400 而且內文提到我們補的欄位（cache_control、chat_template_kwargs、think…）。"""
    if not keys:
        return False
    kind = getattr(err, "kind", None)
    text = f"{getattr(err, 'detail_text', '') or ''} {err}".lower()
    if kind not in (None, "bad_request", "unknown") and "400" not in text:
        return False
    return any(k.lower() in text for k in keys)
