"""
python -m synox <指令>

  run       開 bot、收 Telegram（Start.bat）；Ctrl+C 或 Stop.bat 停
  console   不連 Telegram，在終端機用擁有者的身分跟 bot 講話（Console.bat）；沒有 config.json 時用示範設定
  wizard    安裝精靈（tkinter 視窗；Setup.bat 最後一步）
  doctor    健康檢查（--offline 不實際打 AI）
  stop      停掉正在跑的 bot（Stop.bat）；監工（登入時常駐）在跑就先寫停止記號，它不會再開回來
            （--for-update：Update.bat 用，連托盤一起停、等到真的結束才回來，換檔不會被鎖住；docs/adr/0070）
  autostart autostart status｜on｜off｜resume：登入 Windows 時自動開 SYNOX（工作排程器、一般權限、當掉會重開；
            on 只能本人在電腦前打字確認；docs/adr/0070）
  supervise 監工（登入時的工作排程器開它；開 run、當掉退避重開、看 data/ 的記號檔）
  service   service status｜install｜uninstall｜start｜stop：開機服務（NSSM；開機就跑、不用登入、低權限的虛擬帳號；
            跟 autostart 二選一；install／uninstall 要本人在電腦前確認＋按一次 UAC；docs/adr/0073、docs/service.md）
  tray      系統匣小圖示（選裝：deps sync --add tray）：打開網頁、啟動／停止／重新啟動
  open      在這台電腦上打開網頁介面（好記的名字；跟 web-login 一樣）
  web-login 在這台電腦上打開網頁介面：發一個擁有者的一次性登入連結並打開（Open-SYNOX.bat、桌面捷徑；沒在跑就先開）
  about     版本、授權、裝在哪裡
  selfcheck 程式檔自檢：跟發佈時簽好的檔案清單（setup/signed-files.json）比對，列出改過、少了、多出來的檔（只讀；docs/adr/0080）
  tips      隨機一則使用小提示（--all 全部）
  install   裝一個 .synoxpack：安全管線第 1–3 關（--yes 在終端機直接核准；沒有 --yes 就開網頁設定頁給你按）
            同名已經裝了＝升級：先印「改了什麼」，版本要比較新（--allow-downgrade 才能降級／重裝同版）
  packs     packs status（每個 pack 的鎖定狀態）｜packs lock --approve <name>（工程師：重跑 1、2 關、寫 packs.lock）
            ｜packs rollback <name>（_removed 裡最近一份舊版搬回、鎖改回）
            ｜packs env rebuild <name>（重建 runtime.python／node = auto 的環境，data/envs/<name>/）
  link      link <資料夾> [--yes] [--trust-publisher NAME]：連接這台電腦上的本機服務（不複製；只鎖宣告資料夾；寫入權預設關。
            ADR 0039、0067）｜unlink <名字>｜links [show|reapprove <名字>｜writer <名字> on|off｜output-alive <名字> on|off]
  filetype  filetype register｜unregister｜status：.synoxpack 的檔案關聯（圖示、點兩下＝Install-Pack.bat；HKCU，
            Setup.bat／Uninstall.bat 叫；印出動了哪些機碼）
  connect   connect <pack> [--user ID] [--clear]：把 pack 要的帳號存進保管箱（密碼用 getpass，不經聊天）
  init      文字版的安裝引導（沒有視窗也能用）：模式、Telegram、AI、工具庫位置、挑工具裝 → config.json
            （--non-interactive 全部用參數給；--dry-run 只印出來不寫；wizard/init_cli.py）
  tools     tools list [--library 資料夾]（工具庫有哪些、裝了哪些）｜tools install <名字或組合…> [--yes]
            （從工具庫找檔、對 index.json 的雜湊，再走 install 的同一條安全檢查）
            ｜tools check（問官方工具庫：裝著的工具／外觀包有沒有新版；只看，這時才連網）
            ｜tools update <名字…>|--all [--yes]（下載 → 一樣的檢查報告 → 核准才換；舊版留在 packs/_removed/）
  update    update --check（SYNOX 本體有沒有新版；正式版、測試版都列；--include-prerelease 這次也提醒測試版）｜--weekly on|off｜--channel stable|preview
            ｜--prepare [--from-zip <ZIP>]（Update.bat 用；-FromZip 先用本機的 ZIP 測更新）
  deps      deps（status：這版要的套件跟 .venv 裡的一不一樣）｜deps sync [--add 組] [--remove 組]（補裝；`synox run` 開頭也會
            自動補，失敗照常啟動。docs/adr/0047）
  sentinel  提醒哨兵（登入 Windows 時自動啟動；SYNOX 沒開時照樣跳提醒視窗、送 Telegram；開著時讓位。docs/notifications.md）
  remind-window  打開電腦提醒視窗（--demo 跳一張試看看的卡；平常由 SYNOX／哨兵自己開）
  inbox     inbox [list]｜allow <名字>｜deny <名字>：收件夾開給哪些名字（別的程式丟的紙條＝網頁 🔔 的純文字通知；ADR 0068）

`synox`（沒參數）、run、open、wizard、doctor、about 開頭會印歡迎畫面（src/synox/brand.py）；只在互動終端機印，
--quiet／SYNOX_NO_BANNER／管線就不印。
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys

from isdtelekit.host.config import ConfigError

from synox.config import CONFIG_PATH, SynoxConfig

DEMO_CONFIG = {"owner_id": 1, "llm": {"kind": "fake"}}


def _utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def cmd_run(args) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = load_for_run(args.config or None)
        channels = run_channels(config)
    except ConfigError as e:
        print(f"❌ {e}")
        return 2
    from synox import selfcheck                 # 程式檔自檢（ADR 0080）：在載入工具、AI、網頁之前；紅燈＝不開
    stop, integrity = selfcheck.gate_at_start(config.data_dir)
    if stop is not None:
        return stop
    from synox import service as svc
    why = svc.run_guard(os.path.abspath(getattr(config, "root", "") or "."), config.data_dir)
    if why:                                   # 開機服務在跑、或別的帳號的 SYNOX 拿著 host.lock：不開第二支（ADR 0073）
        print(f"❌ {why}")
        return 2
    _deps_at_start(config)
    _console_title()
    from synox.app import build
    app = build(config, config_path=os.path.abspath(args.config or CONFIG_PATH))
    app.on_start.append(lambda a: selfcheck.announce(a, config.data_dir, integrity))   # 黃燈：說一次
    if config.discord_enabled and "discord" not in app.extras:
        print(f"⚠️ Discord 沒有開成：{app.extras.get('discord_error', '原因看 log')}")
        if not channels:
            return 2
    elif app.extras.get("discord_errors"):
        for name, err in app.extras["discord_errors"].items():
            print(f"⚠️ Discord bot {name} 沒有開：{err}")
    print("✅ SYNOX 開始收訊息了。這個視窗可以縮小，但不要關；要停就按 Ctrl+C 或雙擊 Stop.bat。")
    web_only = not config.has_token and not config.discord_enabled
    failed = []
    if config.web.get("enabled", True):
        print(f"🌐 網頁介面：http://127.0.0.1:{config.web.get('port')}/ （登入連結：在聊天裡打 /web，"
              f"或雙擊 SYNOX 資料夾裡的 Open-SYNOX.bat）")
        if web_only:                          # 沒接聊天軟體時網頁就是主要介面：開不起來就停；開起來就幫忙打開
            app.on_start.append(lambda _app: _web_only_started(_app, config, failed, open_browser=_wants_browser(args)))
    app.run(channels)
    return 2 if failed else 0


def _console_title() -> None:
    """監工開的、看得到的 SYNOX 視窗（沒裝托盤時，docs/adr/0070）標題叫 SYNOX，跟 Start.bat 開的一樣好認。"""
    if os.name != "nt" or os.environ.get("SYNOX_LAUNCHER") != "supervisor":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW("SYNOX")
    except Exception:                                    # noqa: BLE001 — 沒有主控台（有托盤時）就算了
        pass


def _deps_at_start(config, sync=None) -> None:
    """換了版本之後，這版要的套件（pyproject.toml 的相依＋使用者選過的選裝組，例如 llm、llop）跟 .venv 裡裝著的不一樣
    → 自動補裝（docs/adr/0047 §2；只有用 SYNOX 自己的 .venv 跑時才裝）。**失敗也照常啟動**：印一句哪個沒補到、怎麼補。
    在開 bot 之前做：還沒 import 那些套件，補完這一次就用得到。"""
    try:
        from synox.update import deps
        (sync or deps.sync)(getattr(config, "root", "."), config.data_dir)
    except Exception:                                    # 什麼都不能讓 SYNOX 起不來
        logging.exception("[DEPS] dependency check at start failed")


def cmd_deps(args, *, sync=None, status=None) -> int:
    """synox deps [status]｜synox deps sync [--add 組] [--remove 組]（docs/adr/0047 §2）。
    結束碼：status 0＝都對、10＝有要補的；sync 0＝補好了（或本來就對）、1＝還有沒補到的。"""
    from synox.config import ROOT
    from synox.update import deps
    from synox.wizard import logic
    path = args.config or CONFIG_PATH
    root = os.path.dirname(os.path.abspath(path)) if args.config else ROOT
    raw = logic.read_existing(path) or {}
    data_dir = str(raw.get("data_dir") or "data")
    data_dir = data_dir if os.path.isabs(data_dir) else os.path.join(root, data_dir)
    if args.deps_action == "sync":
        if args.add or args.remove:
            now = deps.set_extras(data_dir, add=args.add or (), remove=args.remove or ())
            print("記住的選裝組：" + ("、".join(now) if now else "（沒有）"))
        result = (sync or deps.sync)(root, data_dir, force=True)
        if result.get("ok"):
            print("✅ 套件跟這版要的一樣。" if not result.get("fixed") else
                  "✅ 補好了。正在跑的 SYNOX 要重新啟動才會用新的套件。")
            return 0
        return 1
    st = (status or deps.status)(root, data_dir)
    print("選裝組：" + ("、".join(st.get("extras") or []) or "（沒有）")
          + ("（這版有：" + "、".join(st["available"]) + "）" if st.get("available") else ""))
    if st.get("ok"):
        print("✅ 套件跟這版要的一樣。")
        return 0
    for item in st.get("todo") or []:
        print(f"⚠️ {item['name']}：要 {item['need']}，現在是 {item['have'] or '沒有裝'}")
    print("要補：synox deps sync（或重新啟動 SYNOX，啟動時會自動補）。")
    return 10


def load_for_run(path=None) -> SynoxConfig:
    """啟動用：config.json 的 Telegram token 還是明文就先搬進保管箱（synox/telegram_token.py；搬不成＝config 不動、
    log 一句警告），再讀設定（bot_token 是參照就解開；解不開＝當沒填，印原因）。"""
    from synox import telegram_token
    from synox.datastore import core as data_core
    path = path or CONFIG_PATH
    # 資料版本（ADR 0044）：config.json 先升到目前的格式（讀設定之前），讀完設定再升 data/ 裡登記的檔。
    # 任何一份升級失敗＝已還原、原資料沒動，SYNOX 不開（不能用半升級的資料跑）；較新版本寫的＝只提醒、那份不寫
    results = [data_core.upgrade_config(path)] if os.path.exists(path) else []
    _data_upgrade_stop(results)
    telegram_token.migrate(path)
    config = SynoxConfig.load(path, require_token=False)
    results = data_core.upgrade_data_dir(config.data_dir)
    _data_upgrade_stop(results)
    if config.token_problem:
        print(f"⚠️ Telegram 這次不開：{config.token_problem}")
    return config


def _data_upgrade_stop(results) -> None:
    """印升級結果；有失敗的丟 ConfigError（cmd_run 印 ❌ 停下）。"""
    from synox.datastore import core as data_core
    for r in results:
        if r.action == "upgraded":
            print(f"🔁 {r.line()}")
            logging.info("[DATA] %s upgraded %s -> %s (backup %s)", r.kind, r.before, r.after, r.backup)
        elif r.action == "too_new":
            print(f"⚠️ {r.message}")
    bad = data_core.failed(results)
    if bad:
        raise ConfigError("資料升級沒有成功，SYNOX 先不開（資料已經還原、沒有被改）：" + "；".join(r.message for r in bad))


def _wants_browser(args) -> bool:
    """開機自動啟動（Start.bat --no-browser → SYNOX_NO_BROWSER=1）不要每次登入都跳出瀏覽器。"""
    return not getattr(args, "no_browser", False) and os.environ.get("SYNOX_NO_BROWSER", "") not in ("1", "true")


def _web_only_started(app, config, failed: list, open_browser: bool = True) -> None:
    """on_start（排在網頁介面的 start 後面）：只跑網頁卻開不起來（埠被占用…）→ 印原因並停下（不要留一支什麼都收不到的
    程式、也不要把登入連結送到占著那個埠的別支程式）；開起來了 → 用預設瀏覽器打開擁有者的一次性登入連結。"""
    ui = app.extras.get("synox_web")
    if ui is None or not ui.running:
        failed.append(True)
        print(f"❌ {getattr(ui, 'error', '') or '網頁介面沒有開起來'}")
        print("   還沒接 Telegram／Discord 時網頁介面就是 SYNOX 的主畫面，所以先停下來。"
              "（多半是另一個資料夾的 SYNOX 已經開著、占著同一個埠：雙擊**這個**資料夾的 Open-SYNOX.bat，"
              "它會說出是哪一份、問你要不要關掉它改開這一份；或改 config.json 的 web.port。）")
        app.stop()
        return
    if open_browser:
        _open_web_login(config, ui)


def _open_web_login(config, ui=None) -> None:
    """發一個擁有者的一次性登入連結並用預設瀏覽器打開（失敗只印提示，不影響主程式）。"""
    import threading
    import webbrowser
    try:
        if ui is not None:
            link = ui.login_link(config.owner_id)
        else:
            from synox.web import issue_owner_link
            link = issue_owner_link(config)
    except Exception as e:
        print(f"（沒能自動打開網頁：{e}）")
        return
    threading.Thread(target=webbrowser.open, args=(link,), daemon=True, name="OpenBrowser").start()


def run_channels(config) -> tuple:
    """要開哪些「SDK 自己管」的通道：有 Telegram token 就 telegram；Discord 由 synox.discord 在 on_start 自己登記。
    兩個都沒有：網頁介面開著就只跑網頁（本機 App，之後再接 Telegram／Discord）；網頁也關掉 → ConfigError（給人看的訊息）。"""
    if config.has_token:
        return ("telegram",)
    if config.discord_enabled or config.web.get("enabled", True):
        return ()
    raise ConfigError("config.json 的 bot_token 還不是真的 Telegram token，也沒有開 Discord（channels.discord），"
                      "網頁介面（web.enabled）也關著：至少要開一個；只想在終端機試的話用 Console.bat。")


def cmd_console(args) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    path = args.config or CONFIG_PATH
    if os.path.exists(path):
        try:
            config = SynoxConfig.load(path, require_token=False)
        except ConfigError as e:
            print(f"❌ {e}")
            return 2
    else:
        print("（沒有 config.json：用示範設定，AI 是不連網的假 AI）")
        config = SynoxConfig.from_dict(DEMO_CONFIG, require_token=False)
    if args.llm:
        config.llm = {**config.llm, "kind": args.llm}
    from isdtelekit.core.jsonstore import load_json
    from synox.app import build
    app = build(config)
    held = load_json(config.path("host.lock"), {})
    if isinstance(held, dict) and held.get("pid"):
        print(f"⚠️ data/host.lock 記著另一支 bot（pid {held.get('pid')}）；如果它還開著，兩邊會同時改同一份資料。")
    app.run_console(args.as_user)
    return 0


def cmd_wizard(args) -> int:
    from synox.wizard import pages
    lang = getattr(args, "lang", None) or os.environ.get("SYNOX_LANG") or None   # Setup.bat 問過的語言
    rc = pages.main(config_path=args.config or CONFIG_PATH, lang=lang)
    if rc == 1 and sys.stdin is not None and sys.stdin.isatty():     # 開不了視窗（沒有 tkinter）：有終端機就改文字版
        print("→ 改用文字版的安裝引導（python -m synox init）")
        return cmd_init(argparse.Namespace(config=args.config))
    return rc


def cmd_init(args) -> int:
    from synox.wizard import init_cli
    return init_cli.run(args, config_path=args.config or CONFIG_PATH)


def _library_of(args):
    """tools 指令用：--library 或 config.json 的 packs.library（沒寫＝SYNOX 資料夾旁的 tools/）→ Library；不行就印原因回 None。"""
    from synox.wizard import tools as library
    config = _config_quiet(args.config)
    root = config.root if config is not None else os.path.dirname(os.path.abspath(args.config or CONFIG_PATH))
    if args.library:
        folder = library.resolve(args.library, root)
    else:
        from synox.packs.library import library_location
        folder = library_location(config) if config is not None else library.default_location(root)
    if not folder:
        print("❌ 不知道工具庫在哪裡：加 --library <tools 資料夾>，或 config.json 寫 packs.library"
              "（發佈的 zip／安裝程式旁邊附的 tools 資料夾就是）。")
        return None
    try:
        return library.read(folder)
    except library.LibraryError as e:
        print(f"❌ {e}")
        return None


def cmd_tools(args, *, is_up=None, open_url=None, jobs=None, opener=None) -> int:
    from synox.packs.loader import PACK_DIRS
    is_up = is_up or web_is_up
    if args.tools_cmd in ("check", "update"):
        return _tools_online(args, is_up=is_up, open_url=open_url, jobs=jobs, opener=opener)
    from synox.wizard import tools as library
    lib = _library_of(args)
    if lib is None:
        return 2
    have = library.installed_names(PACK_DIRS[0])
    if args.tools_cmd != "install":
        for line in library.list_lines(lib, have):
            print(line)
        print("裝：python -m synox tools install <名字或組合代號…>（看完報告再核准；不會自動全裝）")
        return 0
    if getattr(args, "all", False):          # 安裝程式自訂頁的「全部官方工具都裝（不建議）」；T2 照樣要發行者名字
        chosen, unknown = list(lib.entries), []
    else:
        chosen, unknown = library.pick(lib, args.names)
    if unknown or not chosen:
        print(f"❌ 工具庫裡沒有：{'、'.join(unknown) or '（沒給名字）'}（有：{'、'.join(e.name for e in lib.entries)}）")
        return 2
    worst = 0
    for entry in chosen:
        try:
            path = library.file_of(lib, entry)
        except library.LibraryError as e:
            print(f"❌ {e}")
            worst = 2
            continue
        ns = argparse.Namespace(file=path, yes=args.yes, config=args.config, packs_dir="", trust=None,
                                trust_publisher=args.trust_publisher, runtime=None, allow_downgrade=False,
                                accept_warning=getattr(args, "accept_warning", None))
        worst = max(worst, cmd_install(ns, is_up=is_up, open_url=open_url, jobs=jobs))
    return worst


def _update_label(u: dict) -> str:
    kind = "外觀包" if u.get("kind") == "theme" else "工具"
    title = f"（{kind}：{u['title']}）" if u.get("title") and u["title"] != u["name"] else f"（{kind}）"
    return f"{u['name']}{title} {u['installed']} → {u['version']}"


def _tools_online(args, *, is_up, open_url=None, jobs=None, opener=None, packs_dir: str = "") -> int:
    """`synox tools check`／`synox tools update`：官方工具庫（跟網頁「載入工具清單」同一份、同一個寫死的網址）。
    只有這時才連網。update 每一個都走跟 install 一樣的路：下載（大小、sha256 對清單）→ 第 1、2 關 → 報告 →
    --yes 在這裡核准／網頁按確認 → 第 3 關。從來不跳過報告，也不自己裝。
    結束碼：check 0＝都是最新、10＝有新版、1＝查不到；update 0＝好了（或交給網頁）、1＝還沒核准、2＝有的失敗。"""
    from synox.packs import admin, catalog
    from synox.packs.loader import PACK_DIRS
    from synox.update import check as upd
    packs_dir = packs_dir or getattr(args, "packs_dir", "") or PACK_DIRS[0]
    installed = upd.installed_pack_versions(packs_dir)
    print("問官方工具庫有沒有新版（只看，不會自己下載或安裝）…" if args.tools_cmd == "check"
          else "問官方工具庫有沒有新版（每一個都會先給你看檢查報告，你核准了才換）…")
    try:
        lib = catalog.fetch_library(opener=opener)
    except catalog.CatalogError as e:
        print(f"❌ {e}")
        print(f"   發佈頁：{catalog.RELEASES_PAGE}")
        return 1
    ups = catalog.updates(lib, installed)
    if args.tools_cmd == "check":
        if not installed:
            print(f"還沒有裝任何工具（工具庫 v{lib.version}）。要裝：網頁「設定 → 🧩 功能與安裝」，或 synox tools install。")
            return 0
        if not ups:
            print(f"✅ 裝著的 {len(installed)} 個工具都是最新版（工具庫 v{lib.version}）。")
            return 0
        print(f"有 {len(ups)} 個工具可以更新（工具庫 v{lib.version}）：")
        for u in ups:
            print(f"  • {_update_label(u)}")
        print("更新：python -m synox tools update <名字…>　或　python -m synox tools update --all")
        print("（每一個都一樣先下載、檢查、給你看報告；你核准了才換，舊版留在 packs/_removed/，可以 packs rollback 退回）")
        return 10
    by_name = {t.name: t for t in lib.tools}
    newer = {u["name"]: u for u in ups}
    worst = 0
    if getattr(args, "all", False):
        chosen = [newer[n] for n in sorted(newer)]
        if not chosen:
            print(f"✅ 裝著的工具都是最新版（工具庫 v{lib.version}），沒有要更新的。")
            return 0
    else:
        if not args.names:
            print("❌ 要給工具的名字（python -m synox tools update money notes），或 --all 全部更新。"
                  "先看哪些有新版：python -m synox tools check")
            return 2
        chosen = []
        for name in dict.fromkeys(args.names):
            if name in newer:
                chosen.append(newer[name])
            elif name not in installed:
                print(f"❌ 沒有裝 {name}：更新只換裝著的工具（要裝新的：網頁「功能與安裝」或 synox tools install）。")
                worst = 2
            elif name not in by_name:
                print(f"❌ 官方工具庫裡沒有 {name}（可能是別人做的工具：照它原本的方法更新）。")
                worst = 2
            else:
                print(f"✅ {name} 已經是最新版（{installed[name]}）。")
        if not chosen:
            return worst
    config = _config_quiet(args.config)
    data_dir = _data_dir(config)
    opened = []

    def open_once(url):                         # 好幾個要在網頁確認時只開一次（其他的在「等你核准」）
        if not opened:
            opened.append(url)
            (open_url or _open_browser)(url)

    for i, u in enumerate(chosen, 1):
        tool = by_name[u["name"]]
        print(f"\n── {i}/{len(chosen)}：{_update_label(u)}")
        try:
            token, summary = catalog.stage_tool(tool, data_dir, opener=opener)      # 下載＋第 1、2 關，不裝
        except catalog.CatalogError as e:
            print(f"❌ {e}")
            worst = 2
            continue
        except admin.GateRefused as e:
            if e.summary:
                print(admin.format_summary(e.summary))
            print(f"❌ {e}")
            worst = 2
            continue
        except admin.PackAdminError as e:
            print(f"❌ {e}")
            worst = 2
            continue
        ns = argparse.Namespace(yes=args.yes, config=args.config, packs_dir=packs_dir, trust=None,
                                trust_publisher=getattr(args, "trust_publisher", None), runtime=None,
                                allow_downgrade=False, accept_warning=getattr(args, "accept_warning", None))
        if opened and not args.yes:
            print("（網頁已經開著了：這一個也在「等你核准」裡，一個一個看完按確認）")
        rc = _review_staged(token, summary, ns, config, data_dir, is_up=is_up, open_url=open_once, jobs=jobs,
                            retry="python -m synox tools update " + tool.name + " --yes{extra}")
        worst = max(worst, rc)
    return worst


def cmd_doctor(args) -> int:
    from synox import doctor
    return doctor.run(offline=args.offline, config_path=args.config or "")


def cmd_workers(args) -> int:
    """`workers`：有名字的工作者（agent/workers_cli.py；docs/adr/0069）。核准只在這台電腦的終端機、要親手打名字。"""
    from synox.agent import workers_cli
    return workers_cli.run(_data_dir(_config_quiet(args.config)), args.workers_cmd, args.name or "")


def cmd_data(args, *, running=None) -> int:
    """`data status`：每份資料的版本、要不要升級（只看）；`data upgrade [--dry-run]`：現在就升（SYNOX 開著時不跑：
    開著的那支手上是舊的資料；平常不用跑，SYNOX 啟動、工具載入時會自己升）。ADR 0044、docs/data-migrations.md。"""
    import json as _json

    from synox.datastore import report as data_report
    path = args.config or CONFIG_PATH
    try:
        config = SynoxConfig.load(path, require_token=False) if os.path.exists(path) else \
            SynoxConfig.from_dict(DEMO_CONFIG, require_token=False)
    except ConfigError as e:
        print(f"❌ {e}")
        return 2
    vault = None
    if os.path.exists(os.path.join(config.data_dir, ".synox.key")):
        try:
            from synox.vault import open_vault
            vault = open_vault(config)
        except Exception as e:                  # 打不開就只看得到不用保管箱的資料
            print(f"⚠️ 保管箱打不開（{e}）：用保管箱的工具資料這次看不到")
    upgrade = args.data_cmd == "upgrade"
    really = upgrade and not args.dry_run
    if really and (running or _synox_running)(config):
        print("❌ SYNOX 正在跑：先停掉（Stop.bat），或直接重開 SYNOX（啟動時會自己升級）。")
        return 2
    collected = data_report.collect(path if os.path.exists(path) else None, config, vault,
                                    upgrade=upgrade, dry_run=not really)
    if args.json:
        print(_json.dumps(data_report.to_dict(collected), ensure_ascii=False, indent=2))
    else:
        print("🗂️ 資料版本" + ("（已升級）" if really else "（只看，沒有改任何檔）"))
        for line in data_report.lines(collected):
            print(line)
    return 1 if data_report.problems(collected) else 0


def cmd_stop(args, *, request=None, service_control=None) -> int:
    from isdtelekit.core.jsonstore import load_json
    from synox import supervise
    from synox.config import ROOT
    try:
        config = SynoxConfig.load(args.config, require_token=False)
        lock = config.path("host.lock")
        data_dir = config.data_dir
        root = os.path.abspath(getattr(config, "root", "") or ROOT)
    except ConfigError:
        data_dir = os.path.join(ROOT, "data")
        lock = os.path.join(data_dir, "host.lock")
        root = ROOT
    for_update = bool(getattr(args, "for_update", False))
    stopped = _stop_service(root, data_dir, for_update, control=service_control)      # 開機服務在跑：請 SCM 停（ADR 0073）
    if stopped is not None:
        return stopped
    if for_update or supervise.supervisor_pid(data_dir):
        # 監工（登入時常駐，docs/adr/0070）在跑、或要換檔：先寫記號再停，監工才不會把它開回來
        for line in (request or supervise.request_stop)(data_dir, by="update" if for_update else "stop",
                                                        for_update=for_update):
            print(line)
        return 0
    held = load_json(lock, {})
    pid = held.get("pid") if isinstance(held, dict) else None
    if not pid:
        print("SYNOX 沒有在跑。")
        return 0
    from isdtelekit.host.lock import _alive
    if not _alive(int(pid), held.get("created")):
        print("SYNOX 沒有在跑（留下的鎖檔是舊的，已清掉）。")
        os.remove(lock)
        return 0
    _kill_tree(int(pid))
    try:
        os.remove(lock)
    except OSError:
        pass
    print(f"🛑 SYNOX 停了（pid {pid}）。")
    return 0


def _stop_service(root: str, data_dir: str, for_update: bool, *, control=None) -> "int | None":
    """這一份的開機服務在跑（而且我不是服務自己）→ 請 SCM 停（裝的時候給了本人停止權）。回結束碼；不是服務模式＝None。"""
    from synox import service as svc
    from synox import supervise
    if svc.is_service_process() or svc.service_state(root, control) not in svc.RUNNING_STATES:
        return None
    if for_update:
        supervise.write_mark(data_dir, supervise.UPDATE_MARK, "update")
    try:
        for line in svc.stop(root, control):
            print(line)
        if not svc.wait_stopped(root, control):
            print("⚠️ 開機服務還沒停好（Windows 還在停它）；等一下再看 synox service status。")
            return 2
    except svc.ControlError as e:
        print(f"❌ 停不掉開機服務（Windows 說：{e}）。可以打開「服務」（services.msc）停掉「{svc.service_name(root)}」。")
        return 2
    if for_update:                                       # 托盤也要讓位（放掉 .venv 的檔案鎖）
        for line in supervise.request_stop(data_dir, by="update", for_update=True):
            if line != "SYNOX 沒有在跑。":
                print(line)
    return 0


def cmd_restart(args, *, alive=None, kill=None, is_up=None, running=None, start=None, sleep=None,
                clock=None) -> int:
    """網頁的「🔄 重新啟動 SYNOX」開的小幫手（synox/web/restart.py；不是給人直接打的）：
    等 --after-pid 那支 SYNOX 自己結束（太久就跟 `synox stop` 一樣 taskkill），等網頁的埠放掉、確認沒有別支 SYNOX
    拿著 host.lock，才跟 Open-SYNOX.bat 一樣背景開 Start.bat。任何一步不對就停下來、不開：寧可沒開，也不要兩支。"""
    import time as _time
    from isdtelekit.core.jsonstore import load_json
    from isdtelekit.host.lock import _alive
    from synox.web import restart as restart_mod
    alive = alive or _alive
    is_up = is_up or web_is_up
    running = running or _synox_running
    start = start or _start_synox_quietly
    sleep = sleep or _time.sleep
    clock = clock or _time.monotonic
    pid = int(args.after_pid)
    created = args.created
    try:
        created = int(created) if created not in (None, "") else None    # 鎖檔記的建立時間（pid 被重用時分得出來）
    except ValueError:
        created = None
    try:
        config = SynoxConfig.load(args.config or None, require_token=False)
    except ConfigError as e:
        print(f"❌ {e}")
        return 2
    port = int((config.web or {}).get("port") or 0) if (config.web or {}).get("enabled", True) else 0

    def wait(cond, seconds: float) -> bool:
        end = clock() + seconds
        while clock() < end:
            if cond():
                return True
            sleep(0.5)
        return cond()

    print(f"🔄 等 SYNOX（pid {pid}）結束…")
    if not wait(lambda: not alive(pid, created), restart_mod.STOP_WAIT):
        print("   等太久了：直接停掉它（跟 Stop.bat 一樣）。")
        (kill or _kill_tree)(pid)
        if not wait(lambda: not alive(pid, created), 10):
            print("❌ 停不掉舊的那一支，沒有重新開（不要同時開兩支）。請手動：先雙擊 Stop.bat，再雙擊桌面的 SYNOX 捷徑。")
            return 1
        lock = config.path("host.lock")
        held = load_json(lock, {})
        if isinstance(held, dict) and held.get("pid") == pid:
            try:
                os.remove(lock)
            except OSError:
                pass
    if port and not wait(lambda: not is_up(port), 15):
        print(f"❌ 網頁的埠 {port} 還被占著，沒有重新開。請手動：先雙擊 Stop.bat，再雙擊桌面的 SYNOX 捷徑。")
        return 1
    if running(config):
        print("SYNOX 已經開著了（別的地方開的），不再開第二支。")
        return 0
    root = os.path.abspath(getattr(config, "root", "") or os.path.dirname(os.path.abspath(args.config or CONFIG_PATH)))
    if not os.path.isfile(os.path.join(root, "Start.bat")):
        print(f"❌ 找不到 Start.bat（{root}），沒有重新開。請雙擊桌面的 SYNOX 捷徑。")
        return 1
    start(root)
    print("✅ 已經重新開了 SYNOX（Start.bat）。")
    return 0


def _kill_tree(pid: int) -> None:
    """跟 cmd_stop 一樣的停法（Windows：taskkill /T /F，連它開的子行程一起）。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:  # pragma: no cover
        os.kill(int(pid), 15)


