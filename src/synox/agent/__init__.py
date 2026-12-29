"""
AI 助理：

  /ai <人話>     跟 AI 說（私訊裡直接打字也一樣：dispatcher 的 fallback）
  /ai_usage      用了多少（擁有者：data/llm_usage.json 全部；成員：自己這個月與額度）
  /ai_reset      忘掉這個聊天的對話紀錄
  /ai_approve    確認卡按鈕綁的節點（不用自己打）；備援「先問我」卡（agent/fallback_card.py）的按鈕也綁在這裡
  /ai_budget     伺服器版、管理員：替某個人設每月 AI 額度（美元）
  /ai_stop       叫 AI 停下正在做的事（再打一次＝強制停）；config agent.steering 開著才有（docs/adr/0051，agent/stop.py）
  /ai_retry_list 排著等 AI 恢復的事（可以取消）；config agent.deferred 開著才有（docs/adr/0053，agent/deferred.py）

誰能用：個人版只有擁有者（群組 agent 是 owner_only）；伺服器版成員以上（群組 role=成員，訪客看不到）。
只能在私訊用（agent 群組 private_only）：Telegram 群組裡打 /ai、/ai_reset 一律被 SDK 擋（Discord 頻道 AI 另走 agent/room.py）。
「這個人的自由文字要不要交給 AI」也問同一個 authorize（AgentFallback.accepts），不另外寫一套判斷。
伺服器版成員有每月額度（agent/budget.py）；AI 拿到的工具只有 ai_decision 對「他」放行的（loop.ai_decision）。
agent 群組本身不給 AI 當工具（HIDDEN_GROUPS）。
"""

from __future__ import annotations

import os
from typing import Optional

from isdtelekit.core.dispatcher import FALLBACK, Route
from isdtelekit.core.registry import DANGER, ROUTINE, TYPED, WRITE

from synox import policy
from synox.agent.approve import PREFIX, ApprovalDesk
from synox.agent.budget import EXHAUSTED, MemberBudget
from synox.agent.loop import AgentLoop, ai_decision
from synox.llm.base import ChatAdapter
from synox.packs.loader import group_policy

NOT_SET = ("🤖 還沒設定 AI（config.json 的 llm.kind 是 none）。\n"
           "重跑 Setup.bat 選一個 AI 來源；不用 AI 也可以，指令照樣能用（/help）。")


