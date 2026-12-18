"""
本地模型（docs/adr/0007）：SYNOX 內建的 platform ability，不是另裝的套件（沒有登入要包）。

    {"kind": "local", "server": "ollama", "base_url": "http://127.0.0.1:11434", "model": "qwen3.5:9b",
     "context_size": 8192, "timeout": 450, "max_total_timeout": 1800, "tools": true, "max_tokens": 1024}

- server：ollama（預設，原生 /api/chat）｜vllm｜lmstudio｜other（後三種走 OpenAI 相容的 /v1/chat/completions）。
- keep_alive（docs/adr/0063）：只有 ollama 送；auto／沒寫＝不送（Ollama 的預設 5 分鐘或 OLLAMA_KEEP_ALIVE），
  "0"＝回完就卸載（最省記憶體、下一句要重新載入），"30m"／"-1"＝留著（回得快、一直佔記憶體）。
  關思考：ollama 送 think=false（llm.think=true 才不送）；其他三種遇到 Qwen3 系列（llm.sampling 的判斷）送
  chat_template_kwargs.enable_thinking=false，伺服器回 400 不認得就拿掉再送。
- context_size：ollama 用 options.num_ctx 帶過去；0（沒填）＝SYNOX 照這台的記憶體自己選 8192～16384（docs/adr/0055，
  num_ctx()）；其他三種客戶端設不了，忽略（probe 會說明），一次能讀多長改用唯讀偵測（detect_context()）。
- timeout：**無進展逾時**（秒；0＝自動 450）。每一次 socket 讀取最多等這麼久——第一個字出來之前也算（CPU 上長提示要很久），
  只要模型還在吐字就不砍。max_total_timeout：很寬的總上限（預設 1800 秒），在兩次讀取之間檢查（最多再多等一個無進展逾時）。
- 只用標準函式庫（urllib）、不走系統 proxy；`opener(request, timeout) -> response` 可以換掉（測試用假的，不開 port、不連網）。
- probe()／inspect() **唯讀**：ollama 只打 GET /api/tags、POST /api/show（只讀模型的中繼資料，不載入模型），
  其他打 GET /v1/models；絕不送 chat／generate。
- smoke_test()（網頁「測一下」的第二步）：模型**已經載入**才真的送一句很短的話（max_tokens 64、無進展 60 秒、總共 120 秒），
  回成功與否、花幾秒、回了什麼。不會自己載入模型：沒載入（或看不出來）就不送，說怎麼載入（LM Studio 開了 JIT
  的話，送 chat 會偷偷載入；Ollama 的 num_ctx 跟載入時不同會重新載入——所以 Ollama 照 /api/ps 的 context 送）。
- 截斷：回報的 prompt token ≥ context 的 97%＝「很可能被截斷」（Ollama 超過 num_ctx 是靜默截掉前面），
  寫 logging.warning、放進 Reply.warnings 與 adapter.last_warning（網頁設定頁、doctor 看得到），不靜默。
- 取樣參數（docs/adr/0019）：`sampling`＝auto（預設：模型名有 qwen3 才送 Qwen3 不思考模式的建議值）｜qwen3｜off，
  `options`＝自己蓋過的 Ollama options（num_ctx／num_predict／stop 由 SYNOX 管，不收）。sampling 的建議值**只有
  server=ollama 會送**；vLLM／LM Studio／其他只送 `options` 裡自己寫的 OPENAI_SAMPLING 那幾個（temperature、top_p…），
  沒寫＝伺服器／模型預設。
- api_key：伺服器有開驗證（LM Studio「Require Authentication」、vLLM `--api-key`）才填，送 `Authorization: Bearer`；
  可以寫 `vault:名稱`／`env:變數`（factory.resolve_secret）。
- LM Studio：唯讀的 `GET /api/v0/models` 那一筆給 context、`type`（vlm＝看得到圖，vision auto 用它）、`state`（載入了沒）。
- 思考段（`reasoning_content`）不給人看；思考把 max_tokens 用光、還沒開始回答時，提醒講明是思考用光的。
- 看圖（docs/adr/0021）：訊息轉換集中在 `ollama_message`（原生 /api/chat 的 `images`：純 base64）與 `openai_message`
  （content parts 的 `image_url`，一律 data URI——Ollama 的 /v1 收到 http 網址回 400）。`vision`＝auto（預設：ollama 唯讀查
  一次 /api/show 的 capabilities 有沒有 vision；其他伺服器查不到＝不支援）｜on｜off；只在有圖的那一輪才查（check_vision）。
  不支援卻收到圖＝LLMError（不偷偷丟掉圖）。
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import logging
import math
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Dict, List, Optional, Sequence

from synox.llm.kinds import http_kind
from synox.llm.base import (ASSISTANT, TOOL, USER, ChatAdapter, LLMError, Message, Reply, ToolCall, ToolSpec, has_images,
                            http_error, no_vision)

SERVERS = ("ollama", "vllm", "lmstudio", "other")
SERVER_LABELS = {"ollama": "Ollama", "vllm": "vLLM", "lmstudio": "LM Studio", "other": "OpenAI 相容伺服器"}
DEFAULT_URLS = {"ollama": "http://127.0.0.1:11434", "vllm": "http://127.0.0.1:8000",
                "lmstudio": "http://127.0.0.1:1234", "other": "http://127.0.0.1:8000"}
DEFAULT_TIMEOUT = 450.0               # 90 秒的 5 倍（擁有者 2026-11-13）；是「無進展」逾時，不是總時限
DEFAULT_MAX_TOTAL = 1800.0
MAX_SECONDS = 86400.0
CONTEXT_MIN, CONTEXT_MAX = 512, 1048576
TRUNCATION_RATIO = 0.97
OLLAMA_DEFAULT_CTX = 4096             # Ollama 沒設 num_ctx／OLLAMA_CONTEXT_LENGTH 時的預設（測試紀錄 /api/ps 看到的）
CHARS_PER_TOKEN = 2.5                 # 估 token 用；中文偏保守（實際 1 個中文字常常 ≥ 1 token）
PROBE_TIMEOUT = 15.0
SMOKE_PROMPT = "請只回一個字：好"
SMOKE_MAX_TOKENS = 64
SMOKE_TIMEOUT, SMOKE_TOTAL = 60.0, 120.0
LOADED_CONTEXT_TTL = 30.0             # 伺服器實際載入的 context 最多記這麼久（重新載入之後很快就看得到新的值）

DEFAULTS = {"server": "ollama", "base_url": "", "model": "", "context_size": 0, "timeout": 0,
            "max_total_timeout": DEFAULT_MAX_TOTAL, "tools": True}
# Qwen3 模型卡的「不思考模式」建議（temperature 0.7、top_p 0.8、top_k 20、min_p 0；不要 greedy，會無限重複）
QWEN3_NO_THINK = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0}
SAMPLINGS = ("auto", "qwen3", "off")
RESERVED_OPTIONS = ("num_ctx", "num_predict", "stop")      # SYNOX 自己管（context_size、max_tokens、停止詞）
# OpenAI 相容伺服器（vLLM／LM Studio／其他）：llm.options 裡只有這幾個會放進請求本體（自己寫了才送，沒寫＝伺服器預設）
OPENAI_SAMPLING = ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "frequency_penalty",
                   "repeat_penalty", "seed")
MAX_OPTIONS = 20
_OPTION_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

Opener = Callable[[urllib.request.Request, float], object]

_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # 本地伺服器不走系統 proxy


def default_opener(request: urllib.request.Request, timeout: float):
    return _DIRECT.open(request, timeout=timeout)


# ── 設定檢查（config.py、精靈、網頁共用）────────────────────────────────

def _number(value, name: str, *, allow_zero: bool = True) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"llm.{name} 要是秒數（數字）。")
    value = float(value)
    if value < 0 or (value == 0 and not allow_zero) or value > MAX_SECONDS:
        raise ValueError(f"llm.{name} 要在 {'0' if allow_zero else '1'}～{int(MAX_SECONDS)} 秒之間。")
    return int(value) if value.is_integer() else value


def parse_context(value) -> int:
    """context_size：整數；0＝自動（Ollama 由 SYNOX 照記憶體選，docs/adr/0055）；其他要在 512～1048576。字串的數字也收（表單送來的）。"""
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if value in (None, ""):
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"llm.context_size 要是整數（0＝自動，或 {CONTEXT_MIN}～{CONTEXT_MAX}）。")
    if value != 0 and not CONTEXT_MIN <= value <= CONTEXT_MAX:
        raise ValueError(f"llm.context_size 要是 0（自動）或 {CONTEXT_MIN}～{CONTEXT_MAX}。")
    return value


def validate(llm: dict) -> dict:
    """kind=local 的 llm 那一塊 → 補好預設、檢查過的一份；不合丟 ValueError（一句中文）。"""
    out = {**DEFAULTS, **{k: v for k, v in (llm or {}).items()}}
    out["kind"] = "local"
    server = str(out.get("server") or "ollama").strip().lower()
    if server not in SERVERS:
        raise ValueError(f"llm.server 只能是 {'、'.join(SERVERS)}（現在是 {out.get('server')!r}）。")
    out["server"] = server
    base = str(out.get("base_url") or "").strip() or DEFAULT_URLS[server]
    if not base.startswith(("http://", "https://")):
        raise ValueError("llm.base_url 要以 http:// 或 https:// 開頭（例如 http://127.0.0.1:11434）。")
    out["base_url"] = base
    if not isinstance(out.get("model"), str):
        raise ValueError("llm.model 要是文字（模型名稱，例如 qwen3.5:9b）。")
    out["model"] = out["model"].strip()
    out["context_size"] = parse_context(out.get("context_size"))
    out["timeout"] = _number(out.get("timeout", 0), "timeout")
    out["max_total_timeout"] = _number(out.get("max_total_timeout", DEFAULT_MAX_TOTAL), "max_total_timeout",
                                       allow_zero=False)
    if out["timeout"] and out["max_total_timeout"] < out["timeout"]:
        raise ValueError("llm.max_total_timeout（總上限）不能比 llm.timeout（無進展逾時）小。")
    if not isinstance(out.get("tools"), bool):
        raise ValueError("llm.tools 只能是 true 或 false（false＝走文字協定）。")
    out["sampling"] = parse_sampling(out.get("sampling"))
    out["options"] = parse_options(out.get("options"))
    if not isinstance(out.get("api_key", ""), str):
        raise ValueError('llm.api_key 要是文字（伺服器有開驗證才要填；可以寫 "vault:名稱" 或 "env:環境變數"）。')
    out["api_key"] = (out.get("api_key") or "").strip()
    if "keep_alive" in out:                           # docs/adr/0063：沒寫＝不出現（不送，照 Ollama 的預設）
        from synox.llm.efficiency import parse_keep_alive
        out["keep_alive"] = parse_keep_alive(out["keep_alive"])
    return out


def parse_sampling(value) -> str:
    """llm.sampling：auto（模型名有 qwen3 才送建議值）｜qwen3｜off。"""
    if value in (None, ""):
        return "auto"
    mode = str(value).strip().lower()
    if mode not in SAMPLINGS:
        raise ValueError(f"llm.sampling 只能是 {'、'.join(SAMPLINGS)}（現在是 {value!r}）。")
    return mode


def parse_options(value) -> dict:
    """llm.options：自己蓋過的 Ollama options（數字、布林、短字串）；num_ctx／num_predict／stop 不收（用 context_size、
    max_tokens，停止詞 SYNOX 自己送）。"""
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError('llm.options 要是物件，例如 {"temperature": 0.6}。')
    if len(value) > MAX_OPTIONS:
        raise ValueError(f"llm.options 最多 {MAX_OPTIONS} 個。")
    out = {}
    for key, v in value.items():
        if not isinstance(key, str) or not _OPTION_KEY.match(key):
            raise ValueError(f"llm.options 的名字只能是小寫英數字與 _（{key!r}）。")
        if key in RESERVED_OPTIONS:
            raise ValueError(f"llm.options 不能設 {key}（num_ctx 用 llm.context_size、num_predict 用 llm.max_tokens；"
                             "停止詞 SYNOX 自己送）。")
        if not (isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 100)):
            raise ValueError(f"llm.options.{key} 只能是數字、true／false 或短字串。")
        out[key] = v
    return out


def sampling_options(model: str, sampling: str = "auto") -> dict:
    """要送的取樣參數：qwen3＝Qwen3 不思考模式的建議值；auto＝模型名有 qwen3 才送；off＝不送（伺服器／Modelfile 預設）。"""
    if sampling == "qwen3" or (sampling == "auto" and "qwen3" in (model or "").lower()):
        return dict(QWEN3_NO_THINK)
    return {}


# ── 網址 ──────────────────────────────────────────────────────────────

_PRIVATE_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")


def host_kind(base_url: str) -> str:
    """loopback｜private｜public｜unknown（主機名不是 IP 又看不出來；不查 DNS）。"""
    host = (urllib.parse.urlsplit(base_url or "").hostname or "").strip().lower()
    if not host:
        return "unknown"
    if host == "localhost" or host.endswith(".localhost"):
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith(_PRIVATE_SUFFIXES):
            return "private"
        return "unknown"
    if ip.is_loopback:
        return "loopback"
    if ip.is_private or ip.is_link_local:
        return "private"
    return "public"


def is_local_url(base_url: str) -> bool:
    return host_kind(base_url) in ("loopback", "private")


def url_warning(base_url: str) -> str:
    """不是本機／私網位址時的一句提醒（""＝沒事）。不擋：使用者可能真的有自己的主機。"""
    kind = host_kind(base_url)
    if kind == "public":
        return (f"⚠️ {base_url} 是公網位址：對話內容會經網路送到那台機器。本地模型通常是 127.0.0.1 或家裡網路的 192.168.x.x；"
                "確定是你自己的主機再用，最好走 https。")
    if kind == "unknown":
        return f"⚠️ 看不出 {base_url} 是不是這台或家裡網路的電腦（SYNOX 不查 DNS）；確定是你自己的主機再用。"
    return ""


def root_url(base_url: str) -> str:
    """去掉結尾的 / 與 /v1（使用者常貼 http://127.0.0.1:11434/v1）。"""
    base = (base_url or "").strip().rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3].rstrip("/")
    return base


