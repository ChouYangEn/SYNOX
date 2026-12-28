# -*- coding: utf-8 -*-
"""MCP 新舊版相容（ADR 0072）：SYNOX 的 MCP 用戶端先用 server/discover 探新版（2026-07-28），
對方不是新版再退回舊版的 initialize 握手。stdio 的假伺服器是 tmp 裡一支只用標準函式庫的 Python（本機子程序、stdio 管線）；
HTTP 是記憶體裡的假傳輸。不連網、不開埠、不執行任何下載來的東西。"""
import base64
import json
import os
import sys

import pytest

from conftest import OWNER_ID, trust_core

from synox.packs import confirm as tc
from synox.packs import mcp, mcp_http, mcp_version

from test_mcp_http import TOKEN, URL, Resp, _text

V = "2026-07-28"
PV = mcp_version.META_VERSION
CAPS = mcp_version.META_CLIENT_CAPS

# ── 假的 stdio 伺服器：COMPAT_MODE 決定它是哪一代 ──────────────────────────

SERVER = r'''
import json, os, sys
for s in (sys.stdin, sys.stdout):
    s.reconfigure(encoding="utf-8")
MODE = os.environ.get("COMPAT_MODE", "modern")
PV, CAPS = "io.modelcontextprotocol/protocolVersion", "io.modelcontextprotocol/clientCapabilities"
SUPPORTED = {"dual": ["2026-07-28", "2025-11-25"], "future": ["2099-01-01"]}.get(MODE, ["2026-07-28"])
MODERN_ONLY = MODE in ("modern", "future", "input_required", "weird")
TOOLS = [
    {"name": "echo", "description": "回聲", "inputSchema": {"type": "object", "required": ["text"],
                                                          "properties": {"text": {"type": "string"}}}},
    {"name": "purge", "description": "刪舊的（要確認）", "inputSchema": {"type": "object",
                                                                  "properties": {"days": {"type": "integer"}}}},
]
seen = []
initialized = False
def out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n"); sys.stdout.flush()
def err(mid, code, message, data=None):
    e = {"code": code, "message": message}
    if data is not None:
        e["data"] = data
    out({"jsonrpc": "2.0", "id": mid, "error": e})
def ok(mid, result, modern):
    if modern:
        result = {"resultType": "complete", **result}
    out({"jsonrpc": "2.0", "id": mid, "result": result})
for line in sys.stdin:
    msg = json.loads(line)
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    meta = params.get("_meta") or {}
    seen.append([method, meta.get(PV), CAPS in meta])
    if mid is None:
        continue
    if method == "server/discover":
        if MODE == "legacy_silent":
            continue
        if MODE == "legacy_exit":
            sys.exit(1)
        if MODE == "legacy":
            err(mid, -32601, "Method not found"); continue
        if MODE == "legacy_32602":
            err(mid, -32602, "Invalid request parameters"); continue
        if MODE == "capneeded":
            err(mid, -32021, "Missing required client capability", {"requiredCapabilities": {"elicitation": {}}}); continue
        if MODE == "legacy_listed":
            err(mid, -32022, "Unsupported protocol version", {"supported": ["2025-06-18"], "requested": meta.get(PV)}); continue
        if meta.get(PV) not in SUPPORTED:
            err(mid, -32022, "Unsupported protocol version", {"supported": SUPPORTED, "requested": meta.get(PV)}); continue
        ok(mid, {"supportedVersions": SUPPORTED, "capabilities": {"tools": {}},
                 "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "fake-" + MODE, "version": "2"}}}, True)
        continue
    if method == "initialize":
        if MODERN_ONLY:
            err(mid, -32601, "initialize is not supported; this server speaks MCP " + ", ".join(SUPPORTED)); continue
        initialized = True
        out({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                                     "serverInfo": {"name": "fake-legacy", "version": "1"}}})
        continue
    modern = PV in meta
    if modern and (meta.get(PV) not in SUPPORTED or CAPS not in meta):
        err(mid, -32602, "bad _meta"); continue
    if not modern and not initialized:
        err(mid, -32602, "missing _meta"); continue
    if method == "tools/list":
        ok(mid, {"tools": TOOLS}, modern)
    elif method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if MODE == "input_required":
            out({"jsonrpc": "2.0", "id": mid, "result": {"resultType": "input_required", "inputRequests": {
                "q": {"method": "elicitation/create", "params": {"message": "你是誰？"}}}}})
        elif MODE == "weird":
            out({"jsonrpc": "2.0", "id": mid, "result": {"resultType": "partial", "content": []}})
        elif name == "echo":
            body = json.dumps({"args": args, "meta": meta, "seen": seen, "pid": os.getpid()}, ensure_ascii=False)
            ok(mid, {"content": [{"type": "text", "text": body}], "isError": False}, modern)
        elif name == "purge":
            if meta.get("synox/confirm_token") == "tok-9":
                ok(mid, {"content": [{"type": "text", "text": "刪了 " + str(meta.get(PV))}], "isError": False}, modern)
            else:
                ok(mid, {"content": [{"type": "text", "text": "還沒做"}], "isError": False,
                         "structuredContent": {"needs_confirm": True, "summary": "要刪 2 筆", "confirm_token": "tok-9"}},
                   modern)
        else:
            err(mid, -32602, "Unknown tool")
    else:
        err(mid, -32601, "Method not found")
'''