class AgentFallback:
    """私訊裡的自由文字 → AI（authorize 過 /ai 那個節點的人；排程造的不收）。AI 一輪丟到 app.tasks，不卡收訊的執行緒。"""

    def __init__(self, app, loop: AgentLoop):
        self.app = app
        self.loop = loop

    def accepts(self, user, chat_id: int, via: str) -> bool:
        if via == ROUTINE:
            return False
        node = self.app.registry.node("agent.ai")
        return node is not None and self.app.registry.authorize(user, node, TYPED, chat_id).allowed

    def handle(self, api, inbound, user, text: str, age: float) -> Route:
        from synox.guard.commands import intercept_code
        if intercept_code(self.app, api, inbound.chat_id, user, text):     # 只有 6 位數：當驗證碼處理，不送 AI
            return Route(FALLBACK, "unlock.on")
        route = self.app.dispatcher.log_route(inbound, text, Route(FALLBACK, "agent.ai"))
        bot = policy.current_bot()                   # 收訊的 bot：AI 那一輪在別的執行緒，要帶過去（工具清單照它過濾）
        attached = getattr(api, "attachments", None)   # 網頁對話的附件（web/uploads.py；只有網頁的 channel 有）
        quote = getattr(api, "reply_quote", None)      # 在回覆哪一則（agent/quote.py；目前只有網頁的 channel 有）
        from synox.agent import ask
        desk = ask.desk_of(self.app)
        question = desk.claim_reply(api, inbound.chat_id, user)
        if question is not None:                     # 回覆的是「我正在聽」那一則（docs/adr/0059）：這一句就是那個問題的答案
            quote = ask.quote_of(question)
        elif not quote and not attached:             # 只打了號碼或某個選項的原字（docs/adr/0079）＝按了那一顆
            typed = desk.claim_typed(api, inbound.chat_id, user, text)
            if typed is not None:
                text, quote = typed[0], ask.quote_of(typed[1])
        qkw = {"quote": quote} if quote else {}
        from synox.agent import media, steer
        # 輪中插話與中斷（docs/adr/0051）：驗證碼已經在最前面攔過了；AI 在跑時這一句接進那一輪（或叫停），不另開一輪。
        # 有附件、圖、引用的不插（排進佇列，下一輪才看；問題的答案也是引用）。agent.steering 關＝START，下面照舊。
        has_media = bool(attached) or bool(quote) or str(text or "").startswith(media.MEDIA_PREFIX)
        if steer.offer(self.loop, api, inbound.chat_id, user, text, has_media=has_media) in (steer.STOPPED,
                                                                                            steer.INJECTED):
            return route
        if attached:
            return self._attached(api, inbound, user, text, list(attached), bot, route, **qkw)
        file_id = media.telegram_image(inbound, text)
        if file_id is not None:                      # 私訊傳的照片（docs/adr/0021）：file_id 不當文字給 AI
            from synox.llm import vision
            loader = media.telegram_loader(api, [file_id], vision.limits_of(self.loop.llm))
            tk = self._ticket(api, inbound.chat_id, user, "", images=loader)
            self._start(lambda: policy.run_as(bot, self.loop.run_turn, api, inbound.chat_id, user, "",
                                              images=loader, **qkw, **tk), tk)
            return route
        pkw = {}
        if not quote and not str(text or "").startswith(media.MEDIA_PREFIX):
            from synox.agent import trigger_pick     # 觸發詞撞到（docs/adr/0079）：先問他要用哪個工具（或照記住的）
            what, pick = trigger_pick.check(self.app, self.loop, api, inbound.chat_id, user, text)
            if what == "ask":
                return route
            if pick is not None:
                pkw = {"pick": pick}
        tk = self._ticket(api, inbound.chat_id, user, text)
        self._start(lambda: policy.run_as(bot, self.loop.run_turn, api, inbound.chat_id, user, text, **qkw, **pkw,
                                          **tk), tk)
        return route

    def _ticket(self, api, chat_id: int, user, text: str, **kw) -> dict:
        """佇列（docs/adr/0051）：在收訊的這一刻佔位，執行緒誰先起來都照到達順序跑。插話關著＝{}（呼叫跟以前一字不差）。"""
        ticket = self.loop.reserve(api, chat_id, user, text, **kw)
        return {"ticket": ticket} if ticket is not None else {}

    def _start(self, fn, tk: dict) -> None:
        start_turn(self.app, self.loop, fn, tk)


    def _attached(self, api, inbound, user, text: str, items, bot, route, **qkw) -> Route:
        """網頁附件：圖片照 ADR 0021 走看圖（vision.prepare 去中繼資料、擋大小）；表格／文件／文字檔轉成文字給這一輪。"""
        from synox.llm import vision
        from synox.web import uploads
        pics = [i for i in items if i.kind == uploads.IMAGE]
        blocks, problems = uploads.blocks_for_ai([i for i in items if i.kind != uploads.IMAGE])
        if problems:
            api.send_message(inbound.chat_id, "📎 " + "\n".join(problems))
        loader = None
        if pics:
            limits = vision.limits_of(self.loop.llm)

            def loader():
                big = [p.name for p in pics if p.size > limits["max_bytes"]]
                parts, more = vision.prepare_all([p.data for p in pics if p.size <= limits["max_bytes"]], limits)
                return parts, [f"「{n}」超過 {limits['max_bytes'] // 1048576} MB，沒有送給 AI。" for n in big] + more
            loader.count = len(pics)
        if loader is None and not blocks:
            if not text.startswith("（使用者只傳了附件"):
                tk = self._ticket(api, inbound.chat_id, user, text)
                self._start(lambda: policy.run_as(bot, self.loop.run_turn, api, inbound.chat_id, user, text,
                                                  **qkw, **tk), tk)
            return route
        tk = self._ticket(api, inbound.chat_id, user, text, images=loader, files=blocks)
        self._start(lambda: policy.run_as(bot, self.loop.run_turn, api, inbound.chat_id, user, text,
                                          images=loader, files=blocks, **qkw, **tk), tk)
        return route


