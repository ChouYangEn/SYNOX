"""
外部入口在 SYNOX 這一端（ADR 0071）：runtime 任務 `system.hub` 每秒看一次收發資料夾、分派請求、回覆。

    hub.install(app, config, vault)        app.build 在 web.install 之後叫；app.extras["synox_hub"]＝HubService

- 開關在 hub/settings.py（預設關；只有網頁能開、終端機只能關）。關著＝任務不排（interval None）、不建資料夾、不讀。
- SYNOX 提權在跑＝整個不讀（paths.is_elevated）。收發資料夾不安全（連結、別人的）＝不讀。
- 每個請求：來源 `hub`（不是人）、身分擁有者；上限：每分鐘 PER_MINUTE、同時 INFLIGHT 個直接呼叫；
  ping／tools／task.* 在任務的執行緒上馬上做，call／task.start 丟 app.tasks。
- 每個請求（含被擋的）寫安全紀錄 data/security_audit.jsonl（種類、工具名、結果代號、自稱；不寫參數值）。
- A 的任務：一段新的網頁對話＋AgentLoop.run_turn（來源 hub）；同時 tasks.MAX_RUNNING 件，其他排隊；HubTurnHook 改狀態。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional

from synox.guard import origin as guard_origin
from synox.hub import gate, paths, protocol as P, tasks as tasks_mod
from synox.hub.call import Caller
from synox.hub.settings import HubSettings
from synox.hub.spool import Spool

TASK_ID, TASK_NAME = "system.hub", "📨 外部入口（命令列與其他 AI）"
INTERVAL = 1.0
SWEEP_EVERY = 60.0
LOG_TITLE = "🔌 外部呼叫"
TASK_PREFIX = "📨 "


class NullChannel:
    """沒有網頁介面時給 CaptureApi 的 real：帶按鈕的面板沒有地方送，丟掉（只記 log）。"""
    channel_name = "hub"
    thread = None

    def send_message(self, chat_id, text, reply_markup=None, **kw):
        logging.info("[HUB] a tool sent a message that has nowhere to go (no web UI)")
        return {"ok": True, "result": {"message_id": 0}}

    def __getattr__(self, name):
        def _nothing(*a, **kw):
            return {"ok": False}
        return _nothing


_CHANNEL_CLS = []


def _web_channel_cls():
    if _CHANNEL_CLS:
        return _CHANNEL_CLS[0]
    from synox.web.channel import WebChannel

    class HubChannel(WebChannel):
        """外部入口用的網頁頻道：跟一般的網頁對話一樣（channel_name 還是 web），多一個 hub_task 給 deferred 認
        （外部入口的輪不排延後重跑：重跑時來源不是 hub，寫入就不會出卡）。"""
        def __init__(self, store, tg_id, chat, home=None, task: str = ""):
            super().__init__(store, tg_id, chat, home=home)
            self.hub_task = task or "log"
    _CHANNEL_CLS.append(HubChannel)
    return HubChannel


class LazyLogChannel:
    """直接執行時給 CaptureApi 的 real：工具真的送了帶按鈕的面板、圖片…才建「🔌 外部呼叫」那一段（讀的呼叫不多一段對話）。"""
    channel_name = "web"

    def __init__(self, service):
        self._service = service
        self._real = None

    def _get(self):
        if self._real is None:
            self._real = self._service.log_channel() or NullChannel()
        return self._real

    def send_message(self, *a, **kw):
        return self._get().send_message(*a, **kw)

    def __getattr__(self, name):
        if name.startswith("__") or not hasattr(_web_channel_cls(), name):   # 網頁頻道沒有的（例如 wanted_card）：不建
            raise AttributeError(name)
        return getattr(self._get(), name)


class HubService:

    def __init__(self, app, config, vault=None, *, clock: Callable[[], float] = time.time,
                 elevated: Optional[Callable[[], bool]] = None, env: Optional[Dict[str, str]] = None):
        self.app = app
        self.config = config
        self.data_dir = config.data_dir
        self._clock = clock
        self.settings = HubSettings(self.data_dir, vault, clock)
        self.tasks = tasks_mod.TaskStore(self.data_dir, vault, clock)
        self.caller = Caller(self)
        self.root = paths.root_for(self.data_dir, env)
        self.spool = Spool(self.root, clock)
        self._elevated = elevated
        self._lock = threading.Lock()
        self._inflight = 0
        self._minute: Deque[float] = deque()
        self._ai_slots = threading.Semaphore(tasks_mod.MAX_RUNNING)
        self._cancelled: set = set()
        self._queued: set = set()                  # 排隊中、還沒開跑的 A 任務（跟 _cancelled 一起由 _lock 保護）
        self._prepared = False
        self._last_sweep = 0.0
        self.blocked = ""                       # 開著但不能收的原因（elevated／spool_unsafe）
        self.started = clock()

    # ── 開關 ──────────────────────────────────────────────────────────
    def elevated(self) -> bool:
        return paths.is_elevated(self._elevated)

    def write_allowed(self) -> bool:
        active, data = self.settings.active()
        return bool(active and data.get("write"))

    def status(self) -> Dict[str, Any]:
        active, data = self.settings.active()
        return {"enabled": active, "write": bool(data.get("write")) if active else False,
                "expires_at": data.get("expires_at") if active else None, "blocked": self.blocked if active else "",
                "elevated": self.elevated(), "ai": self.loop() is not None, "web": self.chats() is not None,
                "running": self._prepared}

    def on_change(self) -> None:
        """開關變了（網頁、終端機、到期）：任務排不排、state.json、清掉還沒處理的請求。"""
        active, _data = self.settings.active()
        rt = self._runtime()
        if rt is not None:
            try:
                if active:
                    self.register(rt)
                    self._ensure_hook()
                elif TASK_ID in rt.loop.tasks:
                    rt.loop.reschedule(TASK_ID, None)
            except Exception:
                logging.exception("[HUB] could not reschedule the hub task")
        if active:
            self._prepared = False                 # 下一次 tick 重新檢查資料夾、寫 state.json
            self.blocked = ""
            if rt is not None:
                try:
                    rt.loop.poke(TASK_ID)
                except Exception:
                    pass
        else:
            self._shut()

    def register(self, rt=None) -> None:
        """登記（或重新排）runtime 任務 system.hub：只有外部入口開著才登記——沒用過的 SYNOX 主控頁不會多一個任務。"""
        rt = rt or self._runtime()
        if rt is None:
            return
        if TASK_ID in rt.loop.tasks:
            rt.loop.reschedule(TASK_ID, INTERVAL)
        else:
            rt.loop.register(TASK_ID, TASK_NAME, fn=self.tick, interval=INTERVAL, timeout=30)

    def pending_tasks(self) -> bool:
        return any(t.get("status") in (P.WORKING, P.INPUT_REQUIRED) for t in self.tasks.recent(tasks_mod.KEEP))

    def _shut(self) -> None:
        with self._lock:                           # 排隊中、還沒開跑的外部任務一起取消
            dropped = list(self._queued)
            self._cancelled.update(dropped)
        for tid in dropped:
            self.tasks.update(tid, status=P.CANCELLED, note="外部入口關掉了，這件沒有做")
        if self._prepared or os.path.exists(os.path.join(self.root, paths.STATE)):
            if not paths.is_link_like(self.root):
                self.spool.clear()
        self._prepared = False

    # ── runtime 任務 ─────────────────────────────────────────────────
    def tick(self, ctx=None) -> str:
        active, data = self.settings.active()
        if not active:                             # 終端機 `synox hub off`、到期：收掉、不再每秒排
            self._shut()
            rt = self._runtime()
            if rt is not None and ctx is not None:
                try:
                    rt.loop.reschedule(TASK_ID, None)
                except Exception:
                    pass
            return "關著"
        if self.elevated():
            self._shut()
            if self.blocked != "elevated":
                self.audit("hub_blocked", target="", ok=False, code="elevated")
            self.blocked = "elevated"
            return "SYNOX 以系統管理員身分在跑：外部入口不收"
        if not self._prepared:
            why = self.spool.prepare()
            if why:
                if self.blocked != "spool_unsafe":
                    logging.warning("[HUB] the spool folder is not safe (%s); not reading it", why)
                    self.audit("hub_blocked", target="", ok=False, code="spool_" + why)
                self.blocked = "spool_unsafe"
                return "收發資料夾不安全：外部入口不收"
            self.blocked = ""
            self._prepared = True
            self.spool.write_state({"pid": os.getpid(), "started": self.started, "enabled": True,
                                    "write": bool(data.get("write")), "expires_at": data.get("expires_at"),
                                    "version": _version()})
        self._ensure_hook()
        now = self._clock()
        if now - self._last_sweep >= SWEEP_EVERY:
            self._last_sweep = now
            self.spool.sweep()
            try:
                self.tasks.expire_cards(float(getattr(self.app.timing, "confirm_ttl", 600) or 600))
            except Exception:
                logging.exception("[HUB] expiring card tasks failed")
        handled = 0
        for rid, req, problem in self.spool.claim():
            handled += 1
            if problem:
                if not self._rate_ok():                # 壞掉的請求也算進每分鐘上限；超過的不回、不記（不讓紀錄被灌爆）
                    continue
                code = "too_large" if problem == "too_large" else "bad_request"
                self.audit("hub_request", target="", ok=False, code=code)
                self.spool.respond(rid, P.error(code, f"{P.ERROR_TEXT[code]}（{problem}）"))
                continue
            self.dispatch(rid, req)
        return f"開著；這一次 {handled} 個請求" if handled else "開著"

    def _runtime(self):
        from synox import runtime
        return runtime.of(self.app)

    # ── 分派 ─────────────────────────────────────────────────────────
    def _rate_ok(self) -> bool:
        now = self._clock()
        with self._lock:
            while self._minute and now - self._minute[0] > 60:
                self._minute.popleft()
            if len(self._minute) >= P.PER_MINUTE:
                return False
            self._minute.append(now)
            return True

    def dispatch(self, rid: str, req: Dict[str, Any]) -> None:
        op = req["op"]
        client = P.clean_client(req.get("client"))
        args = req.get("args") or {}
        if not self._rate_ok():
            self.audit("hub_request", target=op, ok=False, code="rate_limited", client=client)
            self.spool.respond(rid, P.error("rate_limited"))
            return
        if op in (P.CALL, P.TASK_START):
            with self._lock:
                if op == P.CALL and self._inflight >= P.INFLIGHT:
                    busy = True
                else:
                    busy = False
                    if op == P.CALL:
                        self._inflight += 1
            if busy:
                self.audit("hub_request", target=op, ok=False, code="busy", client=client)
                self.spool.respond(rid, P.error("busy"))
                return

            def run() -> None:
                try:
                    self.spool.respond(rid, self.handle(op, args, client))
                finally:
                    if op == P.CALL:
                        with self._lock:
                            self._inflight -= 1
            try:
                self.app.tasks.run(run, name=f"hub-{op}")
            except Exception:
                logging.exception("[HUB] could not start a worker")
                if op == P.CALL:
                    with self._lock:
                        self._inflight -= 1
                self.spool.respond(rid, P.error("busy"))
            return
        self.spool.respond(rid, self.handle(op, args, client))

    def handle(self, op: str, args: Dict[str, Any], client: str) -> Dict[str, Any]:
        """一個請求 → 信封。來源 hub；任何例外都變成 internal（不洩漏例外訊息）。"""
        owner = self.owner()
        uid = int(getattr(owner, "tg_id", 0) or 0)
        try:
            with guard_origin.using(guard_origin.Origin("hub", uid, surface="hub")):
                return self._handle(op, args, client)
        except Exception as e:
            logging.exception("[HUB] %s failed", op)
            self.audit("hub_request", target=op, ok=False, code="internal", client=client)
            return P.error("internal", f"{P.ERROR_TEXT['internal']}（{type(e).__name__}）")

    def _handle(self, op: str, args: Dict[str, Any], client: str) -> Dict[str, Any]:
        if op == P.PING:
            st = self.status()
            return P.ok(version=_version(), write=st["write"], expires_at=st["expires_at"], ai=st["ai"], web=st["web"])
        if op == P.TOOLS:
            tool = str(args.get("tool") or "").strip()
            if tool and not P.TOOL_RE.match(tool):
                return P.error("unknown_tool")
            return self.caller.catalog(tool)
        if op == P.CALL:
            return self._op_call(args, client)
        if op == P.TASK_START:
            return self.start_task(args.get("text"), args.get("title"), client)
        if op == P.TASK_GET:
            task = self.tasks.get(str(args.get("id") or ""))
            if task is None or not P.TASK_ID_RE.match(task.get("id", "")):
                return P.error("not_found")
            return self._task_envelope(task)
        if op == P.TASK_LIST:
            try:
                limit = int(args.get("limit") or 20)
            except (TypeError, ValueError):
                limit = 20
            rows = [tasks_mod.public(t) for t in self.tasks.recent(limit)]
            return P.ok(tasks=rows)
        if op == P.TASK_CANCEL:
            return self.cancel_task(str(args.get("id") or ""), client)
        return P.error("bad_request")

    def _task_envelope(self, task: Dict[str, Any]) -> Dict[str, Any]:
        out = P.ok(**tasks_mod.public(task))
        out["status"] = task.get("status", P.WORKING)
        if task.get("status") in (P.FAILED,) and task.get("error"):
            out["ok"] = True                       # 請求本身成功；任務失敗看 status
            out["error"] = task["error"]
        return out

    def _op_call(self, args: Dict[str, Any], client: str) -> Dict[str, Any]:
        tool = str(args.get("tool") or "").strip().lower()
        action = str(args.get("action") or "").strip().lower()
        named = args.get("args") if isinstance(args.get("args"), dict) else {}
        positional = args.get("positional") if isinstance(args.get("positional"), list) else []
        if not tool or len(named) > P.MAX_ARGS or len(positional) > P.MAX_ARGS:
            return P.error("bad_request", "要給工具名；參數最多 32 個。")
        clean: Dict[str, Any] = {}
        nested_ok = self._nested_ok(tool, action)
        for k, v in named.items():
            if not isinstance(k, str) or not 0 < len(k) <= 64:
                return P.error("bad_request", "參數要是 欄位=值。")
            if isinstance(v, (dict, list)):
                if not nested_ok:
                    return P.error("bad_request", "這個工具的參數要是字串（欄位=值）。")
                clean[k] = v
                continue
            text = "" if v is None else str(v)
            if len(text) > P.MAX_ARG_CHARS:
                return P.error("too_large", f"參數 {k} 太長（最多 {P.MAX_ARG_CHARS} 字）。")
            clean[k] = text
        pos = [str(x) for x in positional if isinstance(x, (str, int, float)) and not isinstance(x, bool)]
        name = self.caller_name(tool, action)
        if not name:
            return P.error("unknown_tool")
        return self.caller.call(name, clean, pos, client)

    def _nested_ok(self, tool: str, action: str) -> bool:
        """巢狀參數只給 schema 模式的 MCP 工具（invariant 17）；其他一律字串。"""
        from synox.agent import tools as tools_mod, validate as gate4
        node = tools_mod.node_for(self.app.registry, self.caller_name(tool, action))
        return node is not None and gate4.schema_of(self.app, node) is not None

    @staticmethod
    def caller_name(tool: str, action: str) -> str:
        from synox.hub.call import split_name
        name = split_name(tool, action)
        return name if name and len(name) <= 128 and all(c.isalnum() or c == "_" for c in name) and \
            name[0].isalpha() else ""

    # ── A：任務 ──────────────────────────────────────────────────────
    def start_task(self, text: Any, title: Any, client: str) -> Dict[str, Any]:
        text = str(text or "").strip()
        if not text:
            return P.error("bad_request", "要交辦的事是空的。")
        if len(text) > P.MAX_TASK_TEXT:
            return P.error("too_large", f"太長了（最多 {P.MAX_TASK_TEXT} 字）。")
        loop = self.loop()
        if loop is None:
            self.audit("hub_task", target="", ok=False, code="no_ai", client=client)
            return P.error("no_ai")
        chats = self.chats()
        if chats is None:
            self.audit("hub_task", target="", ok=False, code="needs_web", client=client)
            return P.error("needs_web")
        if not self.tasks.allow_start():
            self.audit("hub_task", target="", ok=False, code="rate_limited", client=client)
            return P.error("rate_limited", f"這一小時交辦的任務太多了（最多 {tasks_mod.MAX_PER_HOUR} 件）。")
        from synox.web.server import mask_code
        owner = self.owner()
        uid = int(owner.tg_id)
        title_text = tasks_mod.title_of(str(title or "") or text)
        chat = chats.new_chat(uid, TASK_PREFIX + title_text)
        task = self.tasks.new(kind="ai", title=title_text, client=client, chat=chat["id"], text=text,
                              note="排隊中")
        chats.append(uid, chat["id"], "note",
                     f"📨 從命令列交辦的任務 {task['id']}（自稱：{client}；不是你在這裡打的字）。"
                     "AI 要寫入或做危險的事都會先出核准卡給你按。")
        chats.append(uid, chat["id"], "me", mask_code(text))
        api = _web_channel_cls()(chats, uid, chat["id"], home=getattr(self.app, "home", None), task=task["id"])
        self._ensure_hook()
        with self._lock:
            self._queued.add(task["id"])
        try:
            self.app.tasks.run(lambda: self._run_task(task["id"], api, owner, text), name="hub-task")
        except Exception:
            logging.exception("[HUB] could not start the task thread")
            self.tasks.update(task["id"], status=P.FAILED, error={"code": "busy", "message": P.ERROR_TEXT["busy"]})
            return P.error("busy")
        self.audit("hub_task", target=task["id"], ok=True, code="started", client=client)
        out = self._task_envelope(self.tasks.get(task["id"]) or task)
        out["status"] = P.WORKING
        return out

    def _run_task(self, tid: str, api, owner, text: str) -> None:
        with self._ai_slots:
            with self._lock:                       # 跟取消同一把鎖：取消落在這之前＝不跑；之後＝走正在跑的停
                self._queued.discard(tid)
                cancelled = tid in self._cancelled
                self._cancelled.discard(tid)
            if cancelled:
                return
            if not self.settings.active()[0] or self.elevated():     # 排隊的時候外部入口關掉、到期、提權了：不跑
                self.tasks.update(tid, status=P.CANCELLED, note="外部入口關掉了，這件沒有做")
                return
            loop = self.loop()
            if loop is None:
                self.tasks.update(tid, status=P.FAILED, error={"code": "no_ai", "message": P.ERROR_TEXT["no_ai"]})
                return
            self.tasks.update(tid, note="在做")
            uid = int(owner.tg_id)
            tasks_mod.mark(api.chat)               # 開輪之前就標記：系統提示與工具清單那一步就不給私人工具
            try:
                with guard_origin.using(guard_origin.Origin("hub", uid, surface="hub")):
                    try:
                        ticket = loop.reserve(api, uid, owner, text)
                        loop.run_turn(api, uid, owner, text, ticket=ticket)
                    except Exception:
                        logging.exception("[HUB] task %s: the turn crashed", tid)
            finally:
                tasks_mod.mark(None)
            task = self.tasks.get(tid)
            if task is not None and task.get("status") == P.WORKING:
                self.tasks.update(tid, status=P.FAILED, note="沒有做完",
                                  error={"code": "internal", "message": "這一輪沒有正常結束（看 SYNOX 的紀錄）"})

    def cancel_task(self, tid: str, client: str) -> Dict[str, Any]:
        task = self.tasks.get(tid)
        if task is None:
            return P.error("not_found")
        if task.get("status") in P.FINAL:
            return self._task_envelope(task)
        self.audit("hub_task", target=tid, ok=True, code="cancel", client=client)
        if task.get("kind") == "call":
            self.tasks.update(tid, status=P.CANCELLED, note="外部呼叫取消了（卡片之後按了也不會記回來）")
            return self._task_envelope(self.tasks.get(tid) or task)
        with self._lock:
            queued = tid in self._queued
            if queued:
                self._cancelled.add(tid)
        if queued:
            self.tasks.update(tid, status=P.CANCELLED, note="還在排隊就取消了")
            return self._task_envelope(self.tasks.get(tid) or task)
        loop = self.loop()
        chats = self.chats()
        if loop is None or chats is None or not getattr(loop, "steering", False):
            out = self._task_envelope(task)
            out["text"] = "SYNOX 的「插話與中斷」沒有開，這一輪跑完才會停。"
            return out
        from synox.agent import stop
        owner = self.owner()
        api = _web_channel_cls()(chats, int(owner.tg_id), task["chat"], home=getattr(self.app, "home", None),
                                 task=tid)
        said = stop.request(loop, api, int(owner.tg_id), owner, source="command")
        out = self._task_envelope(self.tasks.get(tid) or task)
        out["text"] = said
        return out

    # ── 給 call.py／tasks.py 用的 ─────────────────────────────────────
    def owner(self):
        registry = self.app.registry
        return self.app.users.get_or_create(int(registry.owner_id or 0))

    @staticmethod
    def from_hub(o) -> bool:
        return gate.from_hub(o)

    def ai_origin(self, user):
        uid = int(getattr(user, "tg_id", 0) or 0)
        return guard_origin.Origin("ai", uid, surface="ai", on_behalf=guard_origin.Origin("hub", uid, surface="hub"))

    def private_tool(self, path: str) -> bool:
        """pack.json agent.remote: false 的工具（ADR 0056）：外部入口一律不給（決定 8）。"""
        from synox.agent import skillload
        packs = (getattr(self.app, "extras", None) or {}).get("synox_packs", []) or []
        try:
            private = skillload.private_packs(packs)
        except Exception:
            return True
        return skillload.in_groups(path, [g for g in private.values() if g])

    def loop(self):
        return (getattr(self.app, "extras", None) or {}).get("synox_agent")

    def desk(self):
        return (getattr(self.app, "extras", None) or {}).get("synox_approval_desk")

    def chats(self):
        ui = (getattr(self.app, "extras", None) or {}).get("synox_web")
        if ui is None or not getattr(ui, "enabled", False):
            return None
        return getattr(ui, "chats", None)

    def log_channel(self):
        """「🔌 外部呼叫」那一段（直接執行的核准卡、面板、寫入的紀錄）。沒有網頁＝None。"""
        chats = self.chats()
        if chats is None:
            return None
        uid = int(self.owner().tg_id)
        found = next((c for c in chats.list_chats(uid) if c.get("title") == LOG_TITLE), None)
        chat = found or chats.new_chat(uid, LOG_TITLE)
        return _web_channel_cls()(chats, uid, chat["id"], home=getattr(self.app, "home", None))

    @staticmethod
    def null_channel():
        return NullChannel()

    def note(self, text: str) -> None:
        api = self.log_channel()
        if api is None:
            return
        try:
            api.store.append(api.tg_id, api.chat, "note", text)
        except Exception:
            logging.exception("[HUB] could not write the log line")

    def secrets_of(self, user) -> List[str]:
        try:
            from synox.agent.room import stored_secrets
            return stored_secrets(self.app, user)
        except Exception:
            return []

    def scrub(self, text: str, user) -> str:
        from synox.agent import structured
        try:
            return structured.scrub(text, self.secrets_of(user))
        except Exception:
            return text

    def compact(self, payloads: List[Any], user) -> Any:
        """工具信封的結構化那一份（ai 或 data）→ 遮掉 secret、截成合法 JSON（MAX_DATA_CHARS）。沒有＝None。"""
        import json
        from synox.agent import structured
        if not payloads:
            return None
        value = payloads[-1] if len(payloads) == 1 else payloads
        try:
            value = structured.scrub(value, self.secrets_of(user))
            return json.loads(structured.compact(value, P.MAX_DATA_CHARS))
        except Exception:
            logging.exception("[HUB] could not compact the structured result")
            return None

    @staticmethod
    def failure_dict(f) -> Dict[str, Any]:
        try:
            return {"code": f.code, "reason": str(f.reason or "")[:300], "retry": f.retry_text()}
        except Exception:
            return {}

    def pack_of(self, node):
        group = node.path.split(".", 1)[0]
        return next((p for p in (self.app.extras.get("synox_packs", []) or []) if p.manifest.group == group), None)

    def is_hub_chat(self, chat: str) -> bool:
        """這一段對話是外部交辦的嗎：任務紀錄記得（清掉了也記得，最多 KEEP_CHATS 段），或標題是「📨 …」（沒有保管箱、
        重開之後也認得；擁有者自己的對話標題以「📨」開頭＝也當作是，只會比較嚴）。"""
        if not chat:
            return False
        if self.tasks.is_chat(chat):
            return True
        chats = self.chats()
        if chats is None:
            return False
        try:
            found = chats.get(int(self.owner().tg_id), chat)
        except Exception:
            return False
        return bool(found and str(found.get("title") or "").startswith(TASK_PREFIX.strip()))

    def chat_rev(self) -> int:
        chats = self.chats()
        if chats is None:
            return 0
        try:
            return int(chats.rev(int(self.owner().tg_id)))
        except Exception:
            return 0

    def answer_since(self, tid: str, rev: int) -> str:
        """這件任務的那一段對話裡，rev 之後 AI 送的字（不含核准卡這種帶按鈕的、不含小字）。"""
        chats = self.chats()
        task = self.tasks.get(tid)
        if chats is None or task is None:
            return ""
        try:
            messages, _rev = chats.events(int(self.owner().tg_id), task["chat"], int(rev or 0))
        except Exception:
            return ""
        texts = [str(m.get("text") or "") for m in messages
                 if m.get("from") == "bot" and not m.get("buttons") and not m.get("hidden")]
        return "\n\n".join(t for t in texts if t.strip())

    def task_finished(self, tid: str) -> None:
        logging.info("[HUB] task %s ended a turn", tid)

    def audit(self, event: str, *, target: str = "", ok: bool = True, code: str = "", client: str = "") -> None:
        from synox import guard
        g = guard.of(self.app)
        if g is None:
            return
        try:
            g.audit.write(event, by=int(getattr(self.owner(), "tg_id", 0) or 0), origin="hub",
                          target=(f"{client}/{target}" if client else target)[:80], ok=ok, code=code)
        except Exception:
            logging.exception("[HUB] audit write failed")

    def stop(self) -> None:
        """關 SYNOX：拿掉 state.json（命令列就知道沒在跑）；還沒處理的請求留著（120 秒後自然作廢）。"""
        if self._prepared and not paths.is_link_like(self.root):
            self.spool.remove_state()
        self._prepared = False

    def _ensure_hook(self) -> None:
        loop = self.loop()
        if loop is None:
            return
        hooks = getattr(loop, "hooks", None)
        if isinstance(hooks, list) and not any(getattr(h, "name", "") == "hub" for h in hooks):
            loop.add_hook(tasks_mod.HubTurnHook(self))


def _version() -> str:
    try:
        from synox import __version__
        return str(__version__)
    except Exception:
        return ""


def of(app) -> Optional[HubService]:
    return (getattr(app, "extras", None) or {}).get(gate.EXTRAS_KEY)


def install(app, config, vault=None, **kw) -> Optional[HubService]:
    """app.build 叫（web.install 之後）。建 HubService；開著才登記 runtime 任務、掛 AI 的一輪的掛點。不建資料夾。"""
    try:
        service = HubService(app, config, vault, **kw)
    except Exception:
        logging.exception("[HUB] could not set up the external entry (it stays off)")
        return None
    app.extras[gate.EXTRAS_KEY] = service
    active, _data = service.settings.active()
    if active or service.pending_tasks():        # 關著又沒有等著的任務＝AI 的一輪一個掛點都不多（一字不變）
        service._ensure_hook()
    if active:
        service.register()                       # 關著不登記任務（主控頁不多一行）；網頁打開時才登記
    on_stop = getattr(app, "on_stop", None)
    if isinstance(on_stop, list):
        on_stop.append(lambda _app: service.stop())
    return service
