"""
核准卡：AI 想做危險的事（effect=DANGER、包著危險指令的排程、要驗證碼的）時，不直接做，送一張卡給使用者：

    ⚠️ AI 想執行：/note_clear
    全部筆記都刪掉
    （10 分鐘內有效）
    [✅ 執行] [❌ 取消]

- 按鈕綁在 agent.ai_approve 節點上（registry.bind_callback("agent_ok:", "agent.ai_approve", …)）：
  dispatcher 先以按的人身分 authorize 那個節點；ai_approve 是 DANGER，所以按鈕也有 SDK 的 button_ttl。
- 別人按了你的卡（群組、頻道裡看得到同一則訊息時）：先 take，不是他的就只回「這不是你的按鈕」，
  不拿掉按鈕、不作廢卡；過期、不認得、本人按了才拿掉按鈕。
- 卡一律送「下令的那個人」的私訊（chat_id 換成 user.tg_id）；在群組下的指令，群組裡只留一句「卡已私訊給你」。
- 卡片背後的資料放在 SDK 的 Pending：隨機 token、有主人、有期限（Timing.confirm_ttl）、用一次就沒了；重啟後舊卡按不動。
- 按 ✅：再用 via=BUTTON 對**要執行的那個節點** authorize 一次（這時是人按的，不是 AI），通過才用真的 api 執行——
  輸出直接給使用者；要驗證碼的指令這時會照常問碼（驗證碼永遠不經 AI）。
- 工具自己要確認（needs_confirm，SDK P3；packs/confirm.py）：request_tool_confirm() 出同一種卡（why＝工具給的 summary，
  人打字或 AI 呼叫都一樣），payload 多一個一次性確認憑證與 rerun。按 ✅ 一樣先 authorize，再 rerun（同一組參數，
  帶憑證；loader 驗過才給子程序 SYNOX_CONFIRMED=1）；按 ❌ 作廢憑證。
- AI 發的卡（規劃 11.10，agent/wake.py）：卡記得是哪個 AgentLoop 發的（waker：loop 直接出的卡帶 waker=self；
  經 AI 呼叫的工具回 needs_confirm 出的卡，從 CaptureApi.waker 拿）。按 ✅ 用 CardRunApi 執行（每一則照常送給使用者、
  順便記下結果），之後交給 waker.after_card：結果寫進 AI 記憶、開一輪叫醒 AI。取消、按的時候已經不能執行也交過去
  （「沒有執行」）。人自己打的指令出的卡沒有 waker：照舊。
- 「在等你的」總表（docs/adr/0075）：waiting(主人) 只列「還在、沒過期、是他的」卡（代號＝token 的雜湊，不給 token）；
  recall(…) 把**同一張卡**（同一段字、同一個 token 的按鈕）再送一次到主人的私訊——按了走的還是上面 on_button 這一條，
  不新增任何會執行的路。
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from typing import Callable, List, Optional

from isdtelekit.core.registry import BUTTON
from isdtelekit.core.timing import Pending

from synox.agent.capture import CaptureApi, CardRunApi, announce_card
from synox.agent.wake import CardOutcome

PREFIX = "agent_ok:"
EXPIRED = "⌛ 這張確認卡過期了（或不是你的），請重新跟 AI 說一次。"
IN_DM = "🔒 要你確認的卡已經私訊給你了（確認卡不在群組裡按）。"
DM_FIRST = "🔒 這個動作要你確認，但我私訊不到你：先私訊我一次（打 /start）再重做一次。"
NOT_YOURS = "這不是你的按鈕。"
RECALLED = "🔁 叫回在等你的確認卡（跟原本那張是同一張，按哪一張都一樣；按過一張另一張就失效）：\n"


def ref_of(token: str) -> str:
    """給「在等你的」總表看的代號：token 的雜湊前 10 碼（不洩漏 token、按鈕的 callback_data 不能從它算回來）。"""
    return hashlib.sha256(("approval:" + str(token)).encode("utf-8")).hexdigest()[:10]


KEEP_EXPIRED = 50              # 被 put 清掉、還沒交給 AI 記憶的過期卡最多留幾張（docs/adr/0054）


class Cards(Pending):
    """SDK 的 Pending ＋ 問「這張卡還在、但主人不是你嗎」（take 對別人回 None 但留著卡，按鈕不能因此被拿掉）。
    ＋ AI 發的卡過期了沒人按：SDK 的 put 會默默清掉過期的，這裡先把 AI 發的（payload 有 waker）收進 expired，
    等 ApprovalDesk.take_expired 拿去記進 AI 記憶（docs/adr/0054）。只在記憶體。"""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.expired: List[tuple] = []          # (payload, 主人 id)

    def put(self, payload, owner_id, ttl: float) -> str:
        """跟 SDK 的 Pending.put 一樣（清掉過期的、放進新的、回 token），但收起過期的 AI 卡與清掉它們在**同一段鎖**裡做完：
        不會有「收的時候還沒過期、清的時候過期了」而漏記，也不會收兩次。"""
        token = secrets.token_hex(4)
        now = self._clock()
        with self._lock:
            kept = {}
            for key, item in self._items.items():
                if item[2] > now:
                    kept[key] = item
                elif isinstance(item[0], dict) and item[0].get("waker") is not None:
                    self.expired.append((item[0], item[1]))
            del self.expired[:-KEEP_EXPIRED]
            kept[token] = (payload, owner_id, now + ttl)
            self._items = kept
        return token

    def someone_elses(self, token: str, clicker_id) -> bool:
        with self._lock:
            item = self._items.get(token)
        if item is None:
            return False
        _payload, owner, expires = item
        return owner is not None and clicker_id is not None and owner != clicker_id and expires > self._clock()


class ApprovalDesk:

    def __init__(self, app, on_done: Optional[Callable[[int, str], None]] = None):
        self.app = app
        self.pending = Cards()
        self.on_done = on_done                # (chat_id, 一句話, 卡的主人) → 記進他的 AI 對話紀錄

    def request(self, api, chat_id: int, user, node, argv: List[str], why: str = "", *, grant: str = "",
                rerun: Optional[Callable] = None, header: str = "⚠️ AI 想執行", lines: Optional[List[str]] = None,
                run: Optional[Callable] = None, waker=None, outbox=None) -> None:
        """lines＋run：schema 模式（巢狀參數）的卡——參數一行一個列在卡上，按 ✅ 叫 run(api, chat_id, 按的人)
        （同一組結構化參數，不經 argv）。
        waker：發卡的 AgentLoop（按了之後叫醒它，規劃 11.10）；沒給而 api 是 AI 的 CaptureApi＝用它記的那一個。
        outbox（docs/adr/0050，agent.status_card 開著的那一輪才給）：卡的資料（Pending、token、期限）當場建好，
        只有送出（與群組裡那一句）延後到輪結束、排在 AI 的答案後面。經 CaptureApi 出的卡不用給（CaptureApi 自己延後）。"""
        ttl = self.app.timing.confirm_ttl
        where = chat_id
        chat_id = getattr(user, "tg_id", chat_id)          # 卡一律送下令那個人的私訊（不進群組）
        payload = {"path": node.path, "argv": list(argv), "chat_id": chat_id}
        if grant:
            payload.update(grant=grant, rerun=rerun)
        if run is not None:
            payload["run"] = run
        if waker is None and isinstance(api, CaptureApi):
            waker = api.waker
        if waker is not None and callable(getattr(waker, "after_card", None)):
            payload["waker"] = waker
            payload["thread"] = getattr(api, "thread", None)   # 網頁的哪一段對話（過期時記進那一段，docs/adr/0054）
        token = self.pending.put(payload, user.tg_id, ttl)
        shown = " ".join([node.command] + list(argv))
        minutes = max(1, int(ttl // 60))
        listed = ("\n參數：\n" + "\n".join(lines)) if lines else ""
        text = (f"{header}：{shown}\n{node.summary}" + listed + (f"\n{why}" if why else "") +
                f"\n（{minutes} 分鐘內有效；按 ✅ 才會執行）")
        announce_card(api)                                 # 經 AI 的工具出卡：AI 已經寫的字先送（docs/adr/0054）
        markup = {"inline_keyboard": [[
            {"text": "✅ 執行", "callback_data": f"{PREFIX}go:{token}"},
            {"text": "❌ 取消", "callback_data": f"{PREFIX}no:{token}"}]]}
        payload["card"] = (text, markup)                   # 「在等你的」叫回同一張卡用（docs/adr/0075）

        def send(quiet: bool = False) -> None:
            if quiet:
                from synox.agent.turnout import quiet_send
                sent = quiet_send(self.app, api, chat_id, text, markup)
            else:
                sent = api.send_message(chat_id, text, reply_markup=markup)
            if where != chat_id and getattr(api, "wanted_card", False) is not True:   # 頻道 AI 的管子攔下卡時不多說
                ok = isinstance(sent, dict) and sent.get("ok")
                api.send_message(where, IN_DM if ok else DM_FIRST)
        if outbox is not None:
            from synox.agent.turnout import APPROVAL
            outbox.add(APPROVAL, send)
            return
        send()

    def waiting(self, owner_id) -> List[dict]:
        """這個人還沒按、沒過期的卡（docs/adr/0075）：[{ref, command, expires, ai}]，最快過期的在前。不給 token、不給參數。"""
        now = self.pending._clock()
        with self.pending._lock:
            items = list(self.pending._items.items())
        out = []
        for token, (payload, owner, expires) in items:
            if owner != owner_id or expires <= now or not isinstance(payload, dict):
                continue
            node = self.app.registry.node(str(payload.get("path") or ""))
            out.append({"ref": ref_of(token), "command": node.command if node is not None else "/" + str(payload.get("path")),
                        "expires": float(expires), "ai": payload.get("waker") is not None})
        return sorted(out, key=lambda d: d["expires"])

    def recall(self, api, owner_id, ref: str) -> bool:
        """把代號 ref 的那張卡（同一段字、同一組按鈕）再送一次到主人的私訊。不是他的、過期、不認得＝False。"""
        now = self.pending._clock()
        with self.pending._lock:
            found = next(((p, o, e) for t, (p, o, e) in self.pending._items.items() if ref_of(t) == ref), None)
        if found is None:
            return False
        payload, owner, expires = found
        if owner != owner_id or expires <= now or not isinstance(payload, dict) or not payload.get("card"):
            return False
        text, markup = payload["card"]
        api.send_message(int(owner_id), RECALLED + text, reply_markup=markup)
        return True

    def take_expired(self, waker, owner_id) -> List[dict]:
        """這個 AI（waker）發給這個人、已經過期沒人按的卡（還在 pending 裡的、被 put 清掉的都算）：拿出來（之後不會再給），
        給 AgentLoop 開輪時記進 AI 記憶（docs/adr/0054）。"""
        now = self.pending._clock()
        out: List[dict] = []
        with self.pending._lock:
            for token, (payload, owner, expires) in list(self.pending._items.items()):
                if expires <= now and owner == owner_id and isinstance(payload, dict) and payload.get("waker") is waker:
                    del self.pending._items[token]
                    out.append(payload)
            keep = []
            for payload, owner in self.pending.expired:
                if owner == owner_id and payload.get("waker") is waker:
                    out.append(payload)
                else:
                    keep.append((payload, owner))
            self.pending.expired = keep
        return out

    def _note_expired(self, payload: dict, owner_id) -> None:
        waker = payload.get("waker")
        note = getattr(waker, "note_expired", None)
        if not callable(note):
            return
        try:
            note(payload, self.app.users.get_or_create(owner_id))
        except Exception:
            logging.exception("[AGENT] expired-card note failed (ignored)")

    def _restore(self, token: str, payload, owner_id: int, expires: float) -> None:
        """按 ✅ 時還沒解鎖：卡不作廢（ADR 0025 §5.4），原樣放回去、期限不變。"""
        with self.pending._lock:
            self.pending._items[token] = (payload, owner_id, expires)

    def on_button(self, api, cb) -> None:
        _prefix, action, token = (cb.data.split(":") + ["", ""])[:3]
        with self.pending._lock:
            held = self.pending._items.get(token)
        payload = self.pending.take(token, cb.clicker_id)
        if payload is None and self.pending.someone_elses(token, cb.clicker_id):
            # 別人的卡：只回這個按的人一句，**不**拿掉按鈕、不動卡（不然誰都能讓你的卡作廢）
            api.answer_callback_query(cb.cq_id, NOT_YOURS)
            return
        api.answer_callback_query(cb.cq_id)
        registry = self.app.registry
        node = registry.node(payload["path"]) if payload is not None else None
        if payload is not None and action == "go" and node is not None and not node.is_group:
            clicker = self.app.users.get_or_create(cb.clicker_id)
            decision = registry.authorize(clicker, node, BUTTON, cb.chat_id)
            if decision.reason == "stepup" and held is not None:
                self._restore(token, payload, held[1], held[2])
                api.send_message(cb.chat_id, decision.message + "\n解鎖之後再按一次 ✅（這張卡還有效）。")
                return
        api.remove_buttons(cb.chat_id, cb.message_id)
        if payload is None:
            api.send_message(cb.chat_id, EXPIRED)
            if held is not None and held[1] in (None, cb.clicker_id) and isinstance(held[0], dict):
                self._note_expired(held[0], cb.clicker_id)     # 本人按到過期的 AI 卡：馬上記進 AI 記憶
            return
        shown = " ".join([node.command if node else payload["path"]] + payload["argv"])
        grant = payload.get("grant") or ""
        waker = payload.get("waker")
        if action != "go":
            self._discard(grant)
            api.send_message(cb.chat_id, f"好，不執行 {shown}。")
            if waker is not None:
                self._wake(waker, api, cb, CardOutcome(shown, executed=False, reason="使用者按了 ❌ 取消"))
                return
            self._done(cb.chat_id, f"使用者取消了 {shown}", cb.clicker_id, api)
            return
        if node is None or node.is_group:
            self._discard(grant)
            api.send_message(cb.chat_id, f"❌ {payload['path']} 已經不存在了。")
            if waker is not None:
                self._wake(waker, api, cb, CardOutcome(shown, executed=False, reason="這個指令已經不存在了"))
            return
        clicker = self.app.users.get_or_create(cb.clicker_id)
        decision = registry.authorize(clicker, node, BUTTON, cb.chat_id)
        if not decision.allowed:
            self._discard(grant)
            api.send_message(cb.chat_id, decision.message)
            if waker is not None:
                self._wake(waker, api, cb, CardOutcome(shown, executed=False, reason="按的時候權限檢查沒有過"))
            return
        if waker is not None:
            self._run_for_ai(waker, api, cb, clicker, node, payload, shown)
            return
        self._execute(api, cb.chat_id, clicker, node, payload)
        self._done(cb.chat_id, f"使用者按了 ✅，已執行 {shown}", cb.clicker_id, api)

    @staticmethod
    def _execute(api, chat_id: int, clicker, node, payload) -> None:
        grant = payload.get("grant") or ""
        if grant and callable(payload.get("rerun")):
            payload["rerun"](api, chat_id, clicker, grant)        # 同一組參數重跑，帶一次性憑證（loader 驗）
        elif callable(payload.get("run")):
            payload["run"](api, chat_id, clicker)                 # schema 模式：同一組結構化參數
        else:
            node.fn(api, chat_id, clicker, list(payload["argv"]))

    def _slow(self, node, payload) -> bool:
        """這一張要在 app.tasks 上跑：cli／mcp 的工具（要同步跑完才收得到結果，不能卡住收訊的執行緒）。
        其他（kind=python、SYNOX 自己的指令）照以前在按鈕的執行緒上直接跑。"""
        if payload.get("grant") or callable(payload.get("run")):
            return True
        group = node.path.split(".", 1)[0]
        pack = next((p for p in self.app.extras.get("synox_packs", []) if p.manifest.group == group), None)
        return pack is not None and pack.manifest.kind in ("cli", "mcp")

    def _run_for_ai(self, waker, api, cb, clicker, node, payload, shown: str) -> None:
        """AI 發的卡按 ✅（規劃 11.10）：用 CardRunApi 執行（照常送給使用者、順便記下來），再交給 waker.after_card。"""
        run = CardRunApi(api, cb.chat_id, waker=waker)      # 執行中工具又要確認：那張新卡也記得是這個 AI
        effect = node.effect_of(list(payload["argv"]))
        tool = node.path.replace(".", "__")

        def execute() -> None:
            crashed = None
            asking = self._asking(cb.chat_id)
            try:
                self._execute(run, cb.chat_id, clicker, node, payload)
            except Exception as e:                  # 跟以前一樣交給 dispatcher 記 log；AI 那邊記成失敗
                crashed = e
            if crashed is None and run.carded:      # 又出了一張卡（工具回 needs_confirm）：等那一張按了再叫醒
                run.close()
                return
            if crashed is None and not asking and self._asking(cb.chat_id):
                # 指令開了問答在等人（例如問驗證碼）：結果之後直接給人，這時叫醒 AI 只會插話——只記一筆、不叫醒
                run.close()
                try:
                    waker.note_card(cb.chat_id, CardOutcome(shown, executed=False, reason="在等使用者回答（例如驗證碼），"
                                                            "結果會直接給使用者"), clicker, getattr(api, "thread", None))
                except Exception:
                    logging.exception("[AGENT] after-card note failed (ignored)")
                return
            try:
                if crashed is not None:
                    from synox import health
                    run.note_failure(health.failures.from_exception(crashed))
                ok, text = run.outcome(waker.result_limit(), waker.secrets_of(clicker))
                outcome = CardOutcome(shown, executed=True, ok=ok, result=text, tool=tool, effect=effect,
                                      receipts=list(run.receipts) if ok else [])
                self._wake(waker, api, cb, outcome)
            except Exception:
                logging.exception("[AGENT] after-card wake failed (ignored)")
            if crashed is not None:
                raise crashed

        if not self._slow(node, payload):
            execute()
            return
        from synox import policy
        from synox.guard import origin as guard_origin
        bot = policy.current_bot()
        typing = getattr(api, "typing", None)
        if callable(typing):
            typing(cb.chat_id)
        self.app.tasks.run(guard_origin.carry(lambda: policy.run_as(bot, execute)), name="agent-card-run")

    def _asking(self, chat_id: int) -> bool:
        """這個聊天現在有沒有開著的問答（SDK 的 ConversationManager；讀不到＝沒有）。"""
        try:
            return bool(self.app.conversations.is_active(chat_id))
        except Exception:
            return False

    def _wake(self, waker, api, cb, outcome: CardOutcome) -> None:
        try:
            owner = self.app.users.get_or_create(cb.clicker_id)
            waker.after_card(api, cb.chat_id, owner, outcome)
        except Exception:
            logging.exception("[AGENT] after-card handoff failed (ignored)")

    def _discard(self, grant: str) -> None:
        if grant:
            from synox.packs.confirm import grants_of
            grants_of(self.app).discard(grant)

    def _done(self, chat_id: int, note: str, user_id=None, api=None) -> None:
        if self.on_done is not None:
            try:
                self.on_done(chat_id, note, user_id, getattr(api, "thread", None))    # 網頁：記進按卡的那一段對話
            except Exception:
                pass