def start_turn(app, loop, fn, tk: dict) -> None:
    """app.tasks.run(fn)；開不了執行緒就放掉佔好的位（docs/adr/0051：不然這段對話之後的每一句都卡在它後面），再往外丟。"""
    try:
        app.tasks.run(fn, name="agent-turn")
    except BaseException:
        ticket = tk.get("ticket")
        lane = getattr(loop, "_lanes", None)
        if ticket is not None and lane is not None:
            lane.drop(ticket)
        raise


def install(app, adapter: Optional[ChatAdapter], config) -> Optional[AgentLoop]:
    from synox.packs import kit
    kit.install_log_redaction()                     # [ROUTE]／[AGENT] 行的 token 樣式一律遮掉（審查 A #7）
    registry = app.registry
    server = getattr(config, "mode", "personal") == "server"
    # private_only：群組裡打 /ai 不行（跟 /web 一樣）——AI 拿得到這個人的私人工具與記憶，不能在多人看得到的地方用
    registry.ensure_group("agent", "🤖 AI 助理", "跟 AI 說人話，它替你按指令（危險的會先問你）", bare=True,
                          private_only=True, **group_policy(app, "member", server))
    g = registry.group("agent")
    llm = getattr(config, "llm", {}) or {}
    desk = ApprovalDesk(app)
    app.extras["synox_approval_desk"] = desk        # cli pack 的 needs_confirm 也用這張卡（packs/loader.py、packs/confirm.py）
    budget = MemberBudget(app, config) if server else None
    app.extras["synox_budget"] = budget
    app.extras["synox_agent"] = None
    set_adapter(app, adapter, config)                # 同一個函式也給網頁設定頁「存起來」用：換了立刻生效，不用重開
    from synox import procs
    on_stop = getattr(app, "on_stop", None)
    if isinstance(on_stop, list):                    # 關 SYNOX：還在跑的 claude（與帳本上其他子程序）整棵樹收掉（docs/adr/0064）
        on_stop.append(lambda _app: procs.kill_all("shutdown"))

    def cur() -> Optional[AgentLoop]:               # 指令每次都看現在的（設定頁可能剛換過 AI 來源）
        return app.extras.get("synox_agent")

    def cmd_ai(api, chat_id, user, args):
        loop = cur()
        if loop is None:
            api.send_message(chat_id, NOT_SET)
            return
        if not args:
            api.send_message(chat_id, "跟我說人話就好，例如：/ai 幫我記一筆 80 元咖啡\n（私訊裡直接打字也可以）")
            return
        bot = policy.current_bot()
        text = " ".join(args)
        from synox.agent import steer
        if steer.enabled_for(loop):
            from synox.guard.commands import intercept_code
            if intercept_code(app, api, chat_id, user, text):     # 跟私訊打字同一條規矩：6 位數永遠不經 AI
                return
            # 只有人打進來的才能當「途中補充」或停用詞；排程到點跑的 /ai 照順序排隊（docs/adr/0051）
            if steer.from_person() and steer.offer(loop, api, chat_id, user, text) in (steer.STOPPED,
                                                                                         steer.INJECTED):
                return
        ticket = loop.reserve(api, chat_id, user, text)
        tk = {"ticket": ticket} if ticket is not None else {}
        start_turn(app, loop, lambda: policy.run_as(bot, loop.run_turn, api, chat_id, user, text, **tk), tk)

    def line(label, b):
        return f"{label}：{b.get('calls', 0)} 次，輸入 {b.get('input', 0):,} / 輸出 {b.get('output', 0):,} token"

    def cmd_usage(api, chat_id, user, args):
        loop = cur()
        if loop is None:
            api.send_message(chat_id, NOT_SET)
            return
        if budget is not None and not budget.exempt(user):
            s = budget.book(user.tg_id).summary()
            used, limit = budget.month_usd(user.tg_id), budget.limit(user.tg_id)
            api.send_message(chat_id, "\n".join([
                f"🤖 {loop.adapter.name}", line("今天", s["today"]), line("這個月", s["month"]),
                f"這個月的額度：用了約 US${used:.2f}／US${limit:.2f}" + ("（用完了）" if used >= limit else "")]))
            return
        s = loop.usage.summary()
        api.send_message(chat_id, "\n".join([f"🤖 {loop.adapter.name}（每輪最多 {loop.max_steps} 步）",
                                             line("今天", s["today"]), line("這個月", s["month"]),
                                             line("全部", s["total"])]))

    def cmd_reset(api, chat_id, user, args):
        loop = cur()
        n, note = loop.reset_with_note(chat_id, user, getattr(api, "thread", None)) if loop is not None else (0, "")
        # 存檔裡的那段沒刪成（docs/adr/0049）才多一行照實說；平常回覆字一字不改
        api.send_message(chat_id, f"🤖 好，忘掉這裡的對話紀錄了（{n // 2} 輪）。" + (f"\n{note}" if note else ""))

    def cmd_approve(api, chat_id, user, args):
        api.send_message(chat_id, "這是 AI 確認卡的按鈕用的，不用自己打。")

    def cmd_stop(api, chat_id, user, args):
        from synox.agent import stop
        loop = cur()
        if loop is None or not getattr(loop, "steering", False):
            api.send_message(chat_id, stop.NOTHING)
            return
        stop.request(loop, api, chat_id, user, source="command")

    def cmd_budget(api, chat_id, user, args):
        if len(args) != 2 or not args[0].isdigit():
            api.send_message(chat_id, "用法：/ai_budget <使用者 id> <每月美元>（例如 /ai_budget 12345 5；"
                                      "default＝改回預設）")
            return
        target = int(args[0])
        if args[1].lower() == "default":
            budget.set_limit(target, None)
        else:
            try:
                usd = float(args[1])
            except ValueError:
                api.send_message(chat_id, "❌ 金額要是數字（美元）。")
                return
            if usd < 0:
                api.send_message(chat_id, "❌ 金額不能是負的。")
                return
            budget.set_limit(target, usd)
        api.send_message(chat_id, f"🤖 {target} 每月 AI 額度：US${budget.limit(target):.2f}"
                                  f"（這個月用了約 US${budget.month_usd(target):.2f}）")

    g.leaf("ai", cmd_ai, "跟 AI 說人話", usage="<你想做的事>", effect=WRITE)
    g.leaf("ai_usage", cmd_usage, "AI 用了多少")
    g.leaf("ai_reset", cmd_reset, "忘掉這裡的對話紀錄", effect=WRITE)
    g.leaf("ai_approve", cmd_approve, "（確認卡的按鈕，不用自己打）", effect=DANGER, ai=False)
    from synox.agent import steer as steer_mod
    if steer_mod.enabled(agent_settings(config)):   # 輪中插話與中斷（docs/adr/0051）：關著時 /help 逐字照舊
        from synox.agent import stop as stop_mod
        g.leaf("ai_stop", cmd_stop, "叫 AI 停下正在做的事（再打一次＝強制停）", effect=WRITE, ai=False,
               interactive=True)
        registry.bind_callback(stop_mod.STOP_PREFIX, "agent.ai_stop", stop_mod.on_button(cur, app))
    if server:
        g.leaf("ai_budget", cmd_budget, "設某個人每月的 AI 額度（美元）", usage="<id> <美元|default>",
               effect=WRITE, role=app.users.top_role, ai=False)
    registry.bind_callback(PREFIX, "agent.ai_approve", desk.on_button)
    from synox.agent import ask as ask_mod
    ask_desk = ask_mod.AskDesk(app)                  # AI 問使用者的按鈕（docs/adr/0059）：綁 agent.ai＝跟打字給 AI 同一個權限
    app.extras["synox_ask_desk"] = ask_desk
    registry.bind_callback(ask_mod.PREFIX, "agent.ai", ask_desk.on_button)
    from synox.agent import trigger_pick as trigger_mod
    trigger_desk = trigger_mod.desk_of(app)          # 觸發詞撞到時的選擇（docs/adr/0079）：同樣綁 agent.ai
    registry.bind_callback(trigger_mod.PREFIX, "agent.ai", trigger_desk.on_button)
    from synox.agent.fallback_card import PREFIX as FALLBACK_PREFIX, FallbackDesk
    fallback = FallbackDesk(app)                     # 備援的「先問我」卡（llm.waterfall.mode=ask，docs/adr/0046）
    app.extras["synox_fallback_desk"] = fallback
    registry.bind_callback(FALLBACK_PREFIX, "agent.ai_approve", fallback.on_button)
    return cur()


