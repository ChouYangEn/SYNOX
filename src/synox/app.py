"""
build()：SynoxConfig → isdtelekit.build_app → 基本指令（伺服器版多 accounts、limits；/help 換成看得懂的卡片 synox/helpui；
還沒裝工具時 /start、/help 多一段「去哪裡裝」，packs/library.py）→ 新手教學 /tutorial（synox/tour）→ ⏰ 提醒（系統）（schedule.install_system_remind）→ packs.load_all
→ aliases（每人的指令符號與名字）→ agent.install → privacy（隱私瀏覽，ADR 0078）→ runtime.install（排程迴圈、心跳、常駐助理）→ health.install（工具健康）→ schedule.install
→ notify.install_delivery（送達確認＋重試、電腦提醒視窗、提醒哨兵）→ notify.inbox.install（收件夾）→ update.install（選用的每週檢查新版）→ web.install（本機網頁介面）→ notify.install_buttons。
通知中心（synox/notify）最先裝：app.notify_owner 從此同時送網頁的 🔔、Telegram、Discord（docs/notifications.md）。

    config = SynoxConfig.load()
    app = build(config)
    app.run()              # 收 Telegram（Start.bat）；app.run_console() 在終端機試（Console.bat）

測試：build(config, home=FakeChannel(), adapter=FakeAdapter([...]), vault=Vault(...)) 再包成 SDK 的 BotHarness。
"""

from __future__ import annotations

import logging
from typing import Optional

from isdtelekit import build_app
from isdtelekit.host.app import App
from isdtelekit.packs import accounts, basics, help as help_pack, limits

from synox import agent, aliases, discord, guard, health, helpui, notify, policy, runtime, schedule, telegram_link, tour, update, web
from synox.config import SynoxConfig
from synox.llm import make_adapter
from synox.llm.base import LLMError
from synox.packs import library, loader
from synox.vault import open_vault

GREETING = "👋 我在了，按 /help 看我會什麼。"
_UNSET = object()


def welcome(user) -> str:
    return ("👋 嗨！我是 SYNOX，在你自己電腦上跑的小助手。\n"
            "按 /help 看我會什麼；也可以直接跟我說人話（例如「幫我記一筆 80 元咖啡」）。")


def welcome_server(user) -> str:
    return ("👋 嗨！這是一支 SYNOX 小助手。\n"
            "按 /help 看你現在能用什麼；/me 看自己的帳號，/me_upgrade 請管理員讓你用更多功能。")


def install_server_packs(app) -> None:
    """伺服器版（mode=server）才裝：帳號（/me、/me_upgrade、/user_list、/user_role…）與限制（/limit_*）。"""
    accounts.install(app)
    limits.install(app)


