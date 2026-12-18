"""
AI 助理一輪的追蹤檔（docs/adr/0048 §6）：出事時回頭看 AI 每一步做了什麼。

    <data>/agent_trace/<YYYY-MM-DD>.jsonl      一行一個 JSON：{"v": 1, "ts": …, "turn": "<turn id>", "stage": …, …}

- 每一輪一個 turn id（kernel.TurnContext），每一階段一行（STAGE_FIELDS）；子輪的每一行多一個 "parent"。
- **參數值永遠不落檔**：工具呼叫只記 arg_shape（欄位名與長度）。例外只記類別名、不記訊息。系統提示、soul.md、圖、
  附件內容、分隔符的 nonce、卡片結果、金鑰都不寫。
- 預設也不記自由文字（使用者的話、工具結果、回答）。config `agent.trace_text: true` 才多三個欄位（各最多 2000 字）；
  工具宣告「內容不寫」（pack.json `agent.trace: "omit"`；SYNOX 自己的：OMIT_GROUPS 與有驗證碼欄位的節點）＝換成
  「〔不寫：N 字〕」，碰過那種工具的那一輪連回答也不寫。
- 開關：config `agent.trace`（預設開）；loop 沒拿到 agent 設定（測試、評測、臨時建的 loop）＝NullTrace，什麼都不寫。
- 保留：每天第一次寫的時候刪掉早於 `agent.trace_days` 天的檔（0＝不刪）。
- 寫不進去（OSError）：當天第一次記一行 WARNING，之後安靜；**絕不讓一輪壞掉**。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import date, datetime, timedelta
from typing import List, Optional

VERSION = 1
FOLDER = "agent_trace"
TEXT_MAX = 2000
OMIT_GROUPS = ("unlock",)               # SYNOX 自己的節點：內容一律不寫（解鎖）
DEFAULT_DAYS = 30
EXTRAS_KEY = "synox_tracer"

STAGE_FIELDS = {
    "turn.start": ("chat", "key", "kind", "depth", "model", "native", "tools", "tools_all", "history", "images",
                   "files", "quote", "chars", "limits"),
    # context 預算開著時，每次叫模型之前一行（docs/adr/0058）：只有數字（估的 tokens、裁了幾則），沒有任何內容
    "context.fit": ("step", "purpose", "limit", "source", "reply", "tools", "budget", "fixed", "room", "before", "after",
                    "dropped_turns", "omitted_results", "cut_chars", "soul_dropped", "over"),
    "model.call": ("step", "retry", "purpose", "messages"),
    "model.reply": ("step", "ms", "calls", "chars", "finish", "usage", "warnings"),
    "tool.call": ("step", "tool", "args", "recovered"),
    "tool.result": ("step", "tool", "outcome", "ok", "carded", "ms", "chars", "receipts", "capped"),
    "gate.claim": ("step", "reason", "action", "retries"),
    "turn.end": ("exit", "detail", "ms", "steps", "retries", "tool_calls", "usage", "sent"),
    "turn.error": ("where", "type"),
    "turn.stop": ("force", "source", "dropped"),       # 使用者叫停／強制停（docs/adr/0051）：不寫誰、不寫排掉的字
}
TEXT_FIELDS = {"turn.start": "prompt", "tool.result": "text", "turn.end": "reply"}
ERROR_EXITS = ("crash", "adapter_crash", "llm_error", "fallback_ask", "vision_failed")


def omitted(n: int) -> str:
    return f"〔不寫：{int(n)} 字〕"


def clip(text) -> str:
    text = "" if text is None else str(text)
    return text if len(text) <= TEXT_MAX else text[:TEXT_MAX] + "…"


def usage_of(usage) -> dict:
    usage = usage or {}
    return {"input": int(usage.get("input", 0) or 0), "output": int(usage.get("output", 0) or 0)}


def key_kind(key, kind: str = "") -> str:
    """對話鍵 → 種類（不寫段的 id）：room｜thread｜group｜dm。"""
    if kind == "room":
        return "room"
    if isinstance(key, tuple):
        return "thread" if len(key) > 1 and str(key[1]).startswith("thread:") else "group"
    return "dm"


class Tracer:
    """一個 app 一個（app.extras["synox_tracer"]）：一把鎖、附加寫入、每天第一次寫的時候清舊檔。"""

    def __init__(self, folder: str, days: int = DEFAULT_DAYS):
        self.folder = folder
        self.days = days
        self._lock = threading.Lock()
        self._pruned = ""                # 哪一天清過了
        self._warned = ""                # 哪一天已經警告過寫不進去

    def write(self, record: dict) -> None:
        now = datetime.now()
        day = now.strftime("%Y-%m-%d")
        with self._lock:
            try:
                line = json.dumps({"v": VERSION, "ts": now.isoformat(timespec="milliseconds"), **record},
                                  ensure_ascii=False, default=str)
                os.makedirs(self.folder, exist_ok=True)
                if self._pruned != day:
                    self._prune(now.date())
                    self._pruned = day
                with open(os.path.join(self.folder, day + ".jsonl"), "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except (OSError, ValueError) as e:      # ValueError：寫不出來的值（例如循環參照）、資料夾路徑壞掉
                if self._warned != day:
                    self._warned = day
                    logging.warning("[AGENT] trace: could not write %s (%s); trace is off for today",
                                    self.folder, type(e).__name__)

    def _prune(self, today: date) -> None:
        if not self.days or self.days <= 0:
            return
        cutoff = (today - timedelta(days=int(self.days))).strftime("%Y-%m-%d")
        for name in os.listdir(self.folder):
            stem, ext = os.path.splitext(name)
            if ext == ".jsonl" and _is_day(stem) and stem < cutoff:
                try:
                    os.remove(os.path.join(self.folder, name))
                except OSError:
                    pass


def _is_day(stem: str) -> bool:
    try:
        datetime.strptime(stem, "%Y-%m-%d")
        return True
    except ValueError:
        return False


class NullTrace:
    """追蹤關掉：什麼都不寫。"""
    enabled = False
    text = False
    touched_omit = False

    def event(self, stage: str, **fields) -> None:
        pass

    def note_reply(self, text) -> None:
        pass

    def touch_omit(self) -> None:
        pass

    def child(self, turn_id: str, parent: str) -> "NullTrace":
        return self

    def end(self, ctx) -> None:
        pass


NULL = NullTrace()


class TurnTrace:
    """綁一輪：每一行都帶這一輪的 turn id（子輪另帶 parent）。text＝agent.trace_text。"""
    enabled = True

    def __init__(self, tracer: Tracer, turn_id: str, *, parent: Optional[str] = None, text: bool = False):
        self.tracer = tracer
        self.turn_id = turn_id
        self.parent = parent
        self.text = bool(text)
        self.touched_omit = False        # 這一輪碰過「內容不寫」的工具：回答也不寫
        self.reply: Optional[str] = None  # 這一輪記進記憶的回答（只有 text 開著才用）

    def event(self, stage: str, **fields) -> None:
        record = {"turn": self.turn_id, "stage": stage}
        if self.parent:
            record["parent"] = self.parent
        record.update(fields)
        try:
            self.tracer.write(record)
        except Exception:                # 追蹤絕不讓一輪壞掉
            logging.exception("[AGENT] trace write failed (ignored)")

    def note_reply(self, text) -> None:
        self.reply = None if text is None else str(text)

    def touch_omit(self) -> None:
        self.touched_omit = True

    def child(self, turn_id: str, parent: str) -> "TurnTrace":
        """子輪（docs/adr/0052）：同一個檔、帶 parent；父輪已經碰過「內容不寫」的工具＝子輪也當碰過（任務說明與回覆只寫長度）。"""
        out = TurnTrace(self.tracer, turn_id, parent=parent, text=self.text)
        out.touched_omit = self.touched_omit
        return out

    def end(self, ctx) -> None:
        fields = {"exit": ctx.exit, "detail": ctx.exit_detail, "ms": int(ctx.elapsed * 1000),
                  "steps": ctx.steps_used, "retries": ctx.retries, "tool_calls": ctx.tool_calls,
                  "usage": usage_of(ctx.usage), "sent": list(ctx.sent)}
        if self.text and self.reply is not None:
            fields["reply"] = omitted(len(self.reply)) if self.touched_omit else clip(self.reply)
        self.event("turn.end", **fields)


# ── 開與設定 ─────────────────────────────────────────────────────────

def settings_of(agent) -> dict:
    """loop.agent（config 的 agent 區塊）→ 追蹤要的三個值。None／{}＝關。"""
    agent = agent if isinstance(agent, dict) else {}
    if not agent:
        return {"trace": False, "trace_text": False, "trace_days": DEFAULT_DAYS}
    try:
        days = int(agent.get("trace_days", DEFAULT_DAYS))
    except (TypeError, ValueError):
        days = DEFAULT_DAYS
    return {"trace": agent.get("trace", True) is True, "trace_text": agent.get("trace_text") is True,
            "trace_days": max(0, days)}


def tracer_of(app) -> Tracer:
    """這個 app 的 Tracer（懶建）；資料夾＝app.config.path("agent_trace")。"""
    extras = app.extras
    found = extras.get(EXTRAS_KEY)
    if not isinstance(found, Tracer):
        found = extras[EXTRAS_KEY] = Tracer(app.config.path(FOLDER))
    return found


def for_turn(app, agent, turn_id: str):
    """開一輪的追蹤：agent.trace 關、或 loop 沒拿到 agent 設定＝NULL（不建資料夾、不寫）。"""
    settings = settings_of(agent)
    if not settings["trace"]:
        return NULL
    tracer = tracer_of(app)
    tracer.days = settings["trace_days"]
    return TurnTrace(tracer, turn_id, text=settings["trace_text"])


def omit_tool(app, tool: str) -> bool:
    """這個工具的內容不寫進追蹤：pack.json agent.trace == "omit"、SYNOX 自己的 OMIT_GROUPS、有驗證碼欄位的節點。
    查不到＝不 omit（工具名本身照寫）。"""
    try:
        from synox.agent import tools as tools_mod
        node = tools_mod.node_for(app.registry, tool)
        group = (node.path if node is not None else str(tool).split(tools_mod.SEP, 1)[0]).split(".", 1)[0]
        if group in OMIT_GROUPS:
            return True
        if node is not None and any(getattr(f, "fresh_code", False) for f in node.fields):
            return True
        for pack in (getattr(app, "extras", {}) or {}).get("synox_packs", []):
            if pack.manifest.group == group:
                return ((getattr(pack.manifest, "agent", None) or {}).get("trace") == "omit")
    except Exception:
        logging.exception("[AGENT] trace: could not tell whether %s is omitted (writing nothing for it)", tool)
        return True
    return False


# ── 讀 ───────────────────────────────────────────────────────────────

def _folder_of(where) -> str:
    if isinstance(where, str):
        return where
    return where.config.path(FOLDER)


def _read_day(folder: str, day: str) -> List[dict]:
    path = os.path.join(folder, day + ".jsonl")
    out: List[dict] = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue                      # 壞掉的行跳過
                if isinstance(record, dict):
                    out.append(record)
    except OSError:
        return []
    return out


def turn_events(where, turn_id: str, days: int = 2) -> List[dict]:
    """一輪（與它的子輪）的每一行，照時間順序；where＝app 或追蹤資料夾。找最近 days 天的檔。"""
    folder = _folder_of(where)
    today = date.today()
    out: List[dict] = []
    for back in range(max(1, int(days)) - 1, -1, -1):
        day = (today - timedelta(days=back)).strftime("%Y-%m-%d")
        out += [r for r in _read_day(folder, day) if r.get("turn") == turn_id or r.get("parent") == turn_id]
    return out


def day_totals(where, day: str) -> dict:
    """某一天：幾輪、幾次工具、幾輪出錯（出口是錯誤，或有 turn.error 那一行）。"""
    records = _read_day(_folder_of(where), day)
    ends = [r for r in records if r.get("stage") == "turn.end"]
    bad = {r.get("turn") for r in ends if r.get("exit") in ERROR_EXITS}
    bad |= {r.get("turn") for r in records if r.get("stage") == "turn.error"}
    return {"turns": len(ends), "tool_calls": sum(1 for r in records if r.get("stage") == "tool.call"),
            "errors": len(bad)}


# ── 追蹤的 hook（loop 在 __init__ 登記一次，order 10）──────────────────────

def _hook_base():
    from synox.agent.kernel import TurnHook
    return TurnHook


class TraceHook(_hook_base()):
    """把掛點變成追蹤檔的一行。狀態都在 ctx.trace 上（NullTrace＝什麼都不做）。turn.end 由 loop 的 _close_turn 寫。"""
    name = "trace"
    order = 10

    def __init__(self, loop):
        self.loop = loop

    def on_turn_start(self, ctx, info) -> None:
        if not ctx.trace.enabled:
            return
        fields = {"chat": ctx.chat_id, "key": key_kind(ctx.key, ctx.kind), "kind": ctx.kind, "depth": ctx.depth,
                  "model": info.model, "native": info.native, "tools": info.tools, "tools_all": info.tools_all,
                  "history": info.history, "images": info.images, "files": info.files, "quote": info.quote,
                  "chars": info.chars, "limits": ctx.limits.as_dict()}
        if ctx.trace.text:              # 叫醒輪的「使用者訊息」是系統事件（含卡片結果的記號）：只寫長度
            hide = ctx.kind == "wake" or ctx.trace.touched_omit   # 子輪繼承父輪碰過「內容不寫」的工具：任務說明也只寫長度
            fields["prompt"] = omitted(len(info.prompt or "")) if hide else clip(info.prompt)
        ctx.trace.event("turn.start", **fields)

    def before_model(self, ctx, messages, purpose) -> None:
        if ctx.trace.enabled:
            ctx.trace.event("model.call", step=ctx.steps_used, retry=ctx.retries, purpose=purpose,
                            messages=len(messages or ()))

    def after_model(self, ctx, info) -> None:
        if ctx.trace.enabled:
            ctx.trace.event("model.reply", step=info.step, ms=info.ms, calls=info.calls, chars=info.chars,
                            finish=info.finish, usage=usage_of(info.usage), warnings=info.warnings)

    def before_tool(self, ctx, call, step) -> None:
        if ctx.trace.enabled:
            from synox.agent.loop import arg_shape
            ctx.trace.event("tool.call", step=step, tool=call.name, args=arg_shape(call.args),
                            recovered=bool(ctx.recovered))

    def after_tool(self, ctx, info) -> None:
        if not ctx.trace.enabled:
            return
        fields = {"step": info.step, "tool": info.tool, "outcome": info.outcome, "ok": info.ok,
                  "carded": info.carded, "ms": info.ms, "chars": info.chars, "receipts": info.receipts,
                  "capped": info.capped}
        hidden = omit_tool(self.loop.app, info.tool)
        if info.tool == "system__delegate" and ctx.trace.touched_omit:   # 子輪碰過「內容不寫」的工具（docs/adr/0052）
            hidden = True
        if hidden:
            ctx.trace.touch_omit()
        if ctx.trace.text:
            fields["text"] = omitted(len(info.text or "")) if hidden else clip(info.text)
        ctx.trace.event("tool.result", **fields)


__all__ = ["NULL", "NullTrace", "STAGE_FIELDS", "TraceHook", "Tracer", "TurnTrace", "day_totals", "for_turn",
           "omit_tool", "turn_events"]