def set_adapter(app, adapter: Optional[ChatAdapter], config) -> Optional[AgentLoop]:
    """設定 AI 來源（啟動時，以及網頁設定頁「存起來」時）：對話助理與常駐助理一起換，立刻生效。

    - adapter=None ＝ 不用 AI：拿掉私訊的自由文字出口，指令照舊。
    - 原本就有 AgentLoop ＝ 只換它的 adapter（對話紀錄、用量、確認卡都留著；頻道型 bot 的 RoomAgent 讀 base.adapter，跟著換）。
    - 原本沒有（之前是「先不用 AI」）＝ 現在才建。注意：啟動時沒有 AI 就沒建的 Discord 頻道 AI（room.install_for）
      要重開 SYNOX 才會出現。
    """
    llm = getattr(config, "llm", {}) or {}
    agent = agent_settings(config)                    # config 的 agent 區塊（追蹤，docs/adr/0048）
    loop = app.extras.get("synox_agent")
    if adapter is None:
        if loop is not None:
            app.dispatcher.fallback = None
        loop = None
    elif loop is not None:
        loop.adapter = adapter
        loop.max_steps = int(llm.get("max_steps", loop.max_steps))
        loop.llm = dict(llm)                            # 完成宣稱檢查等設定（docs/adr/0008）跟著換
        loop.agent = dict(agent)
    else:
        desk = app.extras["synox_approval_desk"]
        loop = AgentLoop(app, adapter, max_steps=int(llm.get("max_steps", 6)),
                         history_turns=int(llm.get("history_turns", 6)), desk=desk,
                         budget=app.extras.get("synox_budget"), llm=llm, agent=agent)
        desk.on_done = loop.note
        app.dispatcher.fallback = AgentFallback(app, loop)
    app.extras["synox_agent"] = loop
    _memory(app, loop, agent, config)
    _deferred_adapter(app, adapter, agent)
    from synox.agent import deferred as _deferred
    rel = _deferred.of(app)
    if rel is not None:                                 # 換了來源：排著的退避與暫停歸零、馬上探測（docs/adr/0053）
        rel.source_changed()
        rel.poke()
    rt = getattr(app, "extras", {}).get("synox_runtime")
    if rt is not None:                                  # 常駐助理（母 session）用同一個 adapter
        rt.mother.adapter = adapter
    return loop