# ── mcp_version：純函式 ──────────────────────────────────────────────────

def test_choose_and_supported():
    assert mcp_version.choose([V]) == ("modern", V)
    assert mcp_version.choose(["2025-11-25", V]) == ("modern", V)
    assert mcp_version.choose(["2025-06-18"]) == ("legacy", None)
    assert mcp_version.choose(["2099-01-01"]) == (None, None)
    assert mcp_version.choose([]) == (None, None)
    assert mcp_version.supported_of({"supported": [V, 3, "bad version!", "2025-11-25"]}) == [V, "2025-11-25"]
    assert mcp_version.supported_of("nope") == [] and mcp_version.supported_of({"supported": "x"}) == []
    assert len(mcp_version.clean_versions(["2025-06-18"] * 100)) == mcp_version.MAX_LISTED
    assert mcp_version.is_modern_error(-32022) and mcp_version.is_modern_error(-32020)
    assert not mcp_version.is_modern_error(-32601) and not mcp_version.is_modern_error(-32602)
    assert not mcp_version.is_modern_error(True) and not mcp_version.is_modern_error(None)


def test_stamp_keeps_confirm_token_and_overrides_protocol_keys():
    params = {"name": "purge", "arguments": {"days": 7},
              "_meta": {"synox/confirm_token": "tok", PV: "1900-01-01", CAPS: {"sampling": {}}}}
    out = mcp_version.stamp(params, V, {"name": "synox", "version": "1"})
    assert out["_meta"] == {"synox/confirm_token": "tok", PV: V, CAPS: {},
                            mcp_version.META_CLIENT_INFO: {"name": "synox", "version": "1"}}
    assert params["_meta"][PV] == "1900-01-01"                              # 原本的不動
    assert mcp_version.stamp(None, V)["_meta"] == {PV: V, CAPS: {}}


def test_result_problem():
    assert mcp_version.result_problem({"content": []}) == ""                # 沒寫＝complete
    assert mcp_version.result_problem({"resultType": "complete"}) == ""
    assert "多輪" in mcp_version.result_problem({"resultType": "input_required"})
    assert "看不懂" in mcp_version.result_problem({"resultType": "partial"})


