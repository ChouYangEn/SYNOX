"""SYNOX 自己更新（docs/adr/0023）：

- check.py   有沒有新版（按了才查；或使用者自己打開的每週檢查）、版本比較、通知一次；每週檢查也看工具（含外觀包）
             有沒有新版（同一組版本通知一次，只看不裝）；測試模式 SYNOX_UPDATE_API（只從環境變數、只收本機）
- prepare.py Update.bat 的前半段：下載、驗 SHA256／簽章、解到暫存資料夾（不動現在的檔案）
- signing.py release.json 的 Ed25519 簽章與公鑰
- web_api.py 網頁設定「💻 電腦與備份」的「檢查更新」卡片
換檔、退回在 setup/update.ps1（Update.bat）。
"""

from __future__ import annotations

import logging
import os

# 這裡不在載入時 import check（它會連帶載入 synox.packs → 保管箱 → cryptography）：Start.bat 的乾淨程序
# （synox/envcheck.py）只要 `from synox.update import deps`，套件一被載入就換不了（Windows 會鎖住檔案）。
# CheckResult／UpdateError／weekly_tick 照舊可以 `from synox.update import ...`，用到時才載入（PEP 562）。
_LAZY = {"CheckResult", "UpdateError", "weekly_tick"}     # 不匯出 check()：synox.update.check 是模組


def __getattr__(name):
    if name in _LAZY:
        from synox.update import check as _check
        return getattr(_check, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

TASK_ID = "system.update_check"
TICK_INTERVAL = 6 * 3600          # 每 6 小時看一次「到了沒」；真的連網只在打開每週檢查、而且離上次 ≥ 7 天


def install(app, config, config_path: str = "") -> None:
    """登記 runtime 任務 system.update_check（用現有的排程迴圈，不另開執行緒）。沒打開每週檢查時任務照跑但不連網。
    沒有 runtime（舊的組法、測試）就不登記：只剩按了才查。"""
    rt = app.extras.get("synox_runtime")
    if rt is None:
        return
    from synox import notify
    from synox.update.check import weekly_tick
    path = config_path or os.path.join(getattr(config, "root", "."), "config.json")
    data_dir = getattr(config, "data_dir", os.path.join(getattr(config, "root", "."), "data"))
    root = getattr(config, "root", ".")

    def tools():
        """裝著的工具與外觀包有沒有新版（跟網頁「載入工具清單」同一份官方清單）。只看。"""
        from synox.update.check import installed_pack_versions, tools_updates
        report = app.extras.get("synox_pack_report")
        have = {i.name: i.version or "" for i in report.items} if report else \
            installed_pack_versions(os.path.join(root, "packs"))
        return tools_updates(have, opener=getattr(app.extras.get("synox_web"), "catalog_opener", None))

    def tick(_ctx=None) -> str:
        from synox.wizard import logic
        raw = logic.read_existing(path)              # 每次讀檔：網頁上改了開關不用重開 SYNOX
        try:
            return weekly_tick(data_dir, raw, lambda text: notify.owner(app, text, kind="update"), root=root, tools=tools)
        except Exception:                            # 安靜失敗：記 log，下次再說
            logging.exception("[UPDATE] weekly check failed")
            return "這次沒查成"

    rt.loop.register(TASK_ID, "檢查 SYNOX 和工具有沒有新版（每週，要自己打開；只看不裝）", fn=tick, interval=TICK_INTERVAL,
                     timeout=120.0, first_delay=300)


__all__ = ["CheckResult", "TASK_ID", "UpdateError", "install", "weekly_tick"]