def _memory(app, loop: Optional[AgentLoop], agent: dict, config) -> None:
    """AI 對話記憶存檔（docs/adr/0049）：agent.persist_memory 開著而且有保管箱＝接上 MemoryStore（data/agent_memory/）；
    關掉＝拿掉（檔不刪，但「忘掉」照樣從檔裡刪那段：scrubber）；沒有保管箱＝不存（只在記憶體、重開就忘，跟以前一樣；不寫明文的退路）。頻道 AI 不經這裡（永遠不存）。"""
    if loop is None:
        return
    import logging
    from synox.agent import memory_store
    vault = app.extras.get("vault") if hasattr(app, "extras") else None
    data_dir = getattr(config, "data_dir", None)
    if not data_dir:
        loop.set_memory(None)
        loop.set_scrubber(None)
        return
    if not memory_store.enabled(agent):
        loop.set_memory(None)                             # 關掉＝不讀不寫；但 /ai_reset 等「忘掉」照樣從已經存在的檔裡刪掉那段
        current = getattr(loop, "_scrub", None)
        if vault is None:
            loop.set_scrubber(None)
        elif current is None or getattr(current, "_vault", None) is not vault:
            loop.set_scrubber(memory_store.MemoryStore(data_dir, vault, history_turns=loop.history_turns,
                                                       days=memory_store.days_of(agent)))
        return
    loop.set_scrubber(None)
    if vault is None:
        if loop.memory is not None or not getattr(loop, "_memory_warned", False):
            logging.warning("[AGENT] AI conversation memory is not saved (no vault): it is forgotten on restart")
            loop._memory_warned = True
        loop.set_memory(None)
        return
    days = memory_store.days_of(agent)
    current = loop.memory
    if current is not None and current.folder == os.path.join(data_dir, memory_store.FOLDER) \
            and getattr(current, "_vault", None) is vault:
        current.days = days                               # 設定頁存了別的設定：同一個保管箱就沿用（讀過的人不重讀）
        current.history_turns = loop.history_turns
        return
    loop.set_memory(memory_store.MemoryStore(data_dir, vault, history_turns=loop.history_turns, days=days))


