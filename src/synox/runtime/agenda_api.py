"""
/api/agenda（合約 docs/runtime-api.md「排程與自動化」、docs/adr/0061）。web/server.py 的 WebUI.api 把這個前綴轉過來；
登入、CSRF、Origin 已經在 WebUI.route 檢查過。

    GET  /api/agenda                    → runtime/agenda.collect（只讀；每個人只看到自己的，runtime 的只有擁有者）
    POST /api/agenda/<id>/<action>      → 轉交那個來源**本來的** API／函式（不是另一套權限）：

    id                     動作                         轉交給
    alarm:<n>              delete｜dismiss             POST /api/alarms/<n>/delete ／ 提醒引擎的「我知道了」（can_alarm）
    command:<n>            delete｜resume              排程清單 remove_id（要能用 /schedule_rm）／恢復自動暫停的（/schedule_resume，ADR 0076）
    retry:<d…>             delete                      AI 重跑佇列 cancel（只有自己的）
    heartbeat              run_now｜pause｜resume       POST /api/runtime/heartbeat/run-now ／ /api/runtime/heartbeat
    rule:<規則 id>          reset                       POST /api/runtime/activator/rules/<id>/reset
    activator              resume                      POST /api/runtime/activator/resume
    pending:<8hex>         run_now｜dismiss            POST /api/runtime/activator/pending/run ／ …/<id>/dismiss
    sched:<pack>.<id>      run_now｜pause｜resume       rt.automations（擁有者；解鎖看 /api/runtime/automation/…）
    auto:<8hex>            run_now｜dismiss            rt.automations（擁有者；run_now 以按的人 BUTTON 跑）

手機驗證（K5）：轉交到 /api/runtime/ 的，照那個路徑過 stepup gate（跟直接打那個 API 一模一樣）。
"""

from __future__ import annotations

import json
import re

PATH_RE = re.compile(r"^/api/agenda/([a-z]+)(?::([A-Za-z0-9._-]{1,140}))?/([a-z_]{3,10})$")
OWNER_KINDS = ("heartbeat", "rule", "activator", "pending", "sched", "auto")
ALLOWED = {
    "alarm": ("delete", "dismiss"),
    "command": ("delete", "resume"),
    "retry": ("delete",),
    "heartbeat": ("run_now", "pause", "resume"),
    "rule": ("reset",),
    "activator": ("resume",),
    "pending": ("run_now", "dismiss"),
    "sched": ("run_now", "pause", "resume"),
    "auto": ("run_now", "dismiss"),
}
NO_REF = ("heartbeat", "activator")


def _json(status, data):
    from synox.web.server import _json as web_json
    return web_json(status, data)


def _err(status, message):
    return _json(status, {"error": message})


def _authorized(ui, user, path: str) -> bool:
    node = ui.app.registry.node(path)
    if node is None:
        return False
    from synox import policy
    from isdtelekit.core.registry import BUTTON
    return policy.decide(ui.app, user, node, via=BUTTON, chat_id=user.tg_id).allowed


def can_command(ui, user) -> bool:
    """看得到自己的排程指令（/schedule_list 用得了）。"""
    node = ui.app.registry.node("schedule.list")
    return node is not None and ui.app.registry.authorize(user, node, "typed", user.tg_id).allowed


def _gate(ui, user, path: str):
    """跟直接打 path 一樣過手機驗證（開了開關的敏感動作）；擋下＝回 Resp，可以＝None。"""
    from synox.guard.stepup import sensitive_action
    if not sensitive_action("POST", path):
        return None
    from synox import guard
    g = guard.of(ui.app)
    blocked = g.stepup.gate(user, path) if g is not None and g.stepup is not None else None
    if blocked is not None:
        return _json(blocked[0], json.loads(blocked[2]))
    return None


def _runtime(ui, user, path: str, data: dict):
    blocked = _gate(ui, user, path)
    if blocked is not None:
        return blocked
    from synox.runtime import web_api as runtime_api
    return runtime_api.route(ui, user, "POST", path, json.dumps(data).encode("utf-8"))


def route(ui, user, method: str, path: str, body: bytes):
    from synox.notify import web_api as notify_api
    if method == "GET":
        if path != "/api/agenda":
            return _err(404, "沒有這個 API。")
        from synox.runtime import agenda
        return _json(200, agenda.collect(ui.app, user, is_owner=ui.is_owner(user),
                                         can_alarm=notify_api.can_alarm(ui, user), can_command=can_command(ui, user)))
    if method != "POST":
        return _err(405, "只收 GET、POST。")
    m = PATH_RE.match(path)
    if not m:
        return _err(404, "沒有這個項目。")
    kind, ref, action = m.group(1), m.group(2) or "", m.group(3)
    if kind not in ALLOWED or (kind in NO_REF) != (ref == ""):
        return _err(404, "沒有這個項目。")
    if action not in ALLOWED[kind]:
        return _err(400, f"這一項不能 {action}（可以：{'、'.join(ALLOWED[kind])}）。")
    if kind in OWNER_KINDS and not ui.is_owner(user):
        return _err(403, "只有擁有者能做這件事。")
    if kind == "alarm":
        return _alarm(ui, user, ref, action)
    if kind == "command":
        return _command(ui, user, ref, action)
    if kind == "retry":
        return _retry(ui, user, ref)
    if kind == "heartbeat":
        if action == "run_now":
            return _runtime(ui, user, "/api/runtime/heartbeat/run-now", {})
        return _runtime(ui, user, "/api/runtime/heartbeat", {"enabled": action == "resume"})
    if kind == "rule":
        return _runtime(ui, user, f"/api/runtime/activator/rules/{ref}/reset", {})
    if kind == "activator":
        return _runtime(ui, user, "/api/runtime/activator/resume", {})
    if kind == "pending":
        if action == "run_now":
            return _runtime(ui, user, "/api/runtime/activator/pending/run", {})
        return _runtime(ui, user, f"/api/runtime/activator/pending/{ref}/dismiss", {})
    return _automation(ui, user, kind, ref, action)


