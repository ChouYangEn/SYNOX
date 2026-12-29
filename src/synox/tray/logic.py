"""
托盤的邏輯（不畫圖、不 import pystray；測試只測這一層）。docs/adr/0070 決定 5～7。

    snapshot(...)          → Snapshot：狀態（running 綠／stopped 灰／unsure 黃）、一行說明、監工在不在
    menu_model(snap)       → [Item]：打開網頁介面、狀態一行、啟動、停止、重新啟動、記錄資料夾、說明（**沒有「結束」**：
                             關掉就找不回來；登出時跟著結束）
    run_action(id, ctx)    → 給人看的一句話

狀態只看 `/alive`（不用登入；instances.port_state 比對 data/web_alive.json 的開機代號）與鎖檔（host.lock、supervise.lock），
不呼叫任何要登入的 API、不帶 cookie。「打開網頁介面」＝跟 `synox web-login` 同一段：一次性擁有者連結、只送給這個資料夾的
SYNOX、效期只有 LINK_TTL 秒（在確認頁按「登入」那一刻檢查）。叫監工停止／重開只寫 data/ 的記號檔（supervise.py），不開埠。

開機服務模式（docs/adr/0073；service_state 不是 None）：狀態看 Windows 的服務管理員（本人有查詢權）＋`/alive`；
啟動／停止／重新啟動＝請服務管理員做（裝的時候給了本人「啟動／停止」權，不跳 UAC），不碰監工的記號檔。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

LINK_TTL = 15 * 60               # 秒：托盤發的登入連結（從按下去到在確認頁按「登入」；擁有者 2026-12-29 決定 15 分鐘＝web.tokens.TRAY_TOKEN_TTL）
POLL_S = 3.0

COLORS = {"running": (46, 160, 67), "stopped": (140, 140, 140), "unsure": (219, 171, 9)}


@dataclass(frozen=True)
class Snapshot:
    state: str                   # running｜stopped｜unsure
    line: str                    # 狀態一行（給人看）
    supervisor: bool
    running: bool
    updating: bool = False
    service: bool = False        # 這一份裝成開機服務（狀態與啟停都走服務管理員）


@dataclass(frozen=True)
class Item:
    id: str
    label: str
    enabled: bool = True
    default: bool = False        # 點兩下圖示＝這一項


def snapshot(status: Dict[str, object], port_state: Callable[[], str],
             service_state: Optional[str] = None) -> Snapshot:
    """status：supervise.status(data_dir)；port_state：instances.port_state 綁好 data_dir 與 port（ours｜other｜free）；
    service_state：這一份的開機服務在服務管理員的狀態（None＝沒裝成服務）。"""
    if service_state is not None:
        return _service_snapshot(status, port_state, service_state)
    sup = bool(status.get("supervisor"))
    run = bool(status.get("running"))
    if status.get("updating"):
        return Snapshot("unsure", "SYNOX 正在更新…", sup, run, True)
    if run:
        ps = port_state()
        if ps == "ours":
            return Snapshot("running", "SYNOX 在跑" + ("（當掉會自己重開）" if sup else ""), sup, run)
        if ps == "other":
            return Snapshot("unsure", "SYNOX 開著，但網頁的埠被別的程式占了", sup, run)
        return Snapshot("unsure", "SYNOX 正在開…", sup, run)
    if sup:
        return Snapshot("unsure", "正在開／重新開 SYNOX…", sup, run)
    if status.get("gave_up"):
        return Snapshot("unsure", "SYNOX 一直當掉，監工先停了：看記錄資料夾", sup, run)
    return Snapshot("stopped", "SYNOX 沒在跑", sup, run)


def _service_snapshot(status: Dict[str, object], port_state: Callable[[], str], st: str) -> Snapshot:
    if status.get("updating"):
        return Snapshot("unsure", "SYNOX 正在更新…", False, False, True, service=True)
    if st == "running":
        ps = port_state()
        if ps == "ours":
            return Snapshot("running", "SYNOX 在跑（開機服務；當掉會自己重開）", False, True, service=True)
        if ps == "other":
            return Snapshot("unsure", "開機服務在跑，但網頁的埠被別的程式占了", False, True, service=True)
        return Snapshot("unsure", "開機服務在跑，SYNOX 正在開…", False, True, service=True)
    if st in ("start_pending", "continue_pending"):
        return Snapshot("unsure", "開機服務正在啟動…", False, True, service=True)
    if st in ("stop_pending", "pause_pending"):
        return Snapshot("unsure", "開機服務正在停止…", False, True, service=True)
    if st == "stopped":
        return Snapshot("stopped", "開機服務停了（按「啟動」，或下次開機會自己跑）", False, False, service=True)
    return Snapshot("unsure", "看不出開機服務的狀態", False, False, service=True)


def menu_model(snap: Snapshot) -> List[Item]:
    busy = snap.updating
    return [
        Item("open_web", "打開網頁介面", enabled=snap.state == "running", default=True),
        Item("status", snap.line, enabled=False),
        Item("start", "啟動", enabled=not busy and not snap.running and not snap.supervisor),
        Item("stop", "停止", enabled=not busy and (snap.running or snap.supervisor)),
        Item("restart", "重新啟動", enabled=not busy and (snap.running or snap.supervisor)),
        Item("logs", "打開記錄資料夾"),
        Item("help", "說明"),
    ]


@dataclass
class Ctx:
    """run_action 要用到的東西（測試全部換成假的）。"""
    snap: Snapshot
    issue_link: Callable[[int], str]          # 效期（秒）→ 一次性擁有者連結
    open_url: Callable[[str], None]
    request_stop: Callable[[], List[str]]     # supervise.request_stop 綁好 data_dir
    start_supervisor: Callable[[], None]
    write_restart: Callable[[], None]         # 寫 data/supervise.restart
    open_path: Callable[[str], None]
    logs_dir: str
    help_path: str
    service_start: Optional[Callable[[], None]] = None      # 開機服務模式：請服務管理員啟動／停止
    service_stop: Optional[Callable[[], None]] = None


def run_action(action: str, ctx: Ctx) -> str:
    snap = ctx.snap
    if action == "open_web":
        if snap.state != "running":
            return "SYNOX 還沒好，等圖示變綠色再按。"
        ctx.open_url(ctx.issue_link(LINK_TTL))
        return f"已經打開網頁（登入連結 {LINK_TTL // 60} 分鐘內有效、只能用一次）。"
    if snap.service and action in ("start", "stop", "restart"):
        return _service_action(action, ctx)
    if action == "start":
        if snap.running or snap.supervisor:
            return "SYNOX 已經開著了。"
        ctx.start_supervisor()
        return "開 SYNOX 中…"
    if action == "stop":
        return " ".join(ctx.request_stop())
    if action == "restart":
        if snap.supervisor:
            ctx.write_restart()
            return "重新啟動中…"
        if snap.running:                       # 不是監工開的（Start.bat）：停掉，改由監工開
            ctx.request_stop()
            ctx.start_supervisor()
            return "重新啟動中…"
        return "SYNOX 沒在跑：按「啟動」。"
    if action == "logs":
        ctx.open_path(ctx.logs_dir)
        return ""
    if action == "help":
        ctx.open_path(ctx.help_path)
        return ""
    return ""


def _service_action(action: str, ctx: Ctx) -> str:
    snap = ctx.snap
    if ctx.service_start is None or ctx.service_stop is None:
        return "這個托盤不能控制開機服務（請用 synox service start／stop）。"
    if action == "start":
        if snap.running:
            return "SYNOX 已經開著了。"
        ctx.service_start()
        return "已經請 Windows 啟動開機服務…"
    if action == "stop":
        if not snap.running:
            return "開機服務本來就停了。"
        ctx.service_stop()
        return "已經請 Windows 停止開機服務（不會自己再開；下次開機還是會跑）。"
    if not snap.running:
        ctx.service_start()
        return "開機服務原本停了：已經請 Windows 啟動。"
    ctx.service_stop()
    ctx.service_start()
    return "重新啟動中…"


def tooltip(snap: Snapshot) -> str:
    return f"SYNOX：{snap.line}"[:120]


HOW_TO_INSTALL = ("托盤小圖示是選裝的，這台還沒裝。要裝的話，在 SYNOX 資料夾開命令列執行：\n"
                  "  .venv\\Scripts\\python.exe -m synox deps sync --add tray\n"
                  "（會裝 pystray 與 Pillow 兩個套件；不裝也沒關係，SYNOX 照常可以用，網頁用桌面的 SYNOX 捷徑打開。）")


__all__ = ["COLORS", "Ctx", "HOW_TO_INSTALL", "Item", "LINK_TTL", "Snapshot", "menu_model", "run_action", "snapshot",
           "tooltip"]