def _config_quiet(path: str):
    """install／packs 用：有 config.json 就讀（不要 token），沒有就 None（用預設的 data/）。"""
    path = path or CONFIG_PATH
    try:
        return SynoxConfig.load(path, require_token=False) if os.path.exists(path) else None
    except ConfigError:
        return None


def _data_dir(config) -> str:
    from synox.config import ROOT
    return config.data_dir if config is not None else os.path.join(ROOT, "data")


def web_is_up(port: int) -> bool:
    """本機的 SYNOX 網頁介面有沒有在聽（只「連」127.0.0.1，不開埠）。"""
    import socket
    if not port:
        return False
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
            return True
    except OSError:
        return False


def _open_browser(url: str) -> None:
    import webbrowser
    webbrowser.open(url)


def _synox_running(config) -> bool:
    """這個 SYNOX 資料夾（data/host.lock）有沒有一支 bot 在跑。"""
    from isdtelekit.core.jsonstore import load_json
    from isdtelekit.host.lock import _alive
    held = load_json(config.path("host.lock"), {})
    pid = held.get("pid") if isinstance(held, dict) else None
    if bool(pid) and _alive(int(pid), held.get("created")):
        return True
    from synox import service as svc                     # 開機服務（別的帳號）在跑：isdtelekit 的 _alive 看不到它（ADR 0073）
    return svc.running(os.path.abspath(getattr(config, "root", "") or "."), config.data_dir)


