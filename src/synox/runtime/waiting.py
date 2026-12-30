"""
「在等你的」總表（docs/adr/0075）：一個地方看所有在等擁有者（或這個人）的事。**只讀、只顯示**。

    waiting.collect(app, user, full=True)   →  {"waiting": 1, "generated_at", "count", "items": [...]}
    /pending           聊天裡列出來（編號從 1 開始）
    /pending <編號>    叫回那一件：確認卡、AI 的提問＝再送一次**原本那張**（按了走原本的流程）；其他＝說去哪裡處理
    GET /api/waiting   網頁「主控」頁的一張卡（web/server.py；只有 GET，沒有任何動作）

項目（版本 WAITING_VERSION；只加欄位不改意思）：

    {"id": "approval:3fa9c01b2e", "kind": "approval", "title": "/note_clear", "state": "waiting",
     "since": ISO | null, "expires": ISO | null, "where": "去哪裡處理（一句）", "detail": "一行說明", "recall": true}

kind（來源）：
    approval  核准卡（agent/approve.py；AI 想做的危險動作、工具要你確認的）         本人的
    question  AI 的提問（agent/ask.py，ADR 0059）                                本人的
    schedule  排程裡在等你的：響了等你按的提醒、連續失敗被暫停的排程指令（ADR 0076）、
              連動留給心跳的、工具排程要你確認的（ADR 0061 的 waiting 那幾種）      提醒／排程是本人的；連動與工具的只有擁有者
    retry     AI 恢復後要重跑的那句（ADR 0053、0065）                           本人的
    job       連接的本機服務正在跑的長工作（ADR 0067）                            只有擁有者
    inbox     收件夾的紙條還沒讀的（ADR 0068）：只算張數與「來源未驗證」，不給內文      只有擁有者
state：waiting（等你）｜paused（暫停中，要你恢復）｜queued（排著、會自己做）｜running（在跑）。

規則（改這些先改 ADR 0075）：
- **這張表不做任何事**：沒有核准、執行、刪除、恢復的按鈕或 API。要處理一律回到原本那個地方（那張卡、那個指令、網頁那一列），
  所以權限、解鎖、驗證碼、核准卡的規則一條都沒有繞過。「叫回」只是把同一張卡（同一個 token 的按鈕）再送一次。
- full=False（不是這台電腦的請求：手機經中繼、對外網址、代理）＝每一項只給 id、kind、title、state（名字與狀態），
  不給說明、期限、去哪裡處理；收件夾只給張數。
- 不給 token、不給指令參數、不給 AI 提問的選項；收件夾紙條的內文只在這台電腦的網頁 🔔 看（這裡、聊天都不給）。
- 一個來源讀壞了只少那一個來源（記 log），其他照出。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Callable, List, Optional

WAITING_VERSION = 1
KINDS = ("approval", "question", "schedule", "retry", "job", "inbox")
STATES = ("waiting", "paused", "queued", "running")
PUBLIC_KEYS = ("id", "kind", "title", "state")
TITLE_MAX = 80
KIND_ICONS = {"approval": "⚠️", "question": "❓", "schedule": "🗓", "retry": "🔁", "job": "⏳", "inbox": "📮"}
STATE_TEXT = {"waiting": "等你處理", "paused": "暫停中", "queued": "排著", "running": "在跑"}
SURFACE_TEXT = {"telegram": "Telegram", "discord": "Discord", "web": "網頁", "console": "終端機"}
EMPTY = "📥 現在沒有在等你的事。"
HEAD = "📥 在等你的（{n} 件）"
TAIL = "要處理的話打 /pending <編號>：確認卡與 AI 的提問會把原本那張再送一次；其他的會說去哪裡處理。"


def _iso(ts) -> Optional[str]:
    if not isinstance(ts, (int, float)) or isinstance(ts, bool) or ts <= 0:
        return None
    return datetime.fromtimestamp(float(ts)).astimezone().isoformat(timespec="seconds")


def _clip(text) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX] + "…"


def item(id: str, kind: str, title: str, *, state: str = "waiting", since=None, expires=None, where: str = "",
         detail: str = "", recall: bool = False) -> dict:
    assert kind in KINDS and state in STATES
    return {"id": id, "kind": kind, "title": _clip(title), "state": state, "since": since, "expires": expires,
            "where": _clip(where), "detail": _clip(detail), "recall": bool(recall)}


def _allowed(app, user, path: str) -> bool:
    node = app.registry.node(path)
    return node is not None and app.registry.authorize(user, node, "typed", user.tg_id).allowed


# ── 每個來源 ───────────────────────────────────────────────────────────

def _approvals(app, uid: int) -> List[dict]:
    desk = app.extras.get("synox_approval_desk")
    if desk is None:
        return []
    out = []
    for c in desk.waiting(uid):
        out.append(item(f"approval:{c['ref']}", "approval", c["command"], expires=_iso(c["expires"]),
                        where="按對話裡那張卡的 ✅／❌（/pending 的編號可以叫回那張卡）",
                        detail="AI 想執行，等你確認" if c["ai"] else "等你確認才會執行", recall=True))
    return out


def _questions(app, uid: int) -> List[dict]:
    desk = app.extras.get("synox_ask_desk")
    if desk is None:
        return []
    out = []
    for q in desk.waiting(uid):
        place = SURFACE_TEXT.get(str(q["surface"][0]), str(q["surface"][0]))
        out.append(item(f"question:{q['ref']}", "question", q["question"], expires=_iso(time.time() + q["left_s"]),
                        where=f"在 {place} 那段對話回答（同一段對話裡 /pending 的編號可以叫回那一題）",
                        detail=f"AI 在 {place} 問你的", recall=True))
    return out


def _agenda(app, user, uid: int, owner: bool) -> List[dict]:
    """排程與自動化（ADR 0061）裡在等人的：響了等你按的提醒、暫停的排程指令、連動與工具留給你的、AI 重跑。"""
    from synox.runtime import agenda
    data = agenda.collect(app, user, is_owner=owner, can_alarm=_allowed(app, user, "remind.add"),
                          can_command=_allowed(app, user, "schedule.list"))
    out = []
    order = []                                        # /schedule_list 的編號（總表照時間排，不是這個順序）
    if any(it["id"].startswith("command:") for it in data["items"]):
        from synox.schedule.commands import store_for
        order = [f"command:{c.get('id')}" for c in store_for(app).of(uid).items("command")]
    for it in data["items"]:
        aid, kind, state = it["id"], it["kind"], it["state"]
        if kind == "retry":
            waiting = state == "waiting"
            out.append(item(aid, "retry", it["title"], state="waiting" if waiting else "queued", since=it.get("last_at"),
                            where="/ai_retry_list（或網頁「排程與自動化」）", detail=it.get("detail") or ""))
        elif aid.startswith("command:") and state == "paused":
            n = order.index(aid) + 1 if aid in order else 0
            out.append(item(aid, "schedule", it["title"], state="paused",
                            where=f"/schedule_resume {n}（或網頁「排程與自動化」的「恢復」）", detail=it.get("detail") or ""))
        elif state == "waiting" and kind in ("alarm", "pending"):
            where = "按提醒上的按鈕（或網頁「排程與自動化」）" if kind == "alarm" else \
                "網頁「排程與自動化」的「現在執行」或「略過」"
            out.append(item(aid, "schedule", it["title"], since=it.get("last_at"), where=where,
                            detail=it.get("detail") or ""))
    return out


def _jobs(app) -> List[dict]:
    jobs = app.extras.get("synox_link_jobs")          # 沒有長工作就沒有這個（不建）
    if jobs is None:
        return []
    from synox.packs import link_jobs
    out = []
    for job in jobs.list():
        if job.state != link_jobs.WORKING:
            continue
        group = job.group or job.pack
        out.append(item(f"job:{job.id}", "job", f"{job.pack}.{job.command}", state="running",
                        since=_iso(job.started.timestamp()) if job.started else None,
                        where=f"/{group}_{link_jobs.LEAF_STATUS} 看、/{group}_{link_jobs.LEAF_CANCEL} {job.id} 取消",
                        detail=job.line()))
    return out


def _inbox(app, uid: int) -> List[dict]:
    from synox import notify
    from synox.notify import inbox
    hub = notify.of(app)
    if hub is None:
        return []
    unread = [it for it in hub.store.since(uid).get("items", []) if it.get("kind") == inbox.KIND and not it.get("read")]
    if not unread:
        return []
    names = sorted({str((it.get("data") or {}).get("inbox") or "") for it in unread} - {""})
    title = f"收件夾 {len(unread)} 張沒讀的紙條（來源未驗證）"
    return [item("inbox", "inbox", title, since=_iso(max(int(it.get("at") or 0) for it in unread)),
                 where="這台電腦的網頁 🔔 通知（內文只在那裡看）",
                 detail="自稱是：" + "、".join(f"「{n}」" for n in names[:5]) if names else "")]


def _safe(name: str, fn: Callable[[], List[dict]]) -> List[dict]:
    try:
        return fn()
    except Exception:
        logging.exception("[WAITING] source %s failed (skipped)", name)
        return []


ORDER = {"waiting": 0, "paused": 1, "running": 2, "queued": 3}
KIND_ORDER = {k: i for i, k in enumerate(KINDS)}


def collect(app, user, *, full: bool = True, now: Optional[float] = None) -> dict:
    uid = int(user.tg_id)
    owner = bool(app.registry.is_owner(user))
    items: List[dict] = []
    items += _safe("approvals", lambda: _approvals(app, uid))
    items += _safe("questions", lambda: _questions(app, uid))
    items += _safe("agenda", lambda: _agenda(app, user, uid, owner))
    if owner:
        items += _safe("jobs", lambda: _jobs(app))
        items += _safe("inbox", lambda: _inbox(app, uid))
    items.sort(key=lambda it: (ORDER[it["state"]], KIND_ORDER[it["kind"]], it["expires"] or "~", it["id"]))
    if not full:
        items = [{k: it[k] for k in PUBLIC_KEYS} for it in items]
    stamp = datetime.fromtimestamp(time.time() if now is None else now).astimezone().isoformat(timespec="seconds")
    return {"waiting": WAITING_VERSION, "generated_at": stamp, "full": bool(full), "count": len(items), "items": items}


# ── 聊天：/pending ─────────────────────────────────────────────────────

def chat_text(data: dict) -> str:
    items = data.get("items") or []
    if not items:
        return EMPTY
    lines = [HEAD.format(n=len(items))]
    for i, it in enumerate(items, 1):
        icon = KIND_ICONS.get(it["kind"], "•")
        lines.append(f"{i}. {icon} {it['title']}（{STATE_TEXT.get(it['state'], it['state'])}）")
        if it.get("where"):
            lines.append(f"   → {it['where']}")
    lines.append(TAIL)
    return "\n".join(lines)


def recall(app, api, chat_id: int, user, it: dict) -> str:
    """/pending <編號>：確認卡＝同一張再送一次到私訊；AI 的提問＝同一段對話才再送；其他＝說去哪裡處理。回給人看的一句（已送＝""）。"""
    kind, ref = it["kind"], it["id"].partition(":")[2]
    if kind == "approval":
        desk = app.extras.get("synox_approval_desk")
        if desk is not None and desk.recall(api, int(user.tg_id), ref):
            return ""
        return "⌛ 這張卡已經過期或處理掉了。"
    if kind == "question":
        desk = app.extras.get("synox_ask_desk")
        got = desk.recall(api, int(user.tg_id), ref, int(chat_id)) if desk is not None else "gone"
        if got == "sent":
            return ""
        if got == "elsewhere":
            return "這一題是在別的地方問的：" + (it.get("where") or "回到那段對話回答。")
        return "⌛ 這一題已經過期或回答過了。"
    return f"{KIND_ICONS.get(kind, '•')} {it['title']}：{it.get('where') or '到網頁「主控」看。'}"


def install(app, config) -> None:
    """/pending（群組 waiting，bare）：成員以上、只在私訊、AI 不能叫、只收人打的（跟 /web 一樣先收緊）。"""
    from isdtelekit.core.registry import Field
    from synox.packs import kit
    from synox.packs.loader import group_policy
    server = getattr(config, "mode", "personal") == "server"
    registry = app.registry
    registry.ensure_group("waiting", "📥 在等你的", "一張表看所有在等你處理的事（確認卡、AI 的提問、排程、重跑、長工作）",
                          bare=True, private_only=True, **group_policy(app, "member", server))
    g = registry.group("waiting")

    def cmd_pending(api, chat_id, user, values):
        data = collect(app, user, full=True)
        raw = str(values.get("n") or "").strip()
        if not raw:
            api.send_message(chat_id, chat_text(data))
            return
        n = int(raw)
        items = data["items"]
        if not 0 < n <= len(items):
            api.send_message(chat_id, f"❌ 沒有第 {n} 件（/pending 看編號）。")
            return
        text = recall(app, api, chat_id, user, items[n - 1])
        if text:
            api.send_message(chat_id, text)

    node = kit.command(g, "pending", cmd_pending, "看在等你處理的事；加編號＝叫回那一件",
                       fields=[Field("n", "編號（不填＝列出全部）", check=kit.positive_int)], ai=False)
    from synox import guard
    gate = guard.of(app)
    if gate is not None and gate.scope is not None:
        gate.scope.restrict(node.path, callers=("human",))


__all__ = ["KINDS", "PUBLIC_KEYS", "STATES", "WAITING_VERSION", "chat_text", "collect", "install", "item", "recall"]