def _alarm(ui, user, ref: str, action: str):
    from synox.notify import web_api as notify_api
    if not ref.isdigit() or len(ref) > 9:
        return _err(404, "沒有這個鬧鐘。")
    if action == "delete":
        return notify_api.route(ui, user, "POST", f"/api/alarms/{ref}/delete", b"{}")
    if not notify_api.can_alarm(ui, user):
        return _err(403, "你現在不能用提醒。")
    from synox.notify import delivery
    from synox.schedule.commands import store_for
    it = next((x for x in store_for(ui.app).of(user.tg_id).items("remind") if x.get("id") == int(ref)), None)
    actions = ui.app.extras.get(delivery.ACTIONS_EXTRA)
    if it is None or not it.get("occurrence") or actions is None:
        return _err(404, "這個提醒現在沒有在響。")
    out = actions.act(user.tg_id, int(ref), str(it["occurrence"]), "ack", via="web")
    if not out.ok:
        return _err(409, out.text or "沒有收掉。")
    return _json(200, {"ok": True, "message": out.text or "知道了。"})


def _command(ui, user, ref: str, action: str = "delete"):
    if not ref.isdigit() or len(ref) > 9:
        return _err(404, "沒有這個排程。")
    if not _authorized(ui, user, "schedule.resume" if action == "resume" else "schedule.rm"):
        return _err(403, "你不能恢復排程。" if action == "resume" else "你不能刪排程。")
    from synox.schedule.commands import store_for
    mine = store_for(ui.app).of(user)
    found = next((it for it in mine.items("command") if it.get("id") == int(ref)), None)
    if found is None:
        return _err(404, "沒有這個排程（可能已經刪掉了）。")
    if action == "resume":
        from synox.schedule import days as days_mod
        if not days_mod.is_paused(found):
            return _json(200, {"ok": True, "message": "本來就沒有暫停。"})
        mine.resume(int(ref))
        return _json(200, {"ok": True, "message": "恢復了，照時間表跑（失敗次數歸零）。"})
    mine.remove_id(int(ref))
    return _json(200, {"ok": True, "message": "刪掉了。"})


def _retry(ui, user, ref: str):
    from synox.agent import deferred
    store = deferred.store_of(ui.app)
    if store is None or store.cancel(ref, user.tg_id) is None:
        return _err(404, "沒有這一句（可能已經重跑或收掉了）。")
    return _json(200, {"ok": True, "message": "不重跑了。"})


def _automation(ui, user, kind: str, ref: str, action: str):
    from synox import runtime as runtime_mod
    rt = runtime_mod.of(ui.app)
    auto = getattr(rt, "automations", None) if rt is not None else None
    if auto is None:
        return _err(503, "常駐助理沒有啟用（runtime 沒有裝上）。")
    which = "schedules" if kind == "sched" else "pending"
    blocked = _gate(ui, user, f"/api/runtime/automation/{which}/{ref}/{action}")
    if blocked is not None:
        return blocked
    if kind == "auto":
        if action == "dismiss":
            if not auto.dismiss(ref):
                return _err(404, "沒有這件（可能已經處理掉了）。")
            return _json(200, {"ok": True})
        got = auto.run_pending(ref)
        if got is None:
            return _err(404, "沒有這件（可能已經處理掉了）。")
        result, text = got
        return _json(200, {"ok": result in ("ok", "pending"), "result": result, "message": text})
    pack, _sep, sid = ref.partition(".")
    key = f"{pack}/{sid}"
    if auto.task_of(key) is None:
        return _err(404, "沒有這個排程（工具沒有載入、或這一條沒排上）。")
    if action == "run_now":
        if not auto.run_schedule(key):
            return _json(200, {"ok": False, "message": "正在跑，等它做完再按。"})
        return _json(200, {"ok": True, "message": "開始了，結果會送到你的對話。"})
    changed = auto.set_paused(key, action == "pause")
    message = ("暫停了，不會自己跑（「現在執行」照樣可以）。" if action == "pause" else "恢復了，照時間表跑。") \
        if changed else ("本來就暫停了。" if action == "pause" else "本來就在跑。")
    return _json(200, {"ok": True, "message": message})


__all__ = ["ALLOWED", "can_command", "route"]
