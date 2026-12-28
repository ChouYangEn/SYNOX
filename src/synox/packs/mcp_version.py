"""
MCP 協定的兩代（ADR 0072）：新版（2026-07-28 起，每個請求在 `_meta` 自帶版本，沒有 initialize／session／ping，
伺服器一定有 `server/discover`）與舊版（2025-11-25 以前，先 initialize 握手）。

這支檔案只放「跟版本有關、兩邊都會用到」的小工具：版本清單、`_meta` 的鍵、錯誤碼、怎麼從對方的清單挑版本、
新版 Streamable HTTP 要鏡射到標頭的值怎麼編碼。**只用標準函式庫、不 import synox 的其他模組**，
所以 SYNOX 當 MCP 伺服器的那一側也直接拿（`hub/mcp_server.py` 的版本清單、`_meta` 鍵、錯誤碼都從這裡來；`synox_sdk --mcp` 要共用也可以）。

規格（一手來源）：
- https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning
- https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio（Backward Compatibility）
- https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http（Request Metadata、Backward Compatibility）
- https://modelcontextprotocol.io/specification/2026-07-28/server/discover
"""

from __future__ import annotations

import base64
import copy
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

# 我們會講的新版（新的在前；挑版本時照這個順序）
MODERN_VERSIONS: Tuple[str, ...] = ("2026-07-28",)
# 舊版握手時我們提出的版本（照舊，不因為這次相容而改）
LEGACY_REQUEST = "2025-06-18"
# 認得的舊版（對方的清單裡只有這些＝退回 initialize 握手）
LEGACY_VERSIONS: Tuple[str, ...] = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
META_CLIENT_CAPS = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"
PROTOCOL_META_KEYS = (META_VERSION, META_CLIENT_INFO, META_CLIENT_CAPS)

# 新版規格保留給自己的錯誤碼（-32020～-32099）裡，目前定義的三個；收到這些＝對方是新版
HEADER_MISMATCH = -32020
MISSING_CLIENT_CAPABILITY = -32021
UNSUPPORTED_VERSION = -32022
MODERN_ERRORS = frozenset({HEADER_MISMATCH, MISSING_CLIENT_CAPABILITY, UNSUPPORTED_VERSION})

DISCOVER = "server/discover"
NAMED_METHODS = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri"}   # 要帶 Mcp-Name 的方法

MAX_LISTED = 20          # 對方列的版本最多看幾個（防灌爆）
_VERSION_RE = re.compile(r"^[0-9A-Za-z._-]{1,32}$")
_TCHAR_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_SENTINEL_HEAD, _SENTINEL_TAIL = "=?base64?", "?="
_HEADER_TYPES = ("string", "integer", "boolean")
_JS_SAFE = 2 ** 53 - 1


def is_modern(version: Any) -> bool:
    return isinstance(version, str) and version in MODERN_VERSIONS


def is_modern_error(code: Any) -> bool:
    """對方回的錯誤碼是不是新版規格定義的（認得＝對方是新版，不能退回 initialize）。"""
    return isinstance(code, int) and not isinstance(code, bool) and code in MODERN_ERRORS


def clean_versions(listed: Any) -> List[str]:
    """對方列的版本：只留像版本字串的，最多 MAX_LISTED 個。"""
    if not isinstance(listed, list):
        return []
    return [v for v in listed[:MAX_LISTED] if isinstance(v, str) and _VERSION_RE.match(v)]


def supported_of(data: Any) -> List[str]:
    """UnsupportedProtocolVersionError 的 data.supported。"""
    return clean_versions(data.get("supported")) if isinstance(data, dict) else []


def choose(listed: Iterable[str]) -> Tuple[Optional[str], Optional[str]]:
    """從對方支援的版本挑：有我們也會的新版 → ("modern", 版本)；沒有但列了認得的舊版 → ("legacy", None)；
    都沒有 → (None, None)。"""
    listed = list(listed)
    for v in MODERN_VERSIONS:
        if v in listed:
            return "modern", v
    if any(v in LEGACY_VERSIONS for v in listed):
        return "legacy", None
    return None, None


def request_meta(version: str, client_info: Optional[dict] = None) -> Dict[str, Any]:
    """新版每個請求都要帶的 _meta。clientCapabilities 一律是空的：SYNOX 不提供 sampling、elicitation、roots，
    伺服器就不能要求（照規格會回 MissingRequiredClientCapability）。"""
    meta: Dict[str, Any] = {META_VERSION: version, META_CLIENT_CAPS: {}}
    if client_info:
        meta[META_CLIENT_INFO] = dict(client_info)
    return meta


def stamp(params: Optional[dict], version: str, client_info: Optional[dict] = None) -> Dict[str, Any]:
    """把新版的 _meta 蓋上去（回新的 dict，不改原本的）。原本 _meta 的其他鍵（例如 synox/confirm_token）保留；
    協定那三個鍵一律用我們的值（不讓別的地方塞進來的值蓋掉）。"""
    out = copy.deepcopy(params) if isinstance(params, dict) else {}
    meta = out.get("_meta")
    meta = dict(meta) if isinstance(meta, dict) else {}
    for key in PROTOCOL_META_KEYS:
        meta.pop(key, None)
    meta.update(request_meta(version, client_info))
    out["_meta"] = meta
    return out


