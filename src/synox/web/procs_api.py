"""
網頁的「外部程式」清單（docs/adr/0075 §G7）：SYNOX 自己開的子程序（子程序帳本 `synox/procs.py`，ADR 0064）。

    GET  /api/settings/procs              只有擁有者。這台電腦的請求：[{id, kind, kind_text, label, pid, age_s}]；
                                          不是這台電腦（手機經中繼、對外網址、代理）：只給名字與狀態 [{kind_text, label, state}]
    POST /api/settings/procs/<號碼>/stop   {"confirm": true}：停掉帳本上的那一個（整棵樹）

規則（tests/test_waiting_procs.py）：
- **只列帳本上的**（`procs.listing()`）：不看系統的程序清單、不收 pid、不收名字；停的對象只能用帳本的號碼指定。
- 停：擁有者＋**這台電腦的請求**（`guard.web_api.is_local`；不是來源 127.0.0.1 就算）＋body 一定要 `{"confirm": true}`
  （網頁先跳確認框）；CSRF／Origin 在 server.route 先擋過；路徑在 `/api/settings/` 底下，開了「危險的動作也要先解鎖」就先過
  stepup.gate（server.api）。每一次（含被拒的）寫一行安全紀錄 `proc_stop`（只有號碼、種類，沒有標籤與路徑）。
- 聊天沒有這個指令（只在網頁、只在電腦前）。
"""

from __future__ import annotations

import json
import logging
import os
import re

from synox import procs

PATH_RE = re.compile(r"^/api/settings/procs/(\d{1,9})/stop$")
KIND_TEXT = {"claude_code": "Claude Code（AI 來源）", "mcp": "MCP 工具伺服器", "link_job": "本機服務的長工作",
             "tunnel": "手機入口的通道（cloudflared）"}
TEXT = {
    "owner": "只有擁有者能看、能停 SYNOX 開的外部程式。",
    "not_here": "停掉外部程式只能在跑 SYNOX 的這台電腦上的瀏覽器做（手機或經中繼打開的只能看）。",
    "confirm": "要先確認：body 要有 {\"confirm\": true}（網頁會先問你）。",
    "gone": "這個程式已經不在了（可能剛結束），重新整理看看。",
    "failed": "沒停成：{why}",
    "stopped": "停掉了：{label}（連同它開的程式）。",
    "method": "只收 GET、POST。",
}


def handles(method: str, path: str) -> bool:
    return path == "/api/settings/procs" or bool(PATH_RE.match(path))


def _json(status, data):
    from synox.web.server import _json as web_json
    return web_json(status, data)


def _err(status: int, text: str, code: str = ""):
    body = {"error": text}
    if code:
        body["code"] = code
    return _json(status, body)


def _here(ui, headers) -> bool:
    from synox.web.server import _local_request
    return _local_request(ui, headers)


def _audit(ui, user, target: str, ok: bool, code: str = "") -> None:
    from synox.guard.audit import FILE, Audit
    try:
        Audit(os.path.join(ui.config.data_dir, FILE)).write("proc_stop", by=getattr(user, "tg_id", 0), origin="web",
                                                             target=target, ok=ok, code=code)
    except Exception:
        logging.exception("[PROCS] audit failed")


def kind_text(kind: str) -> str:
    return KIND_TEXT.get(kind, kind)


def view(here: bool) -> dict:
    items = procs.listing()
    if not here:
        return {"here": False, "why_not": TEXT["not_here"],
                "items": [{"kind_text": kind_text(i["kind"]), "label": i["label"], "state": "在跑"} for i in items]}
    return {"here": True, "items": [{**i, "kind_text": kind_text(i["kind"])} for i in items]}


def route(ui, user, method: str, path: str, headers, body: bytes):
    if not ui.is_owner(user):
        return _err(403, TEXT["owner"])
    here = _here(ui, headers)
    if method == "GET" and path == "/api/settings/procs":
        return _json(200, view(here))
    m = PATH_RE.match(path)
    if method != "POST" or m is None:
        return _err(405 if path == "/api/settings/procs" else 404, TEXT["method"])
    token = int(m.group(1))
    if not here:
        _audit(ui, user, f"proc:{token}", False, "not_here")
        return _err(403, TEXT["not_here"], "not_here")
    try:
        data = json.loads(body.decode("utf-8") or "{}") if body else {}
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict) or data.get("confirm") is not True:
        _audit(ui, user, f"proc:{token}", False, "confirm")
        return _err(400, TEXT["confirm"], "confirm")
    try:
        gone = procs.stop(token, reason="owner (web)")
    except Exception as e:
        logging.exception("[PROCS] stop %s failed", token)
        _audit(ui, user, f"proc:{token}", False, "failed")
        return _err(500, TEXT["failed"].format(why=type(e).__name__), "failed")
    if gone is None:
        _audit(ui, user, f"proc:{token}", False, "gone")
        return _err(404, TEXT["gone"], "gone")
    _audit(ui, user, f"proc:{token}:{gone['kind']}", True)
    return _json(200, {"ok": True, "message": TEXT["stopped"].format(label=gone["label"] or kind_text(gone["kind"]))})


__all__ = ["KIND_TEXT", "handles", "route", "view"]