def estimate_tokens(chars: int) -> int:
    return int(math.ceil(max(0, chars) / CHARS_PER_TOKEN))


# ── 訊息轉換（圖片也在這兩個函式，docs/adr/0021）──────────────────────────

def ollama_message(m: Message) -> dict:
    item = {"role": m.role, "content": m.content or ""}
    if m.images:                                      # 原生 /api/chat：images 是純 base64（不含 data: 前綴）
        item["images"] = [p.b64() for p in m.images]
    if m.role == ASSISTANT and m.tool_calls:
        item["tool_calls"] = [{"function": {"name": c.name, "arguments": dict(c.args or {})}} for c in m.tool_calls]
    if m.role == TOOL and m.name:
        item["tool_name"] = m.name
    return item


def openai_message(m: Message) -> dict:
    item = {"role": m.role, "content": m.content or ""}
    if m.images:                                      # content parts；圖一律 data URI（http 網址在 Ollama 會 400）
        item["content"] = [{"type": "text", "text": m.content or ""}] + \
            [{"type": "image_url", "image_url": {"url": p.data_uri()}} for p in m.images]
    if m.role == ASSISTANT and m.tool_calls:
        item["tool_calls"] = [{"id": c.id or f"call_{i}", "type": "function",
                               "function": {"name": c.name, "arguments": json.dumps(c.args or {}, ensure_ascii=False)}}
                              for i, c in enumerate(m.tool_calls)]
    if m.role == TOOL:
        item["tool_call_id"] = m.tool_call_id or ""
    return item


