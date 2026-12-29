"""
網頁：外部入口的開關與任務清單（設定 → 🔐 安全 →「📨 命令列與外部 AI」；ADR 0071 決定 9）。畫面在 static/hub.js。

    GET  /api/hub                 擁有者：開著沒、到期、能不能直接寫入、為什麼不能收、最近的任務；here＝這個請求是不是這台電腦
    POST /api/hub/settings        {"enabled": true, "days": 30, "write": false}：打開（只收這台電腦的請求＋要時先解鎖）
                                  {"enabled": false}：關掉（哪裡都可以：只會變嚴）
                                  {"write": true|false}：改「外部呼叫可以直接寫入」（打開＝這台電腦＋要時先解鎖；關＝哪裡都可以）
    POST /api/hub/cancel          {"id": "t-…"}：取消一件任務

- 都要登入（server.route 先擋）、POST 都過 CSRF／Origin；**只有擁有者**。
- 「這台電腦」＝guard.web_api.is_local（真的 loopback、Host 一字不差、沒有代理標頭、沒有對外網址、不在容器）——不是「來源是 127.0.0.1」就算。
- 每個 POST（含被擋的）寫安全紀錄。
"""

from __future__ import annotations

import logging
from typing import Optional

from synox.hub import protocol as P, settings as settings_mod, tasks as tasks_mod

TEXT = {
    "owner": "只有擁有者能做這件事。",
    "not_here": "打開外部入口（或讓它可以直接寫入）只能在跑 SYNOX 的這台電腦上做（打開這台電腦上的 SYNOX 網頁）。",
    "bad_body": "內容格式不對。",
    "bad_days": "有效天數只能選 1、7、30、90。",
    "no_hub": "外部入口沒有裝上（看 SYNOX 的紀錄）。",
    "newer": "外部入口的設定檔是比較新的 SYNOX 寫的，這一版不改它。",
    "not_found": "沒有這件任務。",
}
UNLOCK_LABEL = "打開命令列與外部 AI 入口"


def handles(method: str, path: str) -> bool:
    return path == "/api/hub" or path.startswith("/api/hub/")


def _json(status: int, body: dict):
    from synox.web.server import _json as server_json
    return server_json(status, body)


def _err(status: int, text: str, code: str = ""):
    body = {"error": text}
    if code:
        body["code"] = code
    return _json(status, body)


def _body(body: bytes) -> Optional[dict]:
    from synox.guard import inputs
    try:
        return inputs.json_object(body or b"{}", max_bytes=4096)
    except inputs.Bad:
        return None


def _here(ui, headers) -> bool:
    try:
        from synox.guard import web_api
        return bool(web_api.is_local(ui, headers))
    except Exception:
        logging.exception("[HUB] is_local failed")
        return False


def _gate(ui, user):
    """開著「危險的動作也要先解鎖」而這個登入還沒解鎖 → stepup 的 403（網頁跳出輸入框、解鎖後重送）。"""
    from synox import guard
    g = guard.of(ui.app)
    if g is None or g.stepup is None:
        return None
    blocked = g.stepup.gate(user, UNLOCK_LABEL)
    if blocked is None:
        return None
    import json
    return _json(blocked[0], json.loads(blocked[2]))


def _view(service, here: bool) -> dict:
    st = service.status()
    rows = [tasks_mod.public(t) for t in service.tasks.recent(20)]
    for r in rows:
        r.pop("answer", None)                     # 清單不放答案（點進那一段對話看）
    return {"ok": True, **st, "here": here, "days": list(settings_mod.DAYS), "default_days": settings_mod.DEFAULT_DAYS,
            "tasks": rows, "states": P.STATE_TEXT}


def route(ui, user, session, method: str, path: str, headers, body: bytes):
    from synox import hub
    service = hub.of(ui.app)
    if service is None:
        return _err(503, TEXT["no_hub"])
    if not ui.is_owner(user):
        return _err(403, TEXT["owner"], "owner")
    here = _here(ui, headers)
    if method == "GET" and path == "/api/hub":
        return _json(200, _view(service, here))
    if method != "POST":
        return _err(405, "不支援這個方法。")
    data = _body(body)
    if data is None:
        return _err(400, TEXT["bad_body"])
    uid = int(user.tg_id)
    if path == "/api/hub/settings":
        return _settings(ui, service, user, uid, data, here)
    if path == "/api/hub/cancel":
        tid = data.get("id")
        if not isinstance(tid, str) or not P.TASK_ID_RE.match(tid):
            return _err(400, TEXT["bad_body"])
        out = service.cancel_task(tid, "web")
        if out.get("ok") is False:
            return _err(404, TEXT["not_found"])
        return _json(200, {"ok": True, "task": tasks_mod.public(service.tasks.get(tid) or {}), "note": out.get("text", "")})
    return _err(404, "沒有這個動作。")


def _settings(ui, service, user, uid: int, data: dict, here: bool):
    enabled = data.get("enabled")
    write = data.get("write")
    if enabled is not None and not isinstance(enabled, bool) or write is not None and not isinstance(write, bool):
        return _err(400, TEXT["bad_body"])
    relaxing = enabled is True or write is True
    if relaxing and not here:
        service.audit("hub_settings", target="web", ok=False, code="not_here")
        return _err(403, TEXT["not_here"], "not_here")
    if relaxing:
        blocked = _gate(ui, user)
        if blocked is not None:
            service.audit("hub_settings", target="web", ok=False, code="stepup")
            return blocked
    try:
        if enabled is False:
            service.settings.disable(by=uid, via="web-local" if here else "web")
            code = "off"
        elif enabled is True:
            days = data.get("days", settings_mod.DEFAULT_DAYS)
            if isinstance(days, bool) or days not in settings_mod.DAYS:
                return _err(400, TEXT["bad_days"])
            service.settings.enable(days=int(days), write=bool(write), by=uid, via="web-local")
            code = "on_write" if write else "on"
        elif write is not None:
            service.settings.set_write(write, by=uid, via="web-local" if here else "web")
            code = "write_on" if write else "write_off"
        else:
            return _err(400, TEXT["bad_body"])
    except ValueError:
        return _err(400, TEXT["bad_days"])
    except Exception:
        logging.exception("[HUB] settings write failed")
        return _err(409, TEXT["newer"])
    service.on_change()
    service.audit("hub_settings", target="web", ok=True, code=code)
    return _json(200, _view(service, here))
