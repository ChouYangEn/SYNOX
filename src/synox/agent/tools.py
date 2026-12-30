"""
指令樹的葉節點 → AI 的工具（ToolSpec）。

- 名稱＝節點路徑，`.` 換成 `__`（money.add → money__add）；node_for(name) 反查。
- 說明＝summary＋用法（＋危險的會先送確認卡）；pack.json 寫了 commands[].ai.scenario 的＝「用途。情境：…」
  （EasyTool 式的精簡說明，不放人打的用法；docs/adr/0013）。
- 參數＝node.fields → JSON schema（全部 string；required 照 Field.required）。**驗證碼欄位（fresh_code）不給**——
  驗證碼永遠不經 AI（spec §7.1）。沒有 fields 但有 usage 的節點給一個 `args` 字串參數。
- 哪些節點給 AI：由呼叫端傳入的 decide(node)（loop.ai_decision）決定，這裡不自己判斷——AI 能不能用一個節點只有一個判斷。
- schema 寫 additionalProperties: false 與 maxLength；真正擋的是第 4 關 agent/validate.py（模型不一定照 schema）。
- **schema 模式**（只有 MCP 工具，pack.json 的 mcp.schema_tools；packs/mcp_schema.py）：參數不是平面字串，
  而是那個工具正規化過的 inputSchema（保留整數、布林、陣列、物件），呼叫時整包結構化參數交給 MCP 後端，不轉成 argv。
- 工具參數 → 指令參數（argv）：每個欄位變成一個 `key=value` 片段（kit.parse_args 與 SDK 的 parse_fields 都認得）。
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

from isdtelekit.core.registry import DANGER, CommandRegistry, Node

from synox.agent.validate import MAX_LEN
from synox.llm.base import ToolSpec

SEP = "__"
# 「做不到」的出口（docs/adr/0011）：像 skill_read 一樣是迴圈自己附的偽工具，不是指令樹的節點、不經 ai_decision，
# 也不能做任何事——呼叫它＝這一輪結束、送「做不到：<原因>」。ToolBeHonest 的 UnsolvableQuery 同一個想法。
CANNOT_DO = "system__cannot_do"
CANNOT_DO_REASON_MAX = 200


def cannot_do_spec() -> ToolSpec:
    return ToolSpec(CANNOT_DO, "沒有適合的工具、或做不到使用者要的事時呼叫：說明原因，這一輪就結束。"
                               "不要用它假裝做了什麼；它不會執行任何動作。",
                    {"type": "object", "properties": {"reason": {"type": "string", "description": "做不到的原因（一兩句）",
                                                                  "maxLength": CANNOT_DO_REASON_MAX}},
                     "required": ["reason"], "additionalProperties": False})


# 子 agent 派工（docs/adr/0052）：跟 system__cannot_do 同一類的內部工具（不是指令樹的節點、loop 自己處理）。
# 只有 config 的 agent.subagents 開著、而且這一輪還能派（agent/delegate.offer）才在工具清單裡。
DELEGATE = "system__delegate"
DELEGATE_TASK_MAX = 2000
DELEGATE_LIST_MAX = 40                  # 說明裡最多列幾個可選的工具名（多的寫「…等 N 個」）


DELEGATE_WORKERS_MAX = 20               # 說明與 enum 最多列幾個工作者（docs/adr/0069）


def delegate_spec(offerable=(), workers=()) -> ToolSpec:
    """給 AI 的派工工具規格（原生工具呼叫與文字協定一樣）。offerable：只用來寫說明裡「可選的工具名」。
    workers（docs/adr/0069，已核准、載入的 agent/workers.Worker）：有才多一個選填參數 agent（enum＝名字、說明列
    「名字：描述」）；沒有＝跟 ADR 0052 一字不差。名字與描述在 workers.parse 已經擋過偽造分隔符、控制字元、長度。"""
    names = [str(n) for n in offerable or ()]
    listed = "、".join(names[:DELEGATE_LIST_MAX]) + (f"…等 {len(names)} 個" if len(names) > DELEGATE_LIST_MAX else "")
    spec = _delegate_spec(listed)
    roster = list(workers or ())[:DELEGATE_WORKERS_MAX]
    if roster:
        spec.parameters["properties"]["agent"] = {
            "type": "string", "enum": [w.name for w in roster],
            "description": "選填：交給哪一個有名字的工作者（它有自己的角色說明；工具只會更少，不會更多）。"
                           "不寫＝一般的小幫手。可選：" + "；".join(f"{w.name}：{w.description}" for w in roster)}
    return spec


def _delegate_spec(listed: str) -> ToolSpec:
    return ToolSpec(
        DELEGATE,
        "把一件獨立、範圍清楚的子任務交給一個全新的小幫手做（它看不到這段對話，只看得到你寫的任務說明）。"
        "適合要查好幾樣東西再整理的事。小幫手不能問使用者、不能送確認卡；要確認的動作它會回報給你。",
        {"type": "object",
         "properties": {
             "task": {"type": "string", "maxLength": DELEGATE_TASK_MAX,
                      "description": "要做什麼、做到什麼程度、回報什麼格式。寫清楚，小幫手看不到對話。"},
             "tools": {"type": "array", "items": {"type": "string"},
                       "description": "只給它這幾個工具（沒寫＝你這一輪能用的全部，扣掉會出確認卡的）"
                                      + (f"。可選：{listed}" if listed else "")},
             "steps": {"type": "integer", "minimum": 1, "description": "最多幾步（沒寫＝預設；超過你剩下的會被砍）"}},
         "required": ["task"], "additionalProperties": False})


# 問使用者（docs/adr/0059）：跟 system__cannot_do 同一類的內部工具（不是節點、什麼都不能做、呼叫它＝這一輪結束）。
# 只有 config 的 agent.ask_buttons 開著、私訊、不是頻道 AI、不是子輪才在工具清單裡（loop._ask_offered）。
ASK_USER = "system__ask_user"
ASK_QUESTION_MAX = 300
ASK_OPTIONS_MAX = 5
ASK_LABEL_MAX = 40


def ask_spec() -> ToolSpec:
    return ToolSpec(
        ASK_USER,
        "要使用者在幾個做法裡選一個、或要他回答一個短問題時呼叫：寫一句問題和 2～5 個選項（每個是使用者會說的一句短話），"
        "系統把選項畫成按鈕，最後一定多一顆「我自己輸入」。呼叫之後這一輪就結束；使用者的回答會在下一輪交給你。"
        "不要再把選項寫成一大段文字；不要用它要驗證碼、密碼或金鑰；危險的動作不用問，直接呼叫那個工具（系統會出確認卡）。"
        "一輪只問一題：缺好幾樣資料就寫在同一題裡一次問完；有建議的做法就用 recommended 標出來。",
        {"type": "object",
         "properties": {
             "question": {"type": "string", "maxLength": ASK_QUESTION_MAX, "description": "問題（一兩句）"},
             "options": {"type": "array", "maxItems": ASK_OPTIONS_MAX,
                         "items": {"type": "string", "maxLength": ASK_LABEL_MAX},
                         "description": "選項，每個一句短話（例如「先刪錯的再重記」）；沒有固定選項可以不給"},
             "recommended": {"type": "integer", "minimum": 1, "maximum": ASK_OPTIONS_MAX,
                             "description": "你建議的是第幾個選項（從 1 開始；按鈕會標 ⭐）。只是建議，使用者不按就不會套用"}},
         "required": ["question"], "additionalProperties": False})


def tool_name(node: Node) -> str:
    return node.path.replace(".", SEP)


def node_for(registry: CommandRegistry, name: str) -> Optional[Node]:
    node = registry.node(str(name or "").replace(SEP, "."))
    return None if node is None or node.is_group else node


def schema(node: Node, app=None) -> dict:
    nested = schema_mode(app, node)
    if nested is not None:
        from synox.packs import mcp_schema
        return mcp_schema.tool_schema(nested)
    props: Dict[str, dict] = {}
    required: List[str] = []
    if node.fields:
        for f in node.fields:
            if f.fresh_code:
                continue
            desc = f.ask + (f"（可選：{'/'.join(f.choices)}）" if f.choices else "") + \
                (f"（預設 {f.default}）" if f.default else "")
            props[f.name] = {"type": "string", "description": desc, "maxLength": MAX_LEN}
            if f.required:
                required.append(f.name)
    elif node.usage:
        props["args"] = {"type": "string", "description": f"參數，格式：{node.usage}", "maxLength": MAX_LEN}
    out = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        out["required"] = required
    return out


def scenario_of(app, node: Node) -> str:
    """pack.json 的 commands[].ai.scenario（loader 放在 synox_tool_meta；沒寫＝""）。"""
    if app is None:
        return ""
    meta = (getattr(app, "extras", {}) or {}).get("synox_tool_meta", {}).get(node.path) or {}
    value = meta.get("scenario")
    return value.strip() if isinstance(value, str) else ""


def description(node: Node, app=None) -> str:
    """給 AI 的工具說明。pack 寫了 scenario（docs/adr/0013，EasyTool 式）＝「用途。情境：…」＋要確認的一句，
    不放「人打的用法」（那是給 /help 的，對 AI 是雜訊）；沒寫＝照舊（summary＋人打的用法＋危險提示）。"""
    summary = node.summary or node.title
    danger = node.effect == DANGER or node.wraps is not None
    scenario = scenario_of(app, node)
    warned = pack_warning_note(app, node)          # 這個指令所屬的工具標了警告（ADR 0041）：說明的最前面
    if scenario:
        text = warned + summary.rstrip("。.!！ ") + "。情境：" + scenario.rstrip("。.") + "。"
        return text + ("需使用者確認（系統會先送確認卡）。" if danger else "")
    parts = ([warned] if warned else []) + [summary]
    if node.usage:
        parts.append(f"（人打的用法：{node.command} {node.usage}）")
    if danger:
        parts.append("危險或包著別的指令：系統會先送確認卡給使用者按，按了才執行。")
    return " ".join(parts)


def pack_warning_note(app, node: Node) -> str:
    """這個葉節點所屬的工具（群組＝路徑的第一段）標了警告 →「〔⚠️警告 code：text〕」（短版）；沒有＝""。"""
    if app is None:
        return ""
    group = str(getattr(node, "path", "") or "").split(".", 1)[0]
    for pack in (getattr(app, "extras", {}) or {}).get("synox_packs", []) or []:
        m = getattr(pack, "manifest", None)
        if m is not None and getattr(m, "group", None) == group and getattr(m, "warnings", None):
            from synox.packs.packwarn import agent_note
            return agent_note(m.warnings, long=False)
    return ""


def schema_mode(app, node: Node) -> Optional[dict]:
    """這個節點是 schema 模式的話回它正規化過的 schema（只有 packs/mcp.py 的 install 會標），否則 None。"""
    if app is None:
        return None
    from synox.agent.validate import schema_of
    return schema_of(app, node)


def build(registry: CommandRegistry, decide: Callable[[Node], object], app=None) -> List[ToolSpec]:
    return [ToolSpec(tool_name(n), description(n, app), schema(n, app)) for n in registry.leaves() if decide(n) is not None]


def to_argv(node: Node, args: dict) -> List[str]:
    """工具參數 → 指令的 args。表單欄位一律 key=value；沒有欄位的節點拿 args 字串切開。"""
    args = dict(args or {})
    if node.fields:
        names = {f.name for f in node.fields if not f.fresh_code}
        out = []
        for f in node.fields:
            if f.name in names and str(args.get(f.name, "")).strip():
                out += f"{f.name}={str(args[f.name]).strip()}".split()
        return out
    return str(args.get("args", "")).split()


def unknown_args(node: Node, args: dict) -> List[str]:
    allowed = {f.name for f in node.fields if not f.fresh_code} if node.fields else {"args"}
    return [k for k in (args or {}) if k not in allowed]