def tool_schema(t: ToolSpec) -> dict:
    return {"type": "function", "function": {"name": t.name, "description": t.description,
                                             "parameters": t.parameters or {"type": "object", "properties": {}}}}


def _args(raw) -> tuple:
    """(dict, 合不合法)：Ollama 給物件、OpenAI 給 JSON 字串；壞掉的回 {}（第 4 關會把缺的欄位告訴 AI）。"""
    if isinstance(raw, dict):
        return raw, True
    if raw in (None, ""):
        return {}, True
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}, False
    return (value, True) if isinstance(value, dict) else ({}, False)


def _timeout_like(e: BaseException) -> bool:
    if isinstance(e, (socket.timeout, TimeoutError)):
        return True
    reason = getattr(e, "reason", None)
    return isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason or e).lower()


class LocalAdapter(ChatAdapter):
    kind = "local"
    supports_stop = True              # ollama：options.stop；其他：body.stop（docs/adr/0010）

    def __init__(self, model: str = "", *, server: str = "ollama", base_url: str = "", context_size: int = 0,
                 timeout: float = 0, max_total_timeout: float = DEFAULT_MAX_TOTAL, tools: bool = True,
                 max_tokens: int = 1024, opener: Optional[Opener] = None, clock: Optional[Callable[[], float]] = None,
                 sampling: str = "auto", options: Optional[dict] = None, vision: str = "auto", api_key: str = "",
                 auto_context: bool = True, ram: Optional[Callable[[], tuple]] = None, keep_alive=None,
                 think=None):
        if server not in SERVERS:
            raise LLMError(f"不認得的本地模型伺服器 {server}（只能是 {'、'.join(SERVERS)}）。")
        self.server = server
        self.model = (model or "").strip()
        self.base_url = (base_url or "").strip() or DEFAULT_URLS[server]
        self.root = root_url(self.base_url)
        self.context_size = int(context_size or 0)
        self.timeout = float(timeout or 0) or DEFAULT_TIMEOUT
        self.max_total = max(float(max_total_timeout or DEFAULT_MAX_TOTAL), self.timeout)
        self.supports_tools = bool(tools)
        self.max_tokens = int(max_tokens or 1024)
        self.sampling = sampling if sampling in SAMPLINGS else "auto"
        self.options = dict(options or {})                # Ollama：整包 options；其他：只送 OPENAI_SAMPLING 那幾個
        self.api_key = (api_key or "").strip()             # 伺服器有開驗證（LM Studio「Require Authentication」、vLLM --api-key）
        self._open = opener or default_opener
        self._clock = clock or time.monotonic
        self.server_ctx: Optional[int] = None        # 從伺服器讀到的 context（Ollama /api/ps、vLLM max_model_len）
        self._guess_ctx: Optional[int] = None        # 讀不到時的猜值（LM Studio 模型沒載入＝4096，其他＝8192；docs/adr/0055）
        self._ask_ctx = True                          # False＝不另外問伺服器 context（smoke_test 的一次性測試）
        # Ollama 沒填 context_size：SYNOX 照這台的記憶體自己選 num_ctx（docs/adr/0055、0007）。auto_context=False＝不選
        #（smoke_test、只拿來問 context 的偵測器）；ram：(可用, 總共) 的量法，測試傳假的
        self.auto_context = bool(auto_context)
        self._ram = ram
        self._auto_ctx: Optional[int] = None          # 選好的值（0＝決定不送，照 Ollama 的預設）
        self._auto_at: Optional[float] = None         # 上次試著選的時間（連不上就 30 秒後再試）
        self._ctx_asked_at: Optional[float] = None   # Ollama 上次問 /api/ps 的時間（問不到時 30 秒後再問）
        self._loaded_at: Optional[float] = None      # loaded_context() 上次問伺服器的時間
        self._think = think is not True              # 送 think=false；伺服器不認得就拿掉再試一次（llm.think=true＝不送）
        # docs/adr/0063：Ollama 的 keep_alive（llm.keep_alive；auto＝不送，照 Ollama 的預設 5 分鐘／OLLAMA_KEEP_ALIVE）；
        # OpenAI 相容伺服器上的 Qwen3 系列關思考（chat_template_kwargs；伺服器不認得就拿掉再試一次）
        from synox.llm import efficiency
        self.keep_alive = efficiency.keep_alive_value(keep_alive)
        self._no_think_kwargs = efficiency.no_think(self.model, self.sampling, think)
        self.last_warning = ""
        self.vision = vision if vision in ("auto", "on", "off") else "auto"
        self.supports_vision = self.vision == "on"
        self._vision_looked = self.vision != "auto"
        self.name = f"本地模型 {SERVER_LABELS[server]}（{self.model or '未指定模型'}）"
        warn = url_warning(self.base_url)
        if warn:
            logging.warning("[LLM] local base_url: %s", warn)

    # ── HTTP ─────────────────────────────────────────────────────────

    def _request(self, path: str, payload=None, method: str = "GET") -> urllib.request.Request:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json, text/event-stream, application/x-ndjson"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return urllib.request.Request(self.root + path, data=data, headers=headers, method=method)

    def _where(self) -> str:
        return f"{SERVER_LABELS[self.server]}（{self.root}）"

    def _no_progress(self) -> LLMError:
        err = LLMError(f"本地模型超過 {int(self.timeout)} 秒沒有任何進展（無進展逾時：連第一個字都還沒出來，或吐到一半停住）。"
                       f"CPU 上大模型、長提示可能要更久：調大 llm.timeout，或換小一點的模型、調小 context_size。",
                       kind="timeout")
        err.no_progress = True
        return err

    def _too_long(self) -> LLMError:
        return LLMError(f"本地模型一直有在回，但超過總上限 {int(self.max_total)} 秒，已中止（總上限 llm.max_total_timeout）。"
                        "要等更久就把它調大。")

    def _open_or_raise(self, request, timeout: float):
        try:
            resp = self._open(request, timeout)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")
            except Exception:
                pass
            raise _HTTPProblem(e.code, body)
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            if _timeout_like(e):
                raise self._no_progress()
            raise LLMError(f"連不到本地模型伺服器 {self._where()}："
                           + ("Ollama 有沒有開？（工作列有沒有 Ollama 圖示，或終端機跑 `ollama serve`）"
                              if self.server == "ollama" else "伺服器有沒有開、網址和連接埠對不對？"),
                           kind="connection")          # 種類給備援（llm.waterfall，docs/adr/0046）看
        status = int(getattr(resp, "status", 200) or 200)
        if status >= 400:
            body = ""
            try:
                body = resp.read().decode("utf-8", "replace")
            except Exception:
                pass
            _close(resp)
            raise _HTTPProblem(status, body)
        return resp

    def _lines(self, resp, start: float):
        """一行一行讀（NDJSON 或 SSE）。每次讀取最多等 self.timeout（socket 逾時）；總時間超過 max_total 就中止。"""
        try:
            while True:
                try:
                    line = resp.readline()
                except (socket.timeout, TimeoutError):
                    raise self._no_progress()
                except (OSError, http.client.HTTPException) as e:
                    if _timeout_like(e):
                        raise self._no_progress()
                    raise LLMError(f"本地模型的回應中途斷了：{type(e).__name__}。")
                if not line:
                    return
                if self._clock() - start > self.max_total:
                    raise self._too_long()
                yield line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line)
        finally:
            _close(resp)

    def _get_json(self, path: str, payload=None, method: str = "GET"):
        resp = self._open_or_raise(self._request(path, payload, method), min(self.timeout, PROBE_TIMEOUT))
        try:
            return json.loads(resp.read().decode("utf-8", "replace") or "null")
        except ValueError:
            raise LLMError(f"{self._where()} 回的格式看不懂（網址是不是填錯了？）。")
        finally:
            _close(resp)

    def _http_text(self, p: "_HTTPProblem") -> str:
        body = p.body or ""
        try:
            detail = str((json.loads(body) or {}).get("error") or body)
        except (ValueError, AttributeError):
            detail = body
        low = detail.lower()
        if p.status == 404 and ("not found" in low or "model" in low) or "try pulling" in low:
            if self.server == "ollama":
                return f"模型 {self.model} 不在這台 Ollama 上：先在終端機跑 `ollama pull {self.model}`，或改填已經下載的模型名稱。"
            return f"伺服器上沒有模型 {self.model}（或網址不對）：{' '.join(detail.split())[:160]}"
        if "context" in low and any(w in low for w in ("overflow", "exceed", "greater than", "too long", "too many")):
            return ("提示比模型現在的 context 還長：把 context 調大（LM Studio：用更大的 Context Length 重新載入模型），"
                    f"或少裝幾個工具。\n伺服器說：{' '.join(detail.split())[:200]}")
        if "memory" in low and ("more" in low or "insufficient" in low or "not enough" in low):
            return ("記憶體不夠載入這個模型（或這個 context）：把 context_size 調小、換小一點的模型，或關掉其他吃記憶體的程式。"
                    f"\n伺服器說：{' '.join(detail.split())[:200]}")
        return http_error(p.status, detail)

    # ── chat ─────────────────────────────────────────────────────────

    def num_ctx(self) -> int:
        """Ollama 每次請求帶的 num_ctx（docs/adr/0055）：llm.context_size 有填就是它；沒填＝SYNOX 自己選一次
        （唯讀 inspect＋這台的記憶體，local_advice.auto_ollama_ctx：8192～16384、只選「建議」等級），選好之後每次都送、
        預算也用同一個值。連不上或模型不在＝這次不送（30 秒後再試）；記憶體不夠＝不送（照 Ollama 的預設）。
        不是 Ollama＝0（context 是伺服器決定的）。不丟例外。"""
        if self.server != "ollama":
            return 0
        if self.context_size:
            return self.context_size
        if not self.auto_context or not self.model:
            return 0
        if self._auto_ctx is not None:
            return self._auto_ctx
        now = self._clock()
        if self._auto_at is not None and now - self._auto_at < LOADED_CONTEXT_TTL:
            return 0
        self._auto_at = now
        from synox.llm import local_advice
        try:
            report = self.inspect()
        except Exception:
            return 0
        if not (report.get("reachable") and report.get("model_found")):
            return 0
        try:
            ram = self._ram() if self._ram is not None else local_advice.system_ram()
        except Exception:
            ram = (None, None)
        chosen = local_advice.auto_ollama_ctx(report, ram=ram, max_tokens=self.max_tokens)
        self._auto_ctx = int(chosen or 0)
        logging.info("[LLM] local: no context length set; %s", f"sending num_ctx={self._auto_ctx}" if self._auto_ctx
                     else "not enough free memory for 8192, leaving the Ollama default")
        return self._auto_ctx

    def effective_context(self) -> tuple:
        """(context 長度或 0, 怎麼知道的)。"""
        if self.server == "ollama" and self.context_size:
            return self.context_size, "llm.context_size"
        if self.server == "ollama" and self._auto_ctx:
            return self._auto_ctx, "SYNOX 自動選的長度"
        if self.server_ctx:
            return self.server_ctx, "伺服器回報"
        if self.server == "ollama":
            return OLLAMA_DEFAULT_CTX, f"沒設 context_size，假設 Ollama 預設 {OLLAMA_DEFAULT_CTX}"
        return 0, "不知道"

    supports_max_tokens = True        # chat(max_tokens=) 可以這一次放大回覆上限（agent 自動接續用）

    def server_context(self) -> int:
        """給 agent 的 context 預算用（docs/adr/0055：一定回一個數字，問不到就是保守的猜值）。
        Ollama：llm.context_size 有設就是它（每次請求都帶 num_ctx）；沒設＝唯讀問 /api/ps（模型還沒載入就 30 秒後再問），
        還是不知道＝Ollama 的預設 4096。LM Studio／vLLM／其他：context 是伺服器決定的，SYNOX 送不過去，所以先照
        loaded_context()（實際載入的），問不到退回 llm.context_size，再不行用猜值（LM Studio 沒載入 4096、其他 8192）。
        不送 chat、不載入模型、不丟例外。"""
        if self.server != "ollama":
            from synox.llm.context_window import GUESS_UNKNOWN
            return self.loaded_context() or self.context_size or self._guess_ctx or GUESS_UNKNOWN
        chosen = self.num_ctx()
        if chosen:
            return chosen
        self._learn_context()
        return self.server_ctx or OLLAMA_DEFAULT_CTX

    def loaded_context(self) -> Optional[int]:
        """伺服器**現在實際**用的 context：LM Studio 載入時設的（loaded_context_length，不是模型最多多長）、vLLM 的
        max_model_len、llama.cpp 的 /props。Ollama＝None（context 是 SYNOX 每次請求帶 num_ctx 決定的）。唯讀，最多每 30 秒
        問一次；模型沒載入或問不到＝None（猜值另外記著，server_context() 用）。"""
        if self.server == "ollama":
            return None
        now = self._clock()
        if self._loaded_at is not None and now - self._loaded_at < LOADED_CONTEXT_TTL:
            return self.server_ctx
        self._loaded_at = now
        found, guess = self.detect_context()
        self.server_ctx = found
        self._guess_ctx = guess
        return found

    def detect_context(self) -> tuple:
        """(確切值或 None, 猜值或 None)：伺服器**現在**用多長（docs/adr/0055 的偵測順序）。唯讀、不載入模型、不丟例外、
        不快取（快取在呼叫的人：loaded_context()、context_window.ContextWindow）。
        - LM Studio：/api/v1/models 的 loaded_instances[].config.context_length，退回 /api/v0/models 的
          loaded_context_length（state＝loaded）；**不用** max_context_length。列得到但沒載入＝猜 4096。
        - vLLM：/v1/models 的 max_model_len。
        - Ollama：llm.context_size 有設就是它（SYNOX 送的 num_ctx）；否則 /api/ps 的 context_length（執行中）；
          都沒有＝猜 Ollama 的預設 4096。
        - 其他（llama.cpp 等）：/v1/models 的 max_model_len，再試 /props 的 default_generation_settings.n_ctx【推測】。"""
        from synox.llm.context_window import GUESS_LMSTUDIO_UNLOADED, GUESS_UNKNOWN
        try:
            if self.server == "ollama":
                chosen = self.num_ctx()
                if chosen:
                    return chosen, None
                return self._ollama_running_ctx(), OLLAMA_DEFAULT_CTX
            if self.server == "lmstudio":
                entry = self._lmstudio_entry() if self.model else None
                if entry is None:
                    return None, GUESS_UNKNOWN
                if entry.get("state", "loaded") == "loaded" and entry.get("loaded_context_length"):
                    return int(entry["loaded_context_length"]), None
                return None, GUESS_LMSTUDIO_UNLOADED if entry.get("state") == "not-loaded" else GUESS_UNKNOWN
            found = None
            try:
                found = self._openai_max_len()
            except Exception:
                found = None
            if not found and self.server == "other":
                found = self._props_ctx()
            return (int(found), None) if found else (None, GUESS_UNKNOWN)
        except Exception:
            return None, OLLAMA_DEFAULT_CTX if self.server == "ollama" else GUESS_UNKNOWN

    def _ollama_running_ctx(self) -> Optional[int]:
        """Ollama /api/ps 裡這個模型執行中的 context_length；沒在跑或問不到＝None。"""
        try:
            for m in (self._get_json("/api/ps") or {}).get("models") or []:
                if _same_model(m.get("name") or m.get("model") or "", self.model) and m.get("context_length"):
                    return int(m["context_length"])
        except Exception:
            return None
        return None

    def _props_ctx(self) -> Optional[int]:
        """llama.cpp 的 GET /props：default_generation_settings.n_ctx（較新的版本也可能在最上層 n_ctx）【推測：照公開文件；
        開 --parallel N 時可能是每個槽位的長度，待實測】。問不到＝None。"""
        try:
            data = self._get_json("/props") or {}
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        settings = data.get("default_generation_settings") or {}
        value = (settings.get("n_ctx") if isinstance(settings, dict) else None) or data.get("n_ctx")
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return None
        return value

    def chat(self, messages: Sequence[Message], tools: Sequence[ToolSpec] = (), *, stop: Sequence[str] = (),
             max_tokens: Optional[int] = None) -> Reply:
        limit = int(max_tokens or 0) or self.max_tokens
        if not self.model:
            raise LLMError("還沒填本地模型的名稱（例如 qwen3.5:9b；Ollama 的話是 `ollama list` 看得到的名字）。")
        if has_images(messages) and not self.check_vision():
            raise no_vision(self.name)
        native = bool(tools) and self.supports_tools
        warnings: List[str] = []
        sent_chars = sum(len(m.content or "") for m in messages) + \
            (len(json.dumps([tool_schema(t) for t in tools], ensure_ascii=False)) if native else 0)
        stop = [s for s in (stop or ()) if isinstance(s, str) and s]
        try:
            if self.server == "ollama":
                reply = self._chat_ollama(messages, tools if native else (), warnings, stop, limit)
            else:
                reply = self._chat_openai(messages, tools if native else (), warnings, stop, limit)
        except _HTTPProblem as p:
            raise LLMError(self._http_text(p), kind=http_kind(p.status, p.body))
        from synox.llm.textproto import strip_think
        reply.text = strip_think(reply.text)[0]          # 思考段不給人看（think=false 不一定每個模型都照做）
        self._learn_context()
        ctx, how = self.effective_context()
        used = int(reply.usage.get("input", 0) or 0)
        if ctx and used >= ctx * TRUNCATION_RATIO:
            warnings.append(f"提示用了 {used} tokens，已到 context {ctx}（{how}）的 {int(TRUNCATION_RATIO * 100)}% 以上，"
                            "很可能被截斷（Ollama 會靜默丟掉最前面、也就是系統提示）：把 llm.context_size 調大。")
        elif ctx and estimate_tokens(sent_chars) >= ctx:
            warnings.append(f"送出的提示估計約 {estimate_tokens(sent_chars)} tokens（估算），超過 context {ctx}（{how}），"
                            "可能被截斷（伺服器回報的數字可能沒算快取的部分）：把 llm.context_size 調大。")
        for w in warnings:
            logging.warning("[LLM] local: %s", w)
        if warnings:
            self.last_warning = warnings[0]
        reply.warnings = warnings
        return reply

    def _chat_ollama(self, messages, tools, warnings, stop=(), limit: int = 0) -> Reply:
        limit = limit or self.max_tokens
        body = {"model": self.model, "messages": [ollama_message(m) for m in messages], "stream": True,
                "options": {"num_predict": limit}}
        body["options"].update(sampling_options(self.model, self.sampling))      # Qwen3 不思考模式（docs/adr/0019）
        body["options"].update({k: v for k, v in self.options.items() if k not in RESERVED_OPTIONS})
        chosen = self.num_ctx()                      # 有填照填的；沒填 SYNOX 自己選（docs/adr/0055）
        if chosen:
            body["options"]["num_ctx"] = chosen
        if stop:
            body["options"]["stop"] = list(stop)
        if self._think:
            body["think"] = False                    # 關掉推理輸出（CPU 上太慢；測試紀錄）
        if self.keep_alive is not None:
            body["keep_alive"] = self.keep_alive     # 模型閒置多久才從記憶體卸載（docs/adr/0063）
        if tools:
            body["tools"] = [tool_schema(t) for t in tools]
        start = self._clock()
        try:
            resp = self._open_or_raise(self._request("/api/chat", body, "POST"), self.timeout)
        except _HTTPProblem as p:
            if self._think and p.status == 400 and "think" in (p.body or "").lower():
                self._think = False                  # 舊版 Ollama／不支援的模型：拿掉 think 再試一次
                return self._chat_ollama(messages, tools, warnings, stop, limit)
            raise
        finish = ""
        text: List[str] = []
        calls: List[ToolCall] = []
        usage: Dict[str, int] = {}
        done = False
        for line in self._lines(resp, start):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                raise LLMError(f"{self._where()} 回的格式看不懂（網址是不是填錯了？）。")
            if not isinstance(obj, dict):
                continue
            if obj.get("error"):
                raise LLMError(self._http_text(_HTTPProblem(500, json.dumps({"error": obj["error"]}))))
            msg = obj.get("message") or {}
            if msg.get("content"):
                text.append(str(msg["content"]))
            for tc in msg.get("tool_calls") or []:
                fn = (tc or {}).get("function") or {}
                args, ok = _args(fn.get("arguments"))
                if not ok:
                    warnings.append(f"工具 {fn.get('name')} 的參數不是合法的 JSON（當成沒有參數）。")
                calls.append(ToolCall(name=str(fn.get("name") or ""), args=args,
                                      id=str(tc.get("id") or f"local-{len(calls)}")))
            if obj.get("done"):
                usage = {"input": int(obj.get("prompt_eval_count") or 0), "output": int(obj.get("eval_count") or 0)}
                if obj.get("done_reason") == "length":
                    finish = "length"
                    warnings.append(f"回覆到了 max_tokens（{limit}）被切掉。")
                done = True
                break
        if not done:
            raise LLMError("本地模型的回應中途斷了（沒有收到結束訊號）。")
        return Reply(text="".join(text), tool_calls=[c for c in calls if c.name], usage=usage, finish=finish)

    def _chat_openai(self, messages, tools, warnings, stop=(), limit: int = 0) -> Reply:
        limit = limit or self.max_tokens
        body = {"model": self.model, "messages": [openai_message(m) for m in messages], "stream": True,
                "stream_options": {"include_usage": True}, "max_tokens": limit}
        if stop:
            body["stop"] = list(stop)[:4]           # OpenAI 相容的伺服器多半最多收 4 個
        if tools:
            body["tools"] = [tool_schema(t) for t in tools]
        for key in OPENAI_SAMPLING:                     # 自己在 llm.options 寫了才送（沒寫＝伺服器／模型預設）
            if key in self.options:
                body[key] = self.options[key]
        if self._no_think_kwargs:                      # Qwen3 系列：關思考（docs/adr/0063；llama.cpp／vLLM 的模板參數）
            from synox.llm.efficiency import NO_THINK_BODY
            body.update({k: dict(v) for k, v in NO_THINK_BODY.items()})
        start = self._clock()
        try:
            resp = self._open_or_raise(self._request("/v1/chat/completions", body, "POST"), self.timeout)
        except _HTTPProblem as p:
            if self._no_think_kwargs and p.status == 400 and "chat_template_kwargs" in (p.body or "").lower():
                self._no_think_kwargs = False          # 伺服器不認得：拿掉再試一次，之後都不送
                logging.warning("[LLM] local: %s rejected chat_template_kwargs; sending again without it", self._where())
                return self._chat_openai(messages, tools, warnings, stop, limit)
            raise
        reasoned = False
        cut = ""
        text: List[str] = []
        parts: Dict[int, dict] = {}
        usage: Dict[str, int] = {}
        finished = False
        for line in self._lines(resp, start):
            line = line.strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("{"):                  # 不是 SSE（錯誤時有些伺服器直接回 JSON）
                data = line
            elif line.startswith("data:"):
                data = line[5:].strip()
            else:
                continue
            if data == "[DONE]":
                finished = True
                break
            try:
                obj = json.loads(data)
            except ValueError:
                raise LLMError(f"{self._where()} 回的格式看不懂（網址是不是填錯了？）。")
            if not isinstance(obj, dict):
                continue
            if obj.get("error"):
                err = obj["error"]
                detail = err.get("message") if isinstance(err, dict) else err
                raise LLMError(self._http_text(_HTTPProblem(500, json.dumps({"error": str(detail)}))))
            if isinstance(obj.get("usage"), dict):
                u = obj["usage"]
                usage = {"input": int(u.get("prompt_tokens") or 0), "output": int(u.get("completion_tokens") or 0)}
            for choice in obj.get("choices") or []:
                delta = choice.get("delta") or choice.get("message") or {}
                if delta.get("content"):
                    text.append(str(delta["content"]))
                if delta.get("reasoning_content") or delta.get("reasoning"):
                    reasoned = True                     # 思考段：不給人看，只記得有（max_tokens 被它用光時要講清楚）
                for tc in delta.get("tool_calls") or []:
                    index = tc.get("index")
                    index = index if isinstance(index, int) else len(parts)
                    slot = parts.setdefault(index, {"id": "", "name": "", "args": ""})
                    if tc.get("id"):
                        slot["id"] = str(tc["id"])
                    fn = tc.get("function") or {}
                    name = fn.get("name")
                    if name and name != slot["name"]:
                        slot["name"] = name if not slot["name"] else slot["name"] + name
                    arg = fn.get("arguments")
                    if isinstance(arg, dict):
                        slot["args"] = json.dumps(arg, ensure_ascii=False)
                    elif arg:
                        slot["args"] += str(arg)
                if choice.get("finish_reason"):
                    finished = True
                    if choice["finish_reason"] == "length":
                        if reasoned and not "".join(text).strip():
                            cut = "thinking"
                            warnings.append(f"模型的思考用光了 max_tokens（{limit}），還沒開始回答：把 llm.max_tokens "
                                            "調大（會思考的模型建議 4096 以上），或在伺服器那邊關掉這個模型的思考。")
                        else:
                            cut = "length"
                            warnings.append(f"回覆到了 max_tokens（{limit}）被切掉。")
        if not finished:
            raise LLMError("本地模型的回應中途斷了（沒有收到結束訊號）。")
        calls = []
        for index in sorted(parts):
            slot = parts[index]
            if not slot["name"]:
                continue
            args, ok = _args(slot["args"])
            if not ok:
                warnings.append(f"工具 {slot['name']} 的參數不是合法的 JSON（當成沒有參數）。")
            calls.append(ToolCall(name=slot["name"], args=args, id=slot["id"] or f"local-{index}"))
        return Reply(text="".join(text), tool_calls=calls, usage=usage, finish=cut)

    def _learn_context(self) -> None:
        """伺服器實際用的 context（只讀）：Ollama 沒設 context_size 時看 /api/ps——問到了就記住；模型還沒載入（agent 在
        送第一句之前就會問）問不到就 30 秒後再問，不再「問一次就放棄」（docs/adr/0055）。vLLM／其他看 loaded_context()。"""
        if self.server != "ollama":
            self.loaded_context()                      # 有快取（30 秒）；重新載入之後會跟著換
            return
        if not self._ask_ctx or self.server_ctx or self.context_size or self._auto_ctx:
            return
        now = self._clock()
        if self._ctx_asked_at is not None and now - self._ctx_asked_at < LOADED_CONTEXT_TTL:
            return
        self._ctx_asked_at = now
        found = self._ollama_running_ctx()
        if found:
            self.server_ctx = found

    def _openai_max_len(self) -> Optional[int]:
        for m in (self._get_json("/v1/models") or {}).get("data") or []:
            if m.get("id") == self.model and m.get("max_model_len"):
                return int(m["max_model_len"])
        if self.server == "lmstudio":                 # 只算「現在載入的」；沒載入＝不知道（JIT 會用 LM Studio 的預設）
            m = self._lmstudio_entry()
            if m and m.get("state", "loaded") == "loaded" and m.get("loaded_context_length"):
                return int(m["loaded_context_length"])
        return None

    def _lmstudio_entry(self) -> Optional[dict]:
        """LM Studio 裡這個模型那一筆，統一成 /api/v0/models 的樣子（type：llm｜vlm、state：loaded｜not-loaded、
        max_context_length＝模型本身最多多長、loaded_context_length＝**現在載入時設的**長度）。先問 0.4 起的
        GET /api/v1/models，沒有再退回 /api/v0/models。唯讀、不載入模型；問不到＝None。"""
        try:
            for m in (self._get_json("/api/v1/models") or {}).get("models") or []:
                if isinstance(m, dict) and m.get("key") == self.model:
                    return _lmstudio_v1_entry(m)
        except (LLMError, _HTTPProblem):
            pass
        try:
            for m in (self._get_json("/api/v0/models") or {}).get("data") or []:
                if isinstance(m, dict) and m.get("id") == self.model:
                    return m
        except (LLMError, _HTTPProblem):
            return None
        return None

    # ── 唯讀的探測 ─────────────────────────────────────────────────────

    def check_vision(self) -> bool:
        """收不收得下圖（docs/adr/0021）：on／off 照設定；auto＝ollama 唯讀問一次 /api/show（只讀中繼資料，不載入模型）的
        capabilities 有沒有 vision，記住答案；其他伺服器查不到＝不支援。問不到（連不上）＝這次當不支援，下次再問。"""
        if self._vision_looked:
            return self.supports_vision
        if self.server == "lmstudio" and self.model:      # LM Studio：/api/v0/models 的 type＝vlm 就是看得到圖
            entry = self._lmstudio_entry()
            if entry is None:
                return False                              # 問不到：這次當不支援，下次再問
            self._vision_looked = True
            self.supports_vision = entry.get("type") == "vlm"
            return self.supports_vision
        if self.server != "ollama" or not self.model:
            self._vision_looked = True
            self.supports_vision = False
            return False
        try:
            show = self._get_json("/api/show", {"model": self.model}, "POST") or {}
        except (LLMError, _HTTPProblem) as e:
            logging.warning("[LLM] local: could not read model capabilities: %s", type(e).__name__)
            return False
        self._vision_looked = True
        self.supports_vision = "vision" in (show.get("capabilities") or [])
        return self.supports_vision

    def inspect(self) -> dict:
        """唯讀：模型在不在、最大 context、設定合不合理。不送 chat／generate，不載入模型。"""
        out = {"server": self.server, "base_url": self.root, "model": self.model, "reachable": False,
               "model_found": None, "models": [], "model_size": 0, "max_context": None,
               "loaded_context": None, "loaded": None,
               "context_size": self.context_size, "capabilities": [], "model_info": {}, "problems": [],
               "problem_kinds": [], "notes": []}
        warn = url_warning(self.base_url)
        if warn:
            out["notes"].append(warn)
        if not self.model:
            out["problems"].append("還沒填模型名稱。")
        try:
            if self.server == "ollama":
                self._inspect_ollama(out)
            else:
                self._inspect_openai(out)
        except _HTTPProblem as p:
            _problem(out, self._http_text(p), http_kind(p.status, p.body))
        except LLMError as e:
            _problem(out, str(e), str(getattr(e, "kind", "") or ""))
        _problem(out, None)
        return out

    def _inspect_ollama(self, out: dict) -> None:
        tags = self._get_json("/api/tags") or {}
        out["reachable"] = True
        models = tags.get("models") or []
        out["models"] = [{"name": m.get("name") or m.get("model") or "", "size": int(m.get("size") or 0),
                          "parameter_size": (m.get("details") or {}).get("parameter_size", ""),
                          "quantization": (m.get("details") or {}).get("quantization_level", "")} for m in models]
        if not self.model:
            return
        found = next((m for m in models if _same_model(m.get("name") or m.get("model") or "", self.model)), None)
        out["model_found"] = found is not None
        if found is None:
            names = "、".join(m["name"] for m in out["models"][:8]) or "（一個都沒有）"
            _problem(out, f"模型 {self.model} 不在這台 Ollama 上：先在終端機跑 `ollama pull {self.model}`"
                          f"（已下載的：{names}）。", "model_not_found")
            return
        out["model_size"] = int(found.get("size") or 0)
        try:
            show = self._get_json("/api/show", {"model": found.get("name") or self.model}, "POST") or {}
        except (LLMError, _HTTPProblem):
            show = {}
        info = show.get("model_info") or {}
        out["model_info"] = {k: v for k, v in info.items() if not isinstance(v, list) or len(v) <= 512}
        out["capabilities"] = list(show.get("capabilities") or [])
        arch = info.get("general.architecture") or ""
        max_ctx = info.get(f"{arch}.context_length") or (found.get("details") or {}).get("context_length")
        out["max_context"] = int(max_ctx) if max_ctx else None
        self._judge(out)
        caps = out["capabilities"]
        if self.supports_tools and caps and "tools" not in caps:
            out["problems"].append("這個模型沒有原生工具呼叫（Ollama capabilities 沒有 tools）：把 llm.tools 設成 false（走文字協定）。")
        if caps and self.vision == "auto":               # 唯讀的 /api/show 已經問過了：順便記住看圖能力
            self._vision_looked = True
            self.supports_vision = "vision" in caps
        if "vision" in caps:
            out["notes"].append("這個模型看得懂圖（vision）：" + (
                "llm.vision＝off，SYNOX 不會把圖送給它。" if self.vision == "off" else
                "私訊傳的照片會直接給它看（llm.vision）。"))
        elif self.vision == "on":
            out["notes"].append("llm.vision＝on，但 Ollama 的 capabilities 沒有 vision：這個模型多半看不懂圖。")

    def _inspect_openai(self, out: dict) -> None:
        data = self._get_json("/v1/models") or {}
        out["reachable"] = True
        models = data.get("data") or []
        out["models"] = [{"name": m.get("id") or "", "size": 0} for m in models]
        if self.context_size and self.server != "lmstudio":
            out["notes"].append(f"context_size={self.context_size} 對 {SERVER_LABELS[self.server]} 沒辦法由 SYNOX 設定，會被忽略："
                                + ("在 vLLM 啟動參數設 --max-model-len。" if self.server == "vllm" else
                                   "在 LM Studio 載入模型時設 Context Length。" if self.server == "lmstudio" else
                                   "在伺服器那邊設。"))
        if not self.model:
            return
        found = next((m for m in models if m.get("id") == self.model), None)
        out["model_found"] = found is not None
        if found is None:
            names = "、".join(m["name"] for m in out["models"][:8]) or "（一個都沒有）"
            _problem(out, f"伺服器上沒有模型 {self.model}（有的：{names}）。", "model_not_found")
            return
        if self.server == "lmstudio":                 # 「模型最多多長」跟「現在載入成多長」是兩件事，分開回報
            self._inspect_lmstudio(out)
            return
        try:
            out["max_context"] = self._openai_max_len()
        except (LLMError, _HTTPProblem):
            out["max_context"] = None
        if out["max_context"]:
            self.server_ctx = out["max_context"]
            out["loaded_context"] = out["max_context"]    # vLLM：max_model_len 就是現在實際用的長度
            out["notes"].append(f"伺服器的 context 上限：{out['max_context']}。")
        else:
            out["notes"].append("伺服器沒有回報 context 上限：SYNOX 只能用回報的 token 數事後提醒截斷。")

    def _inspect_lmstudio(self, out: dict) -> None:
        """LM Studio 多給的中繼資料（唯讀）：載入了沒、看不看得到圖、會不會用工具。"""
        entry = self._lmstudio_entry()
        if not entry:
            out["notes"].append("LM Studio 沒有回報這個模型的 context：SYNOX 只能用回報的 token 數事後提醒截斷。")
            return
        caps = [c for c in entry.get("capabilities") or [] if isinstance(c, str)]
        if entry.get("type") == "vlm":
            caps.append("vision")
        out["capabilities"] = caps
        out["model_size"] = int(entry.get("size_bytes") or 0)       # 只有 /api/v1 有；估記憶體用
        max_ctx = entry.get("max_context_length")
        out["max_context"] = int(max_ctx) if max_ctx else None
        state = entry.get("state")
        out["loaded"] = (state == "loaded") if state else None
        loaded_ctx = entry.get("loaded_context_length") if state == "loaded" else None
        out["loaded_context"] = int(loaded_ctx) if loaded_ctx else None
        if out["loaded_context"]:
            self.server_ctx = out["loaded_context"]
            out["notes"].append(f"LM Studio 現在用 context {out['loaded_context']} 載入這個模型"
                                + (f"（模型本身最多 {out['max_context']}）" if out["max_context"] else "") + "。")
            if self.context_size and self.context_size != out["loaded_context"]:
                out["notes"].append(f"設定的 context_size {self.context_size} 跟 LM Studio 現在載入的 {out['loaded_context']} "
                                    f"不一樣：實際用的是 {out['loaded_context']}。要換，按「用 {self.context_size} 重新載入」。")
        elif out["max_context"]:
            out["notes"].append(f"這個模型最多 {out['max_context']}。")
        if state and state != "loaded":
            out["notes"].append("這個模型現在沒有載入：第一次對話時 LM Studio 會先載入（要開 JIT），會多等一下；"
                                "也可以先按「載入這個模型」，或在 LM Studio 裡載入。")
        if self.vision == "auto":
            self._vision_looked = True
            self.supports_vision = "vision" in caps
        if "vision" in caps:
            out["notes"].append("這個模型看得懂圖（vision）：" + (
                "llm.vision＝off，SYNOX 不會把圖送給它。" if self.vision == "off" else "傳給 SYNOX 的照片會直接給它看。"))
        if self.supports_tools and entry.get("capabilities") is not None and "tool_use" not in caps:
            out["notes"].append("LM Studio 沒標這個模型會用工具（tool_use）：工具呼叫不順的話，把 llm.tools 設成 false（走文字協定）。")

    def _judge(self, out: dict) -> None:
        max_ctx, ctx = out.get("max_context"), self.context_size
        if ctx and max_ctx and ctx > max_ctx:
            out["problems"].append(f"context_size={ctx} 比模型的上限 {max_ctx} 還大：調到 {max_ctx} 以下。")
        if not ctx:
            out["notes"].append("沒設 context_size：SYNOX 會照這台的記憶體自己選一個長度（8192～16384，只選估計吃得消的）"
                                "每次送給 Ollama；記憶體連 8192 都不夠時才用 Ollama 的預設"
                                f"（通常 {OLLAMA_DEFAULT_CTX}，提示太長時 Ollama 會靜默截掉最前面）。")
        elif ctx < 8192:
            out["notes"].append(f"context_size={ctx} 偏小：工具一多、對話一長就可能被截斷。")

    def probe(self) -> Optional[str]:
        """唯讀（不載入模型）：None＝模型在、設定合理；否則第一個問題（它的錯誤種類放在 probe_kind，例如伺服器沒開＝
        connection；不知道＝""）。細節看 inspect()。"""
        self.probe_kind, self.probe_retry_after, self.probe_empty = "", None, False
        report = self.inspect()
        if not report["problems"]:
            return None
        self.probe_kind = (report.get("problem_kinds") or [""])[0] or ""
        return report["problems"][0]

    def smoke_test(self, report: Optional[dict] = None) -> dict:
        """「測一下」的第二步：模型已經載入才真的送一句很短的話。report：剛剛 inspect() 的結果（沒給就自己讀）。
        回 {"sent", "ok", "message", "seconds", "reply", "context"}；context＝模型現在實際用的長度（知道的話）。
        不會自己載入模型：沒載入或看不出來就不送（sent＝False），說怎麼載入。"""
        report = report if report is not None else self.inspect()
        out = {"sent": False, "ok": False, "message": "", "seconds": None, "reply": "", "context": None}
        if report.get("problems"):
            out["message"] = "上面的問題先解決，才會真的送一句話給模型試。"
            return out
        not_loaded = (f"模型 {self.model} 還沒載入，所以沒有真的送話給它試。先按「載入這個模型」（或在 "
                      f"{SERVER_LABELS[self.server]} 裡載入），再按一次「測一下」。測一下不會自己載入模型（怕突然吃掉大量記憶體）。")
        ctx = 0
        if self.server == "lmstudio":
            if report.get("loaded") is not True:
                out["message"] = not_loaded if report.get("loaded") is False else \
                    "看不出 LM Studio 有沒有載入這個模型，為了不意外載入，沒有送話給它試。在 LM Studio 確認已經載入再試一次。"
                return out
            out["context"] = report.get("loaded_context")
        elif self.server == "ollama":
            try:
                running = (self._get_json("/api/ps") or {}).get("models") or []
            except (LLMError, _HTTPProblem):
                out["message"] = "讀不到 Ollama 現在載入了哪些模型，為了不意外載入，沒有送話給它試。"
                return out
            found = next((m for m in running if _same_model(m.get("name") or m.get("model") or "", self.model)), None)
            if found is None:
                out["message"] = not_loaded
                return out
            ctx = int(found.get("context_length") or 0) or self.context_size   # 照載入時的 num_ctx 送，才不會重新載入
            out["context"] = ctx or None
        else:
            out["context"] = report.get("loaded_context") or report.get("max_context")
        tester = LocalAdapter(self.model, server=self.server, base_url=self.base_url, context_size=ctx,
                              timeout=SMOKE_TIMEOUT, max_total_timeout=SMOKE_TOTAL, tools=False,
                              max_tokens=SMOKE_MAX_TOKENS, opener=self._open, clock=self._clock, sampling=self.sampling,
                              options=self.options, vision="off", api_key=self.api_key, auto_context=False)
        tester._ask_ctx = False                     # 只測接不接得通：不要另外再問 context
        tester._loaded_at = tester._clock()
        out["sent"] = True
        start = self._clock()
        try:
            reply = tester.chat([Message(USER, SMOKE_PROMPT)])
        except LLMError as e:
            out["seconds"] = round(self._clock() - start, 1)
            if getattr(e, "no_progress", False):
                out["message"] = (f"❌ 送了一句話給模型，{int(SMOKE_TIMEOUT)} 秒內一個字都沒回（測一下只等這麼久）：電腦可能太忙、"
                                  f"模型正在處理別的請求，或還在載入。等一下再試；真正對話時會等到 {int(self.timeout)} 秒。")
            else:
                out["message"] = f"❌ 送了一句話給模型，但失敗了：{e}"
            return out
        secs = round(self._clock() - start, 1)
        out["seconds"] = secs
        text = " ".join((reply.text or "").split())
        out["reply"] = text[:80]
        out["ok"] = True
        if text:
            out["message"] = f"✅ 模型有回話（{secs} 秒）：「{out['reply']}」"
        elif reply.finish in ("thinking", "length"):
            out["message"] = (f"✅ 模型有回應（{secs} 秒），但這次只給 {SMOKE_MAX_TOKENS} 個字的額度，它還在想就用完了、沒回出字。"
                              "接得通；真正對話時額度大很多。")
        else:
            out["message"] = f"⚠️ 模型有回應（{secs} 秒），但回了空白：接得通，只是沒說話。換個模型或再試一次。"
        return out

    def advice(self, *, prompt_chars: Optional[int] = None, ram=None) -> dict:
        """context 建議（synox/llm/local_advice.py）：唯讀探測＋這台的記憶體。連不上就退回靜態表。"""
        from synox.llm import local_advice
        report = self.inspect() if self.model or self.server == "ollama" else None
        return local_advice.from_report(report, prompt_chars=prompt_chars, max_tokens=self.max_tokens,
                                        server=self.server, ram=ram)