def _deferred_adapter(app, adapter, agent: dict) -> None:
    """AI 延後工作（docs/adr/0053）：開著時 Claude Code（含備援裡的）的內建重試調成 agent.deferred_claude_retries
    （「馬上再試」只在 adapter 這一層）；換了來源＝「AI 現在能不能用」重新算。關著＝不動 adapter（不傳 env，跟以前一樣）。"""
    from synox.agent import aicall, deferred
    if not deferred.enabled(agent):
        return
    from synox.llm.router import claude_members
    for member in claude_members(adapter):
        member.internal_retries = deferred.setting(agent, "deferred_claude_retries")
        member.classify_errors = True                 # 錯誤帶種類只在開著時（關著＝Claude Code 的錯誤照舊沒有種類）
    aicall.health_of(app).reset()


def agent_settings(config) -> dict:
    """config 的 agent 區塊（SynoxConfig.agent，沒寫的鍵已經補上預設值）；沒有這一塊的設定物件（測試的裸物件）＝{}（全關）。"""
    value = getattr(config, "agent", None)
    return dict(value) if isinstance(value, dict) else {}


def prompt_chars(app, user) -> int:
    """這個人每一輪固定要送的提示有多長（字元）：系統提示＋工具規格＋soul.md 上限（本地模型的 context 建議用）。
    還沒有 AgentLoop（現在不用 AI）就臨時建一個只算長度的（不叫 AI）。"""
    loop = app.extras.get("synox_agent")
    if loop is None:
        loop = AgentLoop(app, None)
    return loop.prompt_chars(user)


__all__ = ["AgentLoop", "ApprovalDesk", "EXHAUSTED", "MemberBudget", "ai_decision", "install"]
