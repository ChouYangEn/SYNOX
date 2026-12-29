"""
排程與自動化的總表（agenda，docs/adr/0061、docs/runtime-api.md「GET /api/agenda」）：時間或事件會觸發的每一件事，一個模型。

    agenda.collect(app, user, is_owner=…, can_alarm=…, can_command=…)  →  {"agenda": 1, "generated_at", "next", "items"}

**只讀、只轉換**：每個來源一個 adapter（下面的 _alarms、_commands、_retries、_heartbeat、_tasks、_rules、_pending、
_pack），讀它本來就有的 view／清單，換成同一種項目；不改來源怎麼運作、不存任何東西。動作在 runtime/agenda_api.py，
一律轉交那個來源本來的 API／函式（同一套權限）。

項目（版本 AGENDA_VERSION；只加欄位不改意思，要改意思＝升版本）：

    {"id": "alarm:12", "kind": "alarm", "source": "core", "title": "倒垃圾",
     "next_at": "2026-11-13T08:00:00+08:00" | null, "every": "每天 08:00" | null,
     "trigger": {"type": "time" | "interval" | "event", "event": "pack.diary#diary-image 變成 ok" | null},
     "state": "active" | "paused" | "blocked" | "waiting" | "done",
     "last_at": ISO | null, "last_result": "ok" | "failed" | "pending" | "blocked" | "skipped" | null,
     "owner": 使用者 id | null（系統的）, "actions": ["run_now", "pause", …], "detail": "一行說明" | ""}

kind：alarm（⏰ 提醒）｜task（排程指令 /schedule_*、背景任務）｜heartbeat（心跳）｜rule（連動規則；pack 的 on 也是）
｜pending（等你處理：連動留給心跳的、pack 排程要你確認的）｜retry（AI 恢復後要重跑的那句）｜pack_schedule（pack 的 schedule）。
source：core 或 pack:<名字>。

誰看得到什麼（不是另一套權限，照各來源本來的規則）：
- 提醒、排程指令、AI 重跑：只有這個人自己的（伺服器版每人一份；跟 /api/alarms、/schedule_list、/ai_retry_list 一樣）。
- 心跳、背景任務、連動、pack 的排程與自動化：只有擁有者（跟 /api/runtime/ 一樣：is_owner）。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, List, Optional

AGENDA_VERSION = 1
KINDS = ("alarm", "task", "heartbeat", "rule", "pending", "retry", "pack_schedule")
STATES = ("active", "paused", "blocked", "waiting", "done")
ACTIONS = ("run_now", "pause", "resume", "delete", "dismiss", "reset")
TRIGGERS = ("time", "interval", "event")
TITLE_MAX = 80
NEXT_KINDS = ("alarm", "pack_schedule")      # 「下一個…」：提醒、排程指令（command:）、pack 的排程（不算心跳與系統任務）


def _iso(ts) -> Optional[str]:
    from synox.runtime.loop import iso
    return iso(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else None


def _title(text) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX] + "…"


def item(id: str, kind: str, title: str, *, source: str = "core", next_at: Optional[str] = None,
         every: Optional[str] = None, trigger: str = "time", event: Optional[str] = None, state: str = "active",
         last_at: Optional[str] = None, last_result: Optional[str] = None, owner: Optional[int] = None,
         actions=(), detail: str = "") -> dict:
    assert kind in KINDS and state in STATES and trigger in TRIGGERS and all(a in ACTIONS for a in actions)
    return {"id": id, "kind": kind, "source": source, "title": _title(title), "next_at": next_at, "every": every,
            "trigger": {"type": trigger, "event": event}, "state": state, "last_at": last_at,
            "last_result": last_result, "owner": owner, "actions": list(actions), "detail": _title(detail)}


def event_text(task: str, tag: Optional[str], states) -> str:
    return f"{task}{'#' + tag if tag else ''} 變成 {'／'.join(states or ('ok',))}"


# ── 每個人自己的 ─────────────────────────────────────────────────────

def _alarms(app, uid: int, now: datetime) -> List[dict]:
    from synox.notify import alarms
    from synox.schedule import reminder as R
    from synox.schedule.commands import store_for
    out = []
    for it in store_for(app).of(uid).items("remind"):
        status = it.get("status") or R.PENDING
        if status not in R.OPEN or (not it.get("due") and not it.get("time")):
            continue                                    # 收掉的、待辦（沒有時間）不算
        daily = it.get("repeat") == R.DAILY or (not it.get("date") and it.get("repeat") != R.ONCE)
        ringing = status == R.RINGING
        if status == R.SNOOZED and it.get("snooze_until"):
            next_at = str(it["snooze_until"])
        else:
            at = alarms.next_at(it, now)
            next_at = at.astimezone().isoformat(timespec="seconds") if at is not None else None
        actions = ["delete"] + (["dismiss"] if ringing and it.get("occurrence") else [])
        out.append(item(f"alarm:{it.get('id')}", "alarm", it.get("text") or "提醒", next_at=None if ringing else next_at,
                        every=f"每天 {it.get('time')}" if daily else None, trigger="time",
                        state="waiting" if ringing else ("active" if next_at else "done"), owner=uid, actions=actions,
                        detail="響了，等你按" if ringing else ("延後中" if status == R.SNOOZED else "")))
    return out


def _commands(app, uid: int, now: datetime, can_delete: bool) -> List[dict]:
    from synox.schedule import days as days_mod
    from synox.schedule.commands import store_for
    out = []
    for it in store_for(app).of(uid).items("command"):
        at = days_mod.next_at(it, now)
        paused = days_mod.is_paused(it)
        fails = int(it.get("fails") or 0)
        if paused:
            state, detail = "paused", f"連續 {fails} 次跑不成，自動暫停了（按「恢復」或 /schedule_resume）"
        else:
            state, detail = ("active" if at is not None else "done"), "排程指令（/schedule_add）"
        actions = (["resume"] if paused else []) + ["delete"] if can_delete else []
        out.append(item(f"command:{it.get('id')}", "task", it.get("command") or "排程指令",
                        next_at=at.astimezone().isoformat(timespec="seconds") if at is not None else None,
                        every=None if it.get("date") else days_mod.when_text(it), trigger="time",
                        state=state, last_result="failed" if fails else None, owner=uid, actions=actions,
                        detail=detail))
    return out


def _retries(app, uid: int) -> List[dict]:
    from synox.agent import deferred
    from synox.agent import lanes as lanes_mod
    store = deferred.store_of(app)
    if store is None:
        return []
    out = []
    for job in store.jobs(uid):
        waiting = job.state == deferred.ASKED or job.mode == deferred.ASK
        out.append(item(f"retry:{job.id}", "retry", lanes_mod.label_of(job.text) or "排著的那句",
                        next_at=None if waiting else _iso(job.due), trigger="event",
                        event="AI 恢復了", state="waiting" if waiting else "active", owner=uid,
                        actions=["delete"] if job.state != deferred.RUNNING else [],
                        detail=("等你決定要不要重跑" if waiting else "AI 恢復後自動重跑")
                        + f"（你 {deferred.clock_text(job.created)} 說的）"))
    return out


# ── 擁有者：runtime ──────────────────────────────────────────────────

def _heartbeat(rt) -> List[dict]:
    from synox.runtime.heartbeat import TASK_ID
    hb = rt.heartbeat.view()
    task = rt.loop.task(TASK_ID)
    enabled = bool(hb.get("enabled"))
    return [item("heartbeat", "heartbeat", "常駐助理的心跳（巡一次背景任務）", next_at=hb.get("next_run_at"),
                 every=f"每 {hb.get('interval_min')} 分鐘", trigger="interval",
                 state="active" if enabled else "paused", last_at=hb.get("last_run_at"),
                 last_result=_task_result(task), owner=None,
                 actions=["run_now", "pause"] if enabled else ["run_now", "resume"],
                 detail=str(hb.get("last_result") or "")[:TITLE_MAX])]


def _task_result(task) -> Optional[str]:
    if task is None or task.state not in ("ok", "failed"):
        return None
    return task.state


def _tasks(rt, skip: set) -> List[dict]:
    from synox.runtime.heartbeat import TASK_ID
    out = []
    for task in sorted(rt.loop.tasks.values(), key=lambda t: t.id):
        if task.id == TASK_ID or task.id in skip or task.fn is None:
            continue                                     # 只有回報狀態、沒有排程的（pack.<名字>）不是「會觸發的事」
        on = bool(task.interval)
        out.append(item(f"task:{task.id}", "task", task.name, source=_source(task.owner),
                        next_at=_iso(task.next_due) if on and rt.loop.started else None, every=task.schedule,
                        trigger="interval", state="active" if on else "paused", last_at=_iso(task.last_run_at),
                        last_result=_task_result(task), owner=None,
                        detail=(task.last_message or "") if task.state == "failed" else ""))
    return out


def _source(owner: str) -> str:
    return "core" if owner in ("system", "config", "") else f"pack:{owner}"


def _rules(rt, pack_on: dict) -> List[dict]:
    act = rt.activator
    if act is None:
        return []
    view = act.view()
    out = []
    if view.get("paused"):
        out.append(item("activator", "rule", "全部連動暫停中", trigger="event", state="blocked",
                        actions=["resume"], detail=view["paused"]["reason"]))
    for r in view["rules"]:
        declared = pack_on.get(r["id"])
        state = {"tripped": "blocked", "off": "paused"}.get(r["status"], "active")
        detail = r["reason"] or r.get("last_note") or ""
        if declared is not None and declared.get("mode") == "pending" and not r["reason"]:
            detail = "觸發時先排進「等你處理」，不會自己跑"
        last = declared.get("last_result") if declared else None
        out.append(item(f"rule:{r['id']}", "rule", r["name"] or r["id"], source=_source(r["owner"]),
                        trigger="event", event=event_text(r["on"], r["tag"], r["states"]) + f" → {r['action']}",
                        state=state, last_at=r.get("last_fired_at") or (declared or {}).get("last_at"),
                        last_result=last, owner=None, actions=["reset"] if r["status"] == "tripped" else [],
                        detail=detail))
    for rej in view.get("rejected") or []:
        out.append(item(f"rule:{rej['id']}", "rule", rej["id"], source=_source(rej["id"].split(".")[1]
                                                                                if rej["id"].startswith("pack.") else ""),
                        trigger="event", state="blocked", detail="沒收：" + rej["reason"]))
    return out


def _pending(rt) -> List[dict]:
    act = rt.activator
    if act is None:
        return []
    hb_next = rt.heartbeat.view().get("next_run_at")
    out = []
    for p in act.view()["pending"]:
        rule = act.rules.get(p["rule"])
        out.append(item(f"pending:{p['id']}", "pending", (rule.name if rule else p["rule"]),
                        source=_source(rule.owner if rule else ""), next_at=hb_next, trigger="event",
                        event=event_text(p["task"], p.get("tag"), [p["state"]]), state="waiting",
                        last_at=p.get("at"), actions=["run_now", "dismiss"],
                        detail="留給下一次心跳做（「現在執行」＝把留著的全部做掉）"))
    return out


def _pack(rt) -> List[dict]:
    auto = getattr(rt, "automations", None)
    if auto is None:
        return []
    view = auto.view()
    out = []
    for s in view["schedules"]:
        ref = f"{s['pack']}.{s['id']}"
        if s["blocked"]:
            state, actions = "blocked", []
        elif s["paused"]:
            state, actions = "paused", ["run_now", "resume"]
        else:
            state, actions = "active", ["run_now", "pause"]
        detail = s["blocked"] or s["note"] or ("到點時先排進「等你處理」，不會自己跑" if s["mode"] == "pending" else "")
        out.append(item(f"sched:{ref}", "pack_schedule", s["title"], source=f"pack:{s['pack']}",
                        next_at=s["next_at"], every=s["every"], trigger="time", state=state, last_at=s["last_at"],
                        last_result=s["last_result"], owner=None, actions=actions, detail=detail))
    for o in view["on"]:
        if o["blocked"]:                                 # 規則沒登記上（指令對不到、會繞回自己…）：連動那邊看不到，這裡補一筆
            out.append(item(f"decl:{o['pack']}.{o['id']}", "rule", o["title"], source=f"pack:{o['pack']}",
                            trigger="event", event=event_text(o["task"], o["tag"], o["states"]), state="blocked",
                            detail=o["blocked"]))
    for p in view["pending"]:
        out.append(item(f"auto:{p['id']}", "pending", p["title"], source=f"pack:{p['pack']}", trigger="event"
                        if p["kind"] == "on" else "time", event=p["event"] or None, state="waiting", last_at=p["at"],
                        actions=["run_now", "dismiss"], detail=p["why"]))
    for d in view["declared"]:
        if d["kind"] == "schedule":
            out.append(item(f"decl:{d['pack']}.{d['id']}", "pack_schedule", d["title"], source=f"pack:{d['pack']}",
                            every=d["every"], trigger="time", state="blocked", detail=d["reason"]))
        else:
            out.append(item(f"decl:{d['pack']}.{d['id']}", "rule", d["title"], source=f"pack:{d['pack']}",
                            trigger="event", event=event_text(d["task"], d["tag"], ["ok"]), state="blocked",
                            detail=d["reason"]))
    return out


def _pack_on(rt) -> dict:
    auto = getattr(rt, "automations", None)
    if auto is None:
        return {}
    return {o["rule"]: o for o in auto.view()["on"] if o.get("rule")}


def _safe(name: str, fn: Callable[[], List[dict]]) -> List[dict]:
    """一個來源壞了不能讓整張表出不來：那一個來源略過、記 log。"""
    try:
        return fn()
    except Exception:
        logging.exception("[AGENDA] source %s failed (skipped)", name)
        return []


def _sort_key(it: dict):
    order = {"waiting": 0, "active": 1, "paused": 2, "blocked": 3, "done": 4}
    when = it["next_at"]
    try:
        ts = datetime.fromisoformat(when).timestamp() if when else float("inf")
    except ValueError:
        ts = float("inf")
    return ts, order[it["state"]], it["id"]


def collect(app, user, *, is_owner: bool, can_alarm: bool, can_command: bool,
            now: Optional[datetime] = None) -> dict:
    from synox import runtime as runtime_mod
    uid = int(user.tg_id)
    rt = runtime_mod.of(app)
    if now is None:
        now = datetime.fromtimestamp(rt.loop._clock()) if rt is not None else datetime.now()
    items: List[dict] = []
    if can_alarm:
        items += _safe("alarms", lambda: _alarms(app, uid, now))
    if can_command:
        items += _safe("commands", lambda: _commands(app, uid, now, can_command))
    items += _safe("retries", lambda: _retries(app, uid))
    if is_owner and rt is not None:
        auto = getattr(rt, "automations", None)
        skip = set(auto._tasks) if auto is not None else set()
        items += _safe("heartbeat", lambda: _heartbeat(rt))
        items += _safe("tasks", lambda: _tasks(rt, skip))
        items += _safe("rules", lambda: _rules(rt, _pack_on(rt)))
        items += _safe("pending", lambda: _pending(rt))
        items += _safe("pack", lambda: _pack(rt))
    items.sort(key=_sort_key)
    upcoming = [it for it in items if (it["kind"] in NEXT_KINDS or it["id"].startswith("command:"))
                and it["next_at"] and it["state"] == "active"]
    return {"agenda": AGENDA_VERSION, "generated_at": now.astimezone().isoformat(timespec="seconds"),
            "next": upcoming[0] if upcoming else None, "items": items}


__all__ = ["ACTIONS", "AGENDA_VERSION", "KINDS", "STATES", "TRIGGERS", "collect", "item"]
