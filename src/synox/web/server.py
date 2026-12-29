"""
Web UI 的 HTTP 那一層（標準函式庫 ThreadingHTTPServer，只綁 127.0.0.1；唯一例外是 SYNOX 自己的容器，見 bind_host）。

設計：所有判斷都在 WebUI.route(method, path, headers, body, session) -> (status, headers, body)；
BaseHTTPRequestHandler 只是薄殼（讀 body、呼叫 handle、寫回去）。測試直接呼叫 route／handle，不開埠。

    GET  /                          app.html（每次回應一個 nonce 的 CSP；沒有 inline 事件、沒有外部資源）
    GET  /login?t=<token>           一次性登入連結 → 確認頁「你將以 <名字> 登入」（不用掉連結；防 login CSRF）
    POST /login                     確認頁的按鈕（f＝一次性表單 token＋synox_login cookie、Origin 要是自己）
                                    → 用掉連結 → cookie session → 303 到 /#chat
    POST /api/packs/<name>/panel-ticket   看得到這個 pack 的人：拿一張面板的票（綁 pack＋這個登入＋這個人，8 小時；
                                    登出就作廢；web/paneltickets.py、ADR 0028 §5）→ {"ticket"}
    GET  /packs/<name>/panel/<票>/  pack 的 web.panel（工具頁用 <iframe sandbox="allow-scripts"> 掛：opaque origin、
                                    沒有 cookie）。只認票、不看 cookie；回應的 CSP 自己也帶 `sandbox allow-scripts`
    GET  /packs/<name>/panel/<票>/api/<route>   面板讀資料（面板裡寫相對網址 api/<route>）：只有這個 pack 在 web.api
                                    宣告的 GET、以發票那個人的身分；Access-Control-Allow-Origin: null（沒有 credentials）
                                    舊的 /packs/<name>/panel（同源、靠 cookie）不再提供：一律 404
    GET  /theme/preview?name=|staged=&mode=   外觀的預覽小頁（沒有 script；設定 → 外觀、安裝報告用 iframe 掛）
    GET  /theme/font/<pack>/<file>  外觀包附的字型（只收 theme.fonts 宣告的 .woff2）
    GET  /api/appearance            設定 → 外觀：裝了哪些外觀包、這個人選了什麼、自己貼的（synox/theme/appearance.py）
    POST /api/appearance            {"theme", "mode", "reset"}；POST /api/appearance/custom {"slot", "text", "preview"}
    GET  /tutorials/<name>/         圖文教學 docs/tutorials/<name>/index.html（公開文件，不用登入；synox/tutorials.py）
    GET  /api/packs/link            擁有者：連接的本機服務（狀態、寫入權）；不是這台電腦的請求只給名字與狀態（packs/link_web.py）
    POST /api/packs/link/<動作>      stage｜confirm｜reapprove｜unlink｜writer：擁有者＋這台電腦（guard.web_api.is_local）＋解鎖
                                    （ADR 0039 §5、ADR 0067；每一次都記安全紀錄）
    GET  /api/hub                   擁有者：外部入口（命令列與其他 AI，ADR 0071）開著沒、最近的任務（hub/web.py）
    POST /api/hub/settings|cancel   打開（這台電腦＋要時先解鎖）、關掉、直接寫入的開關、取消任務；每次都記安全紀錄
    POST /api/packs/adopt           {"name"}：擁有者按「送去安裝頁檢查」：沒有經過安裝頁的 pack（狀態 unapproved）
                                    原地打包 → 跟上傳同一條路的報告；按確認＝/api/packs/install 帶 adopt: true（packs/adopt.py）
    GET  /api/pack-staged/<token>   `python -m synox install` 暫存好的 pack 的檢查報告（擁有者；網頁 ?pack=<token>#settings:packs）
    GET  /api/packs/staged          擁有者：還沒按確認的暫存 pack（待核准清單，不用 token；過期的順便清掉）
    POST /api/packs/discard         {"token"}：擁有者「不要裝」，刪掉那一份暫存
    POST /api/packs/library         擁有者按「載入工具清單」：抓官方工具庫的清單（網址寫死在 packs/catalog.py，只有這時才連網）
                                    ；updates＝裝著、有新版的工具與外觀包（網頁的「有 N 個工具可以更新」＋「全部更新」）
    POST /api/packs/wardrobe        擁有者按「看衣櫃」：同一份官方清單，只列外觀包（kind=theme；設定 → 外觀 → 衣櫃）
    POST /api/packs/library/install {"name"}：伺服器從官方發佈頁下載那個工具、對大小與雜湊 → admin.stage（跟上傳同一條路）
                                    → 回同一份報告；裝要另外按確認（/api/packs/install）
    GET  /api/pack-secrets/<name>   工具頁「連接」：auth.fields 的狀態（有填、最後 4 碼；secret 的值永遠不回）
    POST /api/pack-secrets/<name>   {"values": {欄位: 值}, "clear": [...]}：存進保管箱（空字串＝沿用原值）
                                    個人版只有擁有者、伺服器版每人設自己的
    GET  /api/glances               🔔 面板的工具分頁：這個人看得到、有宣告 web.glance 的工具的摘要卡（web/glance.py、ADR 0060；
                                    每張卡各自逾時、壞的只顯示「暫時讀不到」；不輪詢、不存、不給 AI）
    GET  /api/glances?only=pinned|<name>   只讀釘上去的／某一個工具的
    GET  /api/toolbar               釘選（🔔 面板的工具分頁、側欄小標籤）：釘了哪些、可以釘哪些、哪些要出「可以放到 🔔 面板」的提示（web/toolbar.py）
    POST /api/toolbar               {"pins": [...]}：整份換掉（順序）；POST /api/toolbar/hint {"pack", "pin"}：提示按了放或不用
    POST /api/glances/<name>/do     {"action", "command", "values", "confirm"}：摘要卡上的動作＝這個工具自己的、pack.json 列出的指令，
                                    伺服器用代號找回固定的值、重新驗過（輸入欄、policy.decide、第 4 關、每人每分鐘上限）再送進「🧰 工具頁」
                                    （跟工具頁同一條路：dispatcher、確認卡）→ {"since", "text"}
    GET  /api/tools                 工具頁：看得到的工具（說明、指令、參數表單）＋這個人的群組排版（layout）
    POST /api/tools/layout          {"groups": [{"id", "title", "tools": [...]}]}｜{"reset": true}：存這個人自己的排版
                                    （web/toolpage.py；不寫進 pack 資料夾，擁有者與成員各自一份）
    POST /api/tools/health          {"key", "action": "recheck"|"release"}：擁有者重新檢查／解除隔離一個工具（docs/tool-health.md）
    GET  /api/tour                  新手教學：這個人看得到的步驟（純資料）＋進度＋要不要問「要不要我帶你走一遍？」（synox/tour）
    POST /api/tour/progress         {"tour", "step", "state", "done"}：只存這個人自己的教學進度（教學不呼叫別的會改東西的 API）
    POST /api/tour/offer            {"answer": "later"|"start"}：第一次打開網頁那句邀請的回答
    GET  /api/usage?period=hour|day|week|month   擁有者：AI 用量與花費（依期間分組；agent/usage_report.py）
    GET  /api/settings/channels     擁有者：Telegram／Discord 的狀態（存了沒、bot 名字、要不要重開；token 永遠不回）
    /api/agenda, /api/agenda/<id>/<action>   排程與自動化的總表與按鈕（ADR 0061；runtime/agenda_api.py、docs/runtime-api.md）
    /api/waiting                             「在等你的」總表（ADR 0075；runtime/waiting.py）：只讀
    /api/settings/procs, …/procs/<n>/stop    SYNOX 開的外部程式（ADR 0075；web/procs_api.py）：停只收這台電腦＋確認
    /api/runtime/...                擁有者：主控面板（心跳、常駐助理、soul.md、任務狀態；合約 docs/runtime-api.md，
                                    `PUT /api/runtime/soul` 是唯一收 PUT 的）
    POST /api/settings/channels/telegram|discord   {"token"}：跟精靈一樣先驗（getMe）再存；重開 SYNOX 才生效
    POST /api/report                「遇到問題？」：給 GitHub 問題單用的安全摘要（web/report.py；擁有者＝完整、其他人＝只有版本；
                                    不連網，開 GitHub 是使用者自己按的連結）
    /api/...                        JSON；都要登入；改東西的（非 GET）都要 X-SYNOX-CSRF 等於 session 的 csrf，
                                    有 Origin 的話要跟 Host 一樣

每個 API 都用 session 的那個人（app.users）算權限：工具頁問 registry.visible、送出的指令經 dispatcher（authorize），
設定頁的 AI、pack、備份只有擁有者；帳號頁是伺服器版的擁有者／管理員。
"""

from __future__ import annotations

import contextvars
import hmac
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html import escape
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from isdtelekit.core.channel import CallbackInfo, Inbound

from synox import __version__, notify, tutorials
from synox.guard import origin as guard_origin
from synox.guard.stepup import sensitive_action as stepup_sensitive
from synox.packs import packwarn
from synox.packs.manifest import stage_text
from synox.theme import contract as theme_contract
from synox.theme.appearance import Appearance, AppearanceError
from synox.web import api_commands, report as reporting, restart as restart_api, toolpage
from synox.web.channel import WEB, WebChannel
from synox.agent.quote import quote_plain, reply_quote
from synox.web.chats import MOTHER_CHAT, TOOLS_CHAT, ChatStore, excerpt
from synox.web.paneltickets import PanelTickets
from synox.tray.logic import LINK_TTL as TRAY_LINK_TTL
from synox.web.tokens import TOKEN_TTL, LoginTokens, Session, Sessions, digest


_UNLOCK_LINE = re.compile(r"^(/(?:unlock|sudo)(?:_on)?)(?:@\w+)?\s+\S.*$", re.IGNORECASE | re.DOTALL)
_CODE_ONLY = re.compile(r"^\d{3} ?\d{3}$")


def mask_code(text: str) -> str:
    """`/unlock 123456` → `/unlock ······`；只有 6 位數的一則 → `······`。"""
    m = _UNLOCK_LINE.match(text)
    if m:
        return m.group(1) + " ······"
    return "······" if _CODE_ONLY.match(text) else text


_PEER: "contextvars.ContextVar[str]" = contextvars.ContextVar("synox_web_peer", default="")


def current_peer() -> str:
    """這個請求連線的對方位址（WebUI.handle 設；沒有＝空字串＝當作不是本機）。"""
    return _PEER.get()


def in_container(environ=None, exists=os.path.exists) -> bool:
    environ = os.environ if environ is None else environ
    return str(environ.get(CONTAINER_ENV, "")).strip() == "1" or any(exists(p) for p in CONTAINER_MARKERS)


def web_origin(session: Session, local: bool = False) -> "guard_origin.Origin":
    """主機台的來源：surface＝"web:"＋這個登入的代號（防偽造 token 的雜湊前 16 碼；兩個登入不一樣，不洩漏 cookie）。
    local：這個請求過了 guard.web_api.is_local（這台電腦的瀏覽器；工具用 kit.caller().local／SYNOX_CALLER_LOCAL 看得到）。"""
    return guard_origin.Origin("web", int(session.tg_id), surface="web:" + digest(session.csrf)[:16], local=bool(local))


def _local_request(ui, headers) -> bool:
    """這個請求是不是這台電腦的瀏覽器（沿用 guard.web_api.is_local；不看「來源是 127.0.0.1」）。出錯＝不是。"""
    from synox.guard.web_api import is_local
    try:
        return bool(is_local(ui, headers))
    except Exception:
        logging.exception("[WEB] is_local failed (treated as not local)")
        return False

HOST = "127.0.0.1"                    # 只綁這個；要對外由營運者自己架反向代理＋TLS（docs/security.md）。
#                                       唯一的例外是 SYNOX 自己的容器（bind_host，docs/docker.md「為什麼容器裡綁 0.0.0.0 是安全的」）
SERVE_POLL_S = 2.0                    # 收請求的執行緒多久看一次「要不要關」（標準函式庫預設 0.5 秒；關網頁本來就在背景收，常駐時少醒幾次）
CONTAINER_ENV = "SYNOX_IN_CONTAINER"  # 映像檔（Dockerfile）設成 1
BIND_ENV = "SYNOX_WEB_BIND"           # 容器裡才收：0.0.0.0（讓宿主經 compose 發佈到宿主 127.0.0.1 的埠連進來）
CONTAINER_BIND_HOSTS = (HOST, "0.0.0.0")
# 設定頁換 AI 來源時沿用的 llm 設定（不是來源本身的欄位；docs/adr/0008、0010、0012、0014～0019）
KEEP_LLM_KEYS = ("completion_guard", "verify_retries", "summarize_on_limit", "think",
                 "max_tools", "tool_result_chars", "prompt_tail", "sampling", "options",   # 0013～0019
                 "vision", "vision_model", "vision_limits",                               # 0021
                 "waterfall",                    # 0046：換主要來源不洗掉備援（備援在自己的那一塊改）
                 "prompt_cache", "keep_alive")   # 0063
# 「真的在容器裡」的證據（任一個存在就算）：Docker 的 /.dockerenv、podman 的 /run/.containerenv、
# SYNOX 映像檔自己放的 /etc/synox/container。光有環境變數不夠：怕有人在一般電腦上照抄容器的環境變數
CONTAINER_MARKERS = ("/.dockerenv", "/run/.containerenv", "/etc/synox/container")
COOKIE = "synox_session"
LOGIN_COOKIE = "synox_login"          # 登入確認頁發的、綁這個瀏覽器（POST /login 要帶）
LOGIN_FORM_TTL = 600.0
LOGIN_FORMS_MAX = 200
LOGIN_HOW = ("在跑 SYNOX 的這台電腦上雙擊桌面的「SYNOX」捷徑（或 SYNOX 資料夾裡的 Open-SYNOX.bat）會打開新的登入連結；"
             "有接 Telegram／Discord 的話，也可以跟 bot 打 /web。")