def test_header_value_matches_spec_examples():
    assert mcp_version.header_value("us-west1") == "us-west1"
    assert mcp_version.header_value("Hello, 世界") == "=?base64?SGVsbG8sIOS4lueVjA==?="
    assert mcp_version.header_value(" padded ") == "=?base64?IHBhZGRlZCA=?="
    assert mcp_version.header_value("line1\nline2") == "=?base64?bGluZTEKbGluZTI=?="
    assert mcp_version.header_value("=?base64?literal?=") == "=?base64?PT9iYXNlNjQ/bGl0ZXJhbD89?="


def test_header_params_validation():
    good = {"type": "object", "properties": {
        "region": {"type": "string", "x-mcp-header": "Region"},
        "opts": {"type": "object", "properties": {"n": {"type": "integer", "x-mcp-header": "N"}}},
        "x-mcp-header": {"type": "string"},                                  # 參數「名字」叫 x-mcp-header 不算標記
        "q": {"type": "string", "default": {"x-mcp-header": "X"}}}}          # default 是資料不是 schema
    marks, problem = mcp_version.header_params(good)
    assert problem == "" and marks == {("region",): "Region", ("opts", "n"): "N"}
    assert mcp_version.param_headers(good, {"region": "台北", "opts": {"n": 3}, "q": "x"}) == {
        "Mcp-Param-Region": "=?base64?" + base64.b64encode("台北".encode()).decode() + "?=", "Mcp-Param-N": "3"}
    assert mcp_version.param_headers(good, {"region": None}) == {}           # null／沒給＝不帶
    assert mcp_version.param_headers({"type": "object", "properties": {
        "on": {"type": "boolean", "x-mcp-header": "On"}}}, {"on": True}) == {"Mcp-Param-On": "true"}
    bad = [
        {"type": "object", "properties": {"l": {"type": "array", "items": {"type": "string", "x-mcp-header": "L"}}}},
        {"type": "object", "properties": {"f": {"type": "number", "x-mcp-header": "F"}}},
        {"type": "object", "properties": {"s": {"type": "string", "x-mcp-header": "has space"}}},
        {"type": "object", "properties": {"s": {"type": "string", "x-mcp-header": ""}}},
        {"type": "object", "properties": {"a": {"type": "string", "x-mcp-header": "Dup"},
                                          "b": {"type": "string", "x-mcp-header": "dup"}}},
        {"type": "object", "anyOf": [{"properties": {"a": {"type": "string", "x-mcp-header": "A"}}}]},
        {"type": "object", "x-mcp-header": "Root"},
    ]
    for schema in bad:
        assert mcp_version.header_params(schema)[1], schema
        assert mcp_version.param_headers(schema, {"l": ["x"], "f": 1, "s": "x", "a": "x", "b": "y"}) == {}


# ── stdio：直接跟子程序講（handshake 這一層） ─────────────────────────────

def _spawn(tmp_path, mode):
    script = tmp_path / "server.py"
    script.write_text(SERVER, encoding="utf-8")
    env = {**os.environ, "COMPAT_MODE": mode, "PYTHONIOENCODING": "utf-8"}
    proc = mcp.spawn([sys.executable, str(script)], env=env, cwd=str(tmp_path), log_path=str(tmp_path / "err.log"))
    return mcp.Session(proc, name=f"compat-{mode}")


def _seen(session, timeout=5):
    result = session.request("tools/call", {"name": "echo", "arguments": {"text": "x"}}, timeout)
    return json.loads(result["content"][0]["text"])


@pytest.mark.parametrize("mode", ["modern", "dual"])
def test_stdio_modern_server_no_initialize(tmp_path, mode):
    s = _spawn(tmp_path, mode)
    try:
        tools = mcp.handshake(s, 10)
        assert set(tools) == {"echo", "purge"}
        assert s.modern and s.protocol == V and s.server_info == {"name": f"fake-{mode}", "version": "2"}
        reply = _seen(s)
        assert [m for m, _v, _c in reply["seen"]] == ["server/discover", "tools/list", "tools/call"]   # 沒有 initialize
        assert all(v == V and caps for _m, v, caps in reply["seen"])              # 每個請求都帶版本與能力
        assert reply["meta"][mcp_version.META_CLIENT_INFO]["name"] == "synox"
    finally:
        s.close()


