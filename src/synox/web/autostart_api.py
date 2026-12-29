r"""
網頁設定頁「💻 電腦與備份」的「🔁 登入時常駐」卡（docs/adr/0070、docs/autostart.md）。只有擁有者。

    GET  /api/settings/autostart    看狀態（只讀；手機、經中繼的也看得到）：登入時自動啟動開了沒、監工與托盤在不在、
                                    托盤裝了沒、上次怎麼結束的、上次當掉重開的時間、這個程序的身分、資料夾權限檢查的結果與修法、
                                    舊的「啟動」資料夾捷徑還在不在；local＝這個請求是不是在這台電腦上（能不能按下面兩個鈕）
    POST /api/settings/autostart    {"action": "stop"｜"restart", "confirm": true}
                                    **只收這台電腦上的網頁**（guard.web_api.is_local：連線的對方真的是 loopback、Host 是本機、
                                    沒有任何代理標頭、沒有設對外網址、不在容器裡；「有沒有經過中繼」看的是這些，不是只看來源 IP）。
                                    手機、經中繼／反向代理的 → 403，只能看。CSRF、Origin 在 server 驗過；手機驗證器（解鎖）
                                    照 guard/stepup.py 的 /api/settings/ 規則（預設就算敏感）。
        stop     監工在跑時：寫 data/supervise.stop（ADR 0070 決定 6）→ 回應送出去之後 SYNOX 自己正常結束 → 監工看到記號就不重開、
                 自己結束。監工沒在跑＝409（說用 Stop.bat）。
        restart  跟使用者選單的「🔄 重新啟動」同一個 Restarter（監工底下＝寫 data/supervise.restart；同一套限速）。

開機服務（NSSM，docs/adr/0073）也在這張卡顯示：裝了沒、Windows 說它現在怎樣、服務的身分（虛擬帳號名稱）。跟登入時常駐
**二選一**；裝、移除只在這台電腦的命令列（要打 yes＋按一次 UAC），網頁只給指令。服務模式下「停止」不在網頁做
（服務自己沒有停止自己服務的權限；用托盤或 synox service stop），「重新啟動」照常（SYNOX 正常結束，NSSM 開回來）。

**開啟（on）不在這裡**：網頁、聊天都開不了（ADR 0070 決定 2）。卡片只顯示「在這台電腦的終端機執行 …、打 yes」的指引；
關掉（off）也只給指令（網頁不碰工作排程器：網頁只碰 data/ 裡的記號檔）。

回應不帶 SID、不帶完整路徑（位置一律寫成相對 SYNOX 資料夾的樣子），經中繼看的人也看不到這台電腦的使用者資料夾在哪。
重的部分（問工作排程器、讀資料夾權限）記 CACHE_TTL 秒；按了按鈕就清掉。
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Dict, List, Optional

CACHE_TTL = 30.0

TEXT = {
    "not_here": "停止、重開只能在這台電腦上的網頁按（手機、經過中繼連進來的只能看狀態）。",
    "confirm": "要先確認。",
    "unknown": "沒有這個動作。",
    "no_supervisor": "現在的 SYNOX 不是由登入時常駐的監工開的，這裡沒辦法停：要停請雙擊 Stop.bat（或在 SYNOX 的視窗按 Ctrl+C）。",
    "stopping": "停止中：SYNOX 會自己關掉，監工不會再把它開回來（這一頁會斷線）。要再開：托盤的「啟動」、桌面的 SYNOX 捷徑，或下次登入 Windows。",
    "busy": "已經在停止或重新啟動了。",
    "last": {
        "crash": "上次 SYNOX 當掉了，監工自己把它開回來。",
        "restart": "上次是有人按了「重新啟動」。",
        "stop": "上次是正常停止（Stop.bat、托盤或網頁的「停止」）。",
        "update": "上次是為了更新而停止。",
        "gave_up": "SYNOX 一小時內當掉太多次，監工先放棄了（不再自己重開）。看 data\\logs\\supervise-run.log 的最後幾行。",
    },
    "legacy": "這台還在用舊的「開機自動啟動」（「啟動」資料夾裡的 SYNOX 捷徑）：當掉不會自己回來。下次更新時會自動換成新的"
              "登入時常駐（換不成就留著舊的）；也可以現在自己開（開的時候會收掉舊的）。",
    "not_windows": "登入時常駐目前只支援 Windows。",
    "how_off": "要關：在 SYNOX 資料夾開命令列執行 {cmd}，或打開 Windows 的「工作排程器」刪掉「{name}」。",
    "service_stop": "這個 SYNOX 是開機服務開的：停止請用托盤的「停止」，或在這台電腦的命令列執行 synox service stop。",
    "service_how": "裝成開機服務（開機就跑、不用登入；跟登入時常駐二選一）：先把官方 NSSM 2.24-101 的 zip 放到 SYNOX 資料夾的"
                   " tools\\nssm\\，再在這台電腦的一般命令列執行 {cmd}（要打 yes，Windows 會問一次「是否允許」）。",
    "service_off": "要移除：在這台電腦的命令列執行 {cmd}（Windows 會問一次「是否允許」）。",
}


def _probe():
    """這個 SYNOX 程序的身分（測試換掉）。"""
    from synox import osident
    return osident.probe()


def _acl_api():
    """讀資料夾權限的 Windows API（None＝osident 自己的；測試換成假的）。"""
    return None


def _place_label(path: str, root: str, data_dir: str) -> str:
    """位置 → 給人看的相對寫法（不露出這台電腦的使用者資料夾路徑）。"""
    full, base = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(root))
    if full == base:
        return "SYNOX 資料夾本身"
    if full.startswith(base + os.sep):
        return os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    data = os.path.normcase(os.path.abspath(data_dir))
    if full == data:
        return "data（資料夾）"
    if full.startswith(data + os.sep):
        return "data" + os.sep + os.path.relpath(os.path.abspath(path), os.path.abspath(data_dir))
    return os.path.basename(path) or "（另一個位置）"


def _checks(web) -> Dict[str, object]:
    """重的部分：工作排程器、身分、資料夾權限。記 CACHE_TTL 秒。"""
    from synox import autostart, osident
    now = time.monotonic()
    hit = getattr(web, "_autostart_cache", None)
    if hit is not None and now - hit[0] < CACHE_TTL:
        return hit[1]
    root = os.path.abspath(getattr(web.config, "root", "") or ".")
    data_dir = web.config.data_dir
    out: Dict[str, object] = {}
    st = autostart.status(root)
    out["supported"] = bool(st["supported"])
    out["registered"] = bool(st["registered"] and st["here"])
    out["registered_elsewhere"] = bool(st["registered"] and not st["here"])
    out["others"] = len(st["others"])
    out["scheduler_error"] = bool(st["error"])
    out["task_name"] = str(st["name"])
    try:
        out["legacy"] = autostart.legacy_present()
    except OSError:
        out["legacy"] = False
    ident = _probe()
    why = osident.blocked(ident) if out["supported"] else None
    out["identity"] = osident.describe(ident)
    out["identity_ok"] = why is None
    out["identity_problem"] = osident.REASONS.get(why, "") if why else ""
    problems: List[Dict[str, object]] = []
    if out["supported"] and ident.sid:
        try:
            bad = osident.folder_problems(root, data_dir, ident.sid, api=_acl_api())
        except Exception:                                  # noqa: BLE001 — 讀不到＝當作有問題（保守）
            logging.warning("[WEB] autostart folder check failed", exc_info=True)
            bad = {root: ["?"]}
        for place, sids in bad.items():
            problems.append({"place": _place_label(place, root, data_dir),
                             "who": [("讀不到權限" if s == "?" else osident.who(s)) for s in sids]})
    out["folder_checked"] = bool(out["supported"] and ident.sid)
    out["folder_ok"] = out["folder_checked"] and not problems
    out["folder_problems"] = problems
    out["folder_fix"] = osident.fix_hint(root) if problems else ""
    out["pythonw"] = os.path.isfile(autostart.pythonw(root))
    from synox import service
    try:
        sv = service.status(root, data_dir)
    except Exception:                                      # noqa: BLE001 — 讀不到就當沒裝
        logging.warning("[WEB] service status failed", exc_info=True)
        sv = {"supported": False, "state": None, "installed": False, "name": "", "account": "", "error": "?"}
    out["service"] = {"supported": bool(sv.get("supported")), "installed": bool(sv.get("installed")),
                      "state": sv.get("state") or "", "name": str(sv.get("name") or ""),
                      "account": str(sv.get("account") or ""), "error": bool(sv.get("error")),
                      "nssm_ready": bool(sv.get("nssm_ready")), "handoff_pending": bool(sv.get("handoff_pending")),
                      "install_command": r".venv\Scripts\python.exe -m synox service install",
                      "uninstall_command": r".venv\Scripts\python.exe -m synox service uninstall"}
    web._autostart_cache = (now, out)
    return out


def status(web, headers) -> Dict[str, object]:
    from synox import autostart, supervise
    from synox.guard.web_api import is_local
    from synox.web.restart import SELF_RESTART
    data_dir = web.config.data_dir
    out = dict(_checks(web))
    sup = supervise.status(data_dir)
    state = supervise.read_state(data_dir)
    restarts = [float(t) for t in state.get("restarts", []) if isinstance(t, (int, float))] if isinstance(state, dict) else []
    last = str(sup.get("last") or "")
    gave_up = sup.get("gave_up") is True
    r = web.restarter
    local = is_local(web, headers)
    out.update({
        "supervisor": bool(sup.get("supervisor")),
        "tray": bool(sup.get("tray")),
        "tray_installed": supervise.tray_available(),
        "updating": bool(sup.get("updating")),
        "gave_up": gave_up,
        "last": "gave_up" if gave_up else last,
        "last_text": TEXT["last"].get("gave_up" if gave_up else last, ""),
        "last_crash_at": max(restarts) if restarts else None,
        "crashes_last_hour": len([t for t in restarts if time.time() - t < 3600]),
        "mode": r.mode,
        "local": local,
        "can_stop": local and bool(sup.get("supervisor")) and not r.busy,
        "can_restart": local and r.mode in SELF_RESTART and not r.busy,
        "on_command": autostart.ON_COMMAND,
        "off_text": TEXT["how_off"].format(cmd=autostart.OFF_COMMAND, name=out.get("task_name", "")),
        "tray_command": r".venv\Scripts\python.exe -m synox deps sync --add tray",
        "legacy_text": TEXT["legacy"] if out.get("legacy") else "",
        "not_here": "" if local else TEXT["not_here"],
    })
    svc = out.get("service") or {}
    out["service_mode"] = r.mode == "service"
    out["service_text"] = (TEXT["service_off"].format(cmd=svc.get("uninstall_command", "")) if svc.get("installed")
                           else TEXT["service_how"].format(cmd=svc.get("install_command", "")))
    if out["service_mode"]:
        out["can_stop"] = False
    out["can_enable_here"] = bool(out["supported"] and not out["registered"] and out["identity_ok"]
                                  and out["folder_ok"] and out["pythonw"] and not svc.get("installed"))
    if not out["supported"]:
        out["not_supported"] = TEXT["not_windows"]
    return out


def route(web, user, method: str, path: str, headers, body: bytes) -> tuple:
    from synox.web.restart import _audit, _json
    denied = web._owner_only(user)
    if denied:
        return denied
    if method == "GET":
        return _json(200, status(web, headers))
    if method != "POST":
        return _json(405, {"error": "只收 GET、POST。"})
    from synox.guard.web_api import is_local
    try:
        data = json.loads(body.decode("utf-8") or "{}") if body else {}
    except (ValueError, UnicodeDecodeError):
        return _json(400, {"error": "送來的不是 JSON。"})
    if not isinstance(data, dict):
        return _json(400, {"error": "送來的不是 JSON。"})
    action = data.get("action")
    audit = _audit(web)

    def note(ok: bool, code: str) -> None:
        if audit is not None:
            audit.write("autostart", by=user.tg_id, origin="web", target=str(action)[:10], ok=ok, code=code)
        logging.info("[WEB] %s asked to %s SYNOX from the autostart card: %s", user.tg_id, str(action)[:10], code)

    if action not in ("stop", "restart"):
        return _json(400, {"error": TEXT["unknown"]})
    if not is_local(web, headers):                    # 手機、經中繼／反向代理：只能看
        note(False, "not_local")
        return _json(403, {"error": TEXT["not_here"], "local": False})
    if data.get("confirm") is not True:
        return _json(400, {"error": TEXT["confirm"]})
    web._autostart_cache = None
    r = web.restarter
    if action == "restart":                           # 跟使用者選單的「🔄 重新啟動」同一個（同一套限速、同一個記號）
        code, out, why = r.request()
        note(code == 202, why)
        if code == 202:
            out = {**out, "boot": web.boot_id}
        return _json(code, out)
    from synox import supervise
    data_dir = web.config.data_dir
    if r.mode == "service":                           # 服務不能停自己的服務（沒有那個權限，也不該有）
        note(False, "service_mode")
        return _json(409, {"error": TEXT["service_stop"]})
    if not supervise.supervisor_pid(data_dir):
        note(False, "no_supervisor")
        return _json(409, {"error": TEXT["no_supervisor"]})
    with r._mu:
        if r.busy:
            note(False, "busy")
            return _json(409, {"error": TEXT["busy"], "busy": True})
        try:
            supervise.write_mark(data_dir, supervise.STOP_MARK, "web")
        except OSError as e:
            note(False, "mark_failed")
            return _json(500, {"error": f"沒辦法寫停止記號（{type(e).__name__}）。請在電腦上雙擊 Stop.bat。"})
        r.busy = True
    note(True, "ok")
    if r.stop is not None:                            # 先讓回應送出去，再自己正常結束；監工看到記號就不重開
        t = r.timer(r.delay, r.stop)
        t.daemon = True
        t.start()
    return _json(202, {"ok": True, "message": TEXT["stopping"]})


__all__ = ["CACHE_TTL", "TEXT", "route", "status"]
