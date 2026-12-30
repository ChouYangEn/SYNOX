"""
`/private on|off`（ADR 0078）：隱私瀏覽模式的開關。掛在 agent 群組（bare）：指令就是 `/private`，權限跟 `/ai` 同一個群組
（私訊、擁有者／成員）；另外只收人（callers human）、不給 AI（ai=False）。

開的條件（缺一個就不開，回一句為什麼）：
- 通道是網頁或終端機，來源是人、`local` 為真（終端機一定是；網頁要過 `guard.web_api.is_local`）；
- 擁有者本人；私訊（chat_id 就是他）；
- 網頁：一般的對話段（不是工具頁、常駐助理）。

開了：登記一段（privacy.Sessions），網頁的 WebChannel 之後送的都標這一段（`use_private`）；終端機把 ConsoleChannel 的
thread 設成這一段的代號。關（或到期）：每個 on_end——AI 忘掉那段記憶、網頁拿掉那段的訊息、終端機拿掉 thread。
"""

from __future__ import annotations

import logging
import time

from isdtelekit.core.registry import WRITE

from synox import privacy
from synox.privacy import texts

TOOLS_CHAT, MOTHER_CHAT = "tools", "mother"      # 跟 web/chats.py 同一份（這裡不 import 網頁）


def _ai_line(app, lang: str) -> str:
    loop = (getattr(app, "extras", None) or {}).get("synox_agent")
    if loop is None or getattr(loop, "adapter", None) is None:
        return texts.t("ai_none", lang)
    try:
        from synox.agent.skillload import remote_source
        return texts.t("ai_remote" if remote_source(loop.adapter) else "ai_local", lang)
    except Exception:
        return texts.t("ai_remote", lang)              # 看不出來＝當作遠端（說得比較嚴）


def problem(app, api, chat_id, user) -> str:
    """能不能在這裡開（"" ＝可以；不然是給人看的那個 key）。"""
    from synox.guard import origin as guard_origin
    channel = str(getattr(api, "channel_name", "") or "")
    o = guard_origin.current()
    if channel not in privacy.CHANNELS or o.kind != channel or not o.human or o.local is not True:
        return "where"
    if getattr(api, "hub_task", None):
        return "where"
    try:
        uid = int(getattr(user, "tg_id", 0) or 0)
        mine = uid and int(chat_id) == uid
    except (TypeError, ValueError):
        mine = False
    if not mine:
        return "chat"
    if not app.registry.is_owner(user):
        return "owner"
    if channel == "web" and str(getattr(api, "chat", "") or "") in ("", TOOLS_CHAT, MOTHER_CHAT):
        return "chat"
    return ""


def start(app, api, chat_id, user):
    """開（已經檢查過 problem）。回 (Session, 是不是新開的)。"""
    from synox.guard import origin as guard_origin
    reg = privacy.of(app)
    channel = str(getattr(api, "channel_name", "") or "")
    base = str(getattr(api, "chat", "") or "") if channel == "web" else ""
    surface = guard_origin.current().surface if channel == "web" else "console"
    before = reg.find(channel, user.tg_id, base)
    s = reg.start(channel, user.tg_id, int(chat_id), base, surface, api=api if channel == "console" else None)
    if channel == "console":
        try:
            setattr(api, "thread", s.tag)             # ConsoleChannel 沒有 thread：之後這個終端機的每一輪都在這一段
        except Exception:
            reg.end(s.tag, privacy.OFF)
            raise
    use = getattr(api, "use_private", None)
    if callable(use):
        use(s.tag)                                    # 網頁：這個通道之後送的（含下面那一句）都標這一段
    loop = (getattr(app, "extras", None) or {}).get("synox_agent")
    if loop is not None:
        loop.reset(int(chat_id), user, s.tag)          # 乾淨的起點（同一個代號不會重用，保險）
    return s, before is None


