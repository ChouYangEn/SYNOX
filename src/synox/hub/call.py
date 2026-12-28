"""
B：直接執行 SYNOX 裝好的工具，不經 AI（ADR 0071 決定 4–8；設計稿第 7 節）。

權限跟 AI 的工具呼叫是同一套（agent/loop.py 的 _call_tool 的順序），只是沒有模型：
找節點 → 私人工具擋掉 → ai_decision（policy.decide(via=AI)；來源 ai、on_behalf=hub）→ 只差 /sudo＝不行 →
隔離清單 → 第 4 關（check_call；schema 模式走 check_schema_call）→ 必填 → 要卡（needs_card、wants_confirm，含外部入口的寫入規則）
＝開一件 kind="call" 的任務、卡送到網頁的「🔌 外部呼叫」那一段、卡記得那件任務（tasks.CallWaker，不叫醒 AI）；
不用卡＝CaptureApi（via_ai：cli 工具同步跑完）執行，純文字與結構化資料交回呼叫者，帶按鈕的面板照常送到那一段。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from isdtelekit.core.registry import DANGER, WRITE

from synox.agent.capture import CaptureApi
from synox.guard import origin as guard_origin
from synox.hub import protocol as P
from synox.hub import tasks as tasks_mod

SEP = "__"


class HubCapture(CaptureApi):
    """CaptureApi＋拿得到工具信封的結構化那一份（給呼叫者的 data）。"""

    def payloads(self) -> List[Any]:
        with self._lock:
            return [payload for _idx, _message, payload in self._structured]


def split_name(tool: str, action: str = "") -> str:
    """("video", "download")／("video__download", "")／("/video_download"…不收) → "video__download"。"""
    tool = str(tool or "").strip()
    action = str(action or "").strip()
    if action:
        return f"{tool}{SEP}{action}"
    return tool


def effect_word(effect: str) -> str:
    return {WRITE: "write", DANGER: "danger"}.get(effect, "read")


def _field_info(f) -> Dict[str, Any]:
    out = {"name": f.name, "ask": str(getattr(f, "ask", "") or "")[:120], "required": bool(getattr(f, "required", False))}
    choices = tuple(getattr(f, "choices", ()) or ())
    if choices:
        out["choices"] = list(choices)[:20]
    kind = getattr(f, "kind", None)
    if isinstance(kind, str) and kind:
        out["kind"] = kind
    return out


def map_positional(node, named: Dict[str, Any], positional: List[str]) -> Dict[str, Any]:
    """沒寫名字的值（命令列 `synox call video download https://…`）照欄位順序填進還沒填的欄位；多的接在最後一個後面。
    沒有欄位的指令＝整串當 args。"""
    args = dict(named or {})
    rest = [str(x) for x in (positional or []) if str(x).strip()]
    if not rest:
        return args
    fields = [f for f in (node.fields or ()) if not getattr(f, "fresh_code", False)]
    if not fields:
        args["args"] = " ".join(([str(args["args"])] if args.get("args") else []) + rest)
        return args
    empty = [f.name for f in fields if not str(args.get(f.name, "")).strip()]
    for i, name in enumerate(empty):
        if not rest:
            break
        if i == len(empty) - 1:
            args[name] = " ".join(rest)
            rest = []
        else:
            args[name] = rest.pop(0)
    if rest and empty:
        args[empty[-1]] = (str(args.get(empty[-1], "")) + " " + " ".join(rest)).strip()
    return args


class Caller:
    """一個 hub service 一份。所有 SYNOX 的東西都經 service 拿（app、擁有者、卡桌、紀錄的那一段）。"""

    def __init__(self, service):
        self.service = service

    @property
    def app(self):
        return self.service.app

    # ── 清單 ──
    def visible(self, user, node) -> bool:
        from synox.agent.loop import ai_decision
        if node is None or node.is_group:
            return False
        if self.service.private_tool(node.path):
            return False
        with guard_origin.using(self.service.ai_origin(user)):
            decision = ai_decision(self.app, user, node)
        return decision is not None and decision.allowed

    def catalog(self, tool: str = "") -> Dict[str, Any]:
        """外部呼叫看得到的工具：{"tools": [{"name", "title", "actions": [...]}]}。tool＝只列這一個。"""
        from synox import health
        registry = self.app.registry
        user = self.service.owner()
        groups: Dict[str, Dict[str, Any]] = {}
        for node in registry.leaves():
            group = node.path.split(".", 1)[0]
            if tool and group != tool:
                continue
            if not self.visible(user, node):
                continue
            g = groups.get(group)
            if g is None:
                gnode = registry.node(group)
                title = str(getattr(gnode, "title", "") or group) if gnode is not None and gnode.is_group else group
                g = groups[group] = {"name": group, "title": title[:60], "actions": []}
            action = node.path[len(group) + 1:] if "." in node.path else node.path
            item = {"name": action.replace(".", SEP), "tool": node.path.replace(".", SEP),
                    "summary": str(node.summary or "")[:200], "effect": effect_word(node.effect),
                    "fields": [_field_info(f) for f in (node.fields or ()) if not getattr(f, "fresh_code", False)]}
            if any(getattr(f, "fresh_code", False) for f in (node.fields or ())) or node.policy.elevated:
                item["card"] = True
            try:
                if health.hidden(self.app, node.path, user) is not None:
                    item["unavailable"] = True
            except Exception:
                pass
            g["actions"].append(item)
        tools = sorted(groups.values(), key=lambda g: g["name"])
        if tool and not tools:
            return P.error("unknown_tool")
        return P.ok(tools=tools)

    # ── 執行 ──
    def call(self, name: str, named: Dict[str, Any], positional: List[str], client: str) -> Dict[str, Any]:
        from synox.agent import tools as tools_mod
        from synox.agent.loop import ai_decision
        user = self.service.owner()
        node = tools_mod.node_for(self.app.registry, name) if P.TOOL_RE.match(name.replace(SEP, "_")[:64] or "x") \
            else None
        if node is None:
            self.service.audit("hub_call", target=name, ok=False, code="unknown_tool", client=client)
            return P.error("unknown_tool")
        tool = node.path.replace(".", SEP)
        if self.service.private_tool(node.path):
            self.service.audit("hub_call", target=tool, ok=False, code="private_tool", client=client)
            return P.error("private_tool")
        with guard_origin.using(self.service.ai_origin(user)):
            return self._call(node, tool, named, positional, client, user, ai_decision)

    def _call(self, node, tool, named, positional, client, user, ai_decision) -> Dict[str, Any]:
        from synox import health
        from synox.agent import tools as tools_mod, validate as gate4
        from synox.agent.loop import needs_card
        from synox.packs import kit
        decision = ai_decision(self.app, user, node)
        if decision is None:
            self.service.audit("hub_call", target=tool, ok=False, code="denied", client=client)
            return P.error("denied")
        if not decision.allowed:
            self.service.audit("hub_call", target=tool, ok=False, code="unlock", client=client)
            return P.error("denied", f"{node.command} 要擁有者自己在電腦前解鎖之後打，外部呼叫不能做。")
        broken = health.hidden(self.app, node.path, user)
        if broken is not None:
            self.service.audit("hub_call", target=tool, ok=False, code="quarantined", client=client)
            return P.error("tool_failed", health.unavailable_line(node, broken))
        args = map_positional(node, named, positional)
        schema = gate4.schema_of(self.app, node)
        if schema is not None:
            structured, problem = gate4.check_schema_call(self.app, node, args, user, tool)
            if problem:
                self.service.audit("hub_call", target=tool, ok=False, code="gate4", client=client)
                return P.error("gate4", problem)
            argv: List[str] = []
        else:
            problem = gate4.check_call(self.app, node, args, user, tool)
            if problem:
                self.service.audit("hub_call", target=tool, ok=False, code="gate4", client=client)
                return P.error("gate4", problem)
            structured = None
            argv = tools_mod.to_argv(node, args)
            if node.wraps is not None:
                try:
                    found = node.inner(argv)
                except Exception:
                    return P.error("gate4", f"看不懂 {node.command} 裡要排的指令。")
                if found is not None and ai_decision(self.app, user, found[0]) is None:
                    self.service.audit("hub_call", target=tool, ok=False, code="denied", client=client)
                    return P.error("denied", f"{found[0].command} 外部呼叫不能用，也不能替你排。")
            if node.fields:
                _values, missing, errors = kit.parse_args(node.fields, argv, positional=0)
                missing = [f for f in missing if not f.fresh_code]
                if errors:
                    return P.error("gate4", "參數不對：" + "；".join(errors))
                if missing:
                    return P.error("gate4", "缺必填參數：" + "、".join(f"{f.name}（{f.ask}）" for f in missing))
        card = needs_card(node, argv) or gate4.wants_confirm(self.app, node)
        if card:
            return self._card(node, tool, argv, structured, client, user)
        return self._run(node, tool, argv, structured, client, user)

    def _card(self, node, tool, argv, structured, client, user) -> Dict[str, Any]:
        desk = self.service.desk()
        api = self.service.log_channel()
        if desk is None or api is None:
            self.service.audit("hub_call", target=tool, ok=False, code="needs_web", client=client)
            return P.error("needs_web", "這個動作要擁有者按核准卡，但 SYNOX 的網頁介面沒有開，所以不能做。")
        store = self.service.tasks
        task = store.new(kind="call", title=f"{node.command}", client=client, chat=api.chat, tool=tool,
                         status=P.INPUT_REQUIRED, note="等擁有者在這台電腦的網頁上按核准卡")
        waker = tasks_mod.CallWaker(store, task["id"], self.service.secrets_of)
        header = f"⚠️ 外部呼叫（自稱：{client}；任務 {task['id']}）想執行"
        try:
            if structured is not None:
                from synox.agent import validate as gate4
                from synox.packs import mcp_schema
                runner = gate4.schema_runner(self.app, node)
                lines = mcp_schema.describe(gate4.schema_of(self.app, node), structured)
                desk.request(api, api.tg_id, user, node, [], header=header, lines=lines, waker=waker,
                             run=lambda api2, chat2, clicker: runner(api2, chat2, clicker, structured))
            else:
                desk.request(api, api.tg_id, user, node, argv, header=header, waker=waker)
        except Exception:
            logging.exception("[HUB] could not send the approval card")
            store.update(task["id"], status=P.FAILED, error={"code": "internal", "message": "核准卡送不出去"})
            return P.error("internal", "核准卡送不出去。")
        self.service.audit("hub_call", target=tool, ok=True, code="card", client=client)
        out = P.ok(**{**tasks_mod.public(store.get(task["id"]) or task), "tool": tool})
        out["status"] = P.INPUT_REQUIRED
        out["text"] = "這個動作要擁有者在這台電腦的 SYNOX 網頁上按核准卡（「🔌 外部呼叫」那一段）。用 synox task " + \
                      task["id"] + " --wait 等結果。"
        return out

    def _run(self, node, tool, argv, structured, client, user) -> Dict[str, Any]:
        from synox import health
        from synox.hub.service import LazyLogChannel
        real = LazyLogChannel(self.service) if self.service.chats() is not None else self.service.null_channel()
        store = self.service.tasks
        tid = "t-" + __import__("secrets").token_hex(4)
        waker = tasks_mod.CallWaker(store, tid, self.service.secrets_of)
        capture = HubCapture(real, user.tg_id, waker=waker)
        try:
            if structured is not None:
                from synox.agent import validate as gate4
                gate4.schema_runner(self.app, node)(capture, user.tg_id, user, structured)
            else:
                node.fn(capture, user.tg_id, user, argv)
        except Exception as e:
            logging.exception("[HUB] tool %s failed", tool)
            capture.close()
            failure = health.failures.from_exception(e)
            try:
                health.observe_failure(self.app, capture, tool=node.path, pack=tool.split(SEP)[0], failure=failure,
                                       user=user)
            except Exception:
                pass
            self.service.audit("hub_call", target=tool, ok=False, code="tool_failed", client=client)
            return P.error("tool_failed", health.failures.ai_line(failure))
        if capture.carded or getattr(capture, "wanted_card", False):     # 工具執行中要確認（needs_confirm）
            text = capture.close()
            task = store.new(kind="call", title=node.command, client=client, chat=str(getattr(real, "chat", "") or ""),
                             tool=tool, status=P.INPUT_REQUIRED, note="工具要確認：等擁有者在網頁上按核准卡",
                             id=tid)
            self.service.audit("hub_call", target=tool, ok=True, code="card", client=client)
            out = P.ok(**{**tasks_mod.public(task), "tool": tool, "text": P.clip(text)})
            out["status"] = P.INPUT_REQUIRED
            return out
        text = capture.close()
        if capture.failure is not None:
            self.service.audit("hub_call", target=tool, ok=False, code="tool_failed", client=client)
            return P.error("tool_failed", health.failures.ai_line(capture.failure),
                           failure=self.service.failure_dict(capture.failure))
        pack = self.service.pack_of(node)
        if pack is not None and pack.manifest.kind == "python":
            try:
                health.observe_success(self.app, capture, node.path, user)
            except Exception:
                pass
        data = self.service.compact([p for p in capture.payloads()], user)
        if node.effect == WRITE:
            self.service.note(f"✍️ 外部呼叫（自稱：{client}）執行了 {node.command}（寫入）")
        self.service.audit("hub_call", target=tool, ok=True, code="ok", client=client)
        return P.ok(tool=tool, text=P.clip(self.service.scrub(text, user)), data=data, task=None)