def result_problem(result: Any) -> str:
    """新版的 result 一定有 resultType：沒寫或 "complete"＝好的；"input_required"（多輪請求，要 SYNOX 補資料）
    SYNOX 不支援；其他沒見過的值照規格一律當無效。回 "" 表示沒問題，否則一句給人看的話。"""
    if not isinstance(result, dict):
        return ""
    kind = result.get("resultType")
    if kind is None or kind == "complete":
        return ""
    if kind == "input_required":
        return "工具伺服器要 SYNOX 先補資料（MCP 多輪請求），SYNOX 還不支援這種工具"
    return "工具伺服器回了 SYNOX 看不懂的結果類型"


def server_info_of(result: Any) -> dict:
    """新版 DiscoverResult 的 _meta.io.modelcontextprotocol/serverInfo（自述、只給人看，不拿來做任何判斷）。"""
    meta = result.get("_meta") if isinstance(result, dict) else None
    info = meta.get(META_SERVER_INFO) if isinstance(meta, dict) else None
    return info if isinstance(info, dict) else {}


# ── 新版 Streamable HTTP：鏡射到標頭的值 ───────────────────────────────

def header_value(value: str) -> str:
    """一個字串放進 HTTP 標頭：看得到的 ASCII（含空白、tab）、前後沒有空白、不像 base64 記號 → 原樣；
    否則照規格用 =?base64?…?= 包 UTF-8 的 base64（所以換行、非 ASCII 都進不了標頭）。"""
    text = str(value)
    plain = (text == text.strip() and all(c == "\t" or 0x20 <= ord(c) <= 0x7E for c in text)
             and not (text.startswith(_SENTINEL_HEAD) and text.endswith(_SENTINEL_TAIL)))
    if plain and text:
        return text
    return _SENTINEL_HEAD + base64.b64encode(text.encode("utf-8")).decode("ascii") + _SENTINEL_TAIL


_DATA_KEYWORDS = frozenset({"enum", "const", "default", "examples"})     # 值是資料、不是 schema


def _marks(node: Any, path: Tuple[str, ...], out: List[Tuple[Tuple[str, ...], dict]]) -> None:
    """找出所有帶 x-mcp-header 的 schema 節點與它的路徑（properties 底下的鍵是參數名，不當關鍵字看）。"""
    if isinstance(node, list):
        for i, v in enumerate(node):
            _marks(v, path + (str(i),), out)
        return
    if not isinstance(node, dict):
        return
    if "x-mcp-header" in node:
        out.append((path, node))
    for k, v in node.items():
        if k == "x-mcp-header" or k in _DATA_KEYWORDS:
            continue
        if k == "properties" and isinstance(v, dict):
            for name, sub in v.items():
                _marks(sub, path + ("properties", str(name)), out)
        else:
            _marks(v, path + (str(k),), out)


def header_params(schema: Any) -> Tuple[Dict[Tuple[str, ...], str], str]:
    """工具 inputSchema 裡的 x-mcp-header 標記 → ({參數路徑: 標頭名}, 問題)。問題不是 "" 時這個工具不合規、
    照規格不能用（HTTP 用戶端 MUST 把它從工具清單拿掉）。"""
    found: List[Tuple[Tuple[str, ...], dict]] = []
    _marks(schema, (), found)
    names: Dict[str, str] = {}
    out: Dict[Tuple[str, ...], str] = {}
    for path, node in found:
        name = node.get("x-mcp-header")
        if len(path) % 2 or any(path[i] != "properties" for i in range(0, len(path), 2)):
            return {}, "x-mcp-header 只能標在一路經 properties 到得了的參數上"
        if not isinstance(name, str) or not name or not _TCHAR_RE.match(name):
            return {}, "x-mcp-header 的名字不合 HTTP 標頭的規則"
        if node.get("type") not in _HEADER_TYPES:
            return {}, "x-mcp-header 只能標在字串、整數、布林的參數上"
        if name.lower() in names:
            return {}, "x-mcp-header 的名字重複"
        names[name.lower()] = name
        out[tuple(path[i] for i in range(1, len(path), 2))] = name
    return out, ""


def param_headers(schema: Any, arguments: Any) -> Dict[str, str]:
    """tools/call 要加的 Mcp-Param-{名字} 標頭（值照 header_value 編碼）。參數沒給、是 null、型別不對＝不帶。"""
    marks, problem = header_params(schema)
    if problem or not marks or not isinstance(arguments, dict):
        return {}
    headers: Dict[str, str] = {}
    for path, name in marks.items():
        value: Any = arguments
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, bool):
            text = "true" if value else "false"
        elif isinstance(value, int) and abs(value) <= _JS_SAFE:
            text = str(value)
        elif isinstance(value, float) and value.is_integer() and abs(value) <= _JS_SAFE:
            text = str(int(value))
        elif isinstance(value, str):
            text = value
        else:
            continue
        headers[f"Mcp-Param-{name}"] = header_value(text)
    return headers


__all__ = ["DISCOVER", "HEADER_MISMATCH", "LEGACY_REQUEST", "LEGACY_VERSIONS", "META_CLIENT_CAPS", "META_CLIENT_INFO",
           "META_SERVER_INFO", "META_VERSION", "MISSING_CLIENT_CAPABILITY", "MODERN_ERRORS", "MODERN_VERSIONS",
           "NAMED_METHODS", "UNSUPPORTED_VERSION", "choose", "clean_versions", "header_params", "header_value",
           "is_modern", "is_modern_error", "param_headers", "request_meta", "result_problem", "server_info_of",
           "stamp", "supported_of"]