@pytest.mark.parametrize("mode", ["legacy", "legacy_32602"])
def test_stdio_legacy_server_falls_back_on_any_error(tmp_path, mode):
    s = _spawn(tmp_path, mode)                    # legacy：回 -32601；legacy_32602：回 -32602（規格：不看錯誤碼）
    try:
        mcp.handshake(s, 10)
        assert not s.modern and s.server_info["name"] == "fake-legacy"
        reply = _seen(s)
        assert [m for m, _v, _c in reply["seen"]] == ["server/discover", "initialize", "notifications/initialized",
                                                      "tools/list", "tools/call"]
        assert reply["meta"] == {}                                                # 舊版：請求不加 _meta
    finally:
        s.close()


def test_stdio_silent_legacy_server_probe_timeout_keeps_process(tmp_path):
    s = _spawn(tmp_path, "legacy_silent")
    try:
        mcp.handshake(s, 1.5)                    # 探測逾時＝舊版；程序不收掉、照樣 initialize
        assert s.alive and not s.modern
        reply = _seen(s)
        assert [m for m, _v, _c in reply["seen"]][:2] == ["server/discover", "initialize"]
    finally:
        s.close()


def test_stdio_unsupported_version_retries_with_listed_version(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_version, "MODERN_VERSIONS", ("2099-01-01", V))   # 假裝我們最想講一個伺服器不會的
    s = _spawn(tmp_path, "modern")
    try:
        mcp.handshake(s, 10)
        assert s.modern and s.protocol == V
        reply = _seen(s)
        assert [(m, v) for m, v, _c in reply["seen"]][:2] == [("server/discover", "2099-01-01"), ("server/discover", V)]
        assert "initialize" not in [m for m, _v, _c in reply["seen"]]           # 認得的新版錯誤：不退回 initialize
    finally:
        s.close()


def test_stdio_unsupported_listing_only_legacy_uses_initialize(tmp_path):
    s = _spawn(tmp_path, "legacy_listed")
    try:
        mcp.handshake(s, 10)
        assert not s.modern and s.server_info["name"] == "fake-legacy"
    finally:
        s.close()


@pytest.mark.parametrize("mode, words", [("future", ["2099-01-01", "都不會講", V]),
                                         ("capneeded", ["新版 MCP", "-32021"])])
def test_stdio_no_common_version_fails_clearly(tmp_path, mode, words):
    s = _spawn(tmp_path, mode)
    try:
        with pytest.raises(mcp.McpError) as e:
            mcp.handshake(s, 10)
        assert e.value.fatal and all(w in e.value.message for w in words), e.value.message
    finally:
        s.close()


@pytest.mark.parametrize("mode, word", [("input_required", "多輪請求"), ("weird", "看不懂")])
def test_stdio_modern_result_types(tmp_path, mode, word):
    s = _spawn(tmp_path, mode)
    try:
        mcp.handshake(s, 10)
        with pytest.raises(mcp.McpError, match=word):
            s.request("tools/call", {"name": "echo", "arguments": {"text": "x"}}, 5)
        assert s.alive                                                            # 不是程序壞了
    finally:
        s.close()


def test_stdio_era_hint_skips_probe(tmp_path):
    s = _spawn(tmp_path, "legacy")
    try:
        mcp.handshake(s, 10, era="legacy")
        assert [m for m, _v, _c in _seen(s)["seen"]][0] == "initialize"
    finally:
        s.close()


# ── stdio：整條路（指令、核准卡、記住舊版） ──────────────────────────────

