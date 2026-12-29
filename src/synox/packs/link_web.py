"""
網頁：連接的本機服務（設定 → 功能與安裝 →「🔗 接本機服務」；ADR 0039 §5、ADR 0067 S1）。packs/link.py 的網頁入口，
跟終端機（packs/link_cli.py）走同一組函式、同一份報告的字。

    GET  /api/packs/link              擁有者：每個連接的服務（狀態、寫入權）。here＝這個請求是不是這台電腦；
                                      不是（手機經中繼、對外網址、代理）＝只給名字、狀態、寫入權，不給路徑，畫面只能看
    POST /api/packs/link/stage        {"path"}：找宣告資料夾、跑第 1、2 關＋收緊表 → 每個找到的一份報告（終端機同一份字）＋token
    POST /api/packs/link/confirm      {"token", "publisher", "trust", "accept_warnings"}：連接 → 重新載入
    POST /api/packs/link/reapprove    {"name", "publisher", "accept_warnings"}：重新核准（寫入權退回關）→ 重新載入
    POST /api/packs/link/unlink       {"name"}：取消連接（服務的檔一個都不動）→ 重新載入
    POST /api/packs/link/writer       {"name", "on": true|false}：寫入權（馬上生效，不用重新載入）
    POST /api/packs/link/output_alive {"name", "on": true|false}：「舊程式有在印東西就算活著」（暫定；下一個長工作起生效）

規則（tests/test_pack_link_web.py）：
- 都要登入；POST 都要 CSRF／Origin（server.route 先擋過）。**只有擁有者**。
- POST 一律只收**這台電腦的請求**（guard.web_api.is_local：對方真的是 loopback、Host 是 127.0.0.1／localhost、沒有代理標頭、
  沒有對外網址、不在容器裡）。過了這一關才把 via="web-local" 交給 packs/link.py——不是「來源是 127.0.0.1」就算。
  經中繼／通道進來的請求到這裡一律拒（403 not_here），也記一筆安全紀錄。
- 開著「危險的動作要先解鎖」：先過 stepup.gate（403 code "stepup"，網頁跳出輸入框、解鎖後重送）；
  開寫入權、宣告有 DANGER 的服務，packs/link.py 自己再要一次（解鎖狀態是「這個瀏覽器的這個登入」的解鎖視窗）。
- token 只記在這個程序的記憶體：綁這個登入（session 的 CSRF 摘要）、15 分鐘；確認時連的是報告上那個資料夾、
  而且檔案跟看報告時一樣（reviewed 雜湊），不收瀏覽器送來的路徑。
- 每一個動作（含被拒的）都記進 data/security_audit.jsonl（packs/link.py 記核心的那一筆；這裡記網頁這一層擋下來的）。
- 連接、重新核准、取消之後：記憶體裡的 packs.dirs 跟著改，再跑「全部重新讀一次」同一個 reload（不用重開 SYNOX）。
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import threading
import time
from typing import Dict, Optional

from synox.packs import link as pack_link

VIA = "web-local"
STAGE_TTL_S = 900
MAX_FOUND = 10
MAX_STAGED = 20
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
ACTIONS = ("stage", "confirm", "reapprove", "unlink", "writer", "output_alive")
TEXT = {
    "owner": "只有擁有者能做這件事。",
    "not_here": "這件事只能在跑 SYNOX 的這台電腦上做（打開這台電腦上的 SYNOX 網頁，或用終端機 python -m synox link）。",
    "bad_body": "內容格式不對。",
    "bad_name": "名字不對。",
    "no_pack": "這個資料夾裡沒有 pack.json（找過：pack.json、skills/*/pack.json、synox-agent/、synox-pack/）。",
    "too_many": "這個資料夾裡找到太多個 pack.json（最多 {n} 個）；請直接給其中一個宣告資料夾。",
    "expired": "這份報告過期了（或不是這個登入看的），請重新按「檢查」。",
    "no_config": "找不到 config.json：SYNOX 不是從設定檔啟動的，網頁不能連接（請用終端機 python -m synox link）。",
    "unknown": "沒有這個動作。",
}

_MU = threading.RLock()            # _store() 在持鎖的地方也會叫


# ── 這台電腦、解鎖、安全紀錄 ──────────────────────────────────────────

def is_here(ui, headers) -> bool:
    """這台電腦的請求（guard.web_api.is_local）。任何例外都當作不是。"""
    try:
        from synox.guard import web_api
        return bool(web_api.is_local(ui, headers))
    except Exception:
        logging.exception("[LINK] is_local failed")
        return False


def unlock_of(ui, user) -> pack_link.Unlock:
    """這個登入現在的驗證器狀態。保管箱打不開、讀不出來＝readable=False（packs/link.py 一律拒）。"""
    try:
        from synox import guard
        from synox.guard import origin as guard_origin
        g = guard.of(ui.app)
        hub = g.stepup if g is not None else None
        if hub is None:
            return pack_link.Unlock(readable=False)
        uid = int(user.tg_id)
        if hub.unreadable(uid):
            return pack_link.Unlock(readable=False)
        return pack_link.Unlock(readable=True, enrolled=hub.enrolled(uid), protects=hub.protects_danger(uid),
                                unlocked=hub.unlocked(uid, guard_origin.current()))
    except Exception:
        logging.exception("[LINK] unlock state failed")
        return pack_link.Unlock(readable=False)


def _gate(ui, user, path: str):
    """開著「危險的動作也要先解鎖」而這個登入還沒解鎖 → 回 stepup 的 403（跟其他敏感動作同一個回應）。"""
    from synox import guard
    g = guard.of(ui.app)
    if g is None or g.stepup is None:
        return None
    return g.stepup.gate(user, path)


def _audit(ui, event: str, user, target: str = "", ok: bool = True, code: str = "", via: str = VIA) -> None:
    pack_link.audit(ui.config.data_dir, event, by=getattr(user, "tg_id", 0), via=via, target=target, ok=ok, code=code)


# ── 回應 ─────────────────────────────────────────────────────────────

def _json(status: int, body: dict):
    from synox.web.server import _json as server_json
    return server_json(status, body)


def _err(status: int, text: str, code: str = ""):
    body = {"error": text}
    if code:
        body["code"] = code
    return _json(status, body)


def _refused(e: Exception):
    """packs/link.py 的 LinkError → 回應。要先解鎖＝code "stepup"（網頁跳出輸入框、解鎖後重送）。"""
    text = str(e)
    if text == pack_link.TEXT["need_unlock"]:
        return _err(403, text, "stepup")
    if text == pack_link.TEXT["need_enroll"]:
        return _err(403, text, "need_enroll")
    if text in (pack_link.TEXT["not_here"], pack_link.TEXT["unreadable"]):
        return _err(403, text, "not_here" if text == pack_link.TEXT["not_here"] else "unreadable")
    return _err(400, text, "refused")


def _body(body: bytes) -> Optional[dict]:
    from synox.guard import inputs
    try:
        return inputs.json_object(body or b"{}", max_bytes=16384)
    except inputs.Bad:
        return None


def _accepted(data: dict) -> list:
    value = data.get("accept_warnings")
    if not isinstance(value, list):
        return []
    from synox.packs import packwarn
    return packwarn.normalize_accept([v for v in value if isinstance(v, str)][:20])


def _text_field(data: dict, key: str, max_len: int = 200) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if len(value) > max_len or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return ""
    return value


# ── 暫存的報告（token） ───────────────────────────────────────────────

def _session_key(session) -> str:
    from synox.web.server import digest
    return digest(str(getattr(session, "csrf", "") or ""))[:24]


def _store(ui) -> Dict[str, dict]:
    with _MU:
        store = getattr(ui, "_link_staged", None)
        if store is None:
            store = {}
            ui._link_staged = store
        return store


def _put(ui, session, entry: dict, now: float) -> str:
    store = _store(ui)
    token = secrets.token_urlsafe(18)
    with _MU:
        for key in [k for k, v in store.items() if v["expires"] <= now]:
            store.pop(key, None)
        while len(store) >= MAX_STAGED:
            store.pop(min(store, key=lambda k: store[k]["expires"]), None)
        store[token] = {**entry, "session": _session_key(session), "expires": now + STAGE_TTL_S}
    return token


def _get(ui, session, token: str, now: float) -> Optional[dict]:
    if not isinstance(token, str) or not re.match(r"^[A-Za-z0-9_-]{16,64}$", token):
        return None
    store = _store(ui)
    with _MU:
        entry = store.get(token)
        if entry is None or entry["expires"] <= now or entry["session"] != _session_key(session):
            return None
        return dict(entry)


def _drop(ui, token: str) -> None:
    with _MU:
        _store(ui).pop(token, None)


# ── 記憶體裡的 packs.dirs（連接、取消之後不用重開） ─────────────────────

def _sync_dirs(ui, folder: str, add: bool) -> None:
    key = pack_link._key(folder)
    dirs = [d for d in ui.pack_dirs if pack_link._key(d) != key]
    if add:
        dirs.append(os.path.normpath(os.path.abspath(folder)))
    ui.pack_dirs = tuple(dirs)
    ui.app.extras["synox_pack_dirs"] = tuple(dirs)
    packs = getattr(ui.config, "packs", None)
    if isinstance(packs, dict):
        base = getattr(ui.config, "root", "") or ""
        listed = [d for d in (packs.get("dirs") or []) if isinstance(d, str)
                  and pack_link._key(d if os.path.isabs(d) else os.path.join(base, d)) != key]
        if add:
            listed.append(os.path.abspath(folder))
        packs["dirs"] = listed


def sync_linked_dirs(ui) -> None:
    """重新載入之前（WebUI._reload 叫）：在終端機 `python -m synox link` 連好、config.json 的 packs.dirs 已經有、
    但這個程序的記憶體還沒有的宣告資料夾，補進記憶體——「全部重新讀一次」才載入得到，不用重開。
    只補「鎖裡有連接的那一筆、而且 config.json 列著」的；別的資料夾一個都不加、不刪。讀不了 config.json＝不動。"""
    path = getattr(ui, "config_path", "") or ""
    if not path or not os.path.isfile(path):
        return
    try:
        raw = pack_link._read_config(path)
        listed = {pack_link._dir_key(path, d) for d in ((raw.get("packs") or {}).get("dirs") or []) if isinstance(d, str)}
        records = (pack_link.pack_lock.load(ui.config.data_dir).get("packs") or {}).values()
    except Exception:
        logging.exception("[LINK] reading packs.dirs for reload failed")
        return
    have = {pack_link._key(d) for d in ui.pack_dirs}
    for record in records:
        if not pack_link.pack_lock.is_linked(record):
            continue
        source = (record.get("link") or {}).get("source") or ""
        if source and pack_link._key(source) in listed and pack_link._key(source) not in have:
            _sync_dirs(ui, source, add=True)
            have.add(pack_link._key(source))


def _reload(ui, name: str = "") -> dict:
    """跟「全部重新讀一次」同一個 reload；回這個服務現在的狀態。失敗不讓動作失敗（鎖已經寫好了），回 reload_error。"""
    try:
        report = ui._reload()
    except Exception as e:
        logging.exception("[LINK] reload after a link change failed")
        return {"reloaded": False, "reload_error": type(e).__name__}
    item = next((i for i in report.items if i.name == name), None) if name else None
    return {"reloaded": True, "status": item.status if item else "", "detail": item.detail if item else ""}


# ── 路由 ─────────────────────────────────────────────────────────────

def handles(method: str, path: str) -> bool:
    if path == "/api/packs/link":
        return True
    return path.startswith("/api/packs/link/") and path[len("/api/packs/link/"):] in ACTIONS


def route(ui, user, session, method: str, path: str, headers, body: bytes):
    action = "list" if path == "/api/packs/link" else path[len("/api/packs/link/"):]
    if action == "list":
        if method != "GET":
            return _err(405, "只收 GET。")
        if not ui.is_owner(user):
            return _err(403, TEXT["owner"])
        return list_view(ui, user, here=is_here(ui, headers))
    if method != "POST" or action not in ACTIONS:
        return _err(404 if method == "POST" else 405, TEXT["unknown"])
    if not ui.is_owner(user):
        _audit(ui, "link_web_refused", user, action, ok=False, code="not_owner", via="web")
        return _err(403, TEXT["owner"])
    if not is_here(ui, headers):
        _audit(ui, "link_web_refused", user, action, ok=False, code="not_here", via="web")
        return _err(403, TEXT["not_here"], "not_here")
    blocked = _gate(ui, user, path)
    if blocked is not None:
        _audit(ui, "link_web_refused", user, action, ok=False, code="stepup")
        return blocked
    data = _body(body)
    if data is None:                            # 太大、太深、有空位元組或控制字元的鍵……：門禁核心的輸入檢查就拒
        _audit(ui, "link_web_refused", user, action, ok=False, code="bad_body")
        return _err(400, TEXT["bad_body"], "bad_body")
    try:
        return {"stage": stage, "confirm": confirm, "reapprove": reapprove, "unlink": unlink,
                "writer": writer, "output_alive": output_alive}[action](ui, user, session, data)
    except pack_link.LinkError as e:
        return _refused(e)


def _public_item(i: dict) -> dict:
    """不是這台電腦的請求：只給名字、狀態、寫入權（沒有路徑、沒有檔名、沒有要跑的程式）。"""
    return {"name": i["name"], "status": i["status"], "status_text": i["status_text"], "writer": i["writer"],
            "writer_text": i["writer_text"], "linked_at": i.get("linked_at", "")}


def list_view(ui, user, *, here: bool):
    data_dir = ui.config.data_dir
    try:
        items = pack_link.links(data_dir, ui.config)
    except Exception as e:
        logging.exception("[LINK] list failed")
        return _err(500, f"讀不了連接的服務（{type(e).__name__}）")
    if not here:
        return _json(200, {"here": False, "why_not": TEXT["not_here"], "items": [_public_item(i) for i in items]})
    from synox.packs.manifest import ManifestError, read
    for i in items:
        if i["status"] == pack_link.CHANGED:
            try:
                i["changed"] = pack_link.changed_report(i["name"], data_dir)
            except pack_link.LinkError as e:
                i["changed"] = {"error": str(e)}
            try:                                # 重新核准要輸入的（現在這份 pack.json 的 publisher，終端機也是問這個）
                i["publisher"] = read(i["source"]).publisher
            except (ManifestError, OSError):
                i["publisher"] = ""
    u = unlock_of(ui, user)
    return _json(200, {"here": True, "items": items,
                       "unlock": {"readable": u.readable, "enrolled": u.enrolled, "protects": u.protects,
                                  "unlocked": u.unlocked},
                       "config": bool(ui.config_path and os.path.isfile(ui.config_path))})


def _report_lines(summary: dict) -> list:
    from synox.packs import admin
    return pack_link.format_link(summary) + admin.format_summary(summary).splitlines()


def stage(ui, user, session, data: dict):
    """終端機 cmd_link 的前半：路徑 → 找宣告資料夾 → 每個一份報告（不寫任何檔）。"""
    config = ui.config
    path = data.get("path")
    bad = pack_link.text_problem(path)
    if bad:
        _audit(ui, "link_stage", user, ok=False, code="bad_path")
        return _err(400, bad, "bad_path")
    synox_root = getattr(config, "root", "") or ""
    # 照瀏覽器送來的字查（不先 abspath：相對路徑在網頁上沒有意義，直接拒）；UNC、裝置路徑在碰檔案之前就擋
    bad = pack_link.path_problem(path.strip(), synox_root=synox_root, data_dir=config.data_dir, inside=False)
    given = os.path.abspath(path.strip())
    if bad:
        _audit(ui, "link_stage", user, ok=False, code="bad_path")
        return _err(400, bad, "bad_path")
    found = pack_link.find_packs(given)
    if not found:
        _audit(ui, "link_stage", user, ok=False, code="no_pack")
        return _err(400, TEXT["no_pack"], "no_pack")
    if len(found) > MAX_FOUND:
        _audit(ui, "link_stage", user, ok=False, code="too_many")
        return _err(400, TEXT["too_many"].format(n=MAX_FOUND), "too_many")
    now = time.time()
    out = []
    for folder in found:
        taken = pack_link.taken_names(ui.pack_dirs, exclude=folder)
        try:
            summary = pack_link.stage_link(folder, config.data_dir, root=given, config=config, taken=taken,
                                           synox_root=synox_root)
        except pack_link.LinkError as e:
            _audit(ui, "link_stage", user, os.path.basename(folder), ok=False, code="refused")
            out.append({"token": "", "name": os.path.basename(folder), "ok": False, "error": str(e),
                        "report": [f"❌ {os.path.basename(folder)}：{e}"]})
            continue
        hashes = summary.pop("hashes", {})
        scan = summary.get("scan") or {}
        ok = bool(scan.get("ok"))
        token = ""
        if ok:
            token = _put(ui, session, {"folder": folder, "root": given, "hashes": dict(hashes),
                                       "name": summary["name"]}, now)
        _audit(ui, "link_stage", user, summary["name"], ok=ok, code="" if ok else "gates")
        link_block = summary.get("link") or {}
        out.append({"token": token, "name": summary["name"], "title": summary.get("title", ""),
                    "version": summary.get("version", ""), "publisher": summary.get("publisher", ""),
                    "ok": ok, "problems": list(scan.get("problems") or []), "report": _report_lines(summary),
                    "warnings": list((summary.get("pack_warnings") or {}).get("items") or []),
                    "danger": list(link_block.get("danger") or []), "link": link_block, "summary": summary})
    return _json(200, {"found": out})


def confirm(ui, user, session, data: dict):
    entry = _get(ui, session, data.get("token"), time.time())
    if entry is None:
        _audit(ui, "link_confirm", user, ok=False, code="expired")
        return _err(400, TEXT["expired"], "expired")
    if not ui.config_path or not os.path.isfile(ui.config_path):
        return _err(400, TEXT["no_config"], "no_config")
    trust = data.get("trust")
    trust = trust if isinstance(trust, str) and trust else None
    config = ui.config
    done = pack_link.confirm_link(entry["folder"], config.data_dir, ui.config_path, approved_by=user.tg_id, via=VIA,
                                  publisher=_text_field(data, "publisher"), root=entry["root"],
                                  reviewed=entry["hashes"], trust=trust, unlock=unlock_of(ui, user),
                                  accept_warnings=_accepted(data), config=config,
                                  taken=pack_link.taken_names(ui.pack_dirs, exclude=entry["folder"]),
                                  synox_root=getattr(config, "root", "") or "")
    _drop(ui, data.get("token"))
    _sync_dirs(ui, done["folder"], add=True)
    return _json(200, {"ok": True, "name": done["name"], "writer": False, **_reload(ui, done["name"])})


def _name(data: dict) -> str:
    name = data.get("name")
    return name if isinstance(name, str) and NAME_RE.match(name) else ""


def reapprove(ui, user, session, data: dict):
    name = _name(data)
    if not name:
        return _err(400, TEXT["bad_name"])
    config = ui.config
    record = pack_link.pack_lock.entry(config.data_dir, name) or {}
    source = (record.get("link") or {}).get("source") or ""          # 只用來排除自己（名字、群組相撞的檢查）
    pack_link.reapprove(name, config.data_dir, approved_by=user.tg_id, via=VIA, publisher=_text_field(data, "publisher"),
                        unlock=unlock_of(ui, user), accept_warnings=_accepted(data),
                        synox_root=getattr(config, "root", "") or "",
                        taken=pack_link.taken_names(ui.pack_dirs, exclude=source))
    return _json(200, {"ok": True, "name": name, "writer": False, **_reload(ui, name)})


def unlink(ui, user, session, data: dict):
    name = _name(data)
    if not name:
        return _err(400, TEXT["bad_name"])
    if not ui.config_path or not os.path.isfile(ui.config_path):
        return _err(400, TEXT["no_config"], "no_config")
    done = pack_link.unlink(name, ui.config.data_dir, ui.config_path, by=user.tg_id, via=VIA, unlock=unlock_of(ui, user))
    if done.get("folder"):
        _sync_dirs(ui, done["folder"], add=False)
    return _json(200, {"ok": True, "name": name, **_reload(ui)})


def writer(ui, user, session, data: dict):
    name = _name(data)
    on = data.get("on")
    if not name or not isinstance(on, bool):
        return _err(400, TEXT["bad_body"])
    block = pack_link.set_writer(ui.config.data_dir, name, on, by=user.tg_id, via=VIA,
                                 unlock=unlock_of(ui, user) if on else None)
    return _json(200, {"ok": True, "name": name, "writer": block.get("on") is True,
                       "writer_text": pack_link.WRITER_TEXT[block.get("on") is True]})


def output_alive(ui, user, session, data: dict):
    """「舊程式有在印東西就算活著」開關（ADR 0067，暫定；跟寫入權一樣只在這台電腦、開要解鎖）。"""
    name = _name(data)
    on = data.get("on")
    if not name or not isinstance(on, bool):
        return _err(400, TEXT["bad_body"])
    block = pack_link.set_output_alive(ui.config.data_dir, name, on, by=user.tg_id, via=VIA,
                                       unlock=unlock_of(ui, user) if on else None)
    return _json(200, {"ok": True, "name": name, "output_alive": block.get("on") is True,
                       "output_alive_text": pack_link.OUTPUT_ALIVE_TEXT[block.get("on") is True]})


__all__ = ["route", "handles", "list_view", "is_here", "unlock_of"]