def install(app, config=None) -> privacy.Sessions:
    """建登記表、log 遮罩、/private 指令、SYNOX 停下來時全部結束。重複叫回同一份。"""
    reg = privacy.of(app)
    if reg is not None:
        return reg
    reg = privacy.Sessions()
    app.extras[privacy.EXTRAS_KEY] = reg
    privacy.install_log_filter(reg)
    try:                                              # 上次當掉留下的私密輸出檔（data/job_quiet；正在跑的不碰）
        from synox.packs import quiet_jobs
        data_dir = getattr(config, "data_dir", None) or getattr(getattr(app, "config", None), "data_dir", None)
        if data_dir:
            quiet_jobs.purge(data_dir)
    except Exception:
        logging.exception("[PRIVACY] could not purge leftover private output files (ignored)")

    def forget(s: privacy.Session, reason: str) -> None:
        loop = app.extras.get("synox_agent")
        if loop is not None:
            loop.reset(s.chat_id, None, s.tag)
        if s.channel == "console" and s.api is not None:
            api = s.api
            if getattr(api, "thread", None) == s.tag:
                try:
                    delattr(api, "thread")
                except AttributeError:
                    pass
            if reason != privacy.OFF:                 # /private off 自己會說；到期的在終端機印一行
                try:
                    api.send_message(s.chat_id, texts.t("ended_" + reason, texts.lang_of(), hours=privacy.MAX_S // 3600))
                except Exception:
                    logging.exception("[PRIVACY] could not tell the terminal that private browsing ended (ignored)")
    reg.on_end.append(forget)

    on_stop = getattr(app, "on_stop", None)
    if isinstance(on_stop, list):
        on_stop.append(lambda _app: (reg.end_all(privacy.STOPPED), reg.stop_timer()))

    def cmd_private(api, chat_id, user, args):
        lang = texts.lang_of()
        word = str(args[0]).strip().lower() if args else ""
        if word not in ("", "on", "off", "status") or len(args) > 1:
            api.send_message(chat_id, texts.t("usage", lang))
            return
        s = privacy.session_of(app, api)
        if word in ("", "status"):
            if s is None:
                api.send_message(chat_id, texts.t("not_on", lang))
                return
            now = time.time()
            left = max(0, min(s.last + privacy.IDLE_S, s.started + privacy.MAX_S) - now)
            api.send_message(chat_id, texts.t("status_on", lang, mins=int((now - s.started) // 60),
                                              left=int(left // 60)))
            return
        if word == "off":
            if s is None:
                api.send_message(chat_id, texts.t("not_on", lang))
                return
            reg.end(s.tag, privacy.OFF)
            note = getattr(api, "private_note", None)  # 網頁：這一句不存（也不標已經結束的那段）
            if callable(note):
                note(texts.t("off", lang))
            else:
                api.send_message(chat_id, texts.t("off", lang))
            return
        why = problem(app, api, chat_id, user)
        if why:
            api.send_message(chat_id, texts.t(why, lang))
            return
        if s is not None:
            api.send_message(chat_id, texts.t("already", lang))
            return
        s, _new = start(app, api, chat_id, user)
        api.send_message(chat_id, texts.t("on", lang, idle=privacy.IDLE_S // 60, ai=_ai_line(app, lang)))

    registry = app.registry
    if registry.node("agent") is None:              # 沒經 agent.install（測試）：跟它一樣的群組（私訊、擁有者）
        registry.ensure_group("agent", "🤖 AI 助理", "跟 AI 說人話，它替你按指令（危險的會先問你）", bare=True,
                              private_only=True, owner_only=True)
    group = registry.group("agent")
    node = group.leaf(privacy.COMMAND, cmd_private, "隱私瀏覽：這一段之後的對話不存（on／off）",
                      usage="on|off", effect=WRITE, ai=False)
    from synox import guard
    gate = guard.of(app)
    if gate is not None and gate.scope is not None:
        gate.scope.restrict(node.path, callers=("human",))
    return reg


__all__ = ["install", "problem", "start"]