def _pack(base, mode, name="demo", **mcp_over):
    folder = os.path.join(str(base), name)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "server.py"), "w", encoding="utf-8") as f:
        f.write(SERVER)
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(f"---\nname: {name}\ndescription: 假的 MCP 伺服器（新舊版）\n---\n正文\n")
    raw = {"name": name, "title": "相容 MCP", "summary": "測試用", "version": "0.1.0", "kind": "mcp",
           "capabilities": ["subprocess"], "data": "user", "skill": "SKILL.md",
           "mcp": {"transport": "stdio", "argv": ["{python}", "./server.py"], "env": {"COMPAT_MODE": mode},
                   "timeout": 5, "start_timeout": 10, "tools_allow": ["echo", "purge"],
                   "effects": {"echo": "READ", "purge": "WRITE"}, **mcp_over}}
    with open(os.path.join(folder, "pack.json"), "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False)
    return folder


@pytest.fixture
def bots():
    made = []
    yield made
    for b in made:
        for hook in list(b.app.on_stop):
            hook(b.app)


def _bot(make_bot, tmp_path, bots, mode, **mcp_over):
    folder = _pack(tmp_path / "packs", mode, **mcp_over)
    trust_core(tmp_path / "data", folder)
    bot = make_bot(None, pack_dirs=(str(tmp_path / "packs"),))
    bots.append(bot)
    item = bot.app.extras["synox_pack_report"].items[0]
    assert item.status == "loaded", item.detail
    return bot


def _say(bot, text):
    bot.say(OWNER_ID, text)
    assert bot.app.tasks.wait(30)
    return bot.last(OWNER_ID)


def _drop_all(bot):
    pool = bot.app.extras["synox_mcp_pool"]
    for key in pool.keys():
        pool.drop(key)


def test_bot_modern_stdio_call_and_confirm_card(make_bot, tmp_path, bots):
    bot = _bot(make_bot, tmp_path, bots, "modern")
    reply = json.loads(_say(bot, "/demo_echo 你好"))
    assert reply["args"] == {"text": "你好"} and reply["meta"][PV] == V
    assert "initialize" not in [m for m, _v, _c in reply["seen"]]
    assert bot.app.registry.node("demo.purge").effect == "write"              # effect 照舊只看 pack.json
    card = _say(bot, "/demo_purge days=7")
    assert "要你確認才會做" in card and "要刪 2 筆" in card
    bot.press_and_wait(OWNER_ID, [b for b in bot.buttons(OWNER_ID) if b.startswith("agent_ok:go:")][0])
    assert bot.last(OWNER_ID) == f"刪了 {V}"                                  # _meta 同時帶 token 與版本
    assert len(tc.grants_of(bot.app)) == 0


def test_bot_legacy_hint_remembered_until_failure(make_bot, tmp_path, bots):
    bot = _bot(make_bot, tmp_path, bots, "legacy_silent", start_timeout=2)
    first = json.loads(_say(bot, "/demo_echo a"))
    assert [m for m, _v, _c in first["seen"]][:2] == ["server/discover", "initialize"]
    _drop_all(bot)
    second = json.loads(_say(bot, "/demo_echo b"))
    assert second["pid"] != first["pid"]
    assert [m for m, _v, _c in second["seen"]][0] == "initialize"             # 記得是舊版：不再等探測


def test_bot_legacy_server_that_exits_on_discover(make_bot, tmp_path, bots):
    bot = _bot(make_bot, tmp_path, bots, "legacy_exit")
    reply = json.loads(_say(bot, "/demo_echo hi"))                            # 第一條死了 → 換新程序直接 initialize
    assert reply["args"] == {"text": "hi"}
    assert [m for m, _v, _c in reply["seen"]][0] == "initialize"


def test_bot_version_mismatch_is_human_error(make_bot, tmp_path, bots):
    bot = _bot(make_bot, tmp_path, bots, "future")
    text = _say(bot, "/demo_echo hi")
    assert "啟動失敗" in text and "2099-01-01" in text and "都不會講" in text
    assert bot.app.extras["synox_mcp_pool"].keys() == []


# ── Streamable HTTP：假的新版遠端 ───────────────────────────────────────

GEO = {"name": "geo", "description": "地區查詢", "inputSchema": {"type": "object", "required": ["region"], "properties": {
    "region": {"type": "string", "x-mcp-header": "Region"}}}}
BADGEO = {"name": "badgeo", "description": "標錯地方", "inputSchema": {"type": "object", "properties": {
    "l": {"type": "array", "items": {"type": "string", "x-mcp-header": "L"}}}}}
HTTP_TOOLS = [{"name": "echo", "description": "回聲。", "inputSchema": {"type": "object", "required": ["text"],
                                                                      "properties": {"text": {"type": "string"}}}},
              GEO, BADGEO]


class ModernRemote:
    """只講新版的遠端：照規格驗標頭（版本、Mcp-Method、Mcp-Name、Mcp-Param-*）跟 body 的 _meta 對得上。"""

    def __init__(self, supported=(V,)):
        self.supported = list(supported)
        self.calls = []
        self.flip_once = False

    def __call__(self):
        return self

    def delete(self, url, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(("DELETE", url, dict(headers or {}), None, allow_redirects))
        return Resp(405)

    @staticmethod
    def _error(status, mid, code, message, data=None):
        err = {"code": code, "message": message, **({"data": data} if data is not None else {})}
        return Resp(status, json.dumps({"jsonrpc": "2.0", "id": mid, "error": err}),
                    {"Content-Type": "application/json"})

    def post(self, url, data=None, headers=None, timeout=None, allow_redirects=True, stream=False):
        headers = dict(headers or {})
        self.calls.append(("POST", url, headers, data, allow_redirects))
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return Resp(401)
        msg = json.loads(data.decode("utf-8"))
        method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        meta = params.get("_meta") or {}
        assert "Mcp-Session-Id" not in headers
        if PV not in meta or CAPS not in meta:
            return self._error(400, mid, -32602, "missing _meta")
        if headers.get("MCP-Protocol-Version") != meta[PV] or headers.get("Mcp-Method") != method:
            return self._error(400, mid, -32020, "Header mismatch")
        key = mcp_version.NAMED_METHODS.get(method)
        if key and headers.get("Mcp-Name") != mcp_version.header_value(params.get(key)):
            return self._error(400, mid, -32020, "Header mismatch: Mcp-Name")
        if meta[PV] not in self.supported or (self.flip_once and method == "tools/call"):
            self.flip_once = False
            return self._error(400, mid, -32022, "Unsupported protocol version",
                               {"supported": self.supported, "requested": meta[PV]})
        if method == "server/discover":
            result = {"supportedVersions": self.supported, "capabilities": {"tools": {}},
                      "_meta": {mcp_version.META_SERVER_INFO: {"name": "modern-remote", "version": "3"}}}
        elif method == "tools/list":
            result = {"tools": HTTP_TOOLS}
        elif method == "tools/call":
            name, args = params["name"], params.get("arguments") or {}
            if name == "geo":
                want = mcp_version.header_value(args["region"])
                if headers.get("Mcp-Param-Region") != want:
                    return self._error(400, mid, -32020, "Header mismatch: Mcp-Param-Region")
            seen = {k: v for k, v in headers.items() if k.lower().startswith("mcp-")}
            result = _text(json.dumps({"args": args, "headers": seen, "version": meta[PV]}, ensure_ascii=False))
        else:
            return self._error(404, mid, -32601, "Method not found")
        return Resp(200, json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"resultType": "complete", **result}},
                                    ensure_ascii=False), {"Content-Type": "application/json"})

    def rpc(self):
        return [json.loads(c[3].decode("utf-8")).get("method") for c in self.calls if c[0] == "POST"]