# 效期依發連結的地方不同（聊天、捷徑：TOKEN_TTL；托盤：tray/logic.LINK_TTL，ADR 0070）：兌換時已經看不出是哪一種，兩種都說
LOGIN_BAD = ("這個連結用過了、過期了（聊天或捷徑拿的連結 {chat} 分鐘內有效；托盤「打開網頁介面」的 {mins} 分鐘），或打錯了。"
             .format(chat=max(1, int(TOKEN_TTL // 60)), mins=max(1, int(TRAY_LINK_TTL // 60))) + LOGIN_HOW)
CSRF_HEADER = "x-synox-csrf"
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
MAX_BODY = 256 * 1024
MAX_TEXT = 4000
CHAT_RE = re.compile(r"^(c\d{1,6}|tools|mother)$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
# 隔開的面板（ADR 0028 §5）：/packs/<name>/panel/<票>/ 與 /packs/<name>/panel/<票>/api/<route>
PANEL_RE = re.compile(r"^/packs/([a-z][a-z0-9_-]{0,31})/panel/([A-Za-z0-9_-]{16,64})/"
                      r"(?:api/([a-z0-9][a-z0-9_-]{0,31}))?$")
PANEL_TICKET_RE = re.compile(r"(/packs/[^/]+/panel/)[^/]+")      # 寫日誌前把票遮掉
# 面板頁的 CSP：`sandbox allow-scripts`＝就算哪裡忘了 iframe 的 sandbox 屬性（或有人直接開這個網址），
# 瀏覽器也把它當 opaque origin（沒有 cookie、碰不到主頁）。connect-src 'self'＝只打得到這台 SYNOX（自己的 api/<route>）。
PANEL_CSP = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
             "img-src data:; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")

Resp = Tuple[int, List[Tuple[str, str]], bytes]

BASE_HEADERS = [("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                ("Cache-Control", "no-store"), ("Cross-Origin-Opener-Policy", "same-origin")]


def _json(status: int, data, extra: Optional[List[Tuple[str, str]]] = None) -> Resp:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return status, BASE_HEADERS + [("Content-Type", "application/json; charset=utf-8"),
                                   ("X-Frame-Options", "DENY"),
                                   ("Cross-Origin-Resource-Policy", "same-origin")] + (extra or []), body


def _err(status: int, message: str) -> Resp:
    return _json(status, {"error": message})


def _member_label(llm: dict) -> str:
    """一個 AI 來源（llm 那一塊或備援的一項）給人看的名字；不帶金鑰、不帶網址。"""
    kind = str((llm or {}).get("kind") or "none")
    model = str((llm or {}).get("model") or "")
    tail = f"（{model}）" if model else ""
    if kind == "local":
        from synox.wizard import logic
        return f"本地 {logic.LOCAL_SERVERS.get(str(llm.get('server') or 'ollama'), '伺服器')}{tail}"
    if kind == "claude_code":
        return f"Claude Code{tail}"
    from synox.llm import sources
    if kind == sources.KIND:
        return sources.label_of(str(llm.get("source") or "")) + tail
    return sources.LEGACY_LABELS.get(kind, kind) + tail


# app.html 裡的 /*{{INCLUDE:檔名}}*/ 換成 static/ 裡那個檔的內容（主控頁的 control.js／control.css）。
# 分成檔好維護、好測；送出去仍是一頁、同一個 nonce，不多開靜態檔的路由。只認 static/ 底下的 .js／.css 檔名。
INLINE_RE = re.compile(r"/\*\{\{INCLUDE:([a-z][a-z0-9_-]{0,40}\.(?:js|css))\}\}\*/")


# 伺服器自己產生的小頁（登入確認、登入失敗）共用的樣式：顏色從 synox/theme/contract.py 拿（ADR 0042：只宣告一次）。
# 這幾頁不套外觀包（還沒登入、沒有 nonce），用的是 SYNOX 原本的顏色；CSP 是 style-src 'unsafe-inline'，沒有 script。
PAGE_TOKENS = ("bg", "surface", "line", "text", "muted", "accent", "accent-ink", "soft", "warn-soft", "warn")


def _page_vars(mode: str) -> str:
    values = theme_contract.default_tokens(mode)
    return ";".join(f"--{'accent-soft' if k == 'soft' else k}:{values[k]}" for k in PAGE_TOKENS)


PAGE_CSS = (
    f":root{{{_page_vars('light')};color-scheme:light dark}}"
    f"@media (prefers-color-scheme:dark){{:root{{{_page_vars('dark')}}}}}"
    "*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:16px;"
    "background:var(--bg);color:var(--text);font:15px/1.6 \"Segoe UI\",\"Microsoft JhengHei UI\","
    "\"Microsoft JhengHei\",\"PingFang TC\",\"Noto Sans TC\",system-ui,sans-serif}"
    ".card{width:min(500px,100%);background:var(--surface);border:1px solid var(--line);border-radius:14px;"
    f"padding:28px;box-shadow:{theme_contract.FIXED['light']['shadow-md']}}}"
    ".mark{width:44px;height:44px;border-radius:13px;display:grid;place-items:center;margin-bottom:16px;"
    "font-weight:800;font-size:20px;color:var(--accent-ink);background:var(--accent)}"
    "h1{font-size:22px;margin:0 0 10px}p{margin:10px 0}.big{font-size:1.15em}.muted{color:var(--muted);font-size:14px}"
    ".warn{background:var(--warn-soft);color:var(--warn);border-radius:10px;padding:10px 12px}"
    "a{color:var(--accent)}button{font:inherit;font-weight:650;font-size:16px;min-height:44px;padding:8px 26px;"
    "margin-top:8px;border-radius:10px;border:1px solid var(--accent);background:var(--accent);"
    "color:var(--accent-ink);cursor:pointer}button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}"
)


def _page(status: int, title: str, text: str, extra: Optional[List[Tuple[str, str]]] = None) -> Resp:
    """伺服器自己產生的小頁（登入失敗等）：內容一律 escape。"""
    html = ("<!doctype html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{escape(title)}</title><style>{PAGE_CSS}</style></head><body><main class=\"card\">"
            "<div class=\"mark\" aria-hidden=\"true\">S</div>"
            f"<h1>{escape(title)}</h1><p>{escape(text)}</p><p><a href=\"/\">回 SYNOX</a></p></main></body></html>")
    return status, BASE_HEADERS + [("Content-Type", "text/html; charset=utf-8"), ("X-Frame-Options", "DENY"),
                                   ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                                                               "frame-ancestors 'none'")] + (extra or []), \
        html.encode("utf-8")


# app.html 裡的 <!-- include: 檔名 -->：送出頁面時換成 static/ 裡那個檔的內容（同一個 nonce 的 <style>／<script>），
# CSP 不用放寬、也不多一個靜態檔的路由。只收這張清單裡的檔（工具頁；scripts/make_ui_preview.py 用同一個函式）。
INCLUDES = {"tools.css": "style", "tools.js": "script", "tour.css": "style", "tour.js": "script",
            "helpdock.css": "style", "helpdock.js": "script", "aliases.js": "script"}
INCLUDE_RE = re.compile(r"<!-- include: ([a-z0-9_.-]+) -->")
# app.html 的 :root 裡的 /*{{TOKENS:light|dark}}*/：換成 synox/theme/contract.py 的顏色（ADR 0042：整個 SYNOX 只宣告一次）
TOKENS_RE = re.compile(r"^([ \t]*)/\*\{\{TOKENS:(light|dark)\}\}\*/", re.MULTILINE)


CHAT_BG_VALUES = ("none", "color", "dots", "grid", "stripes", "glow")       # <html data-chat-bg>（外觀 → 背景）


def render_app(nonce: str, theme_head: str = "", mode: str = "auto", skin: str = "", chat_bg: str = "") -> str:
    """app.html＋include 的檔，{{NONCE}} 換成這次的 nonce。
    theme_head：外觀（synox/theme/appearance.head_html）要塞進 <head> 的東西，放在 <!-- theme --> 那裡；
    mode：light｜dark＝<html data-theme>（auto＝跟系統）；skin：套了哪個外觀包（<html data-skin>，給 CSS 掛勾用）；
    chat_bg：對話背景自己選的（<html data-chat-bg>：none、color、花紋名；空＝看 chat.background 這個 slot）。"""
    def include(m):
        name = m.group(1)
        tag = INCLUDES.get(name)
        if tag is None:
            raise ValueError(f"app.html includes an unknown file: {name}")
        with open(os.path.join(STATIC, name), "r", encoding="utf-8") as f:
            text = f.read()
        if f"</{tag}" in text.lower() or "<!--" in text:      # 會提早結束（或攪亂）那個 <style>／<script>
            raise ValueError(f"{name} must not contain </{tag} or <!--")
        return f'<{tag} nonce="{nonce}">\n{text}</{tag}>'
    def inline(m):
        with open(os.path.join(STATIC, m.group(1)), "r", encoding="utf-8") as f:
            return f.read()
    with open(os.path.join(STATIC, "app.html"), "r", encoding="utf-8") as f:
        html = f.read().replace("{{NONCE}}", nonce)
    html = INCLUDE_RE.sub(include, INLINE_RE.sub(inline, html))
    html = TOKENS_RE.sub(lambda m: theme_contract.root_decls(m.group(2), indent=m.group(1)), html)
    attrs = (f' data-theme="{mode}"' if mode in ("light", "dark") else "") + \
        (f' data-skin="{skin}"' if skin and NAME_RE.match(skin) else "") + \
        (f' data-chat-bg="{chat_bg}"' if chat_bg in CHAT_BG_VALUES else "")
    if attrs:
        html = html.replace('<html lang="zh-Hant">', f'<html lang="zh-Hant"{attrs}>', 1)
    from synox.theme.appearance import default_templates
    head = default_templates() + ("\n" + theme_head if theme_head else "")
    return html.replace("<!-- theme -->", head, 1)


app_html = render_app          # 主控頁的測試與預覽沿用的舊名字


def _cookies(headers: Dict[str, str], name: str) -> List[str]:
    """同名的 cookie 全部（有人在同一台電腦的別的埠種了一個同名的假 cookie 時，真的那個還認得出來）。"""
    out = []
    for part in (headers.get("cookie") or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            out.append(value)
    return out


def _cookie(headers: Dict[str, str], name: str) -> Optional[str]:
    for part in (headers.get("cookie") or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


class BindError(ValueError):
    """SYNOX_WEB_BIND／SYNOX_IN_CONTAINER 不合規則：網頁不開（fail closed），訊息是給人看的那句。"""


def bind_host(environ=None, *, exists=os.path.exists, platform: Optional[str] = None) -> str:
    """網頁要綁哪個位址。預設（沒設 SYNOX_WEB_BIND，或設成 127.0.0.1）＝127.0.0.1，跟以前一樣。
    只有三件事同時成立才綁 0.0.0.0：SYNOX_WEB_BIND=0.0.0.0、SYNOX_IN_CONTAINER=1、不是 Windows 而且看得到容器的證據
    （CONTAINER_MARKERS）。容器裡的 0.0.0.0 只是容器自己的網卡；宿主那一邊由 compose 只發佈到 127.0.0.1（docs/docker.md）。
    其他值（區網位址、::、localhost、打錯字）、或不在容器裡卻要改綁 → BindError，網頁不開。"""
    environ = os.environ if environ is None else environ
    platform = os.name if platform is None else platform
    wanted = (environ.get(BIND_ENV) or "").strip()
    if not wanted or wanted == HOST:
        return HOST
    if wanted not in CONTAINER_BIND_HOSTS:
        raise BindError(f"{BIND_ENV}={wanted!r} 不收：只能是 127.0.0.1（預設）或 0.0.0.0（只限 SYNOX 的容器裡）。"
                        "要讓別台電腦連進來請架反向代理＋TLS（docs/security.md「網頁介面」）。")
    flag = (environ.get(CONTAINER_ENV) or "").strip()
    if flag != "1":
        raise BindError(f"{BIND_ENV}={wanted} 只能在 SYNOX 的容器裡用（要 {CONTAINER_ENV}=1，現在是 {flag or '沒設'}）；"
                        "一般電腦上網頁只綁 127.0.0.1。拿掉這個環境變數就好。")
    if platform == "nt" or not any(exists(p) for p in CONTAINER_MARKERS):
        raise BindError(f"設了 {CONTAINER_ENV}=1，但這裡看起來不是容器（找不到 {'、'.join(CONTAINER_MARKERS)}）："
                        f"不改綁位址。一般電腦上請拿掉 {BIND_ENV}。")
    return wanted


def login_link(config, token: str, port: Optional[int] = None) -> str:
    web = getattr(config, "web", {}) or {}
    base = (web.get("public_url") or "").rstrip("/") or f"http://{HOST}:{port or web.get('port', 8830)}"
    return f"{base}/login?t={token}"


class WebUI:

    def __init__(self, app, config, vault=None, *, pack_dirs=None, config_path: Optional[str] = None,
                 clock=time.time):
        self.app = app
        self.config = config
        self.vault = vault
        self.pack_dirs = tuple(pack_dirs) if pack_dirs is not None else tuple(app.extras.get("synox_pack_dirs", ()))
        self.config_path = config_path or os.path.join(getattr(config, "root", "."), "config.json")
        web = getattr(config, "web", {}) or {}
        self.enabled = bool(web.get("enabled", True))
        self.port = int(web.get("port", 8830))
        self.disabled = False                 # /web_off 之後：到重開之前都不收
        self.error = ""                       # 開不起來的原因（埠被占用…）
        data = config.data_dir
        self.tokens = LoginTokens(os.path.join(data, "web_tokens.json"), clock=clock)
        self.sessions = Sessions(os.path.join(data, "web_sessions.json"), clock=clock)
        self.panel_tickets = PanelTickets(clock=clock)    # 面板的票（只在記憶體；ADR 0028 §5）
        from synox.web.glance import Glances
        self.glances = Glances(self)                      # 🔔 面板的工具分頁（ADR 0060；動作代號只在記憶體）
        self.chats = ChatStore(os.path.join(data, "web_chats"), vault, clock=clock)
        from synox.web.chatmedia import ChatMedia
        self.chats.media = ChatMedia(os.path.join(data, "web_chats", "media"), vault)   # 工具回覆帶的圖（chatmedia.py）
        self.chats.on_drop = self._forget_thread          # 整段對話沒了（擠掉、徹底刪除）：AI 對那段的記憶一起忘掉
        self.chats.private_alive = self._private_alive    # 隱私瀏覽（ADR 0078）：那一段還開著才收它的訊息
        from synox import privacy
        reg = privacy.of(app)
        if reg is not None:
            reg.on_end.append(self._private_ended)        # 隱私段結束：那段的訊息從記憶體拿掉、說一句（不存）
        from synox.web.uploads import UploadStore
        self.uploads = UploadStore(clock=clock)          # 對話的附件：只在記憶體（web/uploads.py）
        self.prefs = toolpage.UserPrefs(os.path.join(data, "web_prefs"), vault)   # 每個人的工具頁排版、外觀
        self.appearance = Appearance(app, config, self.prefs)                     # 設定 → 外觀（synox/theme）
        self._clock = clock
        self._login_forms: Dict[str, tuple] = {}     # 表單 token 的雜湊 → (登入 token 雜湊, 瀏覽器 cookie 雜湊, 到期)
        self._login_lock = threading.Lock()
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.channel_probes = None            # (telegram_probe, discord_probe)；None＝真的（wizard 那兩個）
        self._mother_fresh: set = set()       # 這次執行中已經清過「常駐助理」聊天畫面的人（重開 SYNOX＝它的記憶清空）
        self._channels_changed: set = set()   # 這次執行中改過的聊天通道（要重開才生效）
        self.bind_host = bind_host            # 綁哪個位址（start 時讀環境變數；測試換成假的容器證據）
        self.catalog_opener = None            # 官方工具庫的連網（packs/catalog.py）；None＝真的，測試換假的
        self.boot_id = restart_api.new_boot_id()   # 這次開機的代號（/alive；網頁等重開回來時比對）
        self.started_at = clock()                   # 「已開 N 小時」
        self.restarter = restart_api.Restarter(data, os.path.abspath(getattr(config, "root", ".")),
                                               config_path=self.config_path, stop=restart_api.app_stopper(app),
                                               clock=clock)   # 🔄 重新啟動 SYNOX（web/restart.py；測試換假的）
        reporting.install_log_buffer()        # 「遇到問題？」的最近錯誤（記憶體裡最後幾行，web/report.py）

    # ── 登入連結 ─────────────────────────────────────────────────────

    def login_link(self, tg_id: int) -> str:
        return login_link(self.config, self.tokens.issue(tg_id), self.port)

    @property
    def running(self) -> bool:
        return self._server is not None

    # ── 開／關 ───────────────────────────────────────────────────────

    def start(self) -> bool:
        """開始收網頁請求（App.run 開始時）。埠開不起來只記錯誤、回 False——bot 其他部分照常跑。"""
        if not self.enabled or self.disabled or self._server is not None:
            return False
        try:
            host = self.bind_host()
        except BindError as e:
            self.error = f"網頁介面沒有開：{e}"
            logging.error("[WEB] %s", self.error)
            return False
        try:
            server = _Server((host, self.port), _Handler)
        except OSError as e:
            self.error = (f"網頁介面開不起來：{host}:{self.port} 不能用（{e}）。"
                          f"改 config.json 的 web.port 換一個埠，或設 web.enabled=false 不開；bot 其他功能照常。")
            logging.error("[WEB] %s", self.error)
            return False
        server.daemon_threads = True
        server.ui = self
        self.port = server.server_address[1]
        self._server = server
        self.error = ""
        # 記下「這個埠上是我（這次開機的代號）」：Open-SYNOX.bat、精靈拿 /alive 比對，不會把這個資料夾的登入連結
        # 送到別的資料夾的 SYNOX（那邊不認得 → 「登入連結不能用」；synox/instances.py）
        from synox import instances
        instances.write_alive(self.config.data_dir, self.boot_id, self.port)
        self._thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": SERVE_POLL_S},
                                        daemon=True, name="WebUI")
        self._thread.start()
        if host != HOST:
            logging.info("[WEB] 容器模式：綁容器裡的 %s:%s；宿主那一邊只該發佈到 127.0.0.1（docs/docker.md）",
                         host, self.port)
        logging.info("[WEB] http://%s:%s/ （/web 拿登入連結）", HOST, self.port)
        return True

    def stop(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            threading.Thread(target=lambda: (server.shutdown(), server.server_close()), daemon=True,
                             name="WebUI-stop").start()

    def turn_off(self) -> None:
        """/web_off：關掉、把所有網頁 session 登出，到重開 bot 之前不再開。工具服務全部一起關。"""
        self._stop_apps("web_off")
        self.disabled = True
        self.sessions.drop_all()
        self.panel_tickets.drop_all()
        self.stop()

    # ── 入口 ─────────────────────────────────────────────────────────

    def session_from(self, headers: Dict[str, str]) -> Optional[Session]:
        for sid in _cookies(headers, COOKIE):
            session = self.sessions.get(sid)
            if session is not None:
                return session
        return None

    def session_key(self, headers: Dict[str, str]) -> Optional[str]:
        """這個請求有效的那個登入的雜湊（工具服務的交接票、app 的登入綁在它上面；Sessions.has 查）。"""
        headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        for sid in _cookies(headers, COOKIE):
            if self.sessions.get(sid) is not None:
                return digest(sid)
        return None

    def handle(self, method: str, target: str, headers: Dict[str, str], body: bytes = b"",
               peer: str = "127.0.0.1") -> Resp:
        """peer：連線的對方位址（_Handler 給真的；測試直接呼叫＝本機）。「本機的請求」除了 Host 還要對方真的是 loopback。"""
        headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        token = _PEER.set(str(peer or ""))
        try:
            return self.route(method, target, headers, body, self.session_from(headers))
        finally:
            _PEER.reset(token)

    def route(self, method: str, target: str, headers: Dict[str, str], body: bytes,
              session: Optional[Session]) -> Resp:
        """認出登入之後，這個請求裡做的每件事來源都是 web（ADR 0025 §2）；surface 分得出是哪一個登入。"""
        if session is None:
            return self._route(method, target, headers, body, session)
        with guard_origin.using(web_origin(session, _local_request(self, headers))):
            return self._route(method, target, headers, body, session)

    def _route(self, method: str, target: str, headers: Dict[str, str], body: bytes,
               session: Optional[Session]) -> Resp:
        headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        if self.disabled:
            return _page(503, "網頁介面關掉了", "擁有者用 /web_off 關掉了，重開 SYNOX 才會再開。")
        method = method.upper()
        parts = urlsplit(target)
        path, query = parts.path, parse_qs(parts.query)
        try:
            if path == "/" and method == "GET":
                if session is None and self._local_owner_navigation(headers):
                    return self._auto_login_page()
                return self.app_page(session.tg_id if session is not None else None)
            if path == "/theme/preview" and method == "GET":
                if session is None:
                    return _page(401, "請先登入", LOGIN_HOW)
                return self.theme_preview(self._user(session), query)
            m = re.match(r"^/theme/font/([a-z][a-z0-9_-]{0,31})/([A-Za-z0-9_./-]{1,160}\.woff2)$", path)
            if m and method == "GET":
                return self.theme_font(m.group(1), m.group(2))
            if path == "/alive" and method == "GET":    # 不用登入：只回這次開機的代號（網頁等重開回來用；web/restart.py）
                return restart_api.alive(self)
            if path == "/login" and method == "GET":
                return self.login_page((query.get("t") or [""])[0], headers, session)
            m = re.match(r"^/apps/([a-z][a-z0-9_-]{0,31})/open$", path)
            if m and method == "POST":                  # 工具服務的「打開」：表單送出 → 303 到 127.0.0.2（交接票）
                from synox.web.apps import web_api as apps_api
                return apps_api.open_handoff(self, session, m.group(1), headers, body)
            if m and method == "GET":                   # 重新整理新分頁、貼網址：只給說明頁，不發票、不開服務、不轉址、不回顯名字
                return _page(405, "要從工具頁打開", "這個連結要從 SYNOX 的工具頁按「打開」才能用。請回 SYNOX，到那個工具的頁面再按一次「打開」。",
                             [("Allow", "POST")])
            if path == "/login" and method == "POST":
                return self.login_post(headers, body)
            m = PANEL_RE.match(path)
            if m and method == "GET":                   # 隔開的面板：只認票、不看 cookie（所以在 /api/ 的檢查之前）
                return self.panel_ticketed(m.group(1), m.group(2), m.group(3), headers)
            m = re.match(r"^/tutorials/([a-z][a-z0-9_-]{0,31})/?$", path)
            if m and method == "GET":
                return self.tutorial(m.group(1))
            if path.startswith("/api/"):
                if headers.get("sec-fetch-site") in ("same-site", "cross-site"):    # 別的網頁（含本機別的埠）送來的
                    return _err(403, "來源不對（不是從 SYNOX 自己的頁面送出的）。")
                if session is None:
                    return _err(401, "請先登入：" + LOGIN_HOW)
                if method != "GET":
                    problem = self._csrf_problem(headers, session)
                    if problem:
                        return _err(403, problem)
                return self.api(method, path, query, headers, body, session)
            return _page(404, "找不到", "沒有這一頁。")
        except Exception as e:
            logging.exception("[WEB] %s %s failed", method, PANEL_TICKET_RE.sub(r"\1***", path))   # 票不進日誌
            return _err(500, f"出錯了：{type(e).__name__}")

    # 本機擁有者直接開網址就進（不用連結）：這台電腦的人本來就能改設定檔、裝 pack，網頁不該再擋他。
    # 但網頁能裝 pack＝能在這台電腦跑程式，所以只認「使用者自己在瀏覽器網址列打／書籤／桌面捷徑開」的那一下，
    # 不認別的網站戳過來的請求：Host 必須是 127.0.0.1／localhost 本身（擋 DNS rebinding）、
    # Sec-Fetch-Site 必須是 none（使用者直接導覽；別的網站的連結、圖片、fetch、表單都是 cross-site／same-site）、
    # Sec-Fetch-Mode=navigate 且 Dest=document（不是 API／iframe）。沒有這些標頭（curl、舊瀏覽器）就不自動登入，
    # 照舊用連結。個人版才有；伺服器版、有 public_url（反向代理）、或 web.local_auto_login=false 都關掉。

    def _local_auto_login_enabled(self) -> bool:
        web = getattr(self.config, "web", {}) or {}
        return (not self.server_mode and not str(web.get("public_url") or "").strip()
                and bool(web.get("local_auto_login", True)))

    def _local_owner_navigation(self, headers: Dict[str, str]) -> bool:
        if not self._local_auto_login_enabled():
            return False
        if headers.get("host", "").lower() not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            return False
        return (headers.get("sec-fetch-site") == "none" and headers.get("sec-fetch-mode") == "navigate"
                and headers.get("sec-fetch-dest") == "document" and not headers.get("origin"))

    def _auto_login_page(self) -> Resp:
        owner = int(self.config.owner_id)
        sid, _session = self.sessions.create(owner)
        self.app.users.get_or_create(owner)
        status, headers, body = self.app_page(owner)
        cookie = f"{COOKIE}={sid}; HttpOnly; SameSite=Lax; Path=/; Max-Age={int(self.sessions.ttl)}" + self._secure()
        return status, headers + [("Set-Cookie", cookie)], body

    def _csrf_problem(self, headers: Dict[str, str], session: Session) -> str:
        origin = headers.get("origin")
        if origin and origin != "null":
            host = headers.get("host", "")
            if urlsplit(origin).netloc != host:
                return "來源不對（Origin 跟 Host 不一樣）。"
        if not session.csrf_ok(headers.get(CSRF_HEADER)):
            return "缺少或不對的 CSRF token（重新整理頁面再試）。"
        return ""

    def _user(self, session: Session):
        return self.app.users.get_or_create(session.tg_id)

    def is_owner(self, user) -> bool:
        return self.app.registry.is_owner(user)

    def is_admin(self, user) -> bool:
        return self.is_owner(user) or user.role >= self.app.users.top_role

    @property
    def server_mode(self) -> bool:
        return getattr(self.config, "mode", "personal") == "server"

    # ── 頁面 ─────────────────────────────────────────────────────────

    def _handoff_origins(self) -> List[str]:
        """工具服務「打開」的 303 目的地（127.0.0.2:<埠>）。CSP3 的 form-action 也管表單送出後的轉址：
        只寫 'self' 的話，瀏覽器會擋掉轉去 127.0.0.2 的那一步，新分頁一片空白（重新整理才過，因為那次不是頁面送的表單）。"""
        manager = getattr(self, "apps", None)
        try:
            return list(manager.handoff_origins()) if manager is not None else []
        except Exception:
            logging.exception("[WEB] apps handoff origins failed")
            return []

    def app_page(self, tg_id: Optional[int] = None) -> Resp:
        """tg_id：登入的人（None＝還沒登入，用擁有者選的外觀）。外觀壞掉不擋網頁：照原本的 SYNOX。"""
        nonce = secrets.token_urlsafe(16)
        try:
            mode, skin, head = self.appearance.head(tg_id, nonce)
            chat_bg = self.appearance.chat_bg(tg_id)
        except Exception:
            logging.exception("[WEB] appearance failed; using the original look")
            mode, skin, head, chat_bg = "auto", "", "", ""
        html = render_app(nonce, head, mode, skin, chat_bg)
        csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
               "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-src 'self'; frame-ancestors 'none'; "
               "base-uri 'none'; form-action " + " ".join(["'self'"] + self._handoff_origins()))
        return 200, BASE_HEADERS + [("Content-Type", "text/html; charset=utf-8"), ("X-Frame-Options", "DENY"),
                                    ("Content-Security-Policy", csp)], html.encode("utf-8")

    # 登入（兩步，防 login CSRF）：GET /login?t= 只顯示「你將以 <名字> 登入」，不用掉連結；
    # 按頁上的按鈕 POST /login（一次性表單 token f＋這個瀏覽器的 LOGIN_COOKIE、Origin 要是自己）才兌換。
    # 別人塞給你的連結（他的帳號）：你會先看到要登入的是誰；跨站自動送出的表單拿不到 f、也帶不了 cookie。

    def _who(self, tg_id: int) -> str:
        user = self.app.users.get(tg_id)
        name = (getattr(user, "username", "") or "").strip()
        return f"{name}（id {tg_id}）" if name else f"id {tg_id}"

    def _login_forms_prune(self) -> None:
        now = self._clock()
        self._login_forms = {k: v for k, v in self._login_forms.items() if v[2] > now}

    def login_page(self, token: str, headers: Dict[str, str], session: Optional[Session]) -> Resp:
        tg_id = self.tokens.peek(token)
        if tg_id is None:
            return _page(403, "登入連結不能用", LOGIN_BAD)
        form, binder = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        with self._login_lock:
            self._login_forms_prune()
            if len(self._login_forms) >= LOGIN_FORMS_MAX:          # 有人狂刷確認頁：丟最舊的
                self._login_forms.pop(next(iter(self._login_forms)))
            self._login_forms[digest(form)] = (digest(token), digest(binder), self._clock() + LOGIN_FORM_TTL)
        now_text = ""
        if session is not None and session.tg_id != tg_id:
            now_text = (f"<p class=\"warn\"><b>注意：</b>這個瀏覽器現在登入的是 {escape(self._who(session.tg_id))}，"
                        "按下去會換成上面這個帳號。</p>")
        html = ("<!doctype html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>登入 SYNOX</title>"
                f"<style>{PAGE_CSS}</style></head><body><main class=\"card\">"
                "<div class=\"mark\" aria-hidden=\"true\">S</div>"
                "<h1>登入 SYNOX</h1>"
                f"<p class=\"big\">你將以 <b>{escape(self._who(tg_id))}</b> 登入。</p>{now_text}"
                "<p class=\"muted\">這不是你的帳號（例如別人傳給你的連結）就<b>不要按</b>，直接關掉這一頁。</p>"
                "<form method=\"post\" action=\"/login\">"
                f"<input type=\"hidden\" name=\"f\" value=\"{escape(form)}\">"
                "<button type=\"submit\">登入</button></form>"
                "</main></body></html>")
        csp = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        cookie = (f"{LOGIN_COOKIE}={binder}; HttpOnly; SameSite=Strict; Path=/login; Max-Age={int(LOGIN_FORM_TTL)}"
                  + self._secure())
        base = [h for h in BASE_HEADERS if h[0] != "Referrer-Policy"] + [("Referrer-Policy", "same-origin")]
        return 200, base + [("Content-Type", "text/html; charset=utf-8"), ("X-Frame-Options", "DENY"),
                            ("Content-Security-Policy", csp), ("Set-Cookie", cookie)], html.encode("utf-8")

    def login_post(self, headers: Dict[str, str], body: bytes) -> Resp:
        origin = headers.get("origin")
        fetch_site = headers.get("sec-fetch-site")
        if origin == "null":
            # 頁面帶 Referrer-Policy: no-referrer 時，瀏覽器連「同源」表單 POST 都送 Origin: null（真的 Edge／Chrome 會）。
            # Sec-Fetch-Site 是瀏覽器自己加、網頁改不了的標頭：same-origin 才放行；別的網站送來的是 cross-site／缺標頭。
            origin_ok = fetch_site == "same-origin"
        else:
            origin_ok = not origin or urlsplit(origin).netloc == headers.get("host", "")
        if not origin_ok:
            return _page(403, "登入沒有完成", "來源不對（不是從 SYNOX 自己的登入頁送出的）。")
        if fetch_site not in (None, "", "same-origin", "none"):
            return _page(403, "登入沒有完成", "來源不對（跨站送出的登入）。")
        try:
            form = (parse_qs(body.decode("utf-8")).get("f") or [""])[0]
        except UnicodeDecodeError:
            form = ""
        binder = _cookie(headers, LOGIN_COOKIE)
        with self._login_lock:
            self._login_forms_prune()
            found = self._login_forms.get(digest(form)) if form else None
            if found is None or not binder or not hmac.compare_digest(found[1], digest(binder)):
                found = None
            else:
                self._login_forms.pop(digest(form), None)            # 對得上才用掉（一次性）
        if found is None:
            return _page(403, "登入沒有完成", "這個登入頁過期了，或不是在這個瀏覽器打開的。回去再點一次登入連結。")
        tg_id = self.tokens.redeem_digest(found[0])
        if tg_id is None:
            return _page(403, "登入連結不能用", LOGIN_BAD)
        self._drop_session(_cookie(headers, COOKIE))
        sid, _session = self.sessions.create(tg_id)
        self.app.users.get_or_create(tg_id)
        cookie = f"{COOKIE}={sid}; HttpOnly; SameSite=Lax; Path=/; Max-Age={int(self.sessions.ttl)}" + self._secure()
        gone = f"{LOGIN_COOKIE}=; HttpOnly; SameSite=Strict; Path=/login; Max-Age=0" + self._secure()
        return 303, BASE_HEADERS + [("Location", "/#chat"), ("Set-Cookie", gone), ("Set-Cookie", cookie),
                                    ("Content-Type", "text/plain; charset=utf-8")], b"OK"

    def _secure(self) -> str:
        """對外網址是 https（反向代理＋TLS）：cookie 加 Secure，瀏覽器不會在明文 http 上送出 session。
        只開本機 http://127.0.0.1 時不加（不然瀏覽器收不下 cookie）。"""
        public = str((getattr(self.config, "web", {}) or {}).get("public_url") or "").strip().lower()
        return "; Secure" if public.startswith("https://") else ""

    def _pack(self, name: str):
        return next((p for p in self.app.extras.get("synox_packs", []) if p.name == name), None)

    SIGNATURE_STATUSES = ("official", "author", "none")

    def _signature(self, name: str, warnings=()) -> str:
        """工具頁、設定頁的標章：packs.lock 那一筆的 signature.status（安裝時 SYNOX 自己驗的；ADR 0028 §3）。
        沒有鎖、舊的鎖（簽章功能之前裝的）、看不懂的值 → "none"（⚠️ 不是官方）。pack 自己寫什麼都影響不了它。
        warnings（這個 pack 的標記警告，ADR 0041）帶 vendor_no_security_guarantee → 永遠不顯示成官方（載入時也會拒）。"""
        from synox.packs import lock as pack_lock
        from synox.packs import packwarn
        try:
            sig = (pack_lock.entry(self.config.data_dir, name) or {}).get("signature") or {"status": "none"}
        except Exception:
            logging.exception("[WEB] reading packs.lock for %s failed", name)
            return "none"
        status = sig.get("status") if isinstance(sig, dict) else None
        if status == "official" and any(c in packwarn.NO_OFFICIAL_CODES for c in packwarn.codes(warnings)):
            return "none"
        return status if status in self.SIGNATURE_STATUSES else "none"

    def _pack_visible(self, user, pack) -> bool:
        group = self.app.registry.node(pack.manifest.group)
        return group is not None and self.app.registry.visible(user, group)

    # ── 面板（pack 的 web.panel；ADR 0028 §5）────────────────────────────
    # 面板是工具作者寫的 HTML＋JS：一律隔開（官方的也一樣）。工具頁用 <iframe sandbox="allow-scripts">（沒有
    # allow-same-origin）掛 /packs/<name>/panel/<票>/：面板是 opaque origin，沒有 cookie、讀不到 CSRF、打不到 /api/、
    # 碰不到主頁。它要資料只能打相對網址 api/<route>（這個 pack 在 web.api 宣告的 GET），伺服器只認票。
    # 舊的 /packs/<name>/panel（同源、靠 cookie）拿掉了：留著就是一個「直接開網址就同源跑作者 JS」的門。

    def _drop_session(self, sid: Optional[str]) -> None:
        """登出（含重新登入時換掉舊的）：那個登入發的面板票一起作廢；它開的隱私瀏覽一起結束（ADR 0078）。"""
        if sid:
            self.panel_tickets.drop_session(digest(sid))
            old = self.sessions.get(sid)
            from synox import privacy
            reg = privacy.of(self.app)
            if old is not None and reg is not None:
                reg.end_surface(web_origin(old).surface, privacy.LOGOUT)
        self.sessions.drop(sid)

    def panel_ticket(self, user, name: str, headers: Dict[str, str]) -> Resp:
        pack = self._pack(name)
        if pack is None or not pack.manifest.web.get("panel") or not self._pack_visible(user, pack):
            return _err(404, "沒有這個面板。")
        key = self.session_key(headers)
        if key is None:                                 # api() 前面已經確認過登入；保險
            return _err(401, "請先登入：" + LOGIN_HOW)
        return _json(200, {"ticket": self.panel_tickets.issue(name, key, user.tg_id)})

    def _panel_session(self, name: str, ticket: str):
        """票對、沒過期、發給這個 pack、發票的登入還在、而且同一個人 → (user, session)；不然 None。"""
        found = self.panel_tickets.get(ticket, name)
        if found is None:
            return None
        session = self.sessions.by_key(found.session_key)     # 登出（不管走哪條路）之後票就不能用
        if session is None or session.tg_id != found.tg_id:
            return None
        return self.app.users.get_or_create(found.tg_id), session

    def panel_ticketed(self, name: str, ticket: str, route: Optional[str], headers=None) -> Resp:
        nothing = _page(404, "找不到", "沒有這一頁。")        # 票不對、過期、別的 pack 的：一律一樣的 404，不說為什麼
        found = self._panel_session(name, ticket)
        if found is None:
            return nothing
        user, session = found
        pack = self._pack(name)
        if pack is None or not pack.manifest.web.get("panel") or not self._pack_visible(user, pack):
            return nothing
        if route is None:
            with open(pack.manifest.panel_path, "rb") as f:
                html = f.read()
            return 200, BASE_HEADERS + [("Content-Type", "text/html; charset=utf-8"),
                                        ("X-Frame-Options", "SAMEORIGIN"),
                                        ("Content-Security-Policy", PANEL_CSP)], html
        fn = pack.web_routes.get(route)
        if route not in pack.manifest.web.get("api", []) or fn is None:
            return _err(404, "沒有這個資料。")
        with guard_origin.using(web_origin(session, _local_request(self, headers or {}))):   # 跟 /api/packs/<name>/<route> 一樣算「網頁、這個登入」
            data = fn(user)
        # 標頭：面板是 opaque origin，fetch 送出的 Origin 是 "null"、不帶 cookie（我們也不要 cookie）。
        # - Access-Control-Allow-Origin: null＋Vary: Origin：讓面板讀得到回應；不給 Allow-Credentials（票就是唯一的憑證）。
        # - 不帶 _json 預設的 Cross-Origin-Resource-Policy: same-origin：CORP 只管 no-cors 的讀取，CORS 的 fetch 不看它；
        #   留著只會在某些瀏覽器多一個擋住面板的變數。拿掉也沒有多開什麼：no-cors 讀 JSON 本來就被瀏覽器（ORB）擋，
        #   而且沒有票就是 404。也不需要 CORP: cross-origin。
        # - 其他照 BASE_HEADERS（nosniff、no-referrer、no-store、COOP）＋X-Frame-Options: DENY（JSON 不該被框）。
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        return 200, BASE_HEADERS + [("Content-Type", "application/json; charset=utf-8"), ("X-Frame-Options", "DENY"),
                                    ("Access-Control-Allow-Origin", "null"), ("Vary", "Origin")], body

    # 圖文教學（docs/tutorials/<名字>/index.html；synox/tutorials.py）：公開的說明文件，不碰任何資料、不用登入
    # （第一次設定的人可能還沒配對、還登不進來）。只收合規則的名字、只讀那個資料夾裡的 index.html；
    # CSP 只放行內嵌樣式與 data: 圖，頁裡就算有 <script> 也不會跑。
    def tutorial(self, name: str) -> Resp:
        html = tutorials.read(name)
        if html is None:
            return _page(404, "找不到", "沒有這份教學。")
        csp = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'; base-uri 'none'"
        return 200, BASE_HEADERS + [("Content-Type", "text/html; charset=utf-8"), ("X-Frame-Options", "DENY"),
                                    ("Content-Security-Policy", csp)], html

    # ── 外觀（設定 → 外觀；synox/theme，docs/themes.md）──────────────────────
    # 預覽頁沒有 <script>（CSP 也不放行）；外觀包的 CSS、SVG 都是消毒過的。暫存的外觀包（安裝報告）只有擁有者看得到。
    def theme_preview(self, user, query) -> Resp:
        from synox.theme import pack as theme_pack
        from synox.theme.appearance import preview_page
        from synox.theme.sanitize import Rejected
        mode = (query.get("mode") or ["light"])[0]
        mode = mode if mode in ("light", "dark") else "light"
        name = (query.get("name") or [""])[0]
        staged = (query.get("staged") or [""])[0]
        bundle, tokens, title = None, None, "原本的 SYNOX"
        if staged:
            if not self.is_owner(user):
                return _page(403, "看不到", "只有擁有者能看還沒裝的外觀包。")
            from synox.packs.admin import PackAdminError, _staged_root
            from synox.packs.manifest import ManifestError, read
            try:
                folder = os.path.join(_staged_root(staged, self.config.data_dir), "pack")
                m = read(folder, strict=True)
                if m.kind != "theme":
                    raise ManifestError("不是外觀包")
                bundle = theme_pack.compile_theme(folder, m.name, m.theme)
            except (PackAdminError, ManifestError, Rejected, OSError, UnicodeDecodeError) as e:
                return _page(404, "看不到", f"這個外觀包沒辦法預覽：{e}")
            tokens, title = m.theme.get("tokens"), m.title
        elif name:
            m = self.appearance.manifest(name) if NAME_RE.match(name) else None
            bundle = self.appearance.bundle_of(m) if m is not None else None
            if bundle is None:
                return _page(404, "找不到", "沒有裝這個外觀包，或它過不了消毒。")
            tokens, title = m.theme.get("tokens"), m.title
        html = preview_page(title, mode, bundle, tokens)
        csp = ("default-src 'none'; style-src 'unsafe-inline'; font-src 'self'; img-src data:; "
               "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
        return 200, BASE_HEADERS + [("Content-Type", "text/html; charset=utf-8"), ("X-Frame-Options", "SAMEORIGIN"),
                                    ("Content-Security-Policy", csp)], html.encode("utf-8")

    def theme_font(self, name: str, rel: str) -> Resp:
        """裝好的外觀包宣告的字型（theme.fonts 裡的 .woff2；別的檔一律 404）。不用登入：登入卡也用得到，字型不是秘密。"""
        m = self.appearance.manifest(name)
        if m is None or rel not in {f["file"] for f in m.theme.get("fonts") or []}:
            return _page(404, "找不到", "沒有這個字型。")
        try:
            with open(os.path.join(m.folder, *rel.split("/")), "rb") as f:
                blob = f.read()
        except OSError:
            return _page(404, "找不到", "沒有這個字型。")
        return 200, [("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                     ("Cache-Control", "private, max-age=3600"), ("Content-Type", "font/woff2")], blob

    def appearance_save(self, user, data: dict) -> Resp:
        """POST /api/appearance {"theme": 名字｜""（換回原本的 SYNOX）, "mode": auto｜light｜dark, "reset": true,
        "background": {"kind": theme｜none｜color｜pattern｜svg, "color": "#rrggbb", "pattern": dots…}}。
        每個人改自己的（伺服器版的擁有者＝這台的預設）。"""
        changes = {k: data[k] for k in ("theme", "mode", "background", "reset") if k in data}
        if not changes:
            return _err(400, "沒有要改的東西。")
        try:
            eff = self.appearance.save(user.tg_id, changes)
        except AppearanceError as e:
            return _err(400, str(e))
        return _json(200, {"ok": True, "theme": eff["theme"], "mode": eff["mode"], "background": eff["background"]})

    def appearance_custom(self, user, data: dict) -> Resp:
        """POST /api/appearance/custom {"slot", "text", "preview": true｜false}：自己貼的 SVG／HTML＋CSS。
        preview＝只消毒、回結果（不存）；不然消毒過就存（text 空＝拿掉這一格，換回預設）。"""
        from synox.theme import contract
        slot = str(data.get("slot") or "")
        if contract.slot_name(slot) != slot:
            return _err(400, "不認得這個位置。")
        text = data.get("text")
        if text is not None and not isinstance(text, str):
            return _err(400, "要貼文字。")
        try:
            if data.get("preview"):
                clean = self.appearance.clean_custom(slot, text)
                return _json(200, {"ok": True, **clean.to_dict()})
            self.appearance.save(user.tg_id, {"custom": {"slot": slot, "text": text or ""}})
        except AppearanceError as e:
            return _err(400, str(e))
        return _json(200, {"ok": True})

    # ── API ──────────────────────────────────────────────────────────

    def api(self, method: str, path: str, query, headers, body: bytes, session: Session) -> Resp:
        user = self._user(session)
        if path == "/api/stepup" or path.startswith("/api/stepup/"):     # 手機驗證器（ADR 0025；guard/web_api.py）
            from synox.guard import web_api as stepup_api
            return stepup_api.route(self, user, session, method, path, headers, body)
        m = re.match(r"^/api/packs/([a-z][a-z0-9_-]{0,31})/panel-ticket$", path)
        if m and method == "POST":          # 面板的票：只是「讓這個人看自己看得到的面板」，不改東西，所以排在手機驗證之前
            return self.panel_ticket(user, m.group(1), headers)        # （/api/packs/ 底下預設都算敏感；CSRF 前面驗過了）
        from synox.packs import link_web
        if link_web.handles(method, path):     # 🔗 接本機服務（ADR 0039 §5、0067）：擁有者＋這台電腦＋（POST）解鎖都在裡面查，
            return link_web.route(self, user, session, method, path, headers, body)   # 被擋的也記安全紀錄（packs/link_web.py）
        from synox.hub import web as hub_web
        if hub_web.handles(method, path):      # 📨 命令列與外部 AI（ADR 0071）：擁有者；打開只收這台電腦＋要時先解鎖（hub/web.py）
            return hub_web.route(self, user, session, method, path, headers, body)
        if stepup_sensitive(method, path):                             # 開了開關就要先解鎖的敏感動作（K5；預設就擋）
            from synox import guard
            g = guard.of(self.app)
            blocked = g.stepup.gate(user, path) if g is not None and g.stepup is not None else None
            if blocked is not None:
                return _json(blocked[0], json.loads(blocked[2]))
        if path == "/api/remote" or path.startswith("/api/remote/"):   # 手機入口（ADR 0026；web/remote/web_api.py）
            from synox.web.remote import web_api as remote_api
            return remote_api.route(self, user, method, path, body)
        if path == "/api/apps" or path.startswith("/api/apps/"):       # 工具服務（ADR 0024；web/apps/web_api.py）
            from synox.web.apps import web_api as apps_api
            data = None
            if method == "POST":
                try:
                    data = json.loads(body.decode("utf-8") or "{}") if body else {}
                except (ValueError, UnicodeDecodeError):
                    return _err(400, "內容格式不對。")
            return apps_api.route(self, user, method, path, data, query)
        if path == "/api/settings/update" or path.startswith("/api/settings/update/"):   # SYNOX 更新（ADR 0023）
            from synox.update import web_api as update_api
            return update_api.route(self, user, method, path, body)
        if path == "/api/settings/data":               # 資料版本（只看；ADR 0044，synox/datastore/web_api.py）
            from synox.datastore import web_api as data_api
            return data_api.route(self, user, method, path, body)
        if path == "/api/settings/autostart":          # 🔁 登入時常駐卡（只有擁有者；停止／重開只收這台電腦上的；ADR 0070）
            from synox.web import autostart_api
            return autostart_api.route(self, user, method, path, headers, body)
        if path == "/api/settings/restart":            # 🔄 重新啟動 SYNOX（只有擁有者；web/restart.py）
            return restart_api.route(self, user, method, path, body)
        from synox.web import procs_api
        if procs_api.handles(method, path):            # 外部程式清單（ADR 0075）：擁有者；停只收這台電腦＋確認（解鎖在上面）
            return procs_api.route(self, user, method, path, headers, body)
        if path == "/api/waiting":                     # 「在等你的」總表（ADR 0075）：只有 GET、沒有任何動作；不是這台電腦只給名字與狀態
            if method != "GET":
                return _err(405, "只收 GET。")
            from synox.runtime import waiting
            return _json(200, waiting.collect(self.app, user, full=_local_request(self, headers)))
        if path.startswith("/api/runtime/"):          # 主控面板：常駐助理／心跳／任務（docs/runtime-api.md；含 PUT）
            from synox.runtime import web_api as runtime_api
            return runtime_api.route(self, user, method, path, body)
        if path == "/api/agenda" or path.startswith("/api/agenda/"):    # 排程與自動化（ADR 0061；runtime/agenda_api.py）
            from synox.runtime import agenda_api                        # 動作轉交各來源本來的 API（同一套權限、解鎖）
            return agenda_api.route(self, user, method, path, body)
        if path == "/api/notifications" or path.startswith(("/api/notifications/", "/api/alarms")):   # 🔔、鬧鐘
            from synox.notify import web_api as notify_api           # （synox/notify，docs/notifications.md）
            return notify_api.route(self, user, method, path, body, query)
        if method == "GET":
            if path == "/api/me":
                return _json(200, self.me(user, session))
            if path == "/api/chats":
                if self.is_owner(user):
                    self._chat(user, MOTHER_CHAT)                 # 擁有者的側欄固定有「常駐助理」
                chats = self.chats.list_chats(user.tg_id)
                rest = [c for c in chats if c["id"] != MOTHER_CHAT]
                mine = [c for c in chats if c["id"] == MOTHER_CHAT] if self.is_owner(user) else []
                return _json(200, {"chats": rest + mine,        # 「常駐助理」排最後；畫面自己把它釘在最上面
                                   "archived_count": self.chats.archived_count(user.tg_id)})
            if path == "/api/chats/archived":
                return _json(200, {"chats": self.chats.list_chats(user.tg_id, archived=True)})
            m = re.match(r"^/api/chat/([a-z0-9]+)/events$", path)
            if m:
                return self.events(user, m.group(1), (query.get("since") or ["0"])[0])
            m = re.match(r"^/api/chat/([a-z0-9]+)/file/([A-Za-z0-9_-]{8,40})$", path)
            if m:
                return self.chat_file(user, m.group(1), m.group(2))
            m = re.match(r"^/api/chat/([a-z0-9]+)/image/([A-Za-z0-9_-]{8,40})$", path)
            if m:
                return self.chat_image(user, m.group(1), m.group(2))
            if path == "/api/tools":
                return _json(200, self.tools(user))
            if path == "/api/glances":              # 🔔 面板的工具分頁、側欄小標籤：摘要卡（web/glance.py、ADR 0060）
                return self.glance_cards(user, (query.get("only") or [""])[0])
            if path == "/api/toolbar":              # 釘選：釘了哪些、可以釘哪些（web/toolbar.py）
                return self.toolbar_get(user)
            m = re.match(r"^/api/pack-staged/([A-Za-z0-9_-]{8,64})$", path)
            if m:
                return self.pack_staged(user, m.group(1))
            if path == "/api/packs/staged":
                return self.pack_staged_list(user)
            m = re.match(r"^/api/packs/([a-z][a-z0-9_-]{0,31})/([a-z0-9][a-z0-9_-]{0,31})$", path)
            if m:
                return self.pack_api(user, m.group(1), m.group(2))
            m = re.match(r"^/api/pack-secrets/([a-z][a-z0-9_-]{0,31})$", path)
            if m:
                return self.pack_secrets_get(user, m.group(1))
            if path == "/api/settings":
                return _json(200, self.settings(user))
            if path == "/api/settings/llm/catalog":         # AI 來源目錄（來源 → 認證 → 服務，docs/adr/0046）
                return self.llm_catalog(user)
            if path == "/api/settings/channels":
                return self.channels(user)
            if path == "/api/settings/channels/discord/pair":
                return self.discord_pair_state(user)
            if path == "/api/settings/channels/telegram/pair":
                return self.telegram_pair_state(user)
            if path == "/api/usage":
                return self.usage_report(user, (query.get("period") or ["day"])[0])
            if path == "/api/accounts":
                return self.accounts(user)
            if path == "/api/tour":
                return self.tour_state(user)
            if path == "/api/appearance":
                return _json(200, self.appearance.describe(user.tg_id, self.is_owner(user), self.server_mode))
            if path == "/api/help":                   # 「💡 範例」面板（web/api_commands.py）
                return _json(200, api_commands.help_view(self.app, user))
            if path == "/api/aliases":                # 設定 →「⌨️ 我的指令」
                return _json(*api_commands.get(self.app, user))
            if path == "/api/trigger_picks":          # 同一頁「觸發詞撞到時」（docs/adr/0079）
                return _json(*api_commands.trigger_picks(self.app, user))
            return _err(404, "沒有這個 API。")
        if method != "POST":
            return _err(405, "只收 GET、POST。")
        if path == "/api/packs/upload":
            return self.pack_upload(user, body, headers)
        m = re.match(r"^/api/chat/([a-z0-9]+)/(upload|unupload)$", path)
        if m:
            return self.chat_upload(user, m.group(1), body, headers, drop=m.group(2) == "unupload")
        try:
            data = json.loads(body.decode("utf-8") or "{}") if body else {}
        except (ValueError, UnicodeDecodeError):
            return _err(400, "送來的不是 JSON。")
        if not isinstance(data, dict):
            return _err(400, "送來的 JSON 要是物件。")
        if path == "/api/logout":
            self._drop_session(_cookie(headers, COOKIE))
            return _json(200, {"ok": True}, [("Set-Cookie", f"{COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
                                                            + self._secure())])
        if path == "/api/chats":                  # ＋新對話：AI 從乾淨的起點開始（不帶任何一段的前文）
            chat = self.chats.new_chat(user.tg_id)
            self._forget_thread(user.tg_id, chat["id"])
            return _json(200, {"id": chat["id"], "title": chat["title"]})
        if path == "/api/tools/layout":
            return self.save_layout(user, data)
        if path == "/api/tools/health":
            return self.tool_health(user, data)
        if path == "/api/toolbar":
            return self.toolbar_save(user, data)
        if path == "/api/toolbar/hint":
            return self.toolbar_hint(user, data)
        m = re.match(r"^/api/glances/([a-z][a-z0-9_-]{0,31})/do$", path)
        if m:
            return self.glance_do(user, m.group(1), data)
        m = re.match(r"^/api/chat/([a-z0-9]+)/(send|press|archive|restore|delete)$", path)
        if m:
            if m.group(2) in ("archive", "restore", "delete"):
                return self.chat_keeping(user, m.group(1), m.group(2))
            return self.send(user, m.group(1), data) if m.group(2) == "send" else self.press(user, m.group(1), data)
        if path == "/api/settings/llm":
            return self.save_llm(user, data)
        if path == "/api/settings/llm/test":
            return self.test_llm(user, data)
        if path == "/api/settings/llm/local-advice":
            return self.local_advice(user, data)
        if path == "/api/settings/llm/local-models":
            return self.local_models(user, data)
        if path == "/api/settings/llm/local-load":
            return self.local_load(user, data, unload=False)
        if path == "/api/settings/llm/local-unload":
            return self.local_load(user, data, unload=True)
        if path == "/api/settings/llm/local-reload":
            return self.local_reload(user, data)
        if path == "/api/settings/llm/models":             # 來源目錄上的來源：列模型（會連使用者填的網址，所以是 POST）
            return self.llm_models(user, data)
        if path == "/api/settings/agent/workers":          # 小幫手同時跑幾個（擁有者 2026-12-29 決定預設不限）
            return self.save_workers(user, data)
        if path == "/api/settings/llm/waterfall":          # 備援（docs/adr/0046）
            return self.save_waterfall(user, data)
        if path == "/api/settings/channels/telegram":
            return self.save_telegram(user, data)
        if path == "/api/settings/channels/discord":
            return self.save_discord(user, data)
        if path == "/api/settings/channels/discord/pair":
            return self.discord_pair(user, data)
        if path == "/api/settings/channels/telegram/pair":
            return self.telegram_pair(user, data)
        m = re.match(r"^/api/pack-secrets/([a-z][a-z0-9_-]{0,31})$", path)
        if m:
            return self.pack_secrets_save(user, m.group(1), data)
        if path == "/api/packs/install":
            return self.pack_install(user, data)
        if path == "/api/packs/adopt":
            return self.pack_adopt(user, data)
        if path == "/api/packs/remove":
            return self.pack_remove(user, data)
        if path == "/api/packs/discard":
            return self.pack_discard(user, data)
        if path == "/api/packs/library":
            return self.library_list(user)
        if path == "/api/packs/library/install":
            return self.library_install(user, data)
        if path == "/api/packs/wardrobe":
            return self.wardrobe_list(user)
        if path == "/api/packs/reload":
            return self.pack_reload(user)
        if path == "/api/accounts/role":
            return self.set_role(user, data)
        if path == "/api/backup":
            return self.backup(user)
        if path == "/api/report":
            return self.problem_report(user)
        if path == "/api/tour/progress":
            return self.tour_progress(user, data)
        if path == "/api/tour/offer":
            return self.tour_offer(user, data)
        if path == "/api/appearance":
            return self.appearance_save(user, data)
        if path == "/api/appearance/custom":
            return self.appearance_custom(user, data)
        if path == "/api/aliases":
            return _json(*api_commands.save(self.app, user, data))
        if path == "/api/aliases/preview":
            return _json(*api_commands.preview(self.app, user, data))
        if path == "/api/trigger_picks":
            return _json(*api_commands.trigger_picks_save(self.app, user, data))
        return _err(404, "沒有這個 API。")

    # ── 我 ───────────────────────────────────────────────────────────

    def role_name(self, role) -> str:
        try:
            return self.app.users.roles(int(role)).name.lower()
        except ValueError:
            return str(role)

    def me(self, user, session: Session) -> dict:
        ai = self.app.registry.node("agent.ai")
        can_ai = ai is not None and self.app.registry.authorize(user, ai, "typed", user.tg_id).allowed and \
            self.app.extras.get("synox_agent") is not None
        return {"id": user.tg_id, "username": user.username, "role": self.role_name(user.role),
                "owner": self.is_owner(user), "admin": self.is_admin(user), "mode": self.config.mode,
                "csrf": session.csrf, "ai": bool(can_ai), "accounts": self.server_mode and self.is_admin(user),
                "version": __version__, "uptime_s": max(0, int(self._clock() - self.started_at)),
                "restart": restart_api.status_for_me(self, user)}       # 左下角的使用者選單（static/usermenu.js）

    # ── 對話 ─────────────────────────────────────────────────────────

    def _chat(self, user, chat_id: str):
        if not CHAT_RE.match(chat_id or ""):
            return None
        if chat_id == TOOLS_CHAT:
            return self.chats.ensure(user.tg_id, TOOLS_CHAT, "🧰 工具頁")
        if chat_id == MOTHER_CHAT:
            if not self.is_owner(user):
                return None                                       # 只有擁有者；成員當作沒有這段
            first = user.tg_id not in self._mother_fresh
            chat = self.chats.ensure(user.tg_id, MOTHER_CHAT, "🫀 常駐助理")
            if first:                                             # 這次執行的第一次：它的記憶是空的，畫面也跟著清空
                self._mother_fresh.add(user.tg_id)
                self.chats.clear(user.tg_id, MOTHER_CHAT)
            return chat
        return self.chats.get(user.tg_id, chat_id)

    def _forget_thread(self, tg_id: int, chat_id: str) -> None:
        """AI 對網頁這一段對話的記憶清掉（memory_key 的 thread＝段的 id；給了 thread 就不看 user）。沒有 AI＝不用做。"""
        loop = self.app.extras.get("synox_agent")
        if loop is not None:
            loop.reset(int(tg_id), None, chat_id)

    def chat_keeping(self, user, chat_id: str, action: str) -> Resp:
        """對話的封存／還原／徹底刪除。刪除只收已封存的（要先封存）；刪掉時 AI 對這段的記憶也一起丟（ChatStore.on_drop）。
        封存不動 AI 的記憶：放回來接著講，AI 還記得這段；有保管箱時重開 SYNOX 也一樣（docs/adr/0049），
        除非超過 agent.memory_days 天沒動（沒有保管箱＝記憶只在記憶體，重開就沒了）。"""
        if not CHAT_RE.match(chat_id or "") or chat_id in (TOOLS_CHAT, MOTHER_CHAT):
            return _err(404, "這一段不能封存或刪除。")
        if self.chats.get(user.tg_id, chat_id) is None:
            return _err(404, "沒有這段對話。")
        if action == "archive":
            ok = self.chats.archive(user.tg_id, chat_id)
        elif action == "restore":
            ok = self.chats.restore(user.tg_id, chat_id)
        else:
            ok = self.chats.delete_archived(user.tg_id, chat_id)    # AI 記得的這段由 on_drop 一起忘掉
            if not ok and self.chats.get(user.tg_id, chat_id) is not None:
                return _err(409, "要先封存，才能徹底刪除。")
        if not ok and action != "delete":
            return _err(409, "這段已經是那個狀態了。")
        logging.info("[WEB] %s %s chat %s", user.tg_id, action, chat_id)
        return _json(200, {"ok": True, "archived_count": self.chats.archived_count(user.tg_id)})

    def events(self, user, chat_id: str, since: str) -> Resp:
        if self._chat(user, chat_id) is None:
            return _err(404, "沒有這段對話。")
        try:
            since_n = max(0, int(since))
        except ValueError:
            since_n = 0
        tag = self._private_tag(user, chat_id)
        if tag:                                           # 開那一段的登入還在看：不算「關掉網頁」（ADR 0078）
            from synox import privacy
            reg = privacy.of(self.app)
            if reg is not None:
                reg.seen(tag)
        messages, rev = self.chats.events(user.tg_id, chat_id, since_n, private_ok=tag)
        return _json(200, {"messages": messages, "rev": rev, "private": self._private_state(user, chat_id)})

    def chat_image(self, user, chat_id: str, image_id: str) -> Resp:
        """工具回覆帶的圖（chatmedia.py）：只給這個人、這段對話裡真的有這張圖的訊息。網頁用 <img src> 拿，不 inline 進 DOM；
        CSP 什麼都不准（SVG 直接開也不跑程式、不抓東西）＋sandbox＋nosniff。"""
        chat = self._chat(user, chat_id)
        media = self.chats.media
        if chat is None or media is None:
            return _err(404, "沒有這張圖。")
        if not any(i.get("id") == image_id for m in chat.get("messages") or [] for i in (m.get("images") or [])):
            return _err(404, "沒有這張圖。")
        got = media.get(user.tg_id, image_id)
        if got is None:
            return _err(404, "沒有這張圖。")
        mime, data = got
        return 200, [("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                     ("Cache-Control", "private, max-age=86400"), ("Content-Type", mime),
                     ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; sandbox"),
                     ("Cross-Origin-Resource-Policy", "same-origin"), ("X-Frame-Options", "DENY"),
                     ("Content-Disposition", "inline")], data

    def chat_file(self, user, chat_id: str, file_id: str) -> Resp:
        """工具回傳的檔案（ADR 0074）：只給這個人、這段對話裡真的有這個檔的訊息。一律當附件下載
        （application/octet-stream＋attachment、nosniff、CSP 什麼都不准＋sandbox），瀏覽器不會在頁面裡打開它。"""
        chat = self._chat(user, chat_id)
        media = self.chats.media
        if chat is None or media is None:
            return _err(404, "沒有這個檔。")
        if not any(i.get("id") == file_id for m in chat.get("messages") or [] for i in (m.get("files") or [])
                   if isinstance(i, dict)):
            return _err(404, "沒有這個檔。")
        got = media.get_file(user.tg_id, file_id)
        if got is None:
            return _err(404, "沒有這個檔。")
        name, _mime, data = got
        from urllib.parse import quote
        ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:100] or "file"
        disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"
        return 200, [("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                     ("Cache-Control", "private, no-store"), ("Content-Type", "application/octet-stream"),
                     ("Content-Security-Policy", "default-src 'none'; sandbox"),
                     ("Cross-Origin-Resource-Policy", "same-origin"), ("X-Frame-Options", "DENY"),
                     ("Content-Disposition", disposition)], data

    def channel(self, user, chat_id: str) -> WebChannel:
        return WebChannel(self.chats, user.tg_id, chat_id, home=self.app.home, private_tag=self._private_tag(user, chat_id))

    # ── 隱私瀏覽（ADR 0078，synox/privacy）────────────────────────────────

    def _private_alive(self, tag: str) -> bool:
        from synox import privacy
        reg = privacy.of(self.app)
        return reg is not None and reg.alive(tag)

    def _private_session(self, user, chat_id: str):
        from synox import privacy
        reg = privacy.of(self.app)
        return reg.find("web", user.tg_id, chat_id) if reg is not None else None

    def _private_tag(self, user, chat_id: str) -> Optional[str]:
        """這個請求（這台電腦、開那一段的那個登入）看得到的隱私段代號；這段沒開或不是那個登入＝None。"""
        s = self._private_session(user, chat_id)
        o = guard_origin.current()
        if s is None or o.kind != "web" or o.local is not True or o.surface != s.surface:
            return None
        return s.tag

    def _private_blocked(self, user, chat_id: str) -> Optional[Resp]:
        """這段在隱私瀏覽中、而這個請求不是開它的那個登入：拒（別的登入、手機、對外網址都不能看、不能打字）。"""
        if self._private_session(user, chat_id) is not None and self._private_tag(user, chat_id) is None:
            from synox.privacy import texts
            return _err(409, texts.t("other_login", texts.lang_of()))
        return None

    def _private_ended(self, session, reason: str) -> None:
        """隱私段結束：那段的訊息從記憶體拿掉，說一句不存的（`/private off` 自己會說）。"""
        if session.channel != "web":
            return
        n = self.chats.purge_private(session.user_id, session.base, session.tag)
        if reason != "off" and self.chats.get(session.user_id, session.base) is not None:
            from synox import privacy
            from synox.privacy import texts
            from synox.web.chats import TRANSIENT
            self.chats.append(session.user_id, session.base, "note",
                              texts.t("ended_" + reason, texts.lang_of(), hours=privacy.MAX_S // 3600),
                              private=TRANSIENT)
        logging.info("[WEB] private browsing ended (%s): %d message(s) cleared from memory", reason, n)

    def _private_state(self, user, chat_id: str) -> dict:
        """events 帶的隱私瀏覽狀態（給 static/privacy.js）：字由伺服器照 lang.txt 給，網頁只用 textContent 畫。"""
        from synox import privacy
        from synox.privacy import commands as private_cmd
        from synox.privacy import texts
        lang = texts.lang_of()
        s = self._private_session(user, chat_id)
        if s is not None:
            if self._private_tag(user, chat_id) is None:
                return {"on": True, "mine": False, "text": texts.t("other_login", lang)}
            return {**s.public(self._clock()), "mine": True, "title": texts.t("banner_title", lang),
                    "lines": [texts.t("ai_sees", lang) + " " + private_cmd._ai_line(self.app, lang),
                              texts.t("banner_saved", lang, idle=privacy.IDLE_S // 60),
                              texts.t("banner_kept", lang)],
                    "end": texts.t("button_end", lang), "command": "/private off"}
        o = guard_origin.current()
        can = privacy.of(self.app) is not None and o.local is True and self.is_owner(user) and \
            chat_id not in (TOOLS_CHAT, MOTHER_CHAT)
        out = {"on": False, "can": bool(can)}
        if can:
            out.update({"label": texts.t("button_start", lang), "title": texts.t("button_start_title", lang),
                        "command": "/private on"})
        return out

    def chat_upload(self, user, chat_id: str, body: bytes, headers: Optional[Dict[str, str]], *, drop: bool) -> Resp:
        """對話的附件（web/uploads.py）：原始位元組放 body，檔名放 X-SYNOX-Filename（encodeURIComponent 過的）。
        只放在記憶體、回一個隨機 id；送出訊息時帶 attachments: [id]。檔名只拿來顯示，從來不當路徑。
        unupload：body 是 JSON {"id": …}，把還沒送出的附件拿掉。"""
        chat = self._chat(user, chat_id)
        if chat is None or chat_id == MOTHER_CHAT:
            return _err(404, "沒有這段對話（常駐助理不收附件）。")
        if chat.get("archived"):
            return _err(409, "這段對話封存了：先還原才能繼續。")
        blocked = self._private_blocked(user, chat_id)
        if blocked is not None:
            return blocked
        from synox.web import uploads
        if drop:
            try:
                item_id = str((json.loads(body.decode("utf-8") or "{}") or {}).get("id") or "")
            except (ValueError, UnicodeDecodeError, AttributeError):
                return _err(400, "送來的不是 JSON。")
            return _json(200, {"ok": self.uploads.drop(user.tg_id, chat_id, item_id)})
        from urllib.parse import unquote
        raw_name = unquote(str((headers or {}).get("x-synox-filename") or ""), errors="replace")
        try:
            item = self.uploads.put(user.tg_id, chat_id, raw_name, body)
        except uploads.Refused as e:
            return _err(400, str(e))
        return _json(200, {"ok": True, **item.public()})

    def send(self, user, chat_id: str, data: dict) -> Resp:
        if self._chat(user, chat_id) is None:
            return _err(404, "沒有這段對話。")
        text = str(data.get("text") or "").strip()
        ids = data.get("attachments") or []
        if not isinstance(ids, list) or len(ids) > 20:
            return _err(400, "attachments 要是附件 id 的清單。")
        if not text and not ids:
            return _err(400, "沒有內容。")
        if len(text) > MAX_TEXT:
            return _err(400, f"太長了（最多 {MAX_TEXT} 字）。")
        if (self._chat(user, chat_id) or {}).get("archived"):
            return _err(409, "這段對話封存了：先還原才能繼續。")
        blocked = self._private_blocked(user, chat_id)       # 隱私瀏覽（ADR 0078）：只有開它的那個登入能打字
        if blocked is not None:
            return blocked
        tag = self._private_tag(user, chat_id)
        target = None
        if data.get("reply_to") not in (None, ""):          # 回覆某一則：只能是這一段對話裡、還在的訊息（web/chats.py）
            target = self.chats.reply_target(user.tg_id, chat_id, data.get("reply_to"), private_ok=tag)
            if target is None:
                return _err(400, "要回覆的那則訊息不在這段對話裡（可能刪掉或太舊了）。")
        files = self.uploads.take(user.tg_id, chat_id, ids) if ids else []
        if ids and not files:
            return _err(409, "附件已經過期或送過了：請重新附上。")
        from synox.web.uploads import placeholder
        shown = (mask_code(text) + ("\n" if text and files else "") + placeholder(files)).strip()
        reply_to = ({"id": target["id"], "from": target.get("from", ""), "excerpt": excerpt(target.get("text", ""))}
                    if target else None)
        self.chats.append(user.tg_id, chat_id, "me", shown, reply_to=reply_to,   # 驗證碼不進對話紀錄（ADR 0025 §5.3）；附件只留名字
                          private=tag)                                      # 隱私瀏覽：只在記憶體（ADR 0078）
        quote = reply_quote(target) if target else None      # 給 AI 的引用（agent/quote.py）
        if chat_id == MOTHER_CHAT:
            return self._send_mother(user, text, quote)
        channel = self.channel(user, chat_id)
        if files:
            channel.attachments = files              # agent/__init__.py 的 AgentFallback 會拿去（只有網頁有這個欄位）
        if quote:
            channel.reply_quote = quote              # 同上：AgentFallback 交給 loop.run_turn(quote=…)
        if target:
            channel.reply_to_id = target["id"]       # 回覆的是哪一則（AI 問使用者的「我正在聽」，agent/ask.py，docs/adr/0059）
        said = text or "（使用者只傳了附件）"
        inbound = Inbound(WEB, user.tg_id, user.tg_id, said, username=user.username or "web", sent_at=time.time())
        from synox import privacy
        if tag:
            reg = privacy.of(self.app)
            if reg is not None:
                reg.touch(tag)
        with privacy.quiet_logs(bool(tag)):                  # 隱私瀏覽：[ROUTE] 那一行不印打的字（ADR 0078）
            route = self.app.dispatcher.handle(channel, inbound)
        return _json(200, {"ok": True, "route": getattr(route, "kind", ""), "rev": self.chats.rev(user.tg_id)})

    def _send_mother(self, user, text: str, quote=None) -> Resp:
        """跟常駐助理聊天：不經 dispatcher／對話助理，叫 runtime 的母 session（沒有工具）；背景跑，不卡 request。"""
        from synox import runtime
        rt = runtime.of(self.app)
        tg_id = user.tg_id

        def run():
            try:
                said = quote_plain(quote, text) if quote else text      # 回覆某一則：引用放前面（agent/quote.py）
                answer = rt.mother.chat(said) if rt is not None else "常駐助理沒有啟用（runtime 沒有裝上）。"
            except Exception as e:
                logging.exception("[WEB] mother chat failed")
                answer = f"⚠️ 常駐助理沒有回應：{e}"
            self.chats.append(tg_id, MOTHER_CHAT, "bot", answer)

        self.app.tasks.run(run, name="mother-chat")
        return _json(200, {"ok": True, "route": "mother", "rev": self.chats.rev(tg_id)})

    def press(self, user, chat_id: str, data: dict) -> Resp:
        chat = self._chat(user, chat_id)
        if chat is None:
            return _err(404, "沒有這段對話。")
        if chat.get("archived"):                    # 跟 send 一樣：封存的段不再動作（卡片按了會叫醒 AI、寫進這段）
            return _err(409, "這段對話封存了：先還原才能繼續。")
        try:
            message_id = int(data.get("message_id"))
        except (TypeError, ValueError):
            return _err(400, "message_id 要是數字。")
        blocked = self._private_blocked(user, chat_id)       # 隱私瀏覽（ADR 0078）：只有開它的那個登入能按
        if blocked is not None:
            return blocked
        tag = self._private_tag(user, chat_id)
        callback = str(data.get("data") or "")
        msg = self.chats.has_button(user.tg_id, chat_id, message_id, callback, private_ok=tag)
        if msg is None:
            return _err(409, "這顆按鈕已經不在了（可能按過或過期了）。")
        label = next((b.get("text", "") for row in msg.get("buttons") or [] for b in row
                      if b.get("data") == callback), "")
        self.chats.append(user.tg_id, chat_id, "note", f"你按了「{label}」", private=tag)
        cb = CallbackInfo(chat_id=user.tg_id, message_id=message_id, cq_id="web", clicker_id=user.tg_id,
                          data=callback, text=msg.get("text", ""), message_date=float(msg.get("at") or time.time()))
        channel = self.channel(user, chat_id)
        from synox import privacy
        if tag:
            reg = privacy.of(self.app)
            if reg is not None:
                reg.touch(tag)
        with privacy.quiet_logs(bool(tag)):
            route = self.app.dispatcher.handle(channel, Inbound(WEB, user.tg_id, user.tg_id, button=cb,
                                                                username=user.username or "web"))
        out = {"ok": True, "route": getattr(route, "kind", ""), "rev": self.chats.rev(user.tg_id)}
        listen = getattr(channel, "listen_reply", None)   # 按了〔我自己輸入〕：畫面把輸入框接成回覆那一則（docs/adr/0059）
        if isinstance(listen, dict) and isinstance(listen.get("id"), int):
            out["listen"] = {"id": listen["id"], "from": "bot", "text": str(listen.get("text") or "")}
        return _json(200, out)

    # ── 新手教學（synox/tour；畫面是 static/tour.js）──────────────────

    def _tour(self):
        from synox import tour
        return tour.engine(self.app)

    def tour_state(self, user) -> Resp:
        """這個人看得到的教學（步驟只給這個人該看的）＋進度＋要不要問「要不要我帶你走一遍？」。"""
        eng = self._tour()
        if eng is None:
            return _json(200, {"tours": [], "progress": {}, "offer": False})
        from synox.tour import anchors
        tours, progress = [], {}
        for t in eng.tours():
            steps = eng.steps(user, t)
            if steps:
                tours.append({"id": t.id, "title": t.title, "minutes": t.minutes, "source": t.source,
                              "version": t.version, "steps": [s.to_web() for s in steps]})
                rec = eng.record(user, t)
                if rec:
                    progress[t.id] = rec
        return _json(200, {"anchors_version": anchors.VERSION, "tours": tours, "progress": progress,
                           "offer": eng.should_offer(user), "default": tours[0]["id"] if tours else ""})

    def tour_progress(self, user, data: dict) -> Resp:
        """{"tour", "step", "state": active|paused|finished, "done": [步驟 id]}：只存這個人自己的進度。"""
        eng = self._tour()
        tour = eng.get(str(data.get("tour") or "")) if eng is not None else None
        if tour is None:
            return _err(404, "沒有這份教學。")
        done = data.get("done")
        if done is not None and (not isinstance(done, list) or not all(isinstance(d, str) for d in done)):
            return _err(400, "done 要是步驟 id 的清單。")
        try:
            rec = eng.save(user, tour.id, step=str(data.get("step") or ""), state=str(data.get("state") or ""),
                           done=done)
        except ValueError:
            return _err(400, "步驟或狀態不對。")
        if data.get("state") in ("active", "finished"):
            eng.answer_offer(user, "started")
        return _json(200, {"ok": True, "progress": rec})

    def tour_offer(self, user, data: dict) -> Resp:
        """第一次打開網頁的「要不要我帶你走一遍？」：{"answer": "later"|"start"}。"""
        eng = self._tour()
        if eng is None:
            return _err(404, "沒有教學。")
        answer = str(data.get("answer") or "")
        if answer not in ("later", "start"):
            return _err(400, "answer 只能是 later 或 start。")
        eng.answer_offer(user, answer)
        return _json(200, {"ok": True})

    # ── 工具頁 ───────────────────────────────────────────────────────

    def _leaf_info(self, node) -> dict:
        """工具頁的一張指令卡（說明、危險程度、參數表單；web/toolpage.py）。"""
        meta = (self.app.extras.get("synox_tool_meta") or {}).get(node.path) or {}
        return toolpage.command_info(node, meta)

    def tools(self, user) -> dict:
        registry = self.app.registry
        packs_out, pack_groups = [], set()
        for pack in self.app.extras.get("synox_packs", []):
            group = registry.node(pack.manifest.group)
            pack_groups.add(pack.manifest.group)
            if group is None or not registry.visible(user, group):
                continue
            leaves = [n for n in group.walk() if not n.is_group and registry.visible(user, n)]
            connector = getattr(pack.manifest, "registered_only", pack.manifest.kind in ("connector", "mcp"))
            row = {
                "id": pack.manifest.group, "name": pack.name, "title": pack.manifest.title,
                "summary": pack.manifest.summary, "description": toolpage.skill_description(pack.manifest),
                "category": getattr(pack.manifest, "category", ""),
                "kind": pack.manifest.kind, "version": pack.manifest.version,
                "stage": pack.manifest.stage, "stage_label": pack.manifest.stage_label,     # 穩定度（沒寫＝alpha）
                "stage_text": stage_text(pack.manifest.stage),
                "status": "要先設定" if connector else "已連接",
                "panel": bool(pack.manifest.web.get("panel")),      # 有面板：工具頁先拿票（POST …/panel-ticket）
                "signature": self._signature(pack.name, pack.manifest.warnings),   # 標章：只看鎖裡 SYNOX 驗出來的（ADR 0028 §3）
                # 作者標的警告（ADR 0041）：工具卡上一定顯示（badge＋每條一行）
                "warnings": packwarn.for_agent(pack.manifest.warnings),
                "warning_badge": packwarn.badge(pack.manifest.warnings),
                "app": bool(pack.manifest.web.get("app")),          # 工具服務：有完整畫面（卡片在 static/apps.js）
                "glance": bool(pack.manifest.web.get("glance")),    # 有摘要卡（ADR 0060）
                "glance_hint": self.glance_hint(user, pack.name),   # 出「可以放到 🔔 面板」的提示（按了放或不用就不再出）
                "commands": [self._leaf_info(n) for n in leaves]}
            self._health_marks(row, user)
            fields = getattr(pack, "secret_fields", None) or []
            if fields:                          # auth.fields 由 SYNOX 收：照這個人存了沒算狀態
                store = self._secret_store()
                missing = store.missing(pack.name, fields, user) if store is not None else [f["label"] for f in fields]
                row["connect"] = self._can_connect(user)
                row["missing"] = missing
                row["status"] = "要先設定" if missing else "已連接"
            packs_out.append(row)
        groups_out = []
        basics = [n for n in registry.root.children.values() if not n.is_group and registry.visible(user, n)]
        if basics:
            groups_out.append({"id": toolpage.BASICS_ID, "title": "🧭 基本", "summary": "開始、說明、結束問答",
                               "category": toolpage.BUILTIN, "commands": [self._leaf_info(n) for n in basics]})
        for node in registry.root.children.values():
            if not node.is_group or node.name in pack_groups or not registry.visible(user, node):
                continue
            leaves = [n for n in node.walk() if not n.is_group and registry.visible(user, n)
                      and n.path != "agent.ai_approve"]
            if leaves:
                groups_out.append({"id": node.name, "title": node.title, "summary": node.summary,
                                   "category": toolpage.BUILTIN, "commands": [self._leaf_info(n) for n in leaves]})
        out = {"packs": packs_out, "groups": groups_out}
        if self.is_owner(user):                       # 只有擁有者裝得了工具；工具頁空的時候給「去哪裡裝」
            from synox.packs import library
            out["library"] = library.status(self.app)
        try:
            stored = self.prefs.get(user.tg_id, toolpage.LAYOUT_KEY)
        except Exception as e:                    # 保管箱解不開：照預設排，不蓋掉原本的檔
            logging.warning("[WEB] tool layout of %s unreadable: %s", user.tg_id, type(e).__name__)
            stored, out["layout_error"] = None, "你存的群組排法讀不出來，先照建議的排。（進階：保管箱解不開，存檔前請先看 doctor）"
        out["layout"] = toolpage.effective(stored, self._tool_categories(out))
        return out

    def _health_marks(self, row: dict, user) -> None:
        """工具頁每張指令卡的健康狀態（docs/tool-health.md）：不正常的才帶 health（狀態、原因、下次檢查）；
        擁有者另外看得到 diag、能按「重新檢查」「解除隔離」（health_admin）。別人的 scope=user 紀錄不給。出錯＝不顯示（fail open）。"""
        from synox import health
        reg = health.of(self.app)
        owner = self.is_owner(user)
        row["health_admin"] = owner and reg is not None and reg.enabled
        if reg is None or not reg.enabled:
            return
        try:
            for cmd in row["commands"]:
                mine = [e for e in reg.problems(cmd["path"]) if e.user is None or e.user == user.tg_id]
                if mine:
                    cmd["health"] = [reg.view(e, owner=owner) for e in mine]
        except Exception:
            logging.exception("[WEB] health marks failed (ignored)")

    def tool_health(self, user, data: dict) -> Resp:
        """POST /api/tools/health {"key": "<工具>[@<id>]", "action": "recheck"|"release"}：只有擁有者。
        recheck＝用 pack 宣告的自我檢查重新檢查一次（背景跑，不叫 AI）；release＝解除（含隔離）。"""
        from synox import health
        if not self.is_owner(user):
            return _err(403, "只有擁有者能重新檢查或解除隔離。")
        reg = health.of(self.app)
        if reg is None or not reg.enabled:
            return _err(409, "工具健康管理沒有開（config.json 的 health.enabled）。")
        key, action = str(data.get("key") or ""), data.get("action")
        entry = reg.entry(key)
        if entry is None or action not in ("recheck", "release"):
            return _err(404, "沒有這筆紀錄，或動作不對（recheck｜release）。")
        if action == "release":
            reg.release(key)
            return _json(200, {"ok": True, "state": entry.state})
        if entry.state == health.QUARANTINED:
            return _err(409, "隔離中的工具要先「解除隔離」。")
        self.app.tasks.run(lambda: health.recheck(self.app, entry, manual=True), name="health-recheck")
        return _json(200, {"ok": True, "queued": True})

    @staticmethod
    def _tool_categories(tools: dict):
        return [(row["id"], row.get("category") or "") for row in tools["packs"] + tools["groups"]]

    def save_layout(self, user, data: dict) -> Resp:
        """工具頁的「編輯群組」：存這個人自己的排版（{"reset": true}＝回到 pack 建議的排法）。"""
        tools = self.tools(user)
        if "layout_error" in tools:
            return _err(409, tools["layout_error"])
        visible = [tid for tid, _cat in self._tool_categories(tools)]
        if data.get("reset") is True:
            self.prefs.set(user.tg_id, toolpage.LAYOUT_KEY, None)
            return _json(200, {"ok": True, "layout": toolpage.effective(None, self._tool_categories(tools))})
        try:
            layout = toolpage.parse_layout(data)
        except toolpage.LayoutError as e:
            return _err(400, str(e))
        old = self.prefs.get(user.tg_id, toolpage.LAYOUT_KEY)
        layout = toolpage.merge_hidden(layout, old, visible)
        self.prefs.set(user.tg_id, toolpage.LAYOUT_KEY, layout)
        logging.info("[WEB] %s saved tool layout (%d groups)", user.tg_id, len(layout["groups"]))
        return _json(200, {"ok": True, "layout": toolpage.effective(layout, self._tool_categories(tools))})

    def pack_api(self, user, name: str, route: str) -> Resp:
        pack = self._pack(name)
        if pack is None or not self._pack_visible(user, pack):
            return _err(404, "沒有這個 pack。")
        fn = pack.web_routes.get(route)
        if route not in pack.manifest.web.get("api", []) or fn is None:
            return _err(404, f"{name} 沒有宣告 GET /{route}。")
        return _json(200, fn(user))

    def glance_cards(self, user, only: str) -> Resp:
        """only＝""：全部；"pinned"：這個人釘上去的；其他＝那一個工具的名字（打開那一個分頁）。"""
        from synox.web import toolbar
        if not only:
            names = None
        elif only == "pinned":
            names = set(toolbar.read(self.prefs, user.tg_id)[0]["pins"])
        elif re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", only):
            names = {only}
        else:
            return _err(400, "only 要是 pinned 或一個工具的名字。")
        return _json(200, {"cards": self.glances.cards(user, names) if names is None or names else []})

    def _toolbar_view(self, user, bar: dict, writable: bool) -> dict:
        from synox.web import toolbar
        packs = self.glances.capable(user)
        names = [p["pack"] for p in packs]
        return {"pins": [p for p in bar["pins"] if p in names], "packs": packs,
                "hints": [n for n in names if n not in bar["pins"] and n not in bar["hinted"]],
                "max_tabs": toolbar.MAX_TABS, "max_chips": toolbar.MAX_CHIPS, "writable": writable}

    def toolbar_get(self, user) -> Resp:
        from synox.web import toolbar
        bar, writable = toolbar.read(self.prefs, user.tg_id)
        return _json(200, self._toolbar_view(user, bar, writable))

    def toolbar_save(self, user, data: dict) -> Resp:
        """整份換掉（順序＝畫面上的順序）。只收這個人看得到、有 web.glance 的工具。"""
        from synox.web import toolbar
        bar, writable = toolbar.read(self.prefs, user.tg_id)
        if not writable:
            return _err(409, "面板上的工具是比較新版的 SYNOX 存的，這一版不改它。")
        pins = toolbar.clean_pins(data.get("pins"), [p["pack"] for p in self.glances.capable(user)])
        if pins is None:
            return _err(400, "pins 要是工具名字的清單。")
        hinted = bar["hinted"] + [p for p in pins if p not in bar["hinted"]]
        saved = toolbar.write(self.prefs, user.tg_id, pins, hinted)
        return _json(200, self._toolbar_view(user, saved, True))

    def toolbar_hint(self, user, data: dict) -> Resp:
        """「這個工具可以放到 🔔 面板」：pin＝true 放上去（排最後），false＝不用；兩種都不再提示。"""
        from synox.web import toolbar
        bar, writable = toolbar.read(self.prefs, user.tg_id)
        if not writable:
            return _err(409, "面板上的工具是比較新版的 SYNOX 存的，這一版不改它。")
        name = data.get("pack")
        if name not in [p["pack"] for p in self.glances.capable(user)]:
            return _err(404, "這個工具沒有摘要可以放到面板。")
        pins = list(bar["pins"])
        if data.get("pin") is True and name not in pins:
            pins.append(name)
        hinted = bar["hinted"] + ([name] if name not in bar["hinted"] else [])
        saved = toolbar.write(self.prefs, user.tg_id, pins, hinted)
        return _json(200, self._toolbar_view(user, saved, True))

    def glance_hint(self, user, name: str) -> bool:
        """這個工具要不要出「可以放到 🔔 面板」的提示（工具頁的卡、安裝完成頁）。"""
        from synox.web import toolbar
        pack = self._pack(name)
        if pack is None or not (pack.manifest.web or {}).get("glance"):
            return False
        bar, _w = toolbar.read(self.prefs, user.tg_id)
        return name not in bar["pins"] and name not in bar["hinted"] and self.glances._visible(user, pack)

    def glance_do(self, user, name: str, data: dict) -> Resp:
        """摘要卡上的動作（ADR 0060 §5）：web/glance.py 用伺服器記的代號找回動作、重新驗過（現在的 web.glance.actions、
        這個工具自己的指令、輸入欄、欄位檢查、policy.decide、第 4 關；每人每分鐘有上限），DANGER／要確認的先回 confirm；
        再跟工具頁一模一樣送進「🧰 工具頁」那段對話（dispatcher.handle：同一個 authorize、needs_confirm 照樣出確認卡）。
        回 since：網頁拿 /api/chat/tools/events?since=<since> 取結果（短訊息、確認卡）。"""
        got = self.glances.prepare(user, name, data)
        if "error" in got:
            if got["status"] == 409:                     # 代號過期、檔案被改過：網頁重新讀那張卡
                return _json(409, {"error": got["error"], "stale": True})
            return _err(got["status"], got["error"])
        if "confirm" in got:
            return _json(200, {"ok": False, "confirm": got["confirm"], "text": got["command"]})
        since = self.chats.rev(user.tg_id)
        resp = self.send(user, TOOLS_CHAT, {"text": got["text"]})
        if resp[0] != 200:
            return resp
        return _json(200, {"ok": True, "since": since, "text": got["text"]})

    # ── pack 的 secret（工具頁的「連接」） ────────────────────────────
    # 個人版：只有擁有者；伺服器版：每個人設自己的（看得到這個 pack 的人）。值永遠不回傳（只回有填、最後 4 碼）。

    def _secret_store(self):
        from synox.packs import secrets as pack_secrets
        return pack_secrets.of(self.app)

    def _can_connect(self, user) -> bool:
        return self.server_mode or self.is_owner(user)

    def _secret_pack(self, user, name: str):
        """(pack, 錯誤回應)。"""
        pack = self._pack(name)
        if pack is None or not self._pack_visible(user, pack):
            return None, _err(404, "沒有這個 pack。")
        if not getattr(pack, "secret_fields", None):
            return None, _err(404, f"{name} 不用在這裡連接。（進階：沒有宣告 auth.fields，或這個工具自己有設定指令）")
        if not self._can_connect(user):
            return None, _err(403, "只有擁有者可以設定這台電腦上工具的連接。")
        store = self._secret_store()
        if store is None or not store.available:
            return None, _err(400, "現在沒辦法把你填的東西安全地存起來，所以先不存。（進階：保管箱沒有打開，用 python -m synox doctor 看原因）")
        return pack, None

    def _secret_view(self, user, pack) -> dict:
        store = self._secret_store()
        fields = store.status(pack.name, pack.secret_fields, user)
        missing = store.missing(pack.name, pack.secret_fields, user)
        return {"name": pack.name, "title": pack.manifest.title, "type": pack.manifest.auth_info.get("type", ""),
                "fields": fields, "missing": missing, "connected": not missing,
                "status": "要先設定" if missing else "已連接"}

    def pack_secrets_get(self, user, name: str) -> Resp:
        pack, denied = self._secret_pack(user, name)
        if denied:
            return denied
        return _json(200, self._secret_view(user, pack))

    def pack_secrets_save(self, user, name: str, data: dict) -> Resp:
        """{"values": {欄位: 值（空字串＝沿用原值）}, "clear": [欄位…]}。"""
        from synox.packs.secrets import SecretError, short_warning
        pack, denied = self._secret_pack(user, name)
        if denied:
            return denied
        values = data.get("values") or {}
        clear = data.get("clear") or []
        if not isinstance(values, dict) or not isinstance(clear, list) or \
                not all(isinstance(c, str) for c in clear):
            return _err(400, "values 要是 {欄位: 值}，clear 要是欄位名的清單。")
        try:
            short = self._secret_store().update(pack.name, pack.secret_fields, values, user, clear=clear)
        except SecretError as e:
            return _err(400, str(e))
        logging.info("[WEB] %s saved secrets for pack %s (fields: %s)", user.tg_id, pack.name,
                     ",".join(sorted(k for k, v in values.items() if v)) or "-")
        out = self._secret_view(user, pack)
        out["ok"] = True
        out["message"] = "✅ 接好了。你填的東西已經鎖起來，存在這台電腦裡。" if out["connected"] else \
            "存好了，還缺：" + "、".join(out["missing"])
        if short:                                    # 存了，但太短的 secret 第 4 關保護不全：照實說
            out["warning"] = short_warning(short)
            out["message"] += "\n" + out["warning"]
        return _json(200, out)

    # ── 設定頁 ───────────────────────────────────────────────────────

    def settings(self, user) -> dict:
        from synox import brand
        from synox.sdk.author import SDK_VERSION
        out = {"owner": self.is_owner(user), "mode": self.config.mode, "accounts": self.server_mode and
               self.is_admin(user),
               "version": {"core": brand.version(), "sdk": SDK_VERSION}}   # 設定頁標題下那行「SYNOX 核心版本」
        budget = self.app.extras.get("synox_budget")
        if budget is not None and not budget.exempt(user):
            out["ai_budget"] = {"used": round(budget.month_usd(user.tg_id), 4), "limit": budget.limit(user.tg_id)}
        if not self.is_owner(user):
            return out
        out["workers"] = self._workers_view()
        from synox.wizard import logic
        llm = dict(self.config.llm or {})
        out["llm"] = {"kind": llm.get("kind", "none"), "model": llm.get("model", ""),
                      "base_url": llm.get("base_url", ""), "has_key": bool(llm.get("api_key"))}
        if llm.get("kind") == "source":                       # 來源目錄上的來源（docs/adr/0046）
            out["llm"].update({"source": llm.get("source", ""), "options": dict(llm.get("source_options") or {})})
        from synox.llm import router as llm_router
        out["llm"]["waterfall"] = llm_router.status_line(llm)
        if llm.get("kind") == "local":
            out["llm"].update({k: llm.get(k) for k in ("server", "context_size", "timeout", "max_total_timeout", "tools")})
            current = self.app.extras.get("synox_agent")
            warning = getattr(getattr(current, "adapter", None), "last_warning", "")
            if warning:
                out["llm"]["warning"] = warning              # 本地模型最近一次的截斷提醒（不靜默）
        from synox.llm.vision import summary as vision_summary          # 看圖（docs/adr/0021）：唯讀、不連網
        current = self.app.extras.get("synox_agent")
        out["llm"]["vision"] = vision_summary(llm, getattr(current, "adapter", None))
        from synox.llm.local import DEFAULT_URLS
        from synox.llm.local_advice import OPTIONS
        out["llm_choices"] = [{"choice": "claude_code", "label": logic.CLAUDE_TITLE,
                               "models": [{"value": v, "label": lbl} for v, lbl in logic.CLAUDE_MODELS]}] + \
            [{"choice": "keys", "provider": code, "label": v[0], "needs_url": v[3],
              # 相容服務的模型名稱各家不同：不預填（以前是 llama3.1，常常不存在），請按「列出模型」選
              "model": "" if v[3] else v[2]}
             for code, v in logic.KEY_PROVIDERS.items()] + \
            [{"choice": "local", "label": logic.LOCAL_TITLE,
              "servers": [{"value": k, "label": lbl, "base_url": DEFAULT_URLS[k]} for k, lbl in logic.LOCAL_SERVERS.items()],
              "context_options": list(OPTIONS)}] + [{"choice": "none", "label": "先不用 AI"}] + \
            [{"choice": "source", "label": "來源目錄上的其他來源（經 ntu_easy_llm）"}]    # 分步選擇用（docs/adr/0046）
        report = self.app.extras.get("synox_pack_report")
        user_dir = os.path.realpath(self.pack_dirs[0]) if self.pack_dirs else ""
        out["packs"] = [{"name": i.name, "status": i.status, "detail": i.detail, "kind": i.kind,
                         "version": i.version, "lock": getattr(i, "lock", ""),
                         "signature": self._signature(i.name, getattr(i, "warnings", [])),
                         "warnings": list(getattr(i, "warnings", []) or []),            # 標記警告（ADR 0041）
                         "warning_problems": list(getattr(i, "warning_problems", []) or []),
                         # 有警告才有：SYNOX 自己寫的「這台實況」（ADR 0041 S1）；沒有警告的列一個字都不多
                         **({"isolation": i.isolation} if getattr(i, "isolation", None) else {}),
                         "removable": bool(user_dir) and os.path.realpath(os.path.dirname(i.folder)) == user_dir}
                        for i in (report.items if report else [])]
        from synox.packs import library             # 出廠不帶工具：裝了幾個、工具庫在哪、怎麼裝（packs/library.py）
        out["library"] = library.status(self.app)
        out["vault"] = self.vault is not None
        return out

    def _owner_only(self, user) -> Optional[Resp]:
        return None if self.is_owner(user) else _err(403, "只有擁有者能做這件事。")

    def _llm_from(self, data: dict) -> Tuple[dict, str]:
        from synox.wizard import logic
        choice = str(data.get("choice") or "")
        provider = str(data.get("provider") or "openai")
        api_key = str(data.get("api_key") or "")
        current = dict(self.config.llm or {})
        keep = False
        if choice == "source":
            return self._source_from(data, current)
        if choice == "keys" and not api_key.strip() and provider in logic.KEY_PROVIDERS and \
                current.get("kind") == logic.KEY_PROVIDERS[provider][1] and current.get("api_key"):
            api_key, keep = "（沿用）", True               # 留空＝沿用原本的金鑰
        if choice == "local":
            tools = data.get("tools", current.get("tools", True) if current.get("kind") == "local" else True)
            llm, problem = logic.llm_settings("local", server=str(data.get("server") or "ollama"),
                                      base_url=str(data.get("base_url") or ""), model=str(data.get("model") or ""),
                                      context_size=data.get("context_size", 0), tools=tools,
                                      timeout=data.get("timeout") if data.get("timeout") not in (None, "") else
                                      (current.get("timeout") if current.get("kind") == "local" else None),
                                      max_total_timeout=data.get("max_total_timeout")
                                      if data.get("max_total_timeout") not in (None, "") else
                                      (current.get("max_total_timeout") if current.get("kind") == "local" else None))
            if llm:                                    # 伺服器有開驗證才要 API key；留空＝沿用原本的
                if api_key.strip():
                    llm["api_key"] = api_key.strip()
                elif current.get("kind") == "local" and current.get("api_key"):
                    llm["api_key"] = current["api_key"]
            return llm, problem
        llm, problem = logic.llm_settings(choice, base_url=str(data.get("base_url") or ""), api_key=api_key,
                                          model=str(data.get("model") or ""), provider=provider)
        if problem:
            return {}, problem
        if keep:
            llm["api_key"] = current["api_key"]
        return llm, ""

    def _source_from(self, data: dict, current: dict, *, need_model: bool = True) -> Tuple[dict, str]:
        """choice=source（來源目錄上的來源，docs/adr/0046）→ (llm 那一塊, 錯誤)。只收目錄上有、這台能用的來源；
        選項只留那個來源宣告的欄位（sources.clean_options）。金鑰留空＝同一個來源原本有的就沿用。"""
        from synox.llm import sources
        from synox.wizard import logic
        path = str(data.get("source") or "").strip()
        service = sources.find_service(path)
        if service is None or service.get("kind") != sources.KIND:
            return {}, "來源目錄上沒有這個來源（或它要用別的方式設定）。"
        if not service.get("available"):
            return {}, service.get("reason") or "這台還不能用這個來源。"
        raw_options = data.get("options") or {}
        if not isinstance(raw_options, dict):
            return {}, "options 要是 {欄位: 值}。"
        try:
            options = sources.clean_options(service, raw_options)
        except ValueError as e:
            return {}, str(e)
        names = {f["name"]: f for f in service.get("fields", [])}
        model = str(data.get("model") or "").strip() or str((names.get("model") or {}).get("default") or "")
        base_url = str(data.get("base_url") or "").strip()
        if "base_url" not in names:
            base_url = ""
        elif not base_url:
            base_url = str(names["base_url"].get("default") or "")
        api_key = str(data.get("api_key") or "").strip() if "secret" in names else ""
        if not api_key and "secret" in names and current.get("kind") == sources.KIND and \
                current.get("source") == path and current.get("api_key"):
            api_key = str(current["api_key"])               # 留空＝沿用原本的（保管箱引用）
        for name, f in names.items():
            if not f.get("required"):
                continue
            if name == "model" and need_model and not model:
                return {}, "要選或填一個模型（可以先按「列出模型」）。"
            if name == "base_url" and not base_url:
                return {}, "要填伺服器網址（http:// 或 https:// 開頭）。"
            if name == "secret" and not api_key:
                return {}, "要填 API 金鑰（只在這台電腦的網頁填；存進保管箱）。"
            if name not in ("model", "base_url", "secret") and name not in options:
                return {}, f"要填「{f.get('label') or name}」。"
        return logic.llm_settings("source", source=path, model=model, base_url=base_url, api_key=api_key,
                                  options=options)

    def llm_catalog(self, user) -> Resp:
        """GET /api/settings/llm/catalog：設定頁分步選擇的目錄（sources.tree）＋現在的選擇＋備援。只給擁有者；不連網。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.llm import router as llm_router
        from synox.llm import sources
        llm = dict(self.config.llm or {})
        current = {"kind": llm.get("kind", "none"), "model": llm.get("model", ""), "source": llm.get("source", ""),
                   "provider": llm.get("kind") if llm.get("kind") in ("openai", "anthropic", "gemini", "openai_compat")
                   else "", "options": dict(llm.get("source_options") or {}), "base_url": llm.get("base_url", ""),
                   "has_key": bool(llm.get("api_key"))}
        from synox.update import deps as deps_mod
        proj = deps_mod.project(os.path.abspath(getattr(self.config, "root", "."))) or {}
        # 反灰的服務旁「安裝」按鈕能裝的選裝組（pyproject 的 optional-dependencies；llm＝ntu_easy_llm、llop＝LLOP）
        installable = sorted((proj.get("extras") or {}).keys())
        return _json(200, {"tree": sources.tree(), "current": current, "waterfall": self._waterfall_view(llm),
                           "router": llm_router.router_class() is not None, "installable": installable})

    def _waterfall_view(self, llm: dict) -> dict:
        from synox.llm import router as llm_router
        wf = llm.get("waterfall") if isinstance(llm.get("waterfall"), dict) else {}
        return {"mode": str(wf.get("mode") or "off"), "status": llm_router.status_line(llm),
                "backups": [{"label": _member_label(b)} for b in (wf.get("backups") or [])],
                "triggers": list(wf.get("triggers") or [])}

    def llm_models(self, user, data: dict) -> Resp:
        """POST /api/settings/llm/models：來源目錄上的來源有哪些模型（經 ntu_easy_llm 的 list_models，唯讀、不載入模型）。
        會讓 SYNOX 去連使用者填的網址，所以用 POST（要 CSRF header），跟 local-advice 同一個理由。只給擁有者。
        本地內建（kind=local）照舊用 local-models；Claude Code 的模型是固定清單。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.llm import model_list
        from synox.llm.base import LLMError
        from synox.llm.factory import resolve_secret
        from synox.wizard import logic
        choice = str(data.get("choice") or "source")
        if choice == "claude_code":
            return _json(200, {"ok": True, "models": [{"id": v, "label": lbl} for v, lbl in logic.CLAUDE_MODELS if v]})
        current = dict(self.config.llm or {})
        if choice == "source":
            llm, problem = self._source_from(data, current, need_model=False)
        elif choice == "keys":
            llm, problem = self._llm_from({**data, "model": str(data.get("model") or "list")})
        else:
            return _err(400, "choice 只能是 source、keys 或 claude_code（本地內建用 local-models）。")
        if problem:
            return _err(400, problem)
        typed = str(data.get("api_key") or "")
        if str(llm.get("api_key", "")).startswith(("vault:", "env:")):
            try:
                llm = {**llm, "api_key": resolve_secret(llm["api_key"], self.vault)}
            except LLMError as e:
                return _json(200, {"ok": False, "models": [], "message": model_list.failed(e, typed)})
        key = str(llm.get("api_key") or "")                  # 金鑰不進回應、日誌、錯誤訊息（model_list.scrub）
        from synox.llm import make_adapter
        try:
            adapter = make_adapter({"llm": {k: v for k, v in llm.items() if k != "waterfall"}})
            lister = getattr(adapter, "list_models", None)
            if lister is None and callable(getattr(adapter, "native", None)):
                native = adapter.native()
                lister = getattr(native, "list_models", None)
            if lister is None:                                 # 這一版沒有新 adapter：OpenAI 規格的自己問 /models
                lister = model_list.fallback(llm)
            if lister is None:
                return _json(200, {"ok": False, "models": [], "message": model_list.cannot_list(llm.get("kind", ""))})
            models = lister()
        except LLMError as e:
            return _json(200, {"ok": False, "models": [], "kind": str(getattr(e, "kind", "") or ""),
                               "message": model_list.failed(e, key, typed)})
        loaded = sum(1 for m in models if m.get("loaded"))
        if not models:
            return _json(200, {"ok": True, "models": [], "message": "連上了，但伺服器沒有列出可以聊天的模型。"
                               + model_list.MANUAL})
        return _json(200, {"ok": True, "models": models,
                           "message": f"找到 {len(models)} 個模型" + (f"，{loaded} 個已載入。" if loaded else "。")})

    def save_waterfall(self, user, data: dict) -> Resp:
        """POST /api/settings/llm/waterfall：備援（docs/adr/0046）。只給擁有者。
        {"mode": "off|auto|ask", "keep": [保留的備援的舊序號，照新的順序], "add": <跟「存起來」同一種內容>|null}。
        新加的備援的金鑰放進保管箱（llm_api_key_backup_<n>），config 只寫引用。順序就是使用者排的，不預設任何來源。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.config import ConfigError, parse_waterfall
        from synox.llm.factory import VAULT_PREFIX
        from synox.wizard import logic
        mode = str(data.get("mode") or "off").strip().lower()
        cfg = logic.read_existing(self.config_path)
        llm_cfg = dict(cfg.get("llm") or {})
        old = llm_cfg.get("waterfall") if isinstance(llm_cfg.get("waterfall"), dict) else {}
        old_backups = list(old.get("backups") or [])
        keep = data.get("keep")
        if keep is None:
            keep = list(range(len(old_backups)))
        if not isinstance(keep, list) or not all(isinstance(i, int) and not isinstance(i, bool) and
                                                 0 <= i < len(old_backups) for i in keep) or len(set(keep)) != len(keep):
            return _err(400, "keep 要是現有備援的序號清單（不重複）。")
        backups = [old_backups[i] for i in keep]
        add = data.get("add")
        if add:
            if not isinstance(add, dict):
                return _err(400, "add 要是一個 {…}（跟「存起來」同一種內容）。")
            member, problem = self._llm_from(add)
            if problem:
                return _err(400, problem)
            if member.get("kind") in ("none", "fake"):
                return _err(400, "備援要是一個真的 AI 來源。")
            key = member.get("api_key", "")
            if key == self.config.llm.get("api_key") and str(key).startswith(VAULT_PREFIX):
                pass                                        # 沿用主要來源的金鑰（同一把）：照抄引用
            elif key and not str(key).startswith((VAULT_PREFIX, "env:")):
                if self.vault is None:
                    return _err(400, "保管箱沒有打開，金鑰沒地方放。")
                used = {str(b.get("api_key", "")) for b in backups + old_backups}
                n = 1
                while f"{VAULT_PREFIX}{logic.SECRET_NAME}_backup_{n}" in used:
                    n += 1
                name = f"{logic.SECRET_NAME}_backup_{n}"
                self.vault.set_secret(name, key)
                member["api_key"] = VAULT_PREFIX + name
            backups.append(member)
        raw = {"mode": mode, "backups": backups}
        for k in ("triggers", "retry_429", "max_retry_wait_s", "cooldown_s", "ask_ttl_s"):
            if k in old:
                raw[k] = old[k]
        try:
            parsed = parse_waterfall(raw)
        except ConfigError as e:
            return _err(400, str(e))
        if mode == "off" and not backups:
            llm_cfg.pop("waterfall", None)                  # 全部拿掉＝回到沒寫（照舊只用主要來源）
        else:
            llm_cfg["waterfall"] = raw
        cfg["llm"] = llm_cfg
        logic.write_config(self.config_path, cfg)
        self.config.llm = {**(self.config.llm or {}), "waterfall": parsed if "waterfall" in llm_cfg else None}
        if "waterfall" not in llm_cfg:
            self.config.llm.pop("waterfall", None)
        applied = self._apply_llm({"kind": self.config.llm.get("kind", "none")})
        view = self._waterfall_view(self.config.llm)
        logging.info("[WEB] waterfall saved by the owner: mode=%s backups=%d", mode, len(backups))
        return _json(200, {"ok": True, "waterfall": view,
                           "message": view["status"] + ("" if applied.get("applied") else "　" + applied["message"])})

    def _workers_view(self) -> dict:
        """設定頁「小幫手同時跑幾個」：現在的值（0＝不限）與小幫手開了沒（agent.subagents）。"""
        from synox.agent import delegate
        loop = self.app.extras.get("synox_agent")
        agent = getattr(loop, "agent", None)
        if not isinstance(agent, dict):
            from synox.config import parse_agent
            agent, _problems = parse_agent((getattr(self.config, "raw", None) or {}).get("agent") or {})
        return {"parallel": delegate.parallel_limit(agent), "subagents": agent.get("subagents") is True,
                "max": 5}

    def save_workers(self, user, data: dict) -> Resp:
        """POST /api/settings/agent/workers {"parallel": 0–5}：0＝不限（預設）、1＝一次一個（低效能電腦，整個 SYNOX 排隊）。
        只給擁有者；寫 config.json 的 agent.subagent_parallel，馬上生效（下一次派工起）。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        value = data.get("parallel")
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 5:
            return _err(400, "parallel 要是 0–5 的整數（0＝不限、1＝一次一個）。")
        from synox.wizard import logic
        cfg = logic.read_existing(self.config_path)
        agent_cfg = dict(cfg.get("agent") or {})
        if value == 0:
            agent_cfg.pop("subagent_parallel", None)       # 0＝預設：不寫（config.json 保持乾淨）
        else:
            agent_cfg["subagent_parallel"] = value
        if agent_cfg:
            cfg["agent"] = agent_cfg
        else:
            cfg.pop("agent", None)
        logic.write_config(self.config_path, cfg)
        loop = self.app.extras.get("synox_agent")
        if isinstance(getattr(loop, "agent", None), dict):
            loop.agent["subagent_parallel"] = value
        raw = getattr(self.config, "raw", None)
        if isinstance(raw, dict):
            raw.setdefault("agent", {})
            if isinstance(raw["agent"], dict):
                raw["agent"]["subagent_parallel"] = value
        logging.info("[WEB] subagent_parallel set to %d by the owner", value)
        return _json(200, {"ok": True, "workers": self._workers_view()})

    def save_llm(self, user, data: dict) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.llm.factory import VAULT_PREFIX
        from synox.wizard import logic
        llm, problem = self._llm_from(data)
        if problem:
            return _err(400, problem)
        key = llm.get("api_key", "")
        if key and not str(key).startswith((VAULT_PREFIX, "env:")):
            if self.vault is None:
                return _err(400, "保管箱沒有打開，金鑰沒地方放。")
            self.vault.set_secret(logic.SECRET_NAME, key)
            llm["api_key"] = VAULT_PREFIX + logic.SECRET_NAME
        cfg = logic.read_existing(self.config_path)
        old = cfg.get("llm") or {}
        from synox.config import LOCAL_MAX_TOKENS
        max_tokens = old.get("max_tokens", 1024)
        if llm.get("kind") == "local" and old.get("kind") != "local" and max_tokens == 1024:
            max_tokens = LOCAL_MAX_TOKENS                    # 換成本地模型：舊的預設 1024 對會思考的模型太少
        cfg["llm"] = {"max_steps": old.get("max_steps", 6), "max_tokens": max_tokens,
                      **{k: old[k] for k in KEEP_LLM_KEYS if k in old}, **llm}     # 換來源不洗掉完成宣稱檢查等設定
        logic.write_config(self.config_path, cfg)
        stale = ("kind", "api_key", "base_url", "model", "tools", "server", "context_size", "timeout",
                 "max_total_timeout", "source", "source_options")   # 換來源時，舊來源的欄位不要留在記憶體裡
        self.config.llm = {**{k: v for k, v in (self.config.llm or {}).items() if k not in stale}, **cfg["llm"]}
        return _json(200, self._apply_llm(llm))

    def _apply_llm(self, llm: dict) -> dict:
        """存好之後立刻換上：對話助理與常駐助理都用新的 AI 來源，不用重開。接不上就說原因（設定已經存了）。"""
        from synox import agent
        from synox.llm import make_adapter
        from synox.llm.base import LLMError
        kind = llm["kind"]
        try:
            adapter = make_adapter(self.config, self.vault)
        except LLMError as e:
            self.app.extras["llm_error"] = str(e)
            return {"ok": True, "kind": kind, "applied": False,
                    "message": f"存好了，但現在還接不上：{e}　（修好之後重開 SYNOX，或再按一次「存起來」）"}
        self.app.extras.pop("llm_error", None)
        agent.set_adapter(self.app, adapter, self.config)
        if adapter is None:
            return {"ok": True, "kind": kind, "applied": True, "message": "存好了。現在不用 AI；打指令照常可以用。"}
        msg = "存好了，已經換上，現在就能在對話裡用。常駐助理（主控頁）也用這個來源。"
        if kind == "claude_code":
            from synox.llm.claude_code import find_claude
            if not find_claude():
                msg += "　⚠ 這台電腦還找不到 claude，按「測一下」看安裝方法。"
        return {"ok": True, "kind": kind, "applied": True, "message": msg}

    def usage_report(self, user, period: str) -> Resp:
        """AI 用量與花費（設定頁的小儀表板）：總帳 data/llm_usage.json 依每小時／天／週／月分組。只給擁有者。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from datetime import datetime
        from isdtelekit.core import jsonstore
        from synox.agent import usage_report
        from synox.agent.budget import usd_of
        if period not in usage_report.PERIODS:
            return _err(400, "period 要是 " + "、".join(usage_report.PERIODS) + " 其中之一。")
        data = jsonstore.load_json(self.config.path("llm_usage.json"), {}) or {}
        out = usage_report.series(data, period, datetime.now(),
                                  lambda tin, tout: usd_of(self.config, {"input": tin, "output": tout}))
        kind = (self.config.llm or {}).get("kind", "none")
        out["kind"] = kind
        out["subscription"] = kind == "claude_code"          # 訂閱制：美元是照 API 價換算的約數
        return _json(200, out)

    def test_llm(self, user, data: dict) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.llm.factory import resolve_secret
        from synox.wizard import logic
        llm, problem = self._llm_from(data)
        if problem:
            return _err(400, problem)
        if llm.get("kind") == "local":
            return self._test_local(user, llm)
        if str(llm.get("api_key", "")).startswith(("vault:", "env:")):
            llm["api_key"] = resolve_secret(llm["api_key"], self.vault)
        result, kind = logic.probe_llm_kind(llm)
        out = {"ok": result is None, "message": "✅ 接得通" if result is None else f"❌ {result}"}
        if result is not None:                     # 分辨「模型打錯／不能用」與「連不到」；金鑰不放進回應
            from synox.llm import model_list
            out["message"] = model_list.scrub(out["message"], str(llm.get("api_key") or ""),
                                              str(data.get("api_key") or ""))
            advice = model_list.test_advice(kind)
            if advice:
                out["message"] += "　" + advice
            out["kind"] = kind
            out["relist"] = kind in model_list.RELIST_KINDS
        if result is not None and llm.get("kind") == "claude_code":
            from synox.llm.claude_code import NOT_FOUND
            if result == NOT_FOUND:                 # 沒裝：跟精靈一樣給下載點，裝好再按「測一下」
                out["download_url"] = logic.CLAUDE_DOWNLOAD_URL
            elif "登入" in result:                  # 裝了但還沒登入
                out["message"] += "　→ 在終端機輸入 claude，照畫面登入一次，再按「測一下」。"
        return _json(200, out)

    def _test_local(self, user, llm: dict) -> Resp:
        """本地模型的「測一下」：① 唯讀讀模型資料（在不在、context）② 模型已經載入才真的送一句很短的話（smoke_test：
        max_tokens 很小、逾時很短；沒載入就不送、不會自己載入）③ 模型現在實際的 context 放不放得下 SYNOX 的提示。"""
        from synox.llm import make_adapter
        from synox.llm.factory import resolve_secret
        from synox.llm.local import report_lines
        if str(llm.get("api_key", "")).startswith(("vault:", "env:")):
            try:
                llm = {**llm, "api_key": resolve_secret(llm["api_key"], self.vault)}
            except Exception:
                pass
        try:
            adapter = make_adapter({"llm": llm})
            report = adapter.inspect()
        except Exception as e:
            return _json(200, {"ok": False, "message": f"❌ {e}"})
        lines = report_lines(report)
        if report["problems"]:
            return _json(200, {"ok": False, "message": "❌ " + report["problems"][0], "lines": lines})
        smoke = adapter.smoke_test(report)
        message = smoke["message"]
        lines.append(("🧪 " if smoke["sent"] else "ℹ️ ") + smoke["message"])
        warn = self._context_fit_line(user, smoke.get("context"), llm.get("server") or "ollama")
        if warn:
            lines.append(warn)
            if smoke["ok"] and not warn.startswith("✅"):
                message += "　" + warn
        return _json(200, {"ok": bool(smoke["ok"]), "sent": smoke["sent"], "message": message,
                           "seconds": smoke["seconds"], "reply": smoke["reply"], "context": smoke.get("context"),
                           "lines": lines})

    def _context_fit_line(self, user, ctx, server: str) -> str:
        """模型現在實際的 context 夠不夠放這個人的 SYNOX 提示（一句人話；不知道 context＝""）。"""
        if not ctx:
            return ""
        from synox.llm import local_advice
        try:
            from synox.agent import prompt_chars
            prompt = local_advice.tokens_from_chars(prompt_chars(self.app, user))
        except Exception:
            return ""
        try:
            max_tokens = int((self.config.llm or {}).get("max_tokens") or 1024)
        except (TypeError, ValueError):
            max_tokens = 1024
        min_ctx = prompt + max_tokens
        comfortable = prompt + local_advice.HISTORY_RESERVE + max_tokens
        want = next((c for c in local_advice.OPTIONS if c >= comfortable * 1.25), comfortable)
        return local_advice.loaded_context_note(int(ctx), min_ctx=min_ctx, comfortable=comfortable, want=want,
                                                server=server)

    def local_reload(self, user, data: dict) -> Resp:
        """LM Studio：用選的 context 重新載入這個模型（先估記憶體、只動這個模型、載入後讀回來確認）。只給擁有者按按鈕；
        畫面上先跳確認框。ok 只在 LM Studio 讀回來的 context＝要的值時才是 True。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        target, bad = self._local_target(data)
        if bad:
            return bad
        from synox.llm import local_models
        from synox.llm.base import LLMError
        server, base_url, api_key = target
        try:
            out = local_models.reload(server, base_url, str(data.get("model") or "").strip(),
                                      data.get("context_length"), api_key)
        except LLMError as e:
            return _json(200, {"ok": False, "message": f"❌ {e}"})
        logging.info("[WEB] local model reload on %s by the owner: ok=%s", server, out.get("ok"))
        return _json(200, out)

    def local_advice(self, user, data: dict) -> Resp:
        """本地模型的 context-size 建議（docs/adr/0007）：只給擁有者；唯讀探測（Ollama /api/tags、/api/show，不載入模型）＋
        這台的記憶體＋這個人實際的提示長度（系統提示＋全部工具規格）。連不上就退回靜態表並說明。
        用 POST（要 CSRF header）：這個 API 會讓 SYNOX 去連使用者填的網址，不能被別的網頁用連結觸發。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.wizard import logic
        server = str(data.get("server") or "ollama")
        if server not in logic.LOCAL_SERVERS:
            return _err(400, "server 只能是 " + "、".join(logic.LOCAL_SERVERS) + "。")
        base_url = str(data.get("base_url") or "").strip()
        if base_url and not base_url.startswith(("http://", "https://")):
            return _err(400, "網址要以 http:// 或 https:// 開頭。")
        try:
            from synox.agent import prompt_chars
            chars = prompt_chars(self.app, user)
        except Exception:
            logging.exception("[WEB] cannot measure the prompt size (advice falls back to a fixed estimate)")
            chars = None
        try:
            max_tokens = int((self.config.llm or {}).get("max_tokens") or 1024)
        except (TypeError, ValueError):
            max_tokens = 1024
        target, _bad = self._local_target(data)
        api_key = target[2] if target else ""
        try:
            advice = logic.local_advice(server, base_url, str(data.get("model") or ""), prompt_chars=chars,
                                        max_tokens=max_tokens, api_key=api_key)
        except Exception as e:
            return _err(400, f"算不出建議：{e}")
        from synox.llm.local_advice import option_label
        for row in advice["options"]:
            row["label"] = option_label(row)
        from synox.llm.local import url_warning
        if url_warning(base_url):
            advice["notes"].insert(0, url_warning(base_url))
        return _json(200, advice)

    def _local_target(self, data: dict):
        """(server, base_url, api_key) 或 錯誤 Resp。API key：表單填的；沒填＝現在設定裡的（同一台伺服器才沿用）。"""
        from synox.wizard import logic
        server = str(data.get("server") or "ollama")
        if server not in logic.LOCAL_SERVERS:
            return None, _err(400, "server 只能是 " + "、".join(logic.LOCAL_SERVERS) + "。")
        base_url = str(data.get("base_url") or "").strip()
        if base_url and not base_url.startswith(("http://", "https://")):
            return None, _err(400, "網址要以 http:// 或 https:// 開頭。")
        from synox.llm.local import DEFAULT_URLS, root_url
        base_url = base_url or DEFAULT_URLS[server]
        api_key = str(data.get("api_key") or "").strip()
        current = self.config.llm or {}
        if not api_key and current.get("kind") == "local" and current.get("api_key") and \
                root_url(str(current.get("base_url") or "")) == root_url(base_url):
            from synox.llm.factory import resolve_secret
            try:
                api_key = resolve_secret(current["api_key"], self.vault)
            except Exception:
                api_key = ""
        return (server, base_url, api_key), None

    def local_models(self, user, data: dict) -> Resp:
        """設定頁的模型下拉選單：唯讀列出本地伺服器上的模型（哪些已載入、看不看得到圖、會不會用工具）。只給擁有者；
        用 POST（要 CSRF header）：會讓 SYNOX 去連使用者填的網址。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        target, bad = self._local_target(data)
        if bad:
            return bad
        from synox.llm import local_models
        from synox.llm.base import LLMError
        try:
            out = local_models.list_models(*target)
        except LLMError as e:
            return _json(200, {"ok": False, "message": f"❌ 連不上：{e}", "models": [], "can_load": False})
        out["ok"] = True
        out["suggested"] = local_models.pick_default(out["models"])
        return _json(200, out)

    def local_load(self, user, data: dict, *, unload: bool) -> Resp:
        """載入／卸載本地模型（「釋放顯卡」＝model 空、全部卸載）。只給擁有者按按鈕；AI 叫不到（不是工具）。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        target, bad = self._local_target(data)
        if bad:
            return bad
        from synox.llm import local_models
        from synox.llm.base import LLMError
        server, base_url, api_key = target
        model = str(data.get("model") or "").strip()
        try:
            if unload:
                message = local_models.unload(server, base_url, model, api_key)
            else:
                try:
                    ctx = int(data.get("context_length") or 0)
                except (TypeError, ValueError):
                    return _err(400, "context_length 要是整數。")
                message = local_models.load(server, base_url, model, ctx, api_key)
        except LLMError as e:
            return _json(200, {"ok": False, "message": f"❌ {e}"})
        logging.info("[WEB] local model %s on %s by the owner", "unload" if unload else "load", server)
        return _json(200, {"ok": True, "message": message})

    # ── 聊天通道（Telegram／Discord）：跟精靈同一套檢查與存法；token 永遠不回傳、不寫 log ──────
    # 改了要重開 SYNOX 才生效（App 沒有「執行中換通道」）。擁有者配對不在這裡做（Setup.bat／discord pair）。

    def _probes(self):
        """(telegram_probe, discord_probe)；測試換成假的（channel_probes），不連網。"""
        if self.channel_probes is not None:
            return self.channel_probes
        from synox.wizard import discord_probe, telegram_probe
        return telegram_probe, discord_probe

    @staticmethod
    def _scrub(text, token: str) -> str:
        text = str(text or "")
        return text.replace(token, "（token）") if token else text

    def _file_owner(self, cfg: dict) -> int:
        owner = cfg.get("owner_id", cfg.get("machine_owner_id"))
        try:
            return int(owner)
        except (TypeError, ValueError):
            return int(self.config.owner_id or 0)

    def _discord_paired(self, owner: int, settings: dict) -> bool:
        if str(settings.get("owner_user_id") or "").strip():
            return True
        try:
            from synox.discord.events import DISCORD
            from synox.identity import Identities
            return Identities(self.config.path("identities.json")).external(DISCORD, owner) is not None
        except Exception:
            return False

    def channels(self, user) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.identity import BASE
        from synox.wizard import logic
        tg, dc = self._probes()
        cfg = logic.read_existing(self.config_path)
        owner = self._file_owner(cfg)
        from synox import telegram_token as tt
        try:                                                  # config.json 只有 "vault:telegram_bot_token"
            token, tg_problem = tt.resolve(cfg.get("bot_token"), self.vault), ""
        except tt.TokenUnavailable as e:
            token, tg_problem = "", str(e)
        telegram = {"saved": tg.valid_token(token), "active": bool(self.config.has_token),
                    "owner_paired": 0 < owner < BASE, "bot": "", "problem": tg_problem,
                    "masked": tt.mask(token) if tg.valid_token(token) else ""}    # 畫面只給看「…AB12」
        if telegram["saved"]:
            ok, info = tg.get_me(token)
            telegram["bot" if ok else "problem"] = self._scrub(info, token)
        telegram["restart"] = "telegram" in self._channels_changed or (telegram["saved"] and not telegram["active"])
        link = self.app.extras.get("telegram_link")          # 擁有者是保留號段（只用網頁／Discord 安裝）才有
        tp = self.app.extras.get("telegram_pairing")
        telegram["pairable"] = link is not None or (telegram["saved"] and owner >= BASE)     # 要用網頁配對（不是精靈）
        telegram["paired_as"] = (link.external() or "") if link is not None else ""
        if telegram["paired_as"]:
            telegram["owner_paired"] = True
        telegram["pairing"] = tp.pending() if tp is not None else None
        telegram["pair_ready"] = link is not None and telegram["active"] and not telegram["restart"]
        d = (cfg.get("channels") or {}).get("discord") if isinstance(cfg.get("channels"), dict) else None
        d = d if isinstance(d, dict) else {}
        discord = {"multi": "bots" in d, "saved": False, "active": "discord" in self.app.extras,
                   "owner_paired": self._discord_paired(owner, d), "bot": "", "problem": "", "invite": ""}
        if not discord["multi"] and d.get("bot_token") and d.get("enabled", True):
            discord["saved"] = True
            dtoken = ""
            try:
                from synox.llm.factory import resolve_secret
                dtoken = resolve_secret(str(d["bot_token"]), self.vault).strip()
            except Exception:
                discord["problem"] = "token 在保管箱裡讀不出來（保管箱沒打開，或還沒存）：重新貼一次。"
            if dtoken:
                ok, info = dc.get_me(dtoken)
                discord["bot" if ok else "problem"] = self._scrub(info, dtoken)
                bid = dc.bot_id(dtoken) if ok else None
                discord["invite"] = dc.invite_url(bid) if bid else ""
        discord["restart"] = "discord" in self._channels_changed or (discord["saved"] and not discord["active"])
        discord["paired_as"] = self._discord_external(owner)
        wp = self._discord_pairing()
        discord["pairing"] = wp.pending() if wp is not None else None
        discord["pair_ready"] = wp is not None and discord["active"] and not discord["restart"]   # bot 上線了才收得到配對碼
        return _json(200, {"telegram": telegram, "discord": discord})

    def _discord_pairing(self):
        """配對碼的保管者：Discord 正在跑時 discord.install 建的那個（沒跑＝None）。"""
        return self.app.extras.get("discord_pairing")

    def _discord_external(self, owner: int) -> str:
        """擁有者配對好的 Discord 使用者 id（沒有＝空字串）。"""
        try:
            from synox.discord.events import DISCORD
            from synox.identity import Identities
            ids = Identities(self.config.path("identities.json"))
            return str(ids.external(DISCORD, owner) or "")
        except Exception:
            return ""

    def telegram_pair_state(self, user) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        link = self.app.extras.get("telegram_link")
        tp = self.app.extras.get("telegram_pairing")
        return _json(200, {"pairing": tp.pending() if tp is not None else None,
                           "paired_as": (link.external() or "") if link is not None else "",
                           "just_paired": tp.last_paired if tp is not None else None})

    def telegram_pair(self, user, data: dict) -> Resp:
        """擁有者配對 Telegram 帳號（只給擁有者是保留號段的安裝）：start 產生六位數字（私訊 bot 傳它）、cancel、
        manual（直接給 Telegram 編號）。做法是 telegram_link.py 的對照表：資料不動、不換擁有者 id。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox import telegram_link
        link = self.app.extras.get("telegram_link")
        tp = self.app.extras.get("telegram_pairing")
        action = str(data.get("action") or "")
        if action == "cancel":
            if tp is not None:
                tp.cancel()
            return _json(200, {"ok": True})
        if link is None:
            return _err(409, "Telegram 還沒在執行（先存好 bot token、重新啟動 SYNOX），或你的擁有者本來就是 Telegram 帳號"
                             "（用安裝精靈配對的，不用在這裡配）。")
        if action == "start":
            started = tp.start()
            logging.info("[WEB] %s started a Telegram owner pairing", user.tg_id)
            return _json(200, {"ok": True, **started})
        if action == "manual":
            raw = "".join(str(data.get("user_id") or "").split())
            if not (raw.isdigit() and 5 <= len(raw) <= 15):
                return _err(400, "Telegram 編號是一串 6～12 位的數字（對 Telegram 的 @userinfobot 傳任何訊息，它會告訴你）。")
            try:
                notes = telegram_link.bind_owner(link.identities, raw, link.owner_id)
            except Exception as e:
                return _err(400, str(e))
            logging.info("[WEB] %s paired Telegram user %s as the owner", user.tg_id, raw)
            return _json(200, {"ok": True, "paired_as": raw,
                               "message": "✅ 配對好了：這個 Telegram 帳號現在是擁有者。" + "".join(notes)})
        return _err(400, "action 要是 start、cancel 或 manual。")

    def discord_pair_state(self, user) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        wp = self._discord_pairing()
        owner = int(self.config.owner_id)
        return _json(200, {"pairing": wp.pending() if wp is not None else None, "paired_as": self._discord_external(owner),
                           "just_paired": wp.last_paired if wp is not None else None})

    def discord_pair(self, user, data: dict) -> Resp:
        """擁有者配對 Discord 帳號：action=start 產生六位數字（私訊 bot 傳它，正在跑的 SYNOX 接上，不用開終端機）、
        cancel、manual（直接給 Discord 使用者 ID，馬上接上）。接上的做法跟 `discord pair` 同一個（discord.bind_owner）。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox import discord as dc_mod
        from synox.identity import Identities, IdentityError, IdentityFileError
        action = str(data.get("action") or "")
        wp = self.app.extras.get("discord_pairing")           # Discord 正在跑才有
        owner = int(self.config.owner_id)
        if action == "start":
            if wp is None:
                return _err(409, "Discord 還沒在執行：先存好 bot token、重新啟動 SYNOX，再來配對。")
            started = wp.start()
            logging.info("[WEB] %s started a Discord owner pairing", user.tg_id)
            return _json(200, {"ok": True, **started})
        if action == "cancel":
            if wp is not None:
                wp.cancel()
            return _json(200, {"ok": True})
        if action == "manual":
            raw = "".join(str(data.get("user_id") or "").split())
            if not (raw.isdigit() and 15 <= len(raw) <= 22):
                return _err(400, "Discord 使用者 ID 是一串 17～19 位的數字（Discord 設定 → 進階 → 開啟開發者模式，"
                                 "再對自己的頭像按右鍵 → 複製使用者 ID）。")
            try:
                ids = Identities(self.config.path("identities.json"))
                notes = dc_mod.bind_owner(ids, raw, owner)
            except (IdentityError, IdentityFileError) as e:
                return _err(400, str(e))
            logging.info("[WEB] %s paired Discord user %s as the owner", user.tg_id, raw)
            return _json(200, {"ok": True, "paired_as": raw, "message": "✅ 配對好了：這個 Discord 帳號現在是擁有者。"
                                                                          + ("".join(notes) if notes else "")})
        return _err(400, "action 要是 start、cancel 或 manual。")

    def save_telegram(self, user, data: dict) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.identity import BASE
        from synox.wizard import logic
        tg, _dc = self._probes()
        token = str(data.get("token") or "").strip()
        if not token:
            return _err(400, "要貼上 Telegram bot 的 token（@BotFather 給的那串）。")
        if self.vault is None:
            return _err(400, "保管箱沒有打開，token 沒地方放（python -m synox doctor 看原因）。")
        ok, info = tg.get_me(token)
        if not ok:
            return _err(400, self._scrub(info, token))
        cfg = logic.read_existing(self.config_path)
        if not cfg:
            return _err(400, "讀不到 config.json，沒有存（重跑 Setup.bat）。")
        from synox import telegram_token
        try:                                                    # 跟精靈一樣：token 進保管箱，config.json 只寫參照
            telegram_token.store(cfg, token, self.vault)
        except Exception as e:
            return _err(400, "token 存不進保管箱：" + self._scrub(e, token))
        if cfg.get("owner_id", cfg.get("machine_owner_id")) in (None, ""):
            cfg["owner_id"] = int(self.config.owner_id)         # 只用 Discord 的設定沒寫 owner_id：照現在的擁有者寫
        logic.write_config(self.config_path, cfg)
        self._channels_changed.add("telegram")
        bot = self._scrub(info, token)
        logging.info("[WEB] %s saved a Telegram bot token (bot @%s)", user.tg_id, bot)
        if 0 < self._file_owner(cfg) < BASE:
            after = "之後在 Telegram 私訊 bot 打 /web 也能拿網頁的登入連結。（只能私訊 bot；加進群組沒有用。）"
        else:
            after = ("還沒配對擁有者：bot 還不認得你的 Telegram 帳號（陌生人會被擋）。"
                     "重新啟動 SYNOX 後，到設定 → 聊天通道 → Telegram →「配對我的 Telegram 帳號」，照畫面私訊 bot 六個數字。")
        return _json(200, {"ok": True, "bot": bot,
                           "message": f"✅ 存好了：bot @{bot}。重新啟動 SYNOX 後生效（雙擊 Stop.bat，再雙擊桌面的 SYNOX 捷徑）。"
                                      + after})

    def save_discord(self, user, data: dict) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.wizard import logic
        _tg, dc = self._probes()
        token = str(data.get("token") or "").strip()
        if not token:
            return _err(400, "要貼上 Discord bot 的 token（Developer Portal 的 Bot 頁）。")
        cfg = logic.read_existing(self.config_path)
        if not cfg:
            return _err(400, "讀不到 config.json，沒有存（重跑 Setup.bat）。")
        d = (cfg.get("channels") or {}).get("discord") if isinstance(cfg.get("channels"), dict) else None
        if isinstance(d, dict) and "bots" in d:
            return _err(400, "config.json 的 channels.discord 已經用 bots 寫法（多個 bot）：網頁不動它，"
                             "請直接改 config.json（或用 python -m synox discord token --bot 名字）。")
        if self.vault is None:
            return _err(400, "保管箱沒有打開，token 沒地方放（python -m synox doctor 看原因）。")
        ok, info = dc.get_me(token)
        if not ok:
            return _err(400, self._scrub(info, token))
        bid = dc.bot_id(token)
        try:
            logic.save_discord_token(self.config_path, cfg, token, vault_opener=lambda _c: self.vault)
        except ValueError as e:
            return _err(400, self._scrub(e, token))
        self._channels_changed.add("discord")
        bot = self._scrub(info, token)
        logging.info("[WEB] %s saved a Discord bot token (bot %s)", user.tg_id, bot)
        invite = dc.invite_url(bid) if bid else ""
        return _json(200, {"ok": True, "bot": bot, "invite": invite,
                           "message": f"✅ 存好了：bot {bot}（token 在保管箱，密文）。⚠ 要重新啟動 SYNOX 才會生效。接下來："
                                      "① 用邀請連結把 bot 加進你也在的（任一個）Discord 伺服器（只是為了能私訊它；bot 只回私訊，不會在伺服器頻道裡回話）；"
                                      "② 配對擁有者：在 SYNOX 資料夾跑 python -m synox discord pair（或重跑 Setup.bat），"
                                      "私訊 bot 畫面上的六個數字（配對前 bot 不認得你的 Discord 帳號）；"
                                      "③ 重新啟動 SYNOX（雙擊 Stop.bat，再雙擊桌面的 SYNOX 捷徑）才會生效。"})

    def pack_upload(self, user, body: bytes, headers: Optional[Dict[str, str]] = None) -> Resp:
        """設定頁的「上傳並檢查」與拖進網頁的 .synoxpack（static/packdrop.js 交給同一個按鈕）：只暫存＋第 1、2 關，
        回報告；裝要另外按確認（/api/packs/install）。大小、zip 檔頭在 admin.stage 驗（_Handler 先擋超過的 Content-Length）。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.packs.admin import MAX_UPLOAD, UPLOAD_TYPES, GateRefused, PackAdminError, stage
        ctype = (headers or {}).get("content-type", "").split(";")[0].strip().lower()
        if ctype not in UPLOAD_TYPES:
            return _err(415, "只收 .synoxpack（zip）檔。")
        if len(body) > MAX_UPLOAD:
            return _err(413, f"檔案太大（最多 {MAX_UPLOAD // (1024 * 1024)} MB）。")
        try:
            _token, summary = stage(body, self.config.data_dir, config=self.config)   # 安全管線第 1、2 關
        except GateRefused as e:
            return _json(400, {"error": str(e), "refused": e.summary})
        except PackAdminError as e:
            return _err(400, str(e))
        return _json(200, self._with_upgrade(summary))

    def pack_adopt(self, user, data: dict) -> Resp:
        """設定頁「送去安裝頁檢查」（ADR 0028 §4）：沒有經過安裝頁、所以沒載入的 pack（狀態 unapproved）
        原地打包、走跟上傳一樣的檢查（zip、簽章、第 1、2 關）→ 同一份報告；裝要另外按確認（install 帶 adopt: true）。
        不附「升級報告」：原地那一份就是它自己，跟自己比版本只會擋住確認鈕。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        name = str(data.get("name") or "")
        if not NAME_RE.match(name) or not self.pack_dirs:
            return _err(400, "工具名字不對。")
        try:
            from synox.packs import adopt
        except ImportError:
            return _err(400, "這一版 SYNOX 還不能把手放的工具送進安裝流程。請改用「上傳並檢查」裝它的 .synoxpack 檔。")
        from synox.packs.admin import GateRefused, PackAdminError
        try:
            _token, summary = adopt.stage_unlocked(name, self.pack_dirs[0], self.config.data_dir, config=self.config)
        except GateRefused as e:
            return _json(400, {"error": str(e), "refused": e.summary})
        except PackAdminError as e:
            return _err(400, str(e))
        return _json(200, {**summary, "adopt": summary.get("adopt") or name})

    def _with_upgrade(self, summary: dict) -> dict:
        """同名的已經裝了：摘要多一段 upgrade（「改了什麼」、版本檢查；見 packs/upgrade.py）。"""
        from synox.packs.admin import PackAdminError
        from synox.packs.upgrade import staged_upgrade
        if not self.pack_dirs or not summary.get("token"):
            return summary
        try:
            upg = staged_upgrade(summary["token"], self.config.data_dir, self.pack_dirs[0])
        except PackAdminError:
            upg = None
        return {**summary, "upgrade": upg} if upg else summary

    def pack_staged(self, user, token: str) -> Resp:
        """`python -m synox install` 已經暫存好、跑過 1、2 關的那一份：網頁拿報告給人看、按確認。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.packs.admin import PackAdminError, staged_summary
        try:
            return _json(200, self._with_upgrade(staged_summary(token, self.config.data_dir)))
        except PackAdminError as e:
            return _err(404, str(e))

    def pack_staged_list(self, user) -> Resp:
        """等核准的暫存 pack（不用 token 也看得到；網頁「功能與安裝」的待核准清單）。過期的順便清掉。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.packs.admin import STAGED_MAX_AGE, list_staged
        return _json(200, {"staged": list_staged(self.config.data_dir), "max_age_days": STAGED_MAX_AGE // 86400})

    def pack_discard(self, user, data: dict) -> Resp:
        """「不要裝」：刪掉那一份暫存（沒裝過的東西，不進 _removed）。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.packs.admin import PackAdminError, discard_staged
        try:
            discard_staged(str(data.get("token") or ""), self.config.data_dir)
        except PackAdminError as e:
            return _err(404, str(e))
        return _json(200, {"ok": True})

    # ── 官方工具庫（設定頁「工具庫（官方）」；packs/catalog.py）──────────────
    # 只在擁有者按按鈕時連網（POST＋CSRF）；網址寫死在 catalog.py，送來的資料只用 name 挑工具。
    def _installed_versions(self) -> Dict[str, str]:
        report = self.app.extras.get("synox_pack_report")
        return {i.name: i.version or "" for i in (report.items if report else [])}

    def _library(self):
        """(工具庫, 錯誤回應)。"""
        from synox.packs import catalog
        try:
            return catalog.fetch_library(opener=self.catalog_opener), None
        except catalog.CatalogError as e:
            return None, _json(502 if e.offline else 400, {"error": str(e), "releases": catalog.RELEASES_PAGE})

    def library_list(self, user) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.packs import catalog
        lib, failed = self._library()
        if failed:
            return failed
        have = self._installed_versions()
        return _json(200, {"version": lib.version, "releases": catalog.RELEASES_PAGE, "overview": catalog.OVERVIEW_URL,
                           "tools": catalog.cards(lib, have), "updates": catalog.updates(lib, have)})

    def wardrobe_list(self, user) -> Resp:
        """「看衣櫃」：同一份官方清單（同一個寫死的網址、同一套安全的抓法），只列外觀包。
        清單裡還沒有外觀包＝themes 是空的（網頁說「衣櫃還沒上架，先到網頁看看」）。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.packs import catalog
        lib, failed = self._library()
        if failed:
            return failed
        themes = catalog.wardrobe_cards(lib, self._installed_versions())
        return _json(200, {"version": lib.version, "page": catalog.WARDROBE_URL, "releases": catalog.RELEASES_PAGE,
                           **catalog.wardrobe_info(lib), "themes": themes,
                           "empty": "" if themes else catalog.TEXT["wardrobe_empty"]})

    def library_install(self, user, data: dict) -> Resp:
        """「安裝」：重新抓清單 → 下載那一個檔（大小、雜湊對清單）→ admin.stage → 同一份報告（升級就多「改了什麼」）。
        壓縮檔裡的 pack 名字／版本跟清單不一樣＝丟掉暫存、不給確認。"""
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.packs import catalog
        from synox.packs.admin import GateRefused, PackAdminError, discard_staged, stage
        name = str(data.get("name") or "")
        if not catalog.NAME_RE.match(name):
            return _err(404, catalog.TEXT["unknown"])
        lib, failed = self._library()
        if failed:
            return failed
        tool = next((t for t in lib.tools if t.name == name), None)
        if tool is None:
            return _err(404, catalog.TEXT["unknown"])
        try:
            blob = catalog.download(tool, opener=self.catalog_opener)
        except catalog.CatalogError as e:
            return _json(502 if e.offline else 400, {"error": str(e), "releases": catalog.RELEASES_PAGE})
        try:
            token, summary = stage(blob, self.config.data_dir, config=self.config)   # 安全管線第 1、2 關（跟上傳一樣）
        except GateRefused as e:
            return _json(400, {"error": str(e), "refused": e.summary})
        except PackAdminError as e:
            return _err(400, str(e))
        if summary.get("name") != tool.name or summary.get("version") != tool.version or \
                (summary.get("kind") == "theme") != tool.is_theme:          # 清單說是外觀包，裡面就要是外觀包（反過來也一樣）
            try:
                discard_staged(token, self.config.data_dir)
            except PackAdminError:
                logging.warning("[WEB] could not discard mismatched library download %s", token)
            return _err(400, catalog.TEXT["not_listed"])
        return _json(200, self._with_upgrade(summary))

    def pack_install(self, user, data: dict) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.packs.admin import GateRefused, PackAdminError, install_staged
        if not self.pack_dirs:
            return _err(400, "沒有可以裝 pack 的資料夾。")
        if data.get("adopt"):                   # 「送去安裝頁檢查」的那一份：原地那個（沒鎖的）收到 _removed、裝暫存的
            try:
                from synox.packs import adopt
            except ImportError:
                return _err(400, "這一版 SYNOX 還不能把手放的工具送進安裝流程。請改用「上傳並檢查」裝它的 .synoxpack 檔。")
            installer = adopt.install
        elif data.get("upgrade"):
            return self._pack_upgrade(user, data)
        else:
            installer = install_staged
        try:                                                            # 再跑 1、2 關 → 第 3 關（packs.lock）
            name = installer(str(data.get("token") or ""), self.config.data_dir, self.pack_dirs[0],
                             approved_by=user.tg_id, via="web", trust=data.get("trust") or None,
                             trust_publisher=str(data.get("trust_publisher") or "") or None,
                             runtime=str(data.get("runtime") or "") or None,       # S2：用容器／不用
                             accept_warnings=self._accepted_warnings(data))        # ADR 0041：勾過的警告
        except GateRefused as e:
            return _json(400, {"error": str(e), "refused": e.summary})
        except PackAdminError as e:
            return _err(400, str(e))
        env = self._start_env_build(name)
        report = self._reload()
        status = next((i for i in report.items if i.name == name), None)
        return _json(200, {"ok": True, "name": name, "status": status.status if status else "",
                           "detail": status.detail if status else "", "env": env,
                           "kind": status.kind if status else "",
                           "glance_hint": self.glance_hint(user, name)})     # 「這個工具可以放到 🔔 面板」（ADR 0060）

    @staticmethod
    def _accepted_warnings(data: dict) -> list:
        """POST 的 accept_warnings（擁有者在報告上逐條勾的標記警告 code，ADR 0041）：只收字串清單，其他當作沒勾。"""
        value = data.get("accept_warnings")
        if not isinstance(value, list):
            return []
        from synox.packs import packwarn
        return packwarn.normalize_accept([v for v in value if isinstance(v, str)][:20])

    def _start_env_build(self, name: str, what: str = "裝好了") -> str:
        """裝好（或升級好）之後建環境（runtime.python／node = auto）：在 JobRunner 上背景跑，好了重新載入、通知擁有者。
        回 ""（不用建）｜"building"｜"failed: …"（叫不起來）。失敗不影響已經裝好的 pack（升級也不退回）。"""
        from synox.packs.admin import PackAdminError, build_env

        def done(result):
            try:
                self._reload()
            except Exception:
                logging.exception("[WEB] reload after env build failed")
            text = (f"✅ pack {name} 的環境建好了，可以用了。" if result.ok
                    else f"⚠️ pack {name} {what}，但環境沒建好：{result.detail}")
            try:
                notify.owner(self.app, text, kind="tools", level="info" if result.ok else "warn")
            except Exception:
                logging.exception("[WEB] env build notice failed")

        try:
            return "building" if build_env(name, self.config.data_dir, self.pack_dirs[0], self.app.jobs, done) else ""
        except (PackAdminError, OSError) as e:
            return f"failed: {e}"

    def _pack_upgrade(self, user, data: dict) -> Resp:
        """看過「改了什麼」按了「確認升級」：舊的搬到 _removed、新的搬進來、鎖換新、
        環境要建／重建就跟全新安裝一樣在背景建（升級報告的 env.needed）、重新載入。"""
        from synox.packs.admin import GateRefused, PackAdminError
        from synox.packs.upgrade import upgrade_staged
        self._stop_apps("reload")
        try:
            done = upgrade_staged(str(data.get("token") or ""), self.config.data_dir, self.pack_dirs[0],
                                  approved_by=user.tg_id, via="web", allow_downgrade=bool(data.get("allow_downgrade")),
                                  trust=data.get("trust") or None,
                                  trust_publisher=str(data.get("trust_publisher") or "") or None,
                                  runtime=str(data.get("runtime") or "") or None,
                                  accept_warnings=self._accepted_warnings(data))
        except GateRefused as e:
            return _json(400, {"error": str(e), "refused": e.summary})
        except PackAdminError as e:
            return _err(400, str(e))
        env = self._start_env_build(done["name"], "升級好了") if (done.get("env") or {}).get("needed") else ""
        report = self._reload()
        status = next((i for i in report.items if i.name == done["name"]), None)
        return _json(200, {"ok": True, "name": done["name"], "upgraded": True, "from": done["from"], "to": done["to"],
                           "kind": status.kind if status else "",
                           "backup": os.path.relpath(done["backup"], os.path.dirname(self.pack_dirs[0])),
                           "status": status.status if status else "", "detail": status.detail if status else "",
                           "env": env})

    def pack_remove(self, user, data: dict) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox.packs.admin import PackAdminError, remove
        name = str(data.get("name") or "")
        if not NAME_RE.match(name) or not self.pack_dirs:
            return _err(400, "pack 名字不對。")
        self._stop_apps("reload")
        try:
            dest = remove(name, self.pack_dirs[0], data_dir=self.config.data_dir)
        except PackAdminError as e:
            return _err(400, str(e))
        self._reload()
        return _json(200, {"ok": True, "moved_to": os.path.relpath(dest, os.path.dirname(self.pack_dirs[0]))})

    def _stop_apps(self, reason: str) -> None:
        apps = getattr(self, "apps", None)
        if apps is not None:
            apps.stop_all(reason=reason)

    def _reload(self):
        from synox.packs.admin import reload
        from synox.packs import link_web
        self._stop_apps("reload")                  # 工具服務：重新載入、移除、升級之前全部關（ADR 0024）
        link_web.sync_linked_dirs(self)            # 終端機剛連好的本機服務（config.json 有、記憶體還沒有）也讀得到
        return reload(self.app, self.config, self.vault, self.pack_dirs)

    def pack_reload(self, user) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        report = self._reload()
        return _json(200, {"ok": report.ok, "packs": [{"name": i.name, "status": i.status, "detail": i.detail}
                                                       for i in report.items]})

    # ── 帳號（伺服器版） ─────────────────────────────────────────────

    def accounts(self, user) -> Resp:
        if not self.server_mode:
            return _err(404, "個人版沒有帳號管理。")
        if not self.is_admin(user):
            return _err(403, "只有擁有者和管理員能看帳號。")
        limiter = self.app.limiter
        budget = self.app.extras.get("synox_budget")
        rows = []
        for u in sorted(self.app.users.list_all(), key=lambda u: (-int(u.role), u.tg_id)):
            row = {"id": u.tg_id, "username": u.username, "role": self.role_name(u.role),
                   "owner": self.app.registry.is_owner(u), "pending": bool(u.pending_ts)}
            if limiter is not None:
                row["messages_today"] = limiter.used(u.tg_id, "messages")
                row["messages_limit"] = limiter.limit(int(u.role), "messages")
            if budget is not None and not self.app.registry.is_owner(u):
                row["ai_month_usd"] = round(budget.month_usd(u.tg_id), 4)
                row["ai_limit_usd"] = budget.limit(u.tg_id)
            rows.append(row)
        return _json(200, {"users": rows, "roles": [r.name.lower() for r in self.app.users.roles]})

    def set_role(self, user, data: dict) -> Resp:
        if not self.server_mode:
            return _err(404, "個人版沒有帳號管理。")
        if not self.is_admin(user):
            return _err(403, "只有擁有者和管理員能改角色。")
        try:
            target = int(data.get("id"))
        except (TypeError, ValueError):
            return _err(400, "id 要是數字。")
        role = str(data.get("role") or "").lower()
        if role not in [r.name.lower() for r in self.app.users.roles]:
            return _err(400, "不認得的角色。")
        # 走 SDK accounts pack 的同一個指令（同一套保護：擁有者不能被降級、管理員不能升別人當管理員…）
        collector = Collector(user.tg_id, self.app.home)
        inbound = Inbound(WEB, user.tg_id, user.tg_id, f"/user_role {target} {role}",
                          username=user.username or "web", sent_at=time.time())
        self.app.dispatcher.handle(collector, inbound)
        changed = self.app.users.get(target)
        return _json(200, {"ok": True, "message": "\n".join(collector.texts) or "（沒有回覆）",
                           "role": self.role_name(changed.role) if changed else ""})

    # ── 備份 ─────────────────────────────────────────────────────────

    def backup(self, user) -> Resp:
        denied = self._owner_only(user)
        if denied:
            return denied
        from synox import backup
        try:
            blob = backup.export_backup(self.config.data_dir, self.vault)
        except ValueError as e:
            return _err(400, str(e))
        name = backup.filename()
        return 200, BASE_HEADERS + [("Content-Type", "application/zip"),
                                    ("Content-Disposition", f"attachment; filename=\"{name}\"")], blob


    # ── 遇到問題？（web/report.py）──────────────────────────────────────

    def problem_report(self, user) -> Resp:
        """POST /api/report：擁有者拿完整的摘要（版本、AI kind、通道、工具、最近的錯誤，都遮過）；
        其他人只拿版本（伺服器版的成員看不到這台的設定與別人的事）。不連網、不寫檔。"""
        full = self.is_owner(user)
        if not full:
            text = reporting.summary(self.app, self.config, full=False)
        else:
            secrets = reporting.secret_values(self.app, self.config) + [str(self.config.owner_id or "")]
            pack_report = self.app.extras.get("synox_pack_report")
            text = reporting.summary(self.app, self.config, full=True, secrets=secrets,
                                  packs=pack_report.items if pack_report else ())
        return _json(200, {"full": full, "summary": text, "issue": reporting.issue_info()})


class Collector:
    """只收「回給這個人」的純文字（帳號頁用）；送給別人的照常走 app.home。"""

    channel_name = WEB

    def __init__(self, tg_id: int, home=None):
        self.tg_id = tg_id
        self.home = home
        self.texts: List[str] = []

    def send_message(self, chat_id, text, reply_markup=None, **kw):
        from isdtelekit.core.richtext import plain
        if chat_id == self.tg_id:
            self.texts.append(plain(text))
            return {"ok": True, "result": {"message_id": 0}}
        if self.home is None:
            return {"ok": False}
        if reply_markup is not None:
            return self.home.send_message(chat_id, text, reply_markup=reply_markup)
        return self.home.send_message(chat_id, text)

    def __getattr__(self, name):
        return lambda *a, **kw: {"ok": True}


class _Server(ThreadingHTTPServer):
    """埠一定要「獨佔」：HTTPServer 預設 allow_reuse_address=True，在 Windows 上 SO_REUSEADDR 會讓第二支程式
    綁上「已經有人在聽」的埠還回報成功（兩支都說在 8830，連線卻進了別支）——登入連結就被送到別的 SYNOX、
    認不得 token。Windows 改用 SO_EXCLUSIVEADDRUSE；其他平台的 SO_REUSEADDR 不會搶別人正在聽的埠，維持原樣。"""

    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if os.name == "nt" and exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()


class _Handler(BaseHTTPRequestHandler):
    """薄殼：讀 body（有上限）→ server.ui.handle → 寫回去。"""

    server_version = "SYNOX"
    sys_version = ""

    def _go(self, method: str) -> None:
        from synox.packs.admin import MAX_UPLOAD
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        from synox.web.uploads import MAX_FILE_BYTES
        if self.path.startswith("/api/packs/upload"):
            limit = MAX_UPLOAD + 1024
        elif re.match(r"^/api/chat/[a-z0-9]+/upload$", self.path):
            limit = MAX_FILE_BYTES + 1024          # 對話的附件（web/uploads.py）
        else:
            limit = MAX_BODY
        if length < 0 or length > limit:
            status, headers, body = _err(413, "送來的東西太大。")
        else:
            data = self.rfile.read(length) if length else b""
            status, headers, body = self.server.ui.handle(method, self.path, dict(self.headers.items()), data,
                                                          peer=str(self.client_address[0]))
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        self._go("GET")

    def do_POST(self):
        self._go("POST")

    def do_PUT(self):
        self._go("PUT")

    def log_message(self, fmt, *args):
        logging.debug("[WEB] " + fmt, *args)
