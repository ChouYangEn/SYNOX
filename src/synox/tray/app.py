"""
托盤的畫圖層：pystray（選裝 `synox[tray]`）。邏輯全在 tray/logic.py；這裡只把它接到 Windows 的系統匣。

- 一次只有一個托盤（data/tray.lock）。圖示是字母 S（綠＝在跑、灰＝停了、黃＝說不準）。
- **所有改圖示、改選單的動作都在同一條執行緒做**（pystray 的 setup 執行緒；pystray 在 win32 上 update_menu 不是
  執行緒安全的）：選單的按鈕只把動作丟進佇列，由那條執行緒執行、重新看狀態、更新圖示與選單。
- 看到更新記號（data/update.inprogress）就自己結束：放掉 .venv 的檔案鎖，更新完由監工再開。
- 不收任何輸入、不顯示驗證碼或連結內容；沒有「結束」選項。
- 收件夾的紙條：跳一則 Windows 桌面通知「有一張來自「名字」（來源未驗證）的通知」（tray/notices.py；不帶內文、沒有按鈕）。
"""

from __future__ import annotations

import logging
import os
import queue
import time
import webbrowser
from typing import Optional

from synox.tray import logic

SERVICE_TTL = 10.0               # 秒：開機服務的狀態（sc query）多久重看一次


def _image(state: str):
    from PIL import Image, ImageDraw, ImageFont
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((2, 2, size - 2, size - 2), fill=logic.COLORS.get(state, logic.COLORS["unsure"]) + (255,))
    try:
        font = ImageFont.truetype("segoeuib.ttf", 44)
    except OSError:
        font = ImageFont.load_default()
    box = draw.textbbox((0, 0), "S", font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    draw.text(((size - w) / 2 - box[0], (size - h) / 2 - box[1]), "S", font=font, fill=(255, 255, 255, 255))
    return img


def _open_path(path: str) -> None:
    if os.path.isdir(path) or os.path.isfile(path):
        os.startfile(path)                                    # type: ignore[attr-defined]  # Windows only


def main(config_path: Optional[str] = None) -> int:
    try:
        import pystray  # noqa: F401
        import PIL  # noqa: F401
    except ImportError:
        print(logic.HOW_TO_INSTALL)
        return 3
    from isdtelekit.host.lock import claim_lock, release_lock

    from synox import supervise
    from synox.config import CONFIG_PATH, ROOT, SynoxConfig
    path = config_path or CONFIG_PATH
    config = SynoxConfig.load(path, require_token=False)
    data_dir = config.data_dir
    root = os.path.abspath(getattr(config, "root", "") or ROOT)
    port = int((config.web or {}).get("port") or 8830)
    lock = os.path.join(data_dir, supervise.TRAY_LOCK)
    if claim_lock(lock):
        return 0
    try:
        return _loop(config, root, data_dir, port, path if config_path else "")
    finally:
        release_lock(lock)


def _loop(config, root: str, data_dir: str, port: int, config_arg: str) -> int:
    import pystray

    from synox import instances, supervise
    from synox.tray import notices
    from synox.web import issue_owner_link

    jobs: "queue.Queue[str]" = queue.Queue()
    current = {"snap": logic.Snapshot("unsure", "看狀態中…", False, False)}

    from synox import service

    svc_cache = {"at": -1e9, "state": None}

    def service_state(force: bool = False):
        """開機服務的狀態（sc.exe 不要每 3 秒叫一次：記 SERVICE_TTL 秒；按了按鈕就重看）。"""
        now = time.monotonic()
        if force or now - svc_cache["at"] >= SERVICE_TTL:
            svc_cache["state"] = service.service_state(root)
            svc_cache["at"] = now
        return svc_cache["state"]

    def look(force: bool = False) -> logic.Snapshot:
        return logic.snapshot(supervise.status(data_dir), lambda: instances.port_state(data_dir, port),
                              service_state(force))

    def svc_stop() -> None:
        service.stop(root)
        service.wait_stopped(root, timeout=30)

    def ctx() -> logic.Ctx:
        return logic.Ctx(
            snap=current["snap"],
            issue_link=lambda ttl: issue_owner_link(config, ttl=ttl, tray=True),
            open_url=webbrowser.open,
            request_stop=lambda: supervise.request_stop(data_dir, by="tray"),
            start_supervisor=lambda: supervise.start_supervisor_detached(root, config_arg),
            write_restart=lambda: supervise.write_mark(data_dir, supervise.RESTART_MARK, "tray"),
            open_path=_open_path,
            logs_dir=os.path.join(data_dir, "logs"),
            help_path=os.path.join(root, "docs", "service.md" if current["snap"].service else "autostart.md"),
            service_start=lambda: service.start(root),
            service_stop=svc_stop)

    def item(model_id: str) -> pystray.MenuItem:
        def text(_item):
            return next(i.label for i in logic.menu_model(current["snap"]) if i.id == model_id)

        def enabled(_item):
            return next(i.enabled for i in logic.menu_model(current["snap"]) if i.id == model_id)
        default = next(i.default for i in logic.menu_model(current["snap"]) if i.id == model_id)
        return pystray.MenuItem(text, lambda _icon, _item: jobs.put(model_id), enabled=enabled, default=default)

    ids = [i.id for i in logic.menu_model(current["snap"])]
    menu = pystray.Menu(*[item(i) for i in ids[:2]], pystray.Menu.SEPARATOR, *[item(i) for i in ids[2:5]],
                        pystray.Menu.SEPARATOR, *[item(i) for i in ids[5:]])
    icon = pystray.Icon("SYNOX", _image("unsure"), "SYNOX", menu)

    def worker(ic) -> None:                       # 唯一一條會改圖示／選單的執行緒
        ic.visible = True
        shown = None
        while True:
            try:
                job = jobs.get(timeout=logic.POLL_S)
            except queue.Empty:
                job = None
            if job:
                try:
                    msg = logic.run_action(job, ctx())
                    if msg:
                        logging.info("[TRAY] %s: %s", job, msg)
                except Exception:                 # noqa: BLE001 — 托盤不能因為一個按鈕掛掉
                    logging.exception("[TRAY] action %s failed", job)
            if supervise.updating(data_dir):      # 更新中：讓位（放掉 .venv 的檔案鎖）
                ic.stop()
                return
            try:                                  # 收件夾的紙條：只說誰寄的（不帶內文、沒有按鈕）
                names = notices.take(data_dir)
                if names:
                    ic.notify(notices.text_for(names), notices.TITLE)
            except Exception:                     # noqa: BLE001 — 通知跳不出來不能讓托盤掛掉
                logging.exception("[TRAY] desktop notice failed")
            snap = look(force=bool(job))
            current["snap"] = snap
            if snap != shown:
                ic.icon = _image(snap.state)
                ic.title = logic.tooltip(snap)
                ic.update_menu()
                shown = snap

    icon.run(setup=worker)
    return 0


__all__ = ["main"]