def _http_pack(base, name="rmt"):
    folder = os.path.join(str(base), name)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(f"---\nname: {name}\ndescription: 假的新版遠端 MCP\n---\n正文\n")
    raw = {"name": name, "title": "新版遠端", "summary": "測試用", "version": "0.1.0", "kind": "mcp",
           "capabilities": ["network"], "skill": "SKILL.md",
           "auth": {"type": "token", "fields": [{"name": "token", "label": "API token", "secret": True}]},
           "mcp": {"transport": "http", "url": URL, "timeout": 5, "tools_allow": ["echo", "geo", "badgeo"],
                   "effects": {"echo": "READ", "geo": "READ", "badgeo": "READ"}}}
    with open(os.path.join(folder, "pack.json"), "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False)


@pytest.fixture
def modern_remote(monkeypatch):
    r = ModernRemote()
    monkeypatch.setattr(mcp_http, "new_session", r)
    return r


def _http_bot(make_bot, tmp_path, bots):
    _http_pack(tmp_path / "packs")
    bot = make_bot(None, pack_dirs=(str(tmp_path / "packs"),))
    bots.append(bot)
    item = bot.app.extras["synox_pack_report"].items[0]
    assert item.status == "loaded", item.detail
    pack = bot.app.extras["synox_packs"][0]
    pack.secrets.update(pack.manifest.name, pack.secret_fields, {"token": TOKEN}, None)
    return bot


def test_http_modern_full_flow_no_session(make_bot, tmp_path, bots, modern_remote):
    bot = _http_bot(make_bot, tmp_path, bots)
    reply = json.loads(_say(bot, "/rmt_echo hi"))
    assert reply["args"] == {"text": "hi"} and reply["version"] == V
    assert reply["headers"]["Mcp-Name"] == "echo" and reply["headers"]["Mcp-Method"] == "tools/call"
    assert modern_remote.rpc() == ["server/discover", "tools/list", "tools/call"]      # 沒有 initialize／通知
    assert all(c[4] is False and c[1] == URL for c in modern_remote.calls)
    for hook in list(bot.app.on_stop):                                                 # 新版沒有 session：不送 DELETE
        hook(bot.app)
    assert [c for c in modern_remote.calls if c[0] == "DELETE"] == []
    bots.clear()


def test_http_x_mcp_header_mirrored_and_bad_tool_dropped(make_bot, tmp_path, bots, modern_remote):
    bot = _http_bot(make_bot, tmp_path, bots)
    reply = json.loads(_say(bot, "/rmt_geo 台北"))
    assert reply["args"] == {"region": "台北"}
    region = reply["headers"]["Mcp-Param-Region"]                                     # 非 ASCII＝base64 記號
    assert region.startswith("=?base64?") and base64.b64decode(region[9:-2]).decode("utf-8") == "台北"
    sent = len(modern_remote.calls)
    text = _say(bot, "/rmt_badgeo")
    assert "沒有提供" in text and len(modern_remote.calls) == sent                     # x-mcp-header 不合規＝照規格拿掉


def test_http_version_retry_and_mid_session_change(make_bot, tmp_path, bots, modern_remote, monkeypatch):
    monkeypatch.setattr(mcp_version, "MODERN_VERSIONS", ("2099-01-01", V))
    bot = _http_bot(make_bot, tmp_path, bots)
    json.loads(_say(bot, "/rmt_echo a"))
    first = modern_remote.rpc()
    assert first == ["server/discover", "server/discover", "tools/list", "tools/call"]
    modern_remote.flip_once = True                     # 伺服器中途說不支援這個版本：收掉、重新探測、再試一次
    reply = json.loads(_say(bot, "/rmt_echo b"))
    assert reply["args"] == {"text": "b"}
    assert modern_remote.rpc()[len(first):] == ["tools/call", "server/discover", "server/discover", "tools/list",
                                                "tools/call"]


def test_http_no_common_version_fails_clearly(make_bot, tmp_path, bots, modern_remote):
    modern_remote.supported = ["2099-01-01"]
    bot = _http_bot(make_bot, tmp_path, bots)
    text = _say(bot, "/rmt_echo a")
    assert "2099-01-01" in text and "都不會講" in text
    assert "initialize" not in modern_remote.rpc()