def build(config: SynoxConfig, *, home=None, adapter=_UNSET, vault=_UNSET, pack_dirs=None,
          config_path: Optional[str] = None) -> App:
    if pack_dirs is None:                      # 沒指定＝SYNOX 的 packs/（安裝的落點）＋ config.json 的 packs.dirs
        pack_dirs = config.pack_dirs() if hasattr(config, "pack_dirs") else loader.PACK_DIRS
    app = build_app(config, home=home)
    policy.install(app)                        # SDK 的 authorize 改走 synox/policy.py 的 decide（能力上限、bot 範圍）
    app.extras["synox_config"] = config
    app.extras["synox_pack_dirs"] = tuple(pack_dirs)
    if vault is _UNSET:
        try:
            vault = open_vault(config)
        except Exception as e:                 # 金鑰檔壞掉／換了電腦：pack 照樣載入，要保管箱的那些會報錯
            logging.error("[VAULT] cannot open: %s", e)
            app.extras["vault_error"] = str(e)
            vault = None
    app.extras["vault"] = vault
    notify.install(app, config, vault)         # 通知中心：app.notify_owner 改成同時送網頁、Telegram、Discord（synox/notify）
    guard.install(app, config, vault)          # 門禁核心（ADR 0025）：來源、稽核；之後驗證器與範圍也從這裡接上
    server = getattr(config, "mode", "personal") == "server"

    def greet(u) -> str:
        text = welcome(u) if not server or app.registry.is_owner(u) else welcome_server(u)
        hint = library.start_hint(app, u)            # 出廠不帶工具：還沒裝的話告訴擁有者去哪裡裝
        return f"{text}\n\n{hint}" if hint else text

    basics.install(app, welcome=greet)
    help_pack.install(app)
    helpui.install(app)                        # 新的 /help：工具按鈕 → 工具卡 → 指令卡（白話＋範例）；/help all 照舊（synox/helpui）
    from synox import cards as _cards
    _cards.install(app, config)                # 摘要卡（ADR 0077）：一事一卡、原地改；按鈕＝自己下宣告過的指令（synox/cards.py）
    tour.install(app, config, vault)           # 新手教學（核心，出廠就有、不是工具）：/tutorial、/help 那一行（docs/tutorials-engine.md）
    library.install(app)                       # /help 在還沒裝工具時多一則「去哪裡裝」
    if server:
        install_server_packs(app)
    schedule.install_system_remind(app)        # ⏰ 提醒（系統）：系統指令，先佔住群組名再載入 pack（QL5）
    from synox.runtime import habit_card
    habit_card.install(app)                    # 📜 習慣與規則（系統）：soul__propose_habit，AI 只能提議、你按了才寫（11.4）
    loader.load_all(app, config, vault, dirs=pack_dirs)
    aliases.install(app, config, vault)        # 每人自己的指令符號與名字（只在網頁對話；synox/aliases.py）
    if adapter is _UNSET:
        try:
            adapter = make_adapter(config, vault)
        except LLMError as e:
            logging.error("[LLM] %s", e)
            app.extras["llm_error"] = str(e)
            adapter = None
    agent.install(app, adapter, config)
    from synox.privacy import commands as _privacy
    _privacy.install(app, config)            # 隱私瀏覽 /private on|off（ADR 0078）：只在記憶體；要在 agent 之後（掛在 agent 群組）、web 之前
    discord.install(app, config, vault)      # 有開 Discord 才做事；要在 schedule/web 之前（它們用 app.home）
    telegram_link.install(app, config)       # 擁有者沒有真的 Telegram id 時，讓他之後能在網頁配對 Telegram 帳號（資料不動）
    from synox.agent import steer as _steer
    if _steer.enabled(agent.agent_settings(config)):
        _steer.install_entry(app)            # 輪中插話（docs/adr/0051）：包在最外層，拿那則訊息的 id 按 👀（vendor 不改）
    from synox.agent import ask as _ask
    _ask.install_entry(app)                  # AI 問使用者（docs/adr/0059）：記下「回覆哪一則」，認「我正在聽」的回覆（vendor 不改）
    runtime.install(app, config, vault, config_path=config_path or "")   # 要在 agent 之後（拿 adapter）、schedule 之前
    from synox.agent import deferred as _deferred
    _deferred.install(app, config, vault)    # AI 叫不動時的延後工作（docs/adr/0053）：佇列、runtime 任務、/ai_retry_list
    health.install(app, config, vault)       # 工具健康：隔離清單、runtime 任務 system.health（docs/tool-health.md）
    schedule.install(app)                    # 排程登記成 runtime 的任務 system.schedule
    notify.install_delivery(app, config, vault, config_path=config_path or "")   # 送達確認＋重試、電腦提醒視窗、提醒哨兵（ADR 0029）
    from synox.notify import inbox as _inbox
    _inbox.install(app, config)              # 收件夾（ADR 0068）：別的程式丟的紙條＝網頁 🔔 的純文字通知；任務 system.notify.inbox
    from synox.runtime import waiting as _waiting
    _waiting.install(app, config)            # 「在等你的」總表 /pending（ADR 0075）：只讀，叫回＝同一張卡再送一次
    update.install(app, config, config_path or "")   # 每週檢查新版（預設關；打開才連網）：任務 system.update_check
    web.install(app, config, vault, pack_dirs=pack_dirs, config_path=config_path)
    from synox import hub
    hub.install(app, config, vault)            # 外部入口（命令列與其他 AI，ADR 0071）：預設關，關著不建資料夾、不讀
    notify.install_buttons(app)              # Telegram／Discord 上通知的按鈕（提醒的「5 分鐘後再提醒」、工具畫面的「現在關掉」）
    app.on_start.append(lambda a: notify.owner(a, GREETING, kind="greeting"))
    from synox import autostart as _autostart
    app.on_start.append(lambda a: _autostart.announce_migrated(a, config.data_dir))   # 更新時換了舊捷徑：說一次（ADR 0070）
    return app
