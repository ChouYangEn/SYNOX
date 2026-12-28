"""
外部入口的任務（ADR 0071 決定 5、11）：A（交辦給 SYNOX 的 AI）與 B 要等核准卡的那一件，都是一筆任務。

    {"id": "t-1a2b3c4d", "kind": "ai"|"call", "status": "working"|"input_required"|"completed"|"failed"|"cancelled",
     "title": "…", "client": "cli", "chat": "c12"|"hub", "created": …, "updated": …,
     "text": "交辦的那件事（只有 ai）", "tool": "video__download（只有 call）",
     "answer": "AI 的回答／工具的結果", "tools": [{"tool", "ok", "effect"}], "exit": "answered", "note": "排隊中…",
     "error": null|{"code", "message"}}

- 狀態名照 MCP Tasks；A 的狀態由 HubTurnHook 看那一段對話每一輪的出口（ADR 0048）來改。
- 存 data/hub/tasks.json.enc（保管箱；沒有保管箱＝只在記憶體），`{"schema_version": 1, "tasks": [...]}`（鏈 HUB_TASKS）。
  最近 KEEP 件、KEEP_DAYS 天。比這版新的檔＝只在記憶體、不寫回；解不開＝從空的開始（不蓋掉，改名 .corrupt-<時間>）。
- 「外部入口的這一段」：A 的那一段對話裡，外部入口發起的一輪與核准卡之後的叫醒輪，這個執行緒標記成 hub（gate.py 看），
  寫入也要卡；擁有者自己在網頁接著打的字照一般對話。
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from synox.datastore.migrate import Chain
from synox.datastore.versioned import TooNewError
from synox.hub import protocol as P

KEEP = 50
KEEP_DAYS = 14
KEEP_CHATS = 500                # 記得哪幾段對話是外部交辦的（任務紀錄清掉了也記得：那一段的寫入照樣要卡）
TITLE_MAX = 24
VAULT_NAME = "tasks"
MAX_PER_HOUR = 20
MAX_RUNNING = 1

HUB_TASKS = Chain("hub_tasks", current=1, title="外部入口的任務 hub/tasks.json.enc")
CHAT_RE = __import__("re").compile(r"^c\d{1,6}$")


@HUB_TASKS.step(0)
def _tasks_v0(data):
    """0 → 1：沒有版本號（不應該有人寫過）：tasks 不是清單＝空的；每一件要有 id 與看得懂的狀態。"""
    rows = data.get("tasks") if isinstance(data.get("tasks"), list) else []
    keep = [r for r in rows if isinstance(r, dict) and P.TASK_ID_RE.match(str(r.get("id", "")))
            and r.get("status") in P.STATES]
    chats = data.get("chats") if isinstance(data.get("chats"), list) else []
    chats = [c for c in chats if isinstance(c, str) and CHAT_RE.match(c)]
    chats += [r["chat"] for r in keep if r.get("kind") == "ai" and isinstance(r.get("chat"), str)
              and CHAT_RE.match(r["chat"]) and r["chat"] not in chats]
    return {"schema_version": 1, "tasks": keep, "chats": chats}


# 一輪的出口 → 任務狀態（設計稿第 6 節）
EXIT_STATUS = {
    "answered": P.COMPLETED,
    "carded": P.INPUT_REQUIRED, "asked": P.INPUT_REQUIRED, "fallback_ask": P.INPUT_REQUIRED,
    "cancelled": P.CANCELLED, "forced": P.CANCELLED,
    "wake_quiet": P.COMPLETED,
}


def status_of_exit(code: str, detail: str = "") -> str:
    if code == "out_of_steps" and detail == "summary":
        return P.COMPLETED
    return EXIT_STATUS.get(code, P.FAILED)


def title_of(text: str) -> str:
    line = next((x.strip() for x in str(text or "").splitlines() if x.strip()), "")
    return line if len(line) <= TITLE_MAX else line[:TITLE_MAX] + "…"


def public(task: Dict[str, Any]) -> Dict[str, Any]:
    """給呼叫者看的那一份（信封的欄位）。"""
    keys = ("kind", "status", "title", "client", "chat", "created", "updated", "answer", "tools", "exit", "note", "tool")
    out = {"task": task.get("id")}
    out.update({k: task.get(k) for k in keys if task.get(k) not in (None, "", [])})
    out["status_text"] = P.STATE_TEXT.get(task.get("status"), "")
    if task.get("error"):
        out["error"] = task["error"]
    return out


class TaskStore:
    """任務紀錄。執行緒安全。vault＝擁有者那把（data/hub 底下）；None＝只在記憶體。"""

    def __init__(self, data_dir: str, vault=None, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.RLock()
        self._vault = vault.at(os.path.join(data_dir, "hub")) if vault is not None else None
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._chats: List[str] = []                 # 外部交辦的那幾段對話（照時間，最多 KEEP_CHATS）
        self.writable = self._vault is not None
        self._started: List[float] = []            # 最近一小時開的 A 任務（只在記憶體）
        self._load()

    # ── 檔案 ──
    def _load(self) -> None:
        if self._vault is None:
            return
        try:
            raw = self._vault.load_json(VAULT_NAME, None)
        except Exception:
            logging.exception("[HUB] tasks.json.enc unreadable; starting empty (the file is kept aside)")
            self._set_aside()
            return
        if raw is None:
            return
        if not isinstance(raw, dict):
            return
        try:
            data = HUB_TASKS.upgrade_data(dict(raw), where="hub/tasks.json.enc")
        except TooNewError:
            logging.warning("[HUB] tasks.json.enc is from a newer SYNOX; keeping tasks in memory only")
            self.writable = False
            return
        except Exception:
            logging.exception("[HUB] tasks.json.enc could not be upgraded; starting empty")
            self.writable = False
            return
        for row in data.get("tasks") or []:
            if isinstance(row, dict) and P.TASK_ID_RE.match(str(row.get("id", ""))):
                if row.get("status") in (P.WORKING,) and row.get("kind") == "ai":
                    row.update(status=P.FAILED, note="SYNOX 重開了，這件沒做完（要重做請再交辦一次）",
                               error={"code": "internal", "message": "SYNOX 重開，中斷"})
                self._tasks[row["id"]] = row
        self._chats = [c for c in (data.get("chats") or []) if isinstance(c, str) and CHAT_RE.match(c)][-KEEP_CHATS:]
        self._prune()

    def _set_aside(self) -> None:
        try:
            path = self._vault.path(VAULT_NAME)
            os.replace(path, f"{path}.corrupt-{int(self._clock())}")
        except Exception:
            self.writable = False

    def _save(self) -> None:
        if self._vault is None or not self.writable:
            return
        rows = sorted(self._tasks.values(), key=lambda r: r.get("created") or 0)
        data = HUB_TASKS.upgrade_data({"schema_version": HUB_TASKS.current, "tasks": rows,
                                       "chats": list(self._chats)})
        try:
            self._vault.save_json(VAULT_NAME, data)
        except Exception:
            logging.exception("[HUB] could not save tasks.json.enc (kept in memory)")

    def _prune(self) -> None:
        now = self._clock()
        cutoff = now - KEEP_DAYS * 86400

        def when(r) -> float:                       # 沒有時間（舊檔）＝當作現在（不知道多舊，先留著）
            value = r.get("updated") or r.get("created")
            return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else now
        rows = sorted(self._tasks.values(), key=when, reverse=True)
        unfinished = [r for r in rows if r.get("status") not in P.FINAL]          # 還沒結束的一律留著（不會被擠掉）
        done = [r for r in rows if r.get("status") in P.FINAL and when(r) >= cutoff]
        keep = unfinished + done[:max(0, KEEP - len(unfinished))]
        self._tasks = {r["id"]: r for r in keep}

    # ── 操作 ──
    def new(self, *, kind: str, title: str, client: str, chat: str, id: Optional[str] = None,
            **fields) -> Dict[str, Any]:
        """一件新任務。id：呼叫端先產生好的（直接執行時卡片要先記得它）；沒給或格式不對或撞號＝新產生。"""
        now = self._clock()
        with self._lock:
            tid = id if isinstance(id, str) and P.TASK_ID_RE.match(id) and id not in self._tasks else ""
            while not tid or tid in self._tasks:
                tid = "t-" + secrets.token_hex(4)
            task = {"id": tid, "kind": kind, "status": P.WORKING, "title": title, "client": client, "chat": chat,
                    "created": now, "updated": now, "answer": "", "tools": [], "exit": "", "note": "", "error": None}
            task.update(fields)
            self._tasks[tid] = task
            if kind == "ai" and isinstance(chat, str) and CHAT_RE.match(chat) and chat not in self._chats:
                self._chats = (self._chats + [chat])[-KEEP_CHATS:]
            self._prune()
            self._save()
            return dict(task)

    def is_chat(self, chat: str) -> bool:
        with self._lock:
            return chat in self._chats

    def get(self, tid: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            found = self._tasks.get(str(tid or ""))
            return dict(found) if found is not None else None

    def update(self, tid: str, **fields) -> Optional[Dict[str, Any]]:
        with self._lock:
            found = self._tasks.get(str(tid or ""))
            if found is None:
                return None
            found.update(fields)
            found["updated"] = self._clock()
            self._save()
            return dict(found)

    def recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = sorted(self._tasks.values(), key=lambda r: r.get("created") or 0, reverse=True)
            return [dict(r) for r in rows[:max(1, min(int(limit), KEEP))]]

    def by_chat(self, chat: str, kind: str = "ai") -> Optional[Dict[str, Any]]:
        with self._lock:
            for row in self._tasks.values():
                if row.get("chat") == chat and row.get("kind") == kind:
                    return dict(row)
        return None

    def allow_start(self) -> bool:
        """這一小時還能不能再開一件 A 任務（MAX_PER_HOUR）。能＝順便記下這一次。"""
        now = self._clock()
        with self._lock:
            self._started = [t for t in self._started if now - t < 3600]
            if len(self._started) >= MAX_PER_HOUR:
                return False
            self._started.append(now)
            return True

    def expire_cards(self, ttl: float) -> List[str]:
        """B 等核准卡的那一件，卡過期了還沒人按＝失敗。回改了哪幾件。"""
        now = self._clock()
        out = []
        with self._lock:
            for row in self._tasks.values():
                if row.get("kind") == "call" and row.get("status") == P.INPUT_REQUIRED and \
                        now - float(row.get("created") or now) > ttl + 60:
                    row.update(status=P.FAILED, updated=now, note="核准卡過期了，沒有人按",
                               error={"code": "expired", "message": "核准卡過期了（沒有人按），這個動作沒有執行。"})
                    out.append(row["id"])
            if out:
                self._save()
        return out


# ── B 等卡的那一件：卡記得它（approve.ApprovalDesk 的 waker 協定）──────────────

class CallWaker:
    """核准卡按了之後把結果記回任務（不叫醒 AI）。ApprovalDesk 會叫：after_card、note_card、note_expired、
    result_limit、secrets_of。"""

    def __init__(self, store: TaskStore, tid: str, secrets_fn: Callable[[Any], List[str]]):
        self.store = store
        self.tid = tid
        self._secrets = secrets_fn

    def after_card(self, api, chat_id, owner, outcome) -> None:
        if not outcome.executed:
            self.store.update(self.tid, status=P.CANCELLED, note=outcome.reason or "沒有執行",
                              error={"code": "denied", "message": outcome.reason or "沒有執行"})
            return
        if outcome.ok:
            self.store.update(self.tid, status=P.COMPLETED, answer=P.clip(outcome.result), note="擁有者按了 ✅")
        else:
            self.store.update(self.tid, status=P.FAILED, answer=P.clip(outcome.result), note="擁有者按了 ✅，但工具失敗",
                              error={"code": "tool_failed", "message": P.clip(outcome.result, 300)})

    def note_card(self, chat_id, outcome, clicker=None, thread=None) -> None:
        self.store.update(self.tid, status=P.INPUT_REQUIRED, note=outcome.reason or "在等擁有者回答")

    def note_expired(self, payload, owner) -> None:
        self.store.update(self.tid, status=P.FAILED, note="核准卡過期了，沒有人按",
                          error={"code": "expired", "message": "核准卡過期了（沒有人按），這個動作沒有執行。"})

    @staticmethod
    def result_limit() -> int:
        return P.MAX_DATA_CHARS

    def secrets_of(self, user) -> List[str]:
        try:
            return list(self._secrets(user) or [])
        except Exception:
            return []


# ── A 的那一段對話：一輪的掛點與「這個執行緒是外部入口」的標記 ──────────────────

_local = threading.local()


def in_hub_turn() -> bool:
    """這個執行緒正在跑外部交辦的那一段對話的一輪（不管是誰開的：外部入口、核准後叫醒、重送、擁有者自己打的）。
    gate.py（寫入要卡）、AgentLoop.withheld（私人工具不給）看。"""
    return bool(getattr(_local, "task", None))


def mark(chat: Optional[str]) -> None:
    """標記／清掉這個執行緒（service 在開輪之前先標，系統提示與工具清單那一步就看得到）。"""
    _local.task = chat or None


def thread_of(ctx) -> str:
    key = getattr(ctx, "key", None)
    if not isinstance(key, tuple) or len(key) != 2 or not str(key[1]).startswith("thread:"):
        return ""
    return str(key[1])[len("thread:"):]


class HubTurnHook:
    """ADR 0048 的 TurnHook（鴨子型別，不 import kernel）：只觀察。
    on_turn_start：這一輪在外部交辦的那一段對話裡（service.is_hub_chat，任務紀錄清掉了也認得）→ 標記這個執行緒
    （**每一輪都標**：外部入口發起的、核准後的叫醒輪、「先問我」卡的重送、擁有者自己在那一段打的字——那一段的寫入一律要卡、
    私人工具一律不給）；任務狀態只在「外部入口發起／叫醒／任務在等人」時改，並記下開始時的對話 rev。
    on_turn_end：照出口改任務狀態、收這一輪送進那一段的 AI 回答與用過的工具（不帶參數）；清掉標記。"""
    name = "hub"
    order = 60

    def __init__(self, service):
        self.service = service

    def on_turn_start(self, ctx, info=None) -> None:
        if getattr(ctx, "parent", None) is not None:
            return
        chat = thread_of(ctx)
        if not chat or not self.service.is_hub_chat(chat):
            return
        _local.task = chat
        task = self.service.tasks.by_chat(chat)
        if task is None:
            return
        from synox.guard import origin as guard_origin
        hub_origin = self.service.from_hub(guard_origin.current())
        wake = getattr(ctx, "kind", "") == "wake"
        waiting = task.get("status") == P.INPUT_REQUIRED          # 擁有者在網頁回答 AI 的問題
        if not (hub_origin or wake or waiting):
            return
        ctx.hub_task = task["id"]
        ctx.hub_rev = self.service.chat_rev()
        self.service.tasks.update(task["id"], status=P.WORKING, note="在做")

    def on_turn_end(self, ctx) -> None:
        if getattr(ctx, "parent", None) is None:
            _local.task = None
        tid = getattr(ctx, "hub_task", None)
        if not tid:
            return
        status = status_of_exit(getattr(ctx, "exit", "") or "crash", getattr(ctx, "exit_detail", "") or "")
        answer = self.service.answer_since(tid, getattr(ctx, "hub_rev", 0))
        tools = []
        try:
            for e in list(ctx.ledger_view() or [])[:30]:
                tools.append({"tool": str(getattr(e, "tool", "")), "ok": bool(getattr(e, "ok", False)),
                              "effect": str(getattr(e, "effect", ""))})
        except Exception:
            pass
        fields: Dict[str, Any] = {"status": status, "exit": getattr(ctx, "exit", ""), "tools": tools}
        if answer:
            fields["answer"] = P.clip(answer)
        if status == P.INPUT_REQUIRED:
            fields["note"] = "等你在這台電腦的網頁上按核准卡或回答問題"
        elif status == P.FAILED:
            fields["error"] = {"code": "tool_failed" if getattr(ctx, "exit", "") in ("repeat_fail",) else "internal",
                               "message": f"這一輪結束在「{getattr(ctx, 'exit', '') or 'crash'}」"}
            fields["note"] = "沒有做完"
        else:
            fields["note"] = ""
            fields["error"] = None
        self.service.tasks.update(tid, **fields)
        self.service.task_finished(tid)