def report_lines(report: dict) -> List[str]:
    """inspect() 的結果 → doctor／文字精靈印的幾行。"""
    lines = []
    if report.get("reachable"):
        found = report.get("model_found")
        size = report.get("model_size") or 0
        head = f"模型 {report.get('model') or '（沒填）'}：" + ("✅ 在" if found else "❌ 不在" if found is False else "—")
        if size:
            head += f"（權重約 {size / 1e9:.1f} GB）"
        if report.get("max_context"):
            head += f"；模型最大 context {report['max_context']}"
        head += f"；設定的 context_size {report.get('context_size') or '0（自動）'}"
        lines.append(head)
    lines += [f"❌ {p}" for p in report.get("problems") or []]
    lines += [f"ℹ️ {n}" for n in report.get("notes") or []]
    return lines


def _lmstudio_v1_entry(m: dict) -> dict:
    """LM Studio /api/v1/models 的一筆 → /api/v0/models 的樣子（inspect、看圖判斷共用）。"""
    caps = m.get("capabilities") or {}
    inst = [i for i in m.get("loaded_instances") or [] if isinstance(i, dict)]
    ctx = next((int((i.get("config") or {}).get("context_length") or 0) for i in inst), 0) or None
    return {"id": m.get("key"), "type": "vlm" if caps.get("vision") else "llm",
            "state": "loaded" if inst else "not-loaded", "max_context_length": m.get("max_context_length"),
            "loaded_context_length": ctx, "size_bytes": m.get("size_bytes"),
            "capabilities": ["tool_use"] if caps.get("trained_for_tool_use") else []}


def _same_model(name: str, wanted: str) -> bool:
    name, wanted = (name or "").strip(), (wanted or "").strip()
    return bool(wanted) and (name == wanted or name == wanted + ":latest" or name + ":latest" == wanted)


def _close(resp) -> None:
    try:
        resp.close()
    except Exception:
        pass


def _problem(out: dict, text: Optional[str], kind: str = "") -> None:
    """inspect() 記一條問題與它的錯誤種類（problem_kinds 跟 problems 一一對應；直接 append 進 problems 的補 ""）。
    text=None＝只補齊。"""
    kinds_ = out.setdefault("problem_kinds", [])
    kinds_ += [""] * (len(out["problems"]) - len(kinds_))
    if text is not None:
        out["problems"].append(text)
        kinds_.append(kind or "")


class _HTTPProblem(Exception):
    def __init__(self, status: int, body: str = ""):
        super().__init__(f"HTTP {status}")
        self.status = int(status)
        self.body = body or ""