def _start_synox_quietly(root: str) -> None:
    """背景開 Start.bat（它自己會開一個最小化的 SYNOX 視窗）；SYNOX_NO_BROWSER：連結由 web-login 自己開。"""
    from synox import service as svc
    if svc.service_state(root) is not None:              # 裝成開機服務了：請 Windows 開服務，不另外開一支（ADR 0073）
        try:
            svc.start(root)
            return
        except svc.ControlError:
            logging.warning("[SERVICE] cannot start the service; falling back to Start.bat", exc_info=True)
            return
    env = dict(os.environ, SYNOX_NO_BROWSER="1")
    subprocess.Popen(["cmd", "/c", os.path.join(root, "Start.bat")], cwd=root, env=env,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _ask_yes(question: str) -> bool:
    """問一次，直接按 Enter＝好。沒有人在看（輸入被導向、pythonw）＝不要。"""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return False
        return input(question).strip().lower() in ("", "y", "yes", "好", "是")
    except (EOFError, OSError):
        return False


def _free_port_for_us(config, port: int, *, holder=None, ask=None, stop=None, wait_free=None) -> bool:
    """埠上是**別的**資料夾的 SYNOX（或別的程式）：說清楚是誰；認得出是另一份 SYNOX（holder 給了 root）才問一次要不要關掉它。
    關掉了回 True。認不出是誰的程式**一律不關**（可能是使用者自己的服務）：只說 pid 與怎麼辦（改 web.port 或自己關）。
    這就是「桌面一份、下載又一份」時登入連結打不開的原因：連結寫在這一份，回答的是另一份。"""
    from synox import instances
    from synox.config import ROOT
    here = os.path.abspath(getattr(config, "root", "") or ROOT)
    who = (holder or instances.holder)(port, here)
    ask = ask or _ask_yes
    stop = stop or instances.stop_pid
    wait_free = wait_free or instances.wait_port_free
    where = who.get("root") or ""
    print(f"⚠️ 網頁的埠 {port} 被另一個程式占著" + (f"：另一份 SYNOX（{where}）。" if where else
                                                     (f"（pid {who['pid']}）。" if who.get("pid") else "。")))
    print(f"   這一份 SYNOX 在 {here}；它的登入連結送到那邊一定打不開（那邊不認得），所以先不開瀏覽器。")
    if not where:                              # 不是認得出來的 SYNOX：不問、不關（可能是使用者自己的程式）
        print("   SYNOX 認不出那是什麼程式，所以不會幫你關。請自己關掉它"
              + (f"（工作管理員裡 PID {who['pid']} 的那一個）" if who.get("pid") else "")
              + f"，或把 config.json 的 web.port 改成別的號碼（例如 {port + 1}），再點一次這個捷徑。")
        return False
    if not who.get("pid"):
        print("   請先關掉那一個（它的 SYNOX 視窗，或在那個資料夾點兩下 Stop.bat），再點一次這個捷徑。")
        return False
    if not ask("   要關掉那一個、改開這一個嗎？直接按 Enter＝好；輸入 N 再按 Enter＝不要："):
        print("   沒有動。要用那一份的話，請點那個資料夾裡的 Open-SYNOX.bat。")
        return False
    stop(int(who["pid"]))
    if not wait_free(port):
        print(f"❌ 關不掉 pid {who['pid']}（埠 {port} 還是被占著）。重新開機之後再試。")
        return False
    print("✅ 已經關掉那一個。")
    if where:
        print(f"   提醒：{where} 是另一份 SYNOX（它的設定和資料不會搬過來）。用不到的話可以刪掉那個資料夾，"
              "免得開機時兩份互搶；之後下載新版，請在原本那份的資料夾點 Update.bat，或照 Setup.bat 的提示更新原本那一份。")
    return True


def cmd_web_login(args, *, is_up=web_is_up, running=_synox_running, start=_start_synox_quietly,
                  open_url=None, sleep=None, state=None, free_port=None) -> int:
    """Open-SYNOX.bat／桌面捷徑：在「這台電腦上」拿一個擁有者的一次性登入連結並打開（沒在跑就先開 SYNOX）。
    不經網頁、不經聊天：能跑這個指令的人本來就讀得到 data/（＝這台的擁有者），網頁的登入規則一條都沒有放寬。
    連結只送給**這個資料夾**的 SYNOX：埠上是別的 SYNOX（state＝other，synox/instances.py）就先說清楚、問要不要關掉它。"""
    import time
    from synox import instances
    sleep = sleep or time.sleep
    open_url = open_url or _open_browser
    path = args.config or CONFIG_PATH
    try:
        config = SynoxConfig.load(path, require_token=False)
    except ConfigError as e:
        print(f"❌ {e}")
        return 2
    if not config.web.get("enabled", True):
        print("❌ 網頁介面沒有開（config.json 的 web.enabled 是 false）。")
        return 2
    port = int(config.web.get("port") or 8830)
    state = state or (lambda: instances.port_state(config.data_dir, port))
    free_port = free_port or (lambda: _free_port_for_us(config, port))
    if state() == "other":
        if not free_port():
            return 2
        if running(config):
            # 這一份其實開著，只是開的時候埠被占了（網頁沒開起來）：重開它，網頁才會開
            print("重開這一份 SYNOX（剛才它的網頁開不起來）…")
            cmd_stop(argparse.Namespace(config=path))
    wait = 10
    if not running(config):
        if os.path.abspath(path) != os.path.abspath(CONFIG_PATH):
            print("SYNOX 沒有在跑：先用 python -m synox --config … run 開起來，再跑一次這個指令。")
            return 2
        print("SYNOX 還沒開：幫你開起來（會有一個縮小的 SYNOX 視窗）…")
        from synox.config import ROOT
        start(ROOT)
        wait = 60
    seen = "free"
    for _ in range(wait * 2):
        if running(config) and is_up(port):
            seen = state()
            if seen != "other":
                break
        sleep(0.5)
    else:
        if seen == "other":
            print(f"❌ 埠 {port} 上回答的不是這一份 SYNOX（{os.path.dirname(os.path.abspath(path))}）。"
                  "再點一次這個捷徑，照提示關掉另一份。")
        else:
            print(f"❌ 等不到網頁介面（127.0.0.1:{port}）。看一下 SYNOX 視窗裡的訊息（例如埠被占用），"
                  "或雙擊 Start.bat 看錯誤。")
        return 2
    from synox.web import issue_owner_link
    link = issue_owner_link(config)
    print("🌐 打開網頁介面（一次性登入連結，按頁面上的「登入」；不要轉給別人）：")
    print(link)
    open_url(link)
    return 0


def cmd_install_here(args) -> int:
    """Setup.bat、Update.bat 換好檔之後叫（不是給人直接打的，打了也無害）：這一份就是這台電腦現在用的 SYNOX。
    清掉舊版留下、新版沒有的程式檔；桌面捷徑、開機自動啟動、.synoxpack 指著別的 SYNOX 資料夾的改指這一份；
    登記在使用者資料夾（下次 Setup.bat 認得出「這台已經有 SYNOX」）。說明在 synox/instances.py。"""
    from synox import instances
    from synox.config import ROOT
    config = _config_quiet(args.config or CONFIG_PATH)
    root = os.path.abspath(getattr(config, "root", "") or ROOT) if config is not None else ROOT
    for line in instances.install_here(root, _data_dir(config)):
        print(f"[SYNOX] {line}")
    from synox import service as svc                     # 一台一份（ADR 0062）：別份的開機服務刪不了（要 UAC），至少說出來
    others = svc.foreign_services(root)
    if others:
        print("[SYNOX] ⚠️ " + svc.TEXT["foreign"].format(names="、".join(others)))
    return 0


def _root_and_data(args):
    from synox.config import ROOT
    config = _config_quiet(args.config or CONFIG_PATH)
    root = os.path.abspath(getattr(config, "root", "") or ROOT) if config is not None else ROOT
    return config, root, _data_dir(config)


def cmd_autostart(args, *, scheduler=None, ident=None, acl_api=None, interactive=None, confirm=None) -> int:
    """`synox autostart status|on|off|resume`（synox/autostart.py；docs/adr/0070）。"""
    from synox import autostart, osident, supervise
    config, root, data_dir = _root_and_data(args)
    action = args.autostart_action
    if action == "resume":
        return autostart.resume(root, data_dir, scheduler=scheduler)
    if action == "off":
        try:
            for line in autostart.disable(root, scheduler=scheduler):
                print(line)
        except autostart.SchedulerError as e:
            print(f"❌ 關不掉（工作排程器說：{e}）。可以自己打開「工作排程器」刪掉「{autostart.task_name(root)}」。")
            return 2
        return 0
    if action == "on":
        try:
            lines = autostart.enable(root, data_dir, scheduler=scheduler, ident=ident, acl_api=acl_api,
                                     interactive=interactive, confirm=confirm)
        except autostart.Refused as e:
            print(f"❌ 沒有開：{e}")
            return 2
        except autostart.SchedulerError as e:
            print(f"❌ 工作排程器沒有建好（{e}）。")
            return 2
        if not lines:
            print("沒有動。")
            return 1
        for line in lines:
            print(line)
        if not supervise.tray_available():
            print("（托盤小圖示是選裝的：要的話執行 .venv\\Scripts\\python.exe -m synox deps sync --add tray）")
        print("下次登入 Windows 就會生效；現在要開可以登出再登入，或雙擊桌面的 SYNOX 捷徑。")
        return 0
    st = autostart.status(root, scheduler)
    sup = supervise.status(data_dir)
    me = ident if ident is not None else osident.probe()
    print("🔁 登入時自動啟動（常駐）")
    if not st["supported"]:
        print("  這台不是 Windows：目前不支援。")
        return 0
    if st["error"]:
        print(f"  ⚠️ 讀不到工作排程器：{st['error']}")
    print("  工作排程器：" + ("✅ 開著（" + str(st["name"]) + "）" if st["registered"] and st["here"] else
                          "⚠️ 有同名的工作，但指著別的地方" if st["registered"] else "沒有設（synox autostart on 開）"))
    for name, folder in st["others"]:
        print(f"  ⚠️ 這台還有別份 SYNOX 的登入時自動啟動：{folder or name}（在這一份跑 install-here 或 autostart on 會刪掉它）")
    print("  監工：" + (f"在跑（pid {sup['supervisor']}）" if sup["supervisor"] else "沒在跑")
          + ("；上次放棄了（一直當掉）" if sup["gave_up"] else ""))
    print("  托盤：" + (f"在跑（pid {sup['tray']}）" if sup["tray"] else
                     "沒在跑" if supervise.tray_available() else "沒裝（選裝：deps sync --add tray）"))
    print("  這個程序的身分：" + osident.describe(me))
    return 0


def cmd_service(args, *, control=None, elevate=None, ident=None, acl_api=None, interactive=None,
                confirm=None) -> int:
    """`synox service status|install|uninstall|start|stop`（synox/service.py；docs/adr/0073）。"""
    from synox import osident
    from synox import service as svc
    config, root, data_dir = _root_and_data(args)
    action = args.service_action
    try:
        if action == "install":
            mode = ((getattr(config, "vault", None) or {}).get("mode", "dpapi")) if config is not None else "dpapi"
            lines = svc.install(root, data_dir, control=control, elevate=elevate, ident=ident, acl_api=acl_api,
                                interactive=interactive, confirm=confirm, nssm=getattr(args, "nssm", "") or "",
                                vault_mode=mode)
            if not lines:
                print("沒有動。")
                return 1
        elif action == "uninstall":
            yes = bool(getattr(args, "yes", False))
            lines = svc.uninstall(root, data_dir, control=control, elevate=elevate,
                                  confirm=None if yes else (confirm or svc._confirm_yes))
            if not lines:
                print("沒有動。")
                return 1
        elif action == "repair":
            lines = svc.repair(root, data_dir, control=control, elevate=elevate)
        elif action == "start":
            lines = svc.start(root, control)
        elif action == "stop":
            lines = svc.stop(root, control)
        else:
            return _service_status(root, data_dir, control, ident)
    except svc.Refused as e:
        print(f"❌ 沒有做：{e}")
        return 2
    except svc.ControlError as e:
        print(f"❌ {e}")
        return 2
    for line in lines:
        print(line)
    return 0


def _service_status(root: str, data_dir: str, control, ident) -> int:
    from synox import osident
    from synox import service as svc
    st = svc.status(root, data_dir, control)
    print("🖥️ 開機服務（NSSM）")
    if not st["supported"]:
        print("  " + svc.TEXT["not_windows"])
        return 0
    if st["error"]:
        print(f"  ⚠️ 讀不到 Windows 的服務清單：{st['error']}")
    state = st["state"]
    print("  服務：" + (f"✅ 裝好了（{st['name']}，{st['account']}）：{state}" if state else
                     "沒有裝（synox service install 裝；跟「登入時常駐」二選一）"))
    if st["handoff_pending"]:
        print("  ⚠️ 保管箱金鑰的交棒檔還在 data/（服務還沒啟動過、或收不下來）：服務啟動一次就會自己刪掉。")
    if not state:
        print("  NSSM：" + ("tools\\nssm\\nssm.exe 在（裝的時候會比對官方 SHA-256）" if st["nssm_ready"] else
                         f"還沒準備（官方 {svc.NSSM_ZIP_NAME}，放到 tools\\nssm\\；SYNOX 不自動下載）"))
    print("  登入時開托盤：" + ("有" if st["tray_entry"] else "沒有"))
    others = svc.foreign_services(root, control)
    if others:
        print("  ⚠️ " + svc.TEXT["foreign"].format(names="、".join(others)))
    me = ident if ident is not None else osident.probe()
    print("  這個程序的身分：" + osident.describe(me, service=osident.service_identity()))
    return 0


def cmd_supervise(args) -> int:
    from synox import supervise
    config, root, data_dir = _root_and_data(args)

    def envcheck() -> None:
        subprocess.run([supervise.console_python(), "-m", "synox.envcheck"], cwd=root, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=900)
    tray = supervise.tray_available()
    sup = supervise.Supervisor(root, data_dir, config_path=args.config or "",
                               start_tray=(lambda: supervise.start_tray_detached(root, data_dir, args.config or ""))
                               if tray else None,
                               envcheck=envcheck, visible=not tray)
    # 沒裝托盤：SYNOX 開最小化的視窗（看得到、關掉＝停止）；有托盤：不開視窗，狀態在托盤，訊息寫 data/logs/（ADR 0070）
    return sup.run()


def cmd_tray(args) -> int:
    from synox.tray import app
    return app.main(args.config or None)


def cmd_open(args, **kw) -> int:
    """`synox open`：好記的名字，行為就是 web-login（歡迎畫面在 main 印）。kw 跟 cmd_web_login 一樣（測試換掉瀏覽器、啟動）。"""
    return cmd_web_login(args, **kw)


def cmd_selfcheck(args, *, out=print) -> int:
    """synox selfcheck [--json]：程式檔自檢（ADR 0080；`synox run` 開頭跑的同一個）。結束碼：0 綠燈／黃燈／開發版、1 紅燈。
    只讀，不寫 data/selfcheck.json。"""
    import json as _json
    from synox import selfcheck
    from synox.config import ROOT
    from synox.wizard import logic
    path = args.config or CONFIG_PATH
    root = os.path.dirname(os.path.abspath(path)) if args.config else ROOT
    raw = logic.read_existing(path) or {}
    data_dir = str(raw.get("data_dir") or "data")
    data_dir = data_dir if os.path.isabs(data_dir) else os.path.join(root, data_dir)
    report = selfcheck.check(None, data_dir)
    if getattr(args, "json", False):
        out(_json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        for line in report.lines(limit=50):
            out(line)
        if report.red:
            out(selfcheck.TEXT["fix"])
    return 1 if report.red else 0


def cmd_about(args) -> int:
    from synox import brand
    print(brand.about_text(args.config or None), end="")
    return 0


def cmd_tips(args, *, rng=None) -> int:
    from synox import brand
    if getattr(args, "all", False):
        for i, text in enumerate(brand.all_tips(), 1):
            print(f"{i:>2}. {text}")
        return 0
    print("小提示：" + brand.tip(rng))
    return 0


def _job_runner(data_dir: str):
    from isdtelekit.jobs.runner import JobRunner
    return JobRunner(log_root=os.path.join(data_dir, "job_logs"))


def _build_env_now(name: str, data_dir: str, packs_dir: str, jobs=None, what: str = "裝好了") -> bool:
    """終端機：建 runtime.python／node = auto 的環境並等它結束（最多 10 分鐘）。不用建回 True；建失敗回 False
    （pack 已經裝好／升級好，doctor 會標「環境沒建好」）。what：失敗訊息裡 pack 的狀態（裝好了｜升級好了）。"""
    import threading

    from synox.packs import admin
    box = []
    done = threading.Event()

    def finish(result):
        box.append(result)
        done.set()

    try:
        started = admin.build_env(name, data_dir, packs_dir, jobs or _job_runner(data_dir), finish)
    except admin.PackAdminError as e:
        print(f"❌ {e}")
        return False
    if not started:
        return True
    print("🧱 開始建環境（要網路，最多 10 分鐘）…")
    if not done.wait(660) or not box:
        print(f"❌ 建環境超過時間還沒結束。pack 已經{what}；之後跑 python -m synox packs env rebuild " + name)
        return False
    result = box[0]
    if result.ok:
        print(f"✅ {name} 的環境建好了（data/envs/{name}/）。")
        return True
    print(f"⚠️ pack {what}，但環境沒建好：{result.detail}")
    return False


def cmd_install(args, *, is_up=web_is_up, open_url=None, jobs=None) -> int:
    from synox.packs import admin
    config = _config_quiet(args.config)
    data_dir = _data_dir(config)
    try:
        token, summary = admin.stage_file(args.file, data_dir, config=config)   # 第 1、2 關
    except admin.GateRefused as e:
        if e.summary:
            print(admin.format_summary(e.summary))
        print(f"❌ {e}")
        return 2
    except admin.PackAdminError as e:
        print(f"❌ {e}")
        return 2
    return _review_staged(token, summary, args, config, data_dir, is_up=is_up, open_url=open_url, jobs=jobs,
                          retry=f'python -m synox install "{args.file}" --yes{{extra}}')


def _review_staged(token: str, summary: dict, args, config, data_dir: str, *, is_up=web_is_up, open_url=None,
                   jobs=None, retry: str = "") -> int:
    """暫存好、過了第 1、2 關的一份 pack：印報告（升級多「改了什麼」）→ --yes 在這裡核准（第 3 關）｜
    SYNOX 開著＝打開網頁的報告｜都沒有＝說怎麼核准。install、tools update 共用。retry 裡的 {extra} 換成 --trust-publisher。"""
    from synox.packs import admin
    from synox.packs.loader import PACK_DIRS
    packs_dir = args.packs_dir or PACK_DIRS[0]
    trust = getattr(args, "trust", None) or None                         # PERM-2：core｜third-party（寫進 packs.lock）
    upg = _staged_upgrade(token, data_dir, packs_dir, trust)             # 同名已經裝了＝升級：「改了什麼」
    # 升級時「要不要建環境」看升級報告那一段（跟舊版比過），安裝摘要的那一段就不印，免得兩段說法不一樣
    print(admin.format_summary(summary if upg is None else {**summary, "env": {}},
                               details=bool(getattr(args, "details", False))))
    if upg is not None:
        from synox.packs import upgrade as pack_upgrade
        print(pack_upgrade.format_upgrade(upg))
    if upg is not None and not upg["version_ok"] and not (getattr(args, "allow_downgrade", False)
                                                          and upg["can_force"]):
        print("❌ 不升級（版本要比裝著的新；真的要降級／重裝同一版，加 --allow-downgrade）")
        return 2
    if args.yes and upg is not None:
        return _upgrade_now(token, data_dir, packs_dir, config, args, jobs=jobs)
    if args.yes:
        who = getattr(config, "owner_id", None) or "console"
        try:
            name = admin.install_staged(token, data_dir, args.packs_dir or PACK_DIRS[0], approved_by=who,
                                        via="console", trust=trust,          # 第 3 關：packs.lock
                                        trust_publisher=getattr(args, "trust_publisher", None) or None,
                                        runtime=getattr(args, "runtime", None) or None,
                                        accept_warnings=getattr(args, "accept_warning", None))   # ADR 0041
        except admin.PackAdminError as e:
            print(f"❌ {e}")
            return 2
        from synox.packs import lock as pack_lock
        mode = pack_lock.runtime_mode(data_dir, name)
        runtime_text = {"container": "，用容器", "host": "，不用容器"}.get(mode or "", "")
        print(f"✅ 裝好了：{name}（已寫進 packs.lock，信任 {pack_lock.trust_of(data_dir, name) or trust or 'third-party'}{runtime_text}）。"
              "SYNOX 開著的話到網頁設定頁按「重新載入全部」，或重開 SYNOX。")
        _build_env_now(name, data_dir, args.packs_dir or PACK_DIRS[0], jobs)
        return 0
    web = (getattr(config, "web", None) or {}) if config is not None else {}
    port = int(web.get("port") or 0)
    if config is not None and web.get("enabled", True) and is_up(port):
        url = f"http://127.0.0.1:{port}/?pack={token}#packs"
        (open_url or _open_browser)(url)
        print("🌐 已經打開網頁的「功能與安裝」頁：看完報告，按「確認安裝」才會裝。")
        print(f"   {url}")
        print("   （網頁要先登入：雙擊 Open-SYNOX.bat，或在 Telegram 打 /web 拿登入連結。）")
        return 0
    if config is None:                                                   # 沒有 config.json：不是「沒開」，是還沒設定
        print("ℹ️ 還沒裝。SYNOX 還沒設定，先雙擊 Setup.bat（設定好、開了 SYNOX 之後再裝一次這個檔）。")
        return 1
    print("ℹ️ 還沒裝。SYNOX 沒開（或網頁介面關著）：")
    tier = summary.get("tier") or {}
    extra = f' --trust-publisher "{tier.get("publisher")}"' if tier.get("needs_publisher") and tier.get("publisher") else ""
    extra += "".join(f" --accept-warning {c}" for c in (summary.get("pack_warnings") or {}).get("codes") or [])
    print(f'   • 在這裡核准：{retry.format(extra=extra)}')
    print("   • 或開 SYNOX 之後，在網頁「設定 → 功能與安裝」選這個檔（還沒按確認的會列在「等你核准」）")
    return 1


def cmd_filetype(args, *, root=None, writer=None, reader=None, deleter=None, classes=None) -> int:
    """`synox filetype register|unregister|status`：.synoxpack 的檔案關聯（HKCU，只有這個 Windows 使用者、不要管理員）。
    Setup.bat 叫 register、Uninstall.bat 叫 unregister；每一行印出動了哪個機碼（+ 寫了、= 本來就一樣、- 刪了），
    只用 ASCII 與機碼路徑，Setup 的說明文字在 setup/lang/*.psd1。關鍵字參數給測試換成拋棄式的機碼。"""
    from synox.wizard import shortcuts
    if sys.platform != "win32" and writer is None and reader is None:
        print("filetype: Windows only (nothing to do)")
        return 0
    if root is None:
        from synox.config import ROOT as root
    kw = {"classes": classes} if classes else {}

    def show(subkey, name):
        return f"HKCU\\{subkey}  [{name or '(default)'}]"
    try:
        if args.filetype_cmd == "register":
            if not os.path.isfile(shortcuts.pack_icon_path(root)):
                print(f"! icon missing: {shortcuts.pack_icon_path(root)} (Explorer will show a blank icon)")
            done = shortcuts.register_synoxpack(root, writer=writer, reader=reader, **kw)
            for subkey, name, value, changed in done:
                print(f"  {'+' if changed else '='} {show(subkey, name)} = {value}")
            print(f"filetype: {sum(1 for d in done if d[3])} written, {sum(1 for d in done if not d[3])} unchanged")
            return 0
        if args.filetype_cmd == "unregister":
            removed = shortcuts.unregister_synoxpack(reader=reader, deleter=deleter, **kw)
            for subkey in removed:
                print(f"  - HKCU\\{subkey}")
            print(f"filetype: {len(removed)} key(s) removed" if removed else "filetype: nothing registered")
            return 0
        rows = shortcuts.synoxpack_status(root, reader=reader, **kw)
        for subkey, name, want, now in rows:
            mark = "=" if now == want else ("x" if now is None else "~")
            print(f"  {mark} {show(subkey, name)} = {now if now is not None else '(missing)'}")
        ok = all(now == want for *_k, want, now in rows)
        print("filetype: registered" if ok else "filetype: not registered (run Setup.bat, or: python -m synox filetype register)")
        return 0 if ok else 1
    except OSError as e:
        print(f"filetype: registry error: {e}")
        return 2


def _staged_upgrade(token: str, data_dir: str, packs_dir: str, trust=None):
    from synox.packs import admin, upgrade
    try:
        return upgrade.staged_upgrade(token, data_dir, packs_dir, trust=trust)
    except admin.PackAdminError:
        return None


def _upgrade_now(token: str, data_dir: str, packs_dir: str, config, args, jobs=None) -> int:
    from synox.packs import admin, upgrade
    who = getattr(config, "owner_id", None) or "console"
    try:
        done = upgrade.upgrade_staged(token, data_dir, packs_dir, approved_by=who, via="console",
                                      allow_downgrade=getattr(args, "allow_downgrade", False),
                                      trust=getattr(args, "trust", None) or None,
                                      trust_publisher=getattr(args, "trust_publisher", None) or None,
                                      runtime=getattr(args, "runtime", None) or None,
                                      accept_warnings=getattr(args, "accept_warning", None))     # ADR 0041
    except admin.PackAdminError as e:
        print(f"❌ {e}")
        return 2
    print(f"✅ 升級好了：{done['name']} {done['from']} → {done['to']}（已寫進 packs.lock；"
          f"舊的在 {done['backup']}，要退回：python -m synox packs rollback {done['name']}）。"
          "SYNOX 開著的話到網頁設定頁按「重新載入全部」，或重開 SYNOX。")
    if (done.get("env") or {}).get("needed"):                            # 跟全新安裝一樣：等它建完；失敗不退回升級
        _build_env_now(done["name"], data_dir, packs_dir, jobs, what="升級好了")
    return 0


def cmd_rollback(args, data_dir: str, config) -> int:
    from synox.packs import admin, upgrade
    from synox.packs.loader import PACK_DIRS
    packs_dir = args.packs_dir or PACK_DIRS[0]
    try:
        done = upgrade.rollback(args.name, packs_dir, data_dir)
    except admin.PackAdminError as e:
        print(f"❌ {e}")
        return 2
    lock_note = {"restored": "packs.lock 改回當時核准的那一筆",
                 "unlocked": "當時就沒有鎖＝沒有經過安裝頁，SYNOX 不會載入它；要用：python -m synox packs lock --approve "
                             + done["name"],
                 "mismatch": "⚠️ 檔案跟當時的鎖對不上，沒有鎖、不會載入；檢查過再 python -m synox packs lock --approve "
                             + done["name"]}[done["lock"]]
    print(f"↩️ 退回了：{done['name']} 現在是 {done['version']}（{lock_note}）。")
    if done.get("env"):                                                  # 舊版要的環境對不上：只提示，不自動建
        print(f"   ⚠️ 舊版的環境：{done['env']}")
    if done["archived"]:
        print(f"   原本裝著的那份搬到 {done['archived']}")
    print("   資料（data/、使用者資料夾）沒有動。SYNOX 開著的話到網頁設定頁按「重新載入全部」，或重開 SYNOX。")
    return 0


def cmd_theme_check(args, found: dict) -> int:
    """`synox packs theme-check <名字或資料夾>`：外觀包套用時每一個 token／slot 是有給、沿用預設、還是被忽略（ADR 0042）。
    只是提示，不擋套用。--details 列每一項；--json 給 AI／程式看（欄位見 synox/theme/check.py）。
    結束碼：0＝沒有要注意的、10＝有要注意的（還是可以套用）、2＝不是外觀包或 pack.json 不合。"""
    import json
    from synox.packs.manifest import ManifestError, read
    from synox.theme import check as theme_check
    target = args.target
    folder = found.get(target) or (target if os.path.isdir(target) else "")
    if not folder:
        print(f"❌ 找不到叫 {target} 的外觀包（裝好的有：{'、'.join(sorted(found)) or '沒有'}；也可以給 pack 資料夾的路徑）")
        return 2
    try:
        m = read(folder)
    except ManifestError as e:
        print(f"❌ pack.json 不合：{e}")
        return 2
    if m.kind != "theme":
        print(f"❌ {m.name} 不是外觀包（kind={m.kind}）")
        return 2
    check = theme_check.coverage(m.theme)
    if args.json:
        print(json.dumps({"name": m.name, "version": m.version, **check}, ensure_ascii=False, indent=1))
    else:
        print(f"🎨 {m.title}（{m.name} {m.version}）")
        print("\n".join(theme_check.format_lines(check, details=args.details)))
    return 10 if check["issues"] else 0


def cmd_packs(args, *, jobs=None) -> int:
    from synox.packs import admin
    from synox.packs import lock as pack_lock
    from synox.packs.loader import PACK_DIRS, discover
    from synox.packs.manifest import ManifestError, read
    config = _config_quiet(args.config)
    data_dir = _data_dir(config)
    if args.packs_cmd == "rollback":
        return cmd_rollback(args, data_dir, config)
    found = {}
    default_dirs = config.pack_dirs() if config is not None and hasattr(config, "pack_dirs") else PACK_DIRS
    for folder in discover(args.dirs or default_dirs):          # 內建的＋config.json 的 packs.dirs
        try:
            found[read(folder).name] = folder
        except ManifestError:
            found.setdefault(os.path.basename(folder), folder)
    if args.packs_cmd == "theme-check":
        return cmd_theme_check(args, found)
    if args.packs_cmd == "env":
        name = args.name
        if name not in found:
            print(f"❌ 找不到叫 {name} 的 pack（有：{'、'.join(sorted(found)) or '沒有'}）")
            return 2
        from synox.packs import envs
        try:
            m = read(found[name])
        except ManifestError as e:
            print(f"❌ pack.json 不合：{e}")
            return 2
        if not envs.needs_env(m):
            print(f"ℹ️ {name} 不用建環境（pack.json 的 runtime.python／runtime.node 沒有寫 auto）。")
            return 0
        print(envs.builder(data_dir).plan(m).text())
        ok = _build_env_now(name, data_dir, os.path.dirname(found[name]), jobs)
        if ok:
            print("SYNOX 開著的話到網頁設定頁按「重新載入全部」，或重開 SYNOX。")
        return 0 if ok else 2
    if args.packs_cmd == "lock":
        name = args.approve
        if name not in found:
            print(f"❌ 找不到叫 {name} 的 pack（有：{'、'.join(sorted(found)) or '沒有'}）")
            return 2
        try:
            m, report, problems = admin.approve_installed(found[name], data_dir,
                                                          approved_by=getattr(config, "owner_id", None) or "cli",
                                                          trust=getattr(args, "trust", None) or None,
                                                          trust_publisher=getattr(args, "trust_publisher", None) or None,
                                                          runtime=getattr(args, "runtime", None) or None,
                                                          accept_warnings=getattr(args, "accept_warning", None))
        except admin.PackAdminError as e:
            print(f"❌ {e}")
            return 2
        print(report.format(m))
        for warn_line in admin.format_pack_warnings({"pack_warnings": admin.pack_warnings_report(m, config,
                                                                                              installing=False)}):
            print(warn_line)                                     # 作者標的警告（ADR 0041）
        if problems:
            for p in problems:
                if p not in report.format(m):
                    print(f"  - {p}")
            print("❌ 沒有鎖定（先修好上面的問題）")
            return 2
        print(f"🔒 {name} 已鎖定（data/packs.lock）。之後檔案被改過就不會載入。")
        return 0
    if args.packs_cmd == "runtime":
        return cmd_packs_runtime(args, found, data_dir, config)
    marks = {pack_lock.LOCKED: "🔒 鎖定", pack_lock.UNLOCKED: "⛔ 沒有經過安裝頁", pack_lock.TAMPERED: "⚠️ 被改過",
             pack_lock.CHANGED: "🔗 連接的服務改過了（python -m synox links show <名字>）"}
    from synox.packs import loader as pack_loader
    from synox.packs.manifest import synox_problem
    status_dirs = args.dirs or default_dirs
    for name, folder in sorted(found.items()):
        state, changes = pack_lock.verify(data_dir, name, folder)
        print(f"{marks[state]}  {name}  {folder}")
        if changes:
            print("    " + "、".join(changes))
        if state == pack_lock.UNLOCKED:                 # ADR 0028 §4：沒有鎖＝不載入（出廠的例外，BUNDLED 現在是空的）
            try:
                bundled = pack_loader.is_bundled(read(folder))
            except ManifestError:
                bundled = False
            if not bundled:
                if pack_loader.in_user_dir(folder, status_dirs):
                    print("    ⛔ 沒有經過安裝頁，沒有載入。要用：到網頁「設定 → 功能與安裝」按「送去安裝頁檢查」，"
                          "看過報告再按確認")
                else:
                    print("    ⛔ 沒有經過安裝頁，沒有載入。要用（packs.dirs 指過去的）："
                          f"python -m synox packs lock --approve {name}（會先檢查、印報告再鎖）")
                continue
        try:
            too_old = synox_problem(read(folder))
        except ManifestError:
            too_old = None
        if too_old:
            print(f"    ⛔ 不會載入：{too_old}")
        try:                                            # 作者標的警告（ADR 0041）：每條一行；沒確認＝不會載入
            warned_m = read(folder)
        except ManifestError:
            warned_m = None
        if warned_m is not None and warned_m.warnings:
            from synox.packs import packwarn
            for warn_line in packwarn.lines(warned_m.warnings):
                print(f"    ⚠️ {warn_line}")
            from types import SimpleNamespace
            from synox import sandbox as warned_box     # 警告下面：SYNOX 自己寫的「這台實況」（只是顯示）
            iso = warned_box.isolation_line(warned_box.isolation_note(
                config if config is not None else SimpleNamespace(data_dir=data_dir), warned_m))
            if iso:
                print(f"    {iso}")
            warned = pack_loader.warnings_reason(SimpleNamespace(data_dir=data_dir), warned_m)
            if warned:
                print(f"    ⛔ 不會載入：{warned[1]}")
        if config is not None and not changes:          # PERM-8：伺服器版第三方 python pack 只給擁有者
            try:
                m = read(folder)
            except ManifestError:
                continue
            reason = pack_loader.trust_reason(config, m)
            if reason:
                print(f"    🔐 {reason}")
            from synox import sandbox
            note = sandbox.runtime_note(config, m)               # S2：用容器／不用、引擎找不找得到
            if note:
                print(f"    {note}")
    return 0


def cmd_packs_runtime(args, found: dict, data_dir: str, config) -> int:
    """`packs runtime <name> container|host`：只改 packs.lock 的 runtime（擁有者在這台電腦上跑才改得了）。"""
    from synox import sandbox
    from synox.packs import admin
    from synox.packs import lock as pack_lock
    from synox.packs.manifest import ManifestError, read
    name = args.name
    if name not in found:
        print(f"❌ 找不到叫 {name} 的 pack（有：{'、'.join(sorted(found)) or '沒有'}）")
        return 2
    try:
        m = read(found[name])
        mode = admin.check_runtime(m, args.mode)
    except ManifestError as e:
        print(f"❌ pack.json 不合：{e}")
        return 2
    except admin.PackAdminError as e:
        print(f"❌ {e}")
        return 2
    state, _changes = pack_lock.verify(data_dir, name, found[name])
    if state != pack_lock.LOCKED:
        print(f"❌ {name} 沒有鎖（或檔案被改過）：先 python -m synox packs lock --approve {name}")
        return 2
    pack_lock.set_runtime(data_dir, m, mode, getattr(config, "owner_id", None) or "cli")
    print(f"🧱 {name}：{'用容器' if mode == 'container' else '不用容器'}（已寫進 packs.lock）。"
          "SYNOX 開著的話到網頁設定頁按「重新載入全部」，或重開 SYNOX。")
    note = sandbox.runtime_note(config, m) if config is not None else ""
    if note:
        print(f"   {note}")
    return 0


def cmd_update(args, *, opener=None, keys=None) -> int:
    """SYNOX 本體的更新（docs/adr/0023）。--check：問 GitHub 有沒有新版（只看）；--weekly on|off：每週檢查開關；
    --prepare：Update.bat 用的（下載、驗證、解到暫存，不動現在的檔案）。
    結束碼：--check 0＝最新、10＝有新版、1＝沒查成；--prepare 0＝準備好、3＝不用更新、1＝失敗。"""
    from synox import __version__
    from synox.config import ROOT
    from synox.update import check as upd
    path = args.config or CONFIG_PATH
    root = os.path.dirname(os.path.abspath(path)) if args.config else ROOT
    if args.weekly:
        from synox.wizard import logic
        cfg = logic.read_existing(path)
        if not cfg:
            print(f"❌ 讀不到 {path}：先雙擊 Setup.bat 跑安裝精靈。")
            return 1
        logic.write_config(path, upd.set_mode(cfg, args.weekly == "on"))
        print("✅ 每週檢查新版：" + ("開（每週查一次，只看，不會自己裝；查的時候會連到 GitHub）" if args.weekly == "on"
                                    else "關（預設；只有你按「檢查更新」或打 synox update --check 才查）"))
        return 0
    if getattr(args, "channel", None):
        from synox.wizard import logic
        cfg = logic.read_existing(path)
        if not cfg:
            print(f"❌ 讀不到 {path}：先雙擊 Setup.bat 跑安裝精靈。")
            return 1
        logic.write_config(path, upd.set_channel(cfg, args.channel == "preview"))
        print("✅ 更新通道：" + ("preview（也提醒測試版；Update.bat 也會裝測試版，測試版可能還有問題）"
                               if args.channel == "preview" else "stable（預設；只提醒正式版）"))
        return 0
    flag_pre = bool(getattr(args, "include_prerelease", False))
    from synox.wizard import logic as _logic
    config_pre = upd.wants_preview(_logic.read_existing(path))        # 讀不到＝{}＝stable
    pre = flag_pre or config_pre                       # 設定選了 preview，或這一次加了 --include-prerelease
    from_zip = getattr(args, "from_zip", None)
    if args.prepare or from_zip:
        from synox.update import prepare
        try:
            if from_zip:
                ready = prepare.prepare_from_zip(root, from_zip, allow_unsigned=args.allow_unsigned, keys=keys)
            else:
                ready = prepare.prepare(root, allow_unsigned=args.allow_unsigned, opener=opener, keys=keys,
                                        include_prerelease=pre)
        except prepare.AlreadyCurrent as e:
            print(str(e))
            return 3
        except upd.UpdateError as e:
            print(str(e))
            return 1
        print(f"✅ SYNOX {ready['version']} 準備好了（還沒換檔）。")
        return 0
    if args.rollback:
        print("退回上一版：關掉 SYNOX 之後，在 SYNOX 資料夾打 `Update.bat -Rollback`（git 裝的：`git checkout v<上一版>` 再跑 Setup.bat）。")
        return 0
    config = _config_quiet(path)
    data_dir = _data_dir(config)
    packs_dir = os.path.join(root, "packs")

    def tools():
        return upd.tools_newer_count(upd.installed_pack_versions(packs_dir), opener=opener)

    print(f"SYNOX {__version__}：問 GitHub 最新的正式版與測試版" + ("（測試版也提醒）" if pre else "（只提醒正式版）")
          + "（只看，不會下載或安裝）…")
    result = upd.check(__version__, root=root, opener=opener, tools=tools, keys=keys, include_prerelease=pre)
    if (config_pre or not flag_pre) and not result.test_source:
        # 只有這一次加 --include-prerelease（設定還是 stable）、測試模式的結果不存（不出網頁的橫幅、不影響每週通知）
        try:
            upd.remember(data_dir, result)
        except OSError:
            pass
    for line in result.lines():
        print(line)
    if result.status == "newer" and result.kind == "zip" and not result.signed:
        print("（這一版沒有簽章：Update.bat 會先說明，要你明確加 -AllowUnsigned 才換檔）")
    if config is not None and not upd.weekly_enabled(config.raw):
        print("想每週自動看一次（只看，不會自己裝）：synox update --weekly on")
    return {"error": 1, "newer": 10}.get(result.status, 0)     # 10＝有新版（setup/update.ps1 看這個）


def cmd_connect(args) -> int:
    """把一個 pack 要的帳號（pack.json 的 auth.fields）存進保管箱；密碼用 getpass，不經聊天、不進 log。"""
    from synox import connect
    from synox.vault import KeyringError, VaultError, open_vault
    try:
        config = SynoxConfig.load(args.config or None, require_token=False)
    except ConfigError as e:
        print(f"❌ {e}")
        return 2
    try:
        vault = open_vault(config)
        return connect.run(args.pack, config, vault, user=args.user, clear=args.clear)
    except (KeyringError, VaultError) as e:
        print(f"❌ 保管箱打不開：{e}")
        return 2
    except (KeyboardInterrupt, EOFError):
        print("\n（取消了，沒有存）")
        return 1


def cmd_stepup(args) -> int:
    """stepup setup｜status｜reset：手機驗證器（ADR 0025；guard/cli.py）。在這台電腦上做，金鑰不經聊天。"""
    from synox.guard import cli as stepup_cli
    from synox.vault import KeyringError, VaultError, open_vault
    try:
        config = SynoxConfig.load(args.config or None, require_token=False)
    except ConfigError as e:
        print(f"❌ {e}")
        return 2
    try:
        vault = open_vault(config)
        return stepup_cli.run(args.stepup_cmd, config, vault, user=args.user)
    except (KeyringError, VaultError) as e:
        print(f"❌ 保管箱打不開：{e}")
        return 2
    except (KeyboardInterrupt, EOFError):
        print("\n（取消了，沒有存）")
        return 1


def cmd_import_legacy(args) -> int:
    """import-legacy schedule-rules --from=<檔> [--apply]：排程規則 → soul.md「習慣與規則」（runtime/habit_import.py）。
    乾跑不碰保管箱、不改任何檔；--apply 才打開保管箱寫。"""
    from synox.runtime import habit_import
    if not args.apply:
        return habit_import.run(args.import_from, kind=args.import_kind)
    from synox.runtime.soul import SoulStore
    from synox.vault import KeyringError, VaultError, open_vault
    try:
        config = SynoxConfig.load(args.config or None, require_token=False)
        vault = open_vault(config)
    except ConfigError as e:
        print(f"❌ {e}")
        return 2
    except (KeyringError, VaultError) as e:
        print(f"❌ 保管箱打不開：{e}")
        return 2
    return habit_import.run(args.import_from, apply=True, soul=SoulStore(vault), kind=args.import_kind)


def cmd_discord(args) -> int:
    """discord token：把 bot token 存進保管箱（getpass，不經聊天）；加 --clear＝從保管箱刪掉｜
    discord pair：私訊配對碼，把你的 Discord 帳號接到擁有者。"""
    import getpass

    from synox import discord
    from synox.vault import KeyringError, VaultError, open_vault
    try:
        config = SynoxConfig.load(args.config or None, require_token=False)
        vault = open_vault(config)
    except ConfigError as e:
        print(f"❌ {e}")
        return 2
    except (KeyringError, VaultError) as e:
        print(f"❌ 保管箱打不開：{e}")
        return 2
    from synox.discord import bots as bot_specs
    name = (getattr(args, "bot", None) or "").strip() or None
    try:
        if args.discord_cmd == "token":
            if name and not bot_specs.NAME_RE.match(name):
                print(f"❌ bot 名字 {name!r} 不行：只能用小寫英文、數字、- 和 _。")
                return 2
            spec = discord.find_spec(config, name or bot_specs.DEFAULT)
            if spec is None and not name and "bots" in discord.settings(config):
                print("❌ config.json 用的是多個 bot 的寫法（channels.discord.bots）：加 --bot <名字> 指定存哪一個。")
                return 2
            if spec is not None and spec.legacy and spec.vault_name is None:
                spec = None                       # 舊寫法把 token 直接寫在 config：照舊存到 discord_bot_token
            if spec is not None and spec.vault_name is None:
                print(f"❌ config.json 裡 bot {spec.name} 的 token 寫的是 {spec.token.split(':', 1)[0]}:…，不是保管箱；"
                      "要改用保管箱就把它改成 \"vault:<名字>\" 再跑一次。")
                return 2
            vault_name = spec.vault_name if spec is not None else bot_specs.default_vault_name(name or bot_specs.DEFAULT)
            label = f"bot {name} 的" if name else ""
            if getattr(args, "clear", False):
                if not vault.delete_secret(vault_name):
                    print(f"（保管箱裡本來就沒有 Discord {label}bot token（{vault_name}），沒有動任何東西）")
                    return 0
                print(f"🗑 已從保管箱刪掉 Discord {label}bot token（{vault_name}）。\n"
                      "⚠️ 這只是這台電腦不再存它，舊 token 本身還能用：要真正作廢，到 Discord Developer Portal → "
                      "你的應用程式 → Bot → 按 Reset Token。")
                if spec is not None:
                    print(f"config.json 還指著 \"vault:{vault_name}\"：在重新存一個 token（python -m synox discord token"
                          f"{' --bot ' + name if name else ''}）或從 config.json 拿掉之前，這個 bot 開不起來。")
                return 0
            token = getpass.getpass(f"貼上 Discord {label}bot token（畫面不會顯示）：").strip()
            if not token:
                print("（沒有輸入，沒有存）")
                return 1
            vault.set_secret(vault_name, token)
            if spec is not None:
                print(f"✅ 存進保管箱了（{vault_name}），config.json 已經指到這裡。")
            elif name and name != bot_specs.DEFAULT:
                print(f"✅ 存進保管箱了。config.json 的 channels.discord.bots 加上 "
                      f"\"{name}\": {{\"token\": \"vault:{vault_name}\", \"surface\": \"dm\"}}。")
            else:
                print(f"✅ 存進保管箱了。config.json 的 channels.discord.bot_token 寫 \"vault:{vault_name}\"。")
            return 0
        if args.discord_cmd == "pair":
            if getattr(args, "clear", False):
                print("❌ --clear 只給 discord token 用（刪掉存的 bot token）。")
                return 2
            return discord.pair_owner(config, vault, bot=name)
    except (KeyboardInterrupt, EOFError):
        print("\n（取消了）")
        return 1
    print("用法：python -m synox discord token [--bot 名字] [--clear]｜python -m synox discord pair [--bot 名字]")
    return 1


def cmd_sentinel(args) -> int:
    from synox.remindwin import sentinel
    return sentinel.main(args.config or "")


def cmd_inbox(args) -> int:
    """收件夾開給哪些名字（ADR 0068；notify/inbox.py）。只在這台電腦的終端機做。"""
    from synox.notify import inbox
    return inbox.cli(args.inbox_cmd, args.name, _data_dir(_config_quiet(args.config or CONFIG_PATH)))


def cmd_remind_window(args) -> int:
    """打開電腦提醒視窗。--demo：在暫存資料夾放一張試跳的卡（不碰 SYNOX 的資料、不用提醒引擎）。"""
    from synox.notify import desk
    from synox.remindwin import logic, window
    if args.demo:
        import tempfile
        data_dir = tempfile.mkdtemp(prefix="synox-remind-demo-")
        desk.spool_at(data_dir).put_show(logic.demo_card())
        return window.run(data_dir, demo=True)
    try:
        config = SynoxConfig.load(args.config or None, require_token=False)
    except ConfigError as e:
        print(f"❌ {e}")
        return 2
    return window.run(config.data_dir)


ACCEPT_WARNING_HELP = ("pack.json 標了警告（warnings，ADR 0041）：看過報告、決定要用，就明確確認那一個 code 才啟用"
                       "（可以重複：--accept-warning a --accept-warning b）")


def _link_command(fn):
    """link／unlink／links：讀設定（不要 token），交給 packs/link_cli.py（這台電腦的終端機＝via console）。"""
    def run(args, *, console=None) -> int:
        from synox.packs import link_cli
        path = args.config or CONFIG_PATH
        config = _config_quiet(path)
        return getattr(link_cli, fn)(args, config, path, console or link_cli.Console(config))
    return run


cmd_link = _link_command("cmd_link")
cmd_unlink = _link_command("cmd_unlink")
cmd_links = _link_command("cmd_links")


def main(argv=None) -> int:
    _utf8_console()
    parser = argparse.ArgumentParser(prog="python -m synox", description="SYNOX：住在你自己電腦裡的 AI 助理")
    parser.add_argument("--config", default="", help="config.json 的位置（預設在 SYNOX 資料夾）")
    parser.add_argument("-q", "--quiet", action="store_true", help="不要印歡迎畫面（也可以設環境變數 SYNOX_NO_BANNER=1）")
    sub = parser.add_subparsers(dest="cmd")
    p = sub.add_parser("run", help="開 bot、收 Telegram")
    p.add_argument("--no-browser", action="store_true",
                   help="只跑網頁時也不要自動打開瀏覽器（開機自動啟動用；也可以設環境變數 SYNOX_NO_BROWSER=1）")
    sub.add_parser("install-here", help="（Setup.bat、Update.bat 用）這一份是這台電腦現在用的 SYNOX：清舊檔、捷徑指回這裡")
    sub.add_parser("web-login", help="在這台電腦上打開網頁介面（發一個擁有者的一次性登入連結；沒在跑就先開 SYNOX）")
    p = sub.add_parser("console", help="在終端機試（不連 Telegram）")
    p.add_argument("--as", dest="as_user", type=int, default=None, help="用這個使用者 id 講話（預設擁有者）")
    p.add_argument("--llm", choices=["fake", "none"], default=None, help="這次改用假 AI 或不用 AI")
    p = sub.add_parser("wizard", help="安裝精靈")
    p.add_argument("--lang", default=None,
                   help="安裝精靈的語言（zh-TW、zh-CN、en、es、fr、de、pt-BR、ru、ar、hi、ja、ko）；沒給就在第一頁問")
    p = sub.add_parser("init", help="文字版的安裝引導（模式、Telegram、AI、工具庫、挑工具）")
    p.add_argument("--non-interactive", action="store_true", help="不問問題，全部用參數（沒給的用預設或舊設定）")
    p.add_argument("--dry-run", action="store_true", help="只印出會寫進 config.json 的內容與要裝的工具，什麼都不寫")
    p.add_argument("--mode", choices=["personal", "server"], default=None, help="這台給誰用")
    p.add_argument("--telegram-token", default=None, help=argparse.SUPPRESS)      # 會留在 shell 歷史：建議互動時貼
    p.add_argument("--owner-id", default=None, help="你的 Telegram 數字 id（給了 token 才要）")
    p.add_argument("--llm", default=None,
                   choices=["none", "claude_code", "local", "openai", "anthropic", "gemini", "openai_compat"],
                   help="AI 來源（local＝本地模型：Ollama、vLLM、LM Studio）")
    p.add_argument("--model", default=None, help="模型名稱")
    p.add_argument("--base-url", default=None, help="openai_compat／local 的網址")
    p.add_argument("--server", default=None, choices=["ollama", "vllm", "lmstudio", "other"],
                   help="local：本地模型的伺服器（預設 ollama）")
    p.add_argument("--context-size", type=int, default=None,
                   help="local：context 長度（0＝自動：Ollama 由 SYNOX 照記憶體選；沒給＝照建議，init 會印出建議表）")
    p.add_argument("--api-key-env", default=None, metavar="NAME", help="金鑰放在哪個環境變數（config 寫 env:NAME）")
    p.add_argument("--library", default=None, help="工具庫資料夾（打包好的 .synoxpack＋index.json；預設 SYNOX 資料夾旁的 tools）")
    p.add_argument("--tools", nargs="*", default=None, help="要裝的工具名字或組合代號（沒給＝互動時問、非互動時不裝）")
    p = sub.add_parser("tools", help="工具庫：list（有哪些）｜install <名字…>（裝）｜check（有沒有新版）｜update <名字…>|--all")
    p.add_argument("tools_cmd", choices=["list", "install", "check", "update"])
    p.add_argument("names", nargs="*", help="install：工具名字或建議組合的代號；update：要更新的工具名字")
    p.add_argument("--all", action="store_true",
                   help="install：工具庫裡的每一個都裝（不建議：先做教學再挑；安裝程式自訂頁勾了才會用）"
                        "｜update：有新版的全部更新（一樣一個一個給你看報告）")
    p.add_argument("--library", default="", help="工具庫資料夾（預設 config.json 的 packs.library，或 SYNOX 資料夾旁的 tools）")
    p.add_argument("--yes", action="store_true", help="看完報告直接在終端機核准")
    p.add_argument("--trust-publisher", default=None, metavar="NAME", help="T2 工具：明確輸入 pack.json 的 publisher 才裝")
    p.add_argument("--accept-warning", action="append", default=None, metavar="CODE", help=ACCEPT_WARNING_HELP)
    p = sub.add_parser("doctor", help="健康檢查")
    p.add_argument("--offline", action="store_true", help="不實際打 AI")
    p = sub.add_parser("workers", help="有名字的工作者（子 AI 的角色）：list｜show <名字>｜approve <名字>（在這台電腦親手核准）｜revoke <名字>")
    p.add_argument("workers_cmd", nargs="?", choices=["list", "show", "approve", "revoke"], default="list")
    p.add_argument("name", nargs="?", default="")
    p = sub.add_parser("data", help="資料版本：status（每份資料的版本、要不要升級）｜upgrade [--dry-run]（現在就升）")
    p.add_argument("data_cmd", choices=["status", "upgrade"])
    p.add_argument("--dry-run", action="store_true", help="只列出會做什麼，不改任何檔")
    p.add_argument("--json", action="store_true", help="輸出 JSON（給 AI／程式看）")
    p = sub.add_parser("stop", help="停掉正在跑的 bot（監工在跑也一起停、不會再開回來）")
    p.add_argument("--for-update", action="store_true", help="（Update.bat 用）連托盤一起停、等到真的結束，換檔才不會被鎖住")
    p = sub.add_parser("autostart", help="登入 Windows 時自動開 SYNOX：status（看）｜on（開；本人在電腦前確認）｜off（關）")
    p.add_argument("autostart_action", nargs="?", choices=["status", "on", "off", "resume"], default="status")
    sub.add_parser("supervise", help="（登入時的工作排程器用）監工：開 SYNOX、當掉就重開")
    p = sub.add_parser("service", help="開機服務（NSSM；開機就跑、不用登入、低權限）：status｜install｜uninstall｜start｜stop")
    p.add_argument("service_action", nargs="?", choices=["status", "install", "uninstall", "start", "stop", "repair"],
                   default="status")
    p.add_argument("--nssm", default="", help="官方 NSSM 2.24-101 的 zip 或 win64\\nssm.exe（預設看 tools\\nssm\\）")
    p.add_argument("--yes", action="store_true", help="（uninstall；Uninstall.bat 用）不再問一次")
    sub.add_parser("tray", help="系統匣小圖示（選裝：deps sync --add tray）")
    p = sub.add_parser("restart", help="（網頁的「重新啟動 SYNOX」用的）等舊的那支結束，再用 Start.bat 開")
    p.add_argument("--after-pid", required=True, type=int, help=argparse.SUPPRESS)
    p.add_argument("--created", default=None, help=argparse.SUPPRESS)
    p = sub.add_parser("install", help="裝一個 .synoxpack（安全檢查 → 核准 → 裝）")
    p.add_argument("file", help=".synoxpack 檔")
    p.add_argument("--yes", action="store_true", help="看完報告直接在終端機核准（同名已裝＝升級）")
    p.add_argument("--allow-downgrade", action="store_true",
                   help="升級時新版本不比裝著的新（一樣或比較舊）也照換")
    p.add_argument("--trust", choices=["core", "third-party"], default=None,
                   help="信任：core（跟出廠的一樣）｜third-party（預設；升級沒給＝沿用裝著那一份的）")
    p.add_argument("--trust-publisher", default=None, metavar="NAME",
                   help="T2 pack（有掃不到內容的執行檔／外部相依）：明確輸入 pack.json 的 publisher 才裝")
    p.add_argument("--runtime", choices=["container", "host"], default=None,
                   help="用容器（pack 有提供 runtime.container 時的預設）｜host（不用容器；升級沒給＝沿用）")
    p.add_argument("--accept-warning", action="append", default=None, metavar="CODE", help=ACCEPT_WARNING_HELP)
    p.add_argument("--details", action="store_true",
                   help="外觀包：套用檢查每一項都列（每個顏色、位置有沒有給；預設只列摘要與要注意的）")
    p.add_argument("--packs-dir", default="", help=argparse.SUPPRESS)
    p = sub.add_parser("filetype", help=".synoxpack 檔案關聯（圖示＋點兩下安裝；HKCU，不要管理員）")
    p.add_argument("filetype_cmd", choices=["register", "unregister", "status"])
    p = sub.add_parser("packs", help="pack 的鎖定狀態、重新核准、退回上一版")
    psub = p.add_subparsers(dest="packs_cmd")
    psub.add_parser("status", help="每個 pack 鎖了沒、有沒有被改過")
    q = psub.add_parser("lock", help="重跑宣告檢查與靜態掃描，過了就寫 packs.lock")
    q.add_argument("--approve", required=True, metavar="NAME", help="pack 的名字")
    q.add_argument("--trust", choices=["core", "third-party"], default=None,
                   help="信任（沒給＝沿用舊鎖的，沒有舊鎖＝third-party）")
    q.add_argument("--trust-publisher", default=None, metavar="NAME",
                   help="T2 pack：明確輸入 pack.json 的 publisher（舊鎖確認過同一個、沒變多就不用）")
    q.add_argument("--accept-warning", action="append", default=None, metavar="CODE", help=ACCEPT_WARNING_HELP)
    q.add_argument("--runtime", choices=["container", "host"], default=None,
                   help="用容器｜不用（沒給＝沿用舊鎖的）")
    q = psub.add_parser("runtime", help="改用容器／不用容器跑（只改 packs.lock 的 runtime）")
    q.add_argument("name", help="pack 的名字")
    q.add_argument("mode", choices=["container", "host"])
    q = psub.add_parser("rollback", help="把 packs/_removed/ 裡最近一份舊版搬回來、packs.lock 改回當時的")
    q.add_argument("name", help="pack 的名字")
    q = psub.add_parser("theme-check", help="外觀包的套用檢查：每個顏色、位置是有給、沿用預設、還是被忽略（只是提示）")
    q.add_argument("target", help="裝好的外觀包名字，或 pack 資料夾的路徑")
    q.add_argument("--details", action="store_true", help="每一項都列（預設只列摘要與要注意的）")
    q.add_argument("--json", action="store_true", help="輸出 JSON（給 AI／程式看）")
    p.set_defaults(dirs=None, packs_dir="")
    q = psub.add_parser("env", help="pack 的環境（runtime.python／node = auto）")
    esub = q.add_subparsers(dest="env_cmd", required=True)
    e = esub.add_parser("rebuild", help="重建 data/envs/<name>/（要網路，最多 10 分鐘）")
    e.add_argument("name", help="pack 的名字")

    p = sub.add_parser("link", help="連接這台電腦上的本機服務（不複製；只鎖宣告資料夾；寫入權預設關）")
    p.add_argument("folder", help="服務的資料夾（或它的宣告資料夾）")
    p.add_argument("--yes", action="store_true", help="看完報告直接在終端機確認")
    p.add_argument("--trust", choices=["core", "third-party"], default=None, help="信任（預設 third-party）")
    p.add_argument("--trust-publisher", default=None, metavar="NAME",
                   help="一字不差輸入 pack.json 的 publisher（連接的服務每次都要；沒給就問）")
    p.add_argument("--accept-warning", action="append", default=None, metavar="CODE", help=ACCEPT_WARNING_HELP)
    p = sub.add_parser("unlink", help="取消連接一個本機服務（不碰服務的任何檔）")
    p.add_argument("name", help="名字（python -m synox links 看得到）")
    p = sub.add_parser("links", help="連接的本機服務：狀態｜show <名字>｜reapprove <名字>｜writer <名字> on|off｜"
                                     "output-alive <名字> on|off")
    p.add_argument("links_cmd", nargs="?", default="status",
                   choices=["status", "show", "reapprove", "writer", "output-alive"])
    p.add_argument("name", nargs="?", default=None)
    p.add_argument("state", nargs="?", default=None, choices=["on", "off"])
    p.add_argument("--trust-publisher", default=None, metavar="NAME", help="reapprove：一字不差輸入 pack.json 的 publisher")
    p.add_argument("--accept-warning", action="append", default=None, metavar="CODE", help=ACCEPT_WARNING_HELP)

    p = sub.add_parser("connect", help="在這台電腦上設定一個 pack 的帳號（存進保管箱，密碼不經聊天）")
    p.add_argument("pack", help="pack 的名字，例如 apple-reminders")
    p.add_argument("--user", type=int, default=None, help="伺服器版：替哪個 Telegram id 設定（預設擁有者）")
    p.add_argument("--clear", action="store_true", help="清掉存的帳號")
    p = sub.add_parser("discord", help="Discord 通道：token（存 bot token 進保管箱）｜pair（擁有者配對）")
    p.add_argument("discord_cmd", choices=["token", "pair"])
    p.add_argument("--bot", default="", metavar="NAME",
                   help="哪個 bot（config.json 的 channels.discord.bots.<名字>）；不寫＝default（舊的單一 bot 寫法）")
    p.add_argument("--clear", action="store_true",
                   help="discord token --clear：從保管箱刪掉這個 bot 的 token（要作廢舊 token 還是要到 Developer Portal 按 Reset Token）")
    p = sub.add_parser("stepup", help="手機驗證器：setup（設定）｜status（狀態）｜reset（重設）")
    p.add_argument("stepup_cmd", choices=["setup", "status", "reset"])
    p.add_argument("--user", type=int, default=None, help="伺服器版：替哪個 Telegram id（預設擁有者）")
    p = sub.add_parser("import-legacy", help="把另一個助理的設定轉進 soul.md（schedule-rules＝排程規則→習慣與規則；不加 --apply 只印）")
    p.add_argument("import_kind", choices=["schedule-rules"])
    p.add_argument("--from", dest="import_from", required=True, metavar="FILE", help="要轉的 JSON 檔")
    p.add_argument("--apply", action="store_true", help="真的寫進 soul.md（沒加＝乾跑，只印會寫哪幾行）")
    p = sub.add_parser("update", help="SYNOX 有沒有新版：--check（只看）｜--weekly on|off（每週檢查）｜換檔用 Update.bat")
    p.add_argument("--check", action="store_true",
                   help="問 GitHub 最新的正式版與測試版（只看，不下載、不安裝；不加也一樣）")
    p.add_argument("--weekly", choices=["on", "off"], default=None, help="每週自己看一次（預設 off）")
    p.add_argument("--prepare", action="store_true", help=argparse.SUPPRESS)         # Update.bat 用：下載＋驗證＋解到暫存
    p.add_argument("--allow-unsigned", action="store_true", help=argparse.SUPPRESS)  # Update.bat -AllowUnsigned
    p.add_argument("--from-zip", default=None, metavar="ZIP", help=argparse.SUPPRESS)  # Update.bat -FromZip（先測更新）
    p.add_argument("--include-prerelease", action="store_true",
                   help="這一次「有新版」也算測試版（beta／alpha）；--prepare（Update.bat -IncludePrerelease）也一樣")
    p.add_argument("--channel", choices=["stable", "preview"], default=None,
                   help="更新通道：stable＝只提醒正式版（預設）｜preview＝也提醒測試版（Update.bat 也會裝測試版）")
    p.add_argument("--rollback", action="store_true", help="說明怎麼退回上一版（Update.bat -Rollback）")
    p = sub.add_parser("deps", help="套件跟這版要的一不一樣：status（只看）｜sync（補裝；啟動時也會自動做）")
    p.add_argument("deps_action", nargs="?", choices=["status", "sync"], default="status")
    p.add_argument("--add", action="append", default=None, metavar="組",
                   help="sync：多記一組選裝組（例如 llop），之後換版本也會幫你補")
    p.add_argument("--remove", action="append", default=None, metavar="組", help="sync：不要再補這一組")
    p = sub.add_parser("open", help="在這台電腦上打開網頁介面（沒在跑就先開 SYNOX；跟 web-login 一樣）")
    sub.add_parser("about", help="SYNOX 的版本、授權、裝在哪裡")
    p = sub.add_parser("selfcheck", help="程式檔自檢：跟發佈時簽好的檔案清單比對（ADR 0080；只讀）")
    p.add_argument("--json", action="store_true", help="印 JSON")
    p = sub.add_parser("tips", help="隨機一則使用小提示")
    p.add_argument("--all", action="store_true", help="列出全部小提示")
    sub.add_parser("sentinel", help="提醒哨兵：SYNOX 沒開時照樣跳提醒（登入 Windows 時自動啟動；開著時讓位）")
    p = sub.add_parser("remind-window", help="打開電腦提醒視窗（平常由 SYNOX／哨兵自己開）")
    p.add_argument("--demo", action="store_true", help="跳一張試看看的卡（不碰 SYNOX 的資料）")
    p = sub.add_parser("inbox", help="收件夾：list（開給誰）｜allow <名字>（開）｜deny <名字>（關、清掉沒讀的）")
    p.add_argument("inbox_cmd", nargs="?", default="list", choices=["list", "allow", "deny"])
    p.add_argument("name", nargs="?", default=None)
    from synox.hub import cli as hub_cli
    hub_cli.add_parsers(sub)                     # 外部入口：call、do、task、mcp、hub（ADR 0071；synox/hub/cli.py）
    from synox import brand
    brand.add_quiet_flags(sub, [c for c in brand.BANNER_COMMANDS if c])
    args = parser.parse_args(argv)
    handlers = {"run": cmd_run, "console": cmd_console, "wizard": cmd_wizard, "doctor": cmd_doctor, "data": cmd_data, "workers": cmd_workers,
                "stop": cmd_stop, "autostart": cmd_autostart, "supervise": cmd_supervise, "tray": cmd_tray,
                "service": cmd_service,
                "restart": cmd_restart,
                "install": cmd_install, "packs": cmd_packs, "connect": cmd_connect, "discord": cmd_discord, "web-login": cmd_web_login, "install-here": cmd_install_here,
                "stepup": cmd_stepup, "link": cmd_link, "unlink": cmd_unlink, "links": cmd_links,
                "open": cmd_open, "about": cmd_about, "tips": cmd_tips, "selfcheck": cmd_selfcheck,
                "init": cmd_init, "tools": cmd_tools, "filetype": cmd_filetype, "update": cmd_update, "deps": cmd_deps,
                "sentinel": cmd_sentinel, "remind-window": cmd_remind_window, "import-legacy": cmd_import_legacy}
    handlers["inbox"] = cmd_inbox
    handlers.update(hub_cli.HANDLERS)
    if args.cmd in brand.BANNER_COMMANDS:
        brand.show_banner(args.cmd, quiet=args.quiet)
    if args.cmd not in handlers:
        parser.print_help()
        return 1
    try:
        return handlers[args.cmd](args)
    except ImportError as e:
        if not _broken_package(e):
            raise
        logging.exception("[SYNOX] a package in .venv is damaged")
        print(BROKEN_PACKAGE.format(error=f"{type(e).__name__}: {e}"))
        return 3


BROKEN_PACKAGE = ("❌ SYNOX 的 Python 套件壞了（{error}）。\n"
                  "   多半是 SYNOX 開著的時候換過套件、換到一半。怎麼修：關掉所有 SYNOX 視窗 → 點兩下 Setup.bat"
                  "（會先檢查並把壞掉的套件同版本重裝）。還不行：點兩下 Uninstall.bat 選「2 移除環境」→ 再點 Setup.bat。"
                  "設定、資料、工具都不會動。")


def _broken_package(e: ImportError) -> bool:
    """這個 ImportError 是 .venv 裡的套件壞掉（不是 SYNOX 自己的程式）：錯誤裡的檔案在 site-packages。"""
    where = str(getattr(e, "path", "") or "") + " " + str(e)
    return "site-packages" in where


if __name__ == "__main__":
    sys.exit(main())
