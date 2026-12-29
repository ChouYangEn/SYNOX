"""
Web UI（架構 v1 §5）：本機 127.0.0.1 的網頁介面——對話頁、工具頁、設定頁。網頁只是另一條 channel（WebChannel），
走同一個 dispatcher、同一個 authorize。

  /web       拿一個一次性登入連結（10 分鐘、只給你、只能用一次）。個人版：擁有者；伺服器版：每個人（看到的只有自己的）
  /web_off   擁有者：關掉網頁介面、登出所有網頁 session，到重開 bot 之前不再開

config.json：
  "web": {"enabled": true, "port": 8830, "public_url": ""}
  public_url：營運者自己架了反向代理（要有 TLS）時，登入連結用這個網址開頭；沒填就是 http://127.0.0.1:<port>。

開不起來（埠被占用）只記錯誤，bot 其他部分照常跑；/web 會說原因。
"""

from __future__ import annotations

import os
from typing import Optional

from isdtelekit.core.registry import WRITE

from synox.packs.loader import group_policy
from synox.web.server import HOST, WebUI, login_link


def install(app, config, vault=None, *, pack_dirs=None, config_path: Optional[str] = None) -> WebUI:
    ui = WebUI(app, config, vault, pack_dirs=pack_dirs, config_path=config_path)
    app.extras["synox_web"] = ui
    from synox.web import apps as tool_apps
    tool_apps.install(app, config, ui)              # 工具服務（ADR 0024）：只建管理員，不開任何東西
    from synox.web import remote as phone_entry
    phone_entry.install(app, config, ui)            # 手機入口（ADR 0026）：只建管理員，不開任何東西
    registry = app.registry
    server = getattr(config, "mode", "personal") == "server"
    registry.ensure_group("webui", "🌐 網頁介面", "在電腦的瀏覽器裡用 SYNOX：對話、工具、設定", bare=True,
                          **group_policy(app, "everyone" if server else "owner", server))
    g = registry.group("webui")

    def cmd_web(api, chat_id, user, args):
        if not ui.enabled:
            api.send_message(chat_id, "🌐 網頁介面沒有開（config.json 的 web.enabled 是 false）。")
            return
        if ui.disabled:
            api.send_message(chat_id, "🌐 網頁介面被 /web_off 關掉了，重開 SYNOX 才會再開。")
            return
        link = ui.login_link(user.tg_id)
        where = "" if (config.web or {}).get("public_url") else \
            "\n要在跑 SYNOX 的那台電腦上打開（只聽 127.0.0.1）。"
        warn = f"\n⚠️ 現在網頁介面沒有在跑：{ui.error}" if ui.error else ""
        api.send_message(chat_id, f"🌐 網頁介面的登入連結（只能用一次、10 分鐘內有效、只給你，不要轉給別人）：\n{link}"
                                  f"{where}{warn}")

    def cmd_off(api, chat_id, user, args):
        ui.turn_off()
        api.send_message(chat_id, "🌐 網頁介面關掉了，所有網頁登入都登出了。重開 SYNOX 才會再開。")

    web_node = g.leaf("web", cmd_web, "拿網頁介面的登入連結（一次性、10 分鐘）", private_only=True, ai=False)
    off_node = g.leaf("web_off", cmd_off, "關掉網頁介面（重開 bot 才會再開）", owner_only=True, effect=WRITE, ai=False)
    from synox import guard
    gate = guard.of(app)
    if gate is not None and gate.scope is not None:          # 核心先收緊的（ADR 0025 §3）：登入連結與關網頁只收人
        for node in (web_node, off_node):
            gate.scope.restrict(node.path, callers=("human",))
    if ui.enabled:
        app.on_start.append(lambda _app: ui.start())
        app.on_stop.append(lambda _app: ui.stop())
    return ui


def issue_owner_link(config, ttl: Optional[float] = None, *, tray: bool = False) -> str:
    """精靈最後一頁、web-login、托盤用：bot 還沒開起來也能產生擁有者的登入連結（寫進 data/web_tokens.json）。
    ttl：這一個連結的效期（秒）；**只能比預設（tokens.TOKEN_TTL）短**，給更長的一律夾到上限。
    tray=True（只有托盤的「打開網頁介面」）：上限是 tokens.TRAY_TOKEN_TTL（15 分鐘，擁有者 2026-12-29 決定的例外，ADR 0070）。
    效期逐筆存在檔裡，在確認頁按「登入」那一刻檢查。"""
    from synox.web.tokens import TOKEN_TTL, TRAY_TOKEN_TTL, LoginTokens
    cap = TRAY_TOKEN_TTL if tray else TOKEN_TTL
    life = TOKEN_TTL if ttl is None else min(float(ttl), cap)
    if life <= 0:
        raise ValueError("ttl must be positive")
    tokens = LoginTokens(os.path.join(config.data_dir, "web_tokens.json"), ttl=life)
    return login_link(config, tokens.issue(config.owner_id))


__all__ = ["HOST", "WebUI", "install", "issue_owner_link", "login_link"]
