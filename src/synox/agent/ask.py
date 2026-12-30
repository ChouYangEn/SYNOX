"""
AI 問使用者：問題一句、選項畫成按鈕、最後一定有〔✏️ 我自己輸入〕（docs/adr/0059）。

    AI 呼叫 system__ask_user(question, options)        ← 跟 system__cannot_do 同類的內部工具（不是節點、什麼都不能做）
      → loop._ask_user：clean() → AskDesk.open() → 送一則「問題＋按鈕」→ 這一輪結束（出口 asked）
    按了選項       → AskDesk.on_button：問題拿走 → 開**人話的一輪**（說的話＝選項的字，引用＝問題）
    按了我自己輸入 → 送「我正在聽」（Telegram force reply；網頁接好回覆）→ 記下那則的 id
    回覆那一則     → AgentFallback.handle 在 intercept_code 之後叫 claim_reply()：對得上才帶引用開一輪；
                     沒回覆那一則＝一般的新訊息（問題沒有被回答）

規則（ADR 0059 §2、§6）：
- 選項是 AI 寫的字＝資料：一行、最多 LABEL_MAX 字、最多 MAX_OPTIONS 個；像驗證碼（連續 6 位以上數字）、偽造分隔符、
  帶 secret 的整個拿掉。callback_data 只帶隨機 token 與序號，選項的字從這裡記的那一份拿。
- 答案永遠是一則人話：不執行任何東西、不按任何卡，走的路跟打字一樣（reserve → start_turn → run_turn）。
- 誰能答：問的那個人、同一個聊天、同一個通道（網頁＝同一段對話）。按鈕綁 agent.ai（dispatcher 先 authorize 按的人）。
- 只在記憶體：期限 ASK_TTL；同一段對話又問了新的＝舊的作廢；重開＝全部過期。沒有資料檔（ADR 0044 不適用）。
- log 只寫個數與長度，不寫字。
- 「在等你的」總表（docs/adr/0075）：waiting(主人) 列還沒回答的題目（代號＝token 的雜湊）；recall 只在**同一個聊天、同一個通道**
  再送一次同一題、同一組按鈕（別的地方只說去哪裡回答），回答的規則照舊。

問使用者的規則（docs/adr/0079，從使用經驗整理）：
- 按鈕帶編號（「1. …」）；AI 可以標一個**建議**的選項（`recommended`，按鈕多一顆 ⭐、記憶寫「建議：…」）。
  **建議永遠不會自己套用**：過期就是過期（按不動、不叫 AI），不替他選。
- 題目還開著時，他在同一個聊天、同一個通道**只打一個號碼**（1～選項數，全形也行）或**一字不差打出某個選項**＝按了那一顆
  （claim_typed；跟按鈕同一條路、一樣是一則人話）。其他的字照舊是新的話，題目留著。6 位數照舊先當驗證碼（intercept_code 在前）。
- 同一段對話問了新的題目：舊的那一則**明說**「已換成新的問題」並拿掉按鈕（以前只是悄悄作廢，按了才知道）。
"""

from __future__ import annotations

import contextvars
import logging
import re
import secrets
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

PREFIX = "agent_ask:"
ASK_TTL = 1800.0                     # 問題與「我正在聽」的期限（秒）
QUESTION_MAX = 300
LABEL_MAX = 40
MAX_OPTIONS = 5
MAX_ROWS = 5                         # Discord 一則訊息最多 5 列按鈕：〔我自己輸入〕放不下就併進最後一列
KEEP_PER_OWNER = 20                  # 每個人最多同時記幾題（多的丟最舊的）
CODE_DIGITS = 6                      # 連續幾位數字算「像驗證碼」

TYPE_WORD = "我自己輸入"
TYPE_LABEL = "✏️ 我自己輸入"
CHOSE = "👉 你選了：{label}"
NOT_YOURS = "這不是你的按鈕。"
EXPIRED = "⌛ 這個問題已經過期了（或回答過了）。要繼續的話直接跟我說。"
LISTEN = ("✏️ 我正在聽：請「回覆」這一則訊息，打你的答案。\n"
          "沒有回覆這一則、直接打字的話，我會當成新的話，不會接上剛才的問題。")
LISTEN_HINT = {
    "telegram": "（Telegram 通常已經幫你按好「回覆」；沒有的話，長按這一則選「回覆」。）",
    "discord": "（電腦：滑鼠移到這一則按「回覆」；手機：長按這一則選「回覆」。）",
    "web": "（輸入框上面已經幫你接好「回覆這一則」。）",
}
PLACEHOLDER = "回覆這一則：打你的答案"
WAITING = "（選項：{options}；也可以自己輸入。等使用者回答）"
NO_OPTIONS = "（使用者可以自己輸入答案。等使用者回答）"
RECOMMENDED = "（建議：{label}）"
STAR = "⭐ "
SUPERSEDED = "↪ 已換成新的問題（這一題不用回答了）。"

# 交回 AI 的字（參數不對：這一輪照常，跟第 4 關一樣）
NEED_QUESTION = "system__ask_user 要有 question（一句問題）。"
BAD_OPTIONS = "system__ask_user 的 options 要是字串的清單（最多 5 個，每個一句短話）。"
CLAIM_IN_QUESTION = ("問題裡說了這一輪還沒有工具證據的完成（例如「已經…」）：先真的做、或拿掉那句，再問一次。")

_SPACES = re.compile(r"\s+")
_DIGITS = re.compile(r"\d{%d,}" % CODE_DIGITS)


# ── 清理（ADR 0059 §2）───────────────────────────────────────────────

@dataclass
class Asked:
    question: str = ""
    options: List[str] = field(default_factory=list)
    dropped: int = 0                 # 拿掉了幾個選項（給 AI 看的數字；字不寫 log）
    problem: str = ""                # 不是空的＝參數不對，這句交回 AI
    recommended: int = -1            # 建議的那一個（清理後的序號；-1＝沒有）。只是標記，永遠不會自己套用（ADR 0079）


def _line(text) -> str:
    return _SPACES.sub(" ", "".join(" " if (ord(c) < 32 or ord(c) == 127) else c for c in str(text or ""))).strip()


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def looks_like_code(text: str) -> bool:
    """拿掉空白之後有連續 CODE_DIGITS 位以上的數字（像驗證碼「123456」「123 456」；按鈕的答案不經 intercept_code）。
    日期「2026-12-08」、金額「1,000,000」不算（中間有別的符號）。"""
    return bool(_DIGITS.search(re.sub(r"\s+", "", str(text or ""))))


def forged(text: str) -> bool:
    return "⟦" in text or "⟧" in text


def clean(args, mask: Optional[Callable[[str], str]] = None) -> Asked:
    """AI 給的參數 → 可以送的問題與選項。mask：遮 secret 與 token 樣式（loop._masked）；遮過的選項整個拿掉。"""
    mask = mask or (lambda t: t)
    args = args if isinstance(args, dict) else {}
    raw_q = args.get("question")
    if not isinstance(raw_q, str) or not raw_q.strip():
        return Asked(problem=NEED_QUESTION)
    question = "\n".join(_line(x) for x in raw_q.replace("\r", "\n").split("\n"))
    question = re.sub(r"\n{3,}", "\n\n", question).strip()
    question = _clip(mask(question.replace("⟦", "〔").replace("⟧", "〕")), QUESTION_MAX)
    raw = args.get("options", [])
    if raw is None:
        raw = []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return Asked(problem=BAD_OPTIONS)
    out: List[str] = []
    seen = {TYPE_WORD.casefold(), TYPE_LABEL.casefold()}
    dropped = 0
    wanted = _recommended_index(args.get("recommended"), len(raw))
    recommended = -1
    for n, item in enumerate(raw):
        if len(out) >= MAX_OPTIONS:
            dropped += 1
            continue
        label = _line(item) if isinstance(item, (str, int, float)) and not isinstance(item, bool) else ""
        if not label or forged(label) or looks_like_code(label) or mask(label) != label:
            dropped += 1
            continue
        label = _clip(label, LABEL_MAX)
        if label.casefold() in seen:
            dropped += 1
            continue
        seen.add(label.casefold())
        if n == wanted:
            recommended = len(out)
        out.append(label)
    return Asked(question, out, dropped, recommended=recommended)


def _recommended_index(value, count: int) -> int:
    """AI 給的 recommended（第幾個，從 1 開始；數字或數字字串）→ 原始清單的序號；不對＝-1（當作沒給，不交回 AI）。"""
    if isinstance(value, bool) or value is None:
        return -1
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return -1
    return n - 1 if 1 <= n <= count else -1


def button_label(i: int, label: str, recommended: int = -1) -> str:
    """按鈕上的字：編號＋（建議的多一顆 ⭐）＋選項（ADR 0079：打號碼＝按那一顆，所以編號要看得到）。"""
    return f"{i + 1}. " + (STAR if i == recommended else "") + label


def markup(token: str, options: List[str], recommended: int = -1) -> dict:
    """一個選項一列＋最後〔我自己輸入〕；列數超過 MAX_ROWS 時〔我自己輸入〕併進最後一列（永遠在）。"""
    rows = [[{"text": button_label(i, label, recommended), "callback_data": f"{PREFIX}p:{token}:{i}"}]
            for i, label in enumerate(options)]
    typed = {"text": TYPE_LABEL, "callback_data": f"{PREFIX}t:{token}"}
    if len(rows) + 1 > MAX_ROWS:
        rows[-1].append(typed)
    else:
        rows.append([typed])
    return {"inline_keyboard": rows}


def memory_text(text: str, options: List[str], recommended: int = -1) -> str:
    """記進對話記憶的那一則（AI 下一輪知道自己問了什麼）。"""
    tail = WAITING.format(options="／".join(options)) if options else NO_OPTIONS
    if 0 <= recommended < len(options):
        tail += RECOMMENDED.format(label=options[recommended])
    return f"{text}\n{tail}"


_NUMBER = re.compile(r"^#?\s*(\d{1,2})\s*[.。、)）]?$")


def typed_choice(text, options: List[str]) -> Optional[int]:
    """他打的字是不是在選某一個選項（ADR 0079）：整句只有一個號碼（1～選項數；全形也行、前面可以有 #、後面可以有一個點），
    或一字不差（不分大小寫、全半形）就是某個選項。回序號；不是＝None（照舊當新的話）。"""
    raw = unicodedata.normalize("NFKC", str(text or "")).strip()
    if not raw or "\n" in raw:
        return None
    m = _NUMBER.match(raw)
    if m:
        n = int(m.group(1))
        return n - 1 if 1 <= n <= len(options) else None
    key = raw.casefold()
    for i, label in enumerate(options):
        if unicodedata.normalize("NFKC", label).strip().casefold() == key:
            return i
    return None


def surface_of(api) -> Tuple[str, str]:
    """哪個通道（＋網頁的哪一段對話）：不同通道的 message id 會撞號，比對一律帶著它。"""
    return str(getattr(api, "channel_name", "") or ""), str(getattr(api, "thread", "") or "")


def listen_text(api) -> str:
    hint = LISTEN_HINT.get(surface_of(api)[0], "")
    return LISTEN + ("\n" + hint if hint else "")


# ── 「這則訊息在回覆哪一則」（Telegram／Discord；收訊那一刻設、dispatch 完清）──────────────

_REPLY_TO: "contextvars.ContextVar[Optional[int]]" = contextvars.ContextVar("synox_reply_to", default=None)


def _as_id(value) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def set_reply_to(message_id):
    """入口用：回 token，結束時 reset_reply_to(token)。"""
    return _REPLY_TO.set(_as_id(message_id))


def reset_reply_to(token) -> None:
    try:
        _REPLY_TO.reset(token)
    except (ValueError, LookupError):
        _REPLY_TO.set(None)


def reply_to_of(api) -> Optional[int]:
    """這則訊息在回覆哪一則：網頁的 channel 帶 reply_to_id（web/server.py），其他看 contextvar。"""
    web = getattr(api, "reply_to_id", None)
    if web is not None:
        return _as_id(web)
    return _REPLY_TO.get()


def with_reply_to(dispatch):
    """把 Telegram 的 dispatch(api, update, …) 包成「先記下 message.reply_to_message.message_id，結束時清掉」。"""
    def wrapped(api, update, *a, **kw):
        message = update.get("message") if isinstance(update, dict) else None
        ref = (message.get("reply_to_message") or {}) if isinstance(message, dict) else {}
        token = set_reply_to(ref.get("message_id") if isinstance(ref, dict) else None)
        try:
            return dispatch(api, update, *a, **kw)
        finally:
            reset_reply_to(token)
    wrapped.synox_reply_to = True
    if getattr(dispatch, "synox_message_id", False):          # 插話的包裝（agent/steer.py）在裡面：記號照樣看得到
        wrapped.synox_message_id = True
    return wrapped


def install_entry(app) -> None:
    """app.build 在 telegram_link.install（與插話的 install_entry）之後叫：換掉 app.telegram 這個物件的 dispatch（vendor 不改）。"""
    entry = getattr(app, "telegram", None)
    current = getattr(entry, "dispatch", None)
    if entry is None or not callable(current) or getattr(current, "synox_reply_to", False):
        return
    entry.dispatch = with_reply_to(current)


# ── 問題與「我正在聽」的帳 ──────────────────────────────────────────

@dataclass
class _Question:
    owner: int
    chat_id: int
    surface: Tuple[str, str]
    question: str
    options: List[str]
    expires: float
    recommended: int = -1
    sent: Optional[tuple] = None      # (api, message id, 送出的字)：換成新題時明說（ADR 0079）；只在記憶體


@dataclass
class _Listen:
    owner: int
    chat_id: int
    question: str
    expires: float


class AskDesk:
    """只在記憶體（ADR 0059 §3）。app.extras["synox_ask_desk"]；按鈕綁在 agent.ai（agent.install）。"""

    def __init__(self, app, clock: Callable[[], float] = time.monotonic):
        self.app = app
        self.clock = clock
        self._lock = threading.Lock()
        self._questions: Dict[str, _Question] = {}
        self._listens: Dict[Tuple[str, str, int, int], _Listen] = {}      # (通道, 對話段, 主人, message id)

    # ── 開問題 ──
    def open(self, owner: int, chat_id: int, surface: Tuple[str, str], question: str, options: List[str],
             recommended: int = -1) -> str:
        """記一題、回 token。同一個人同一段對話（聊天＋通道）之前還沒回答的那一題與「我正在聽」作廢；
        舊題那一則改寫成「已換成新的問題」、拿掉按鈕（ADR 0079：明說，不悄悄作廢）。"""
        token = secrets.token_hex(4)
        now = self.clock()
        replaced: List[_Question] = []
        with self._lock:
            self._prune(now)
            for key in [k for k, q in self._questions.items()
                        if q.owner == owner and q.chat_id == chat_id and q.surface == surface]:
                replaced.append(self._questions.pop(key))
            for key in [k for k, w in self._listens.items()
                        if w.owner == owner and w.chat_id == chat_id and k[:2] == surface]:
                del self._listens[key]
            mine = [k for k, q in self._questions.items() if q.owner == owner]
            for key in mine[:max(0, len(mine) - KEEP_PER_OWNER + 1)]:
                del self._questions[key]
            self._questions[token] = _Question(int(owner), int(chat_id), tuple(surface), question, list(options),
                                               now + ASK_TTL, recommended=int(recommended))
        for old in replaced:
            if old.sent is not None:
                self._retire(old.chat_id, old.sent, SUPERSEDED)
        return token

    def sent(self, token: str, api, out, text: str = "") -> None:
        """題目送出去了：記下那一則（之後換成新題時改寫它）。out＝send_message 的回傳；拿不到 message id 就不記。"""
        from synox.agent.turnout import message_id_of
        try:
            mid = message_id_of(out)
        except Exception:
            mid = None
        if mid is None:
            return
        with self._lock:
            q = self._questions.get(token)
            if q is not None:
                q.sent = (api, int(mid), str(text or q.question))

    @staticmethod
    def _retire(chat_id: int, sent: tuple, tail: str, text: str = "") -> None:
        """改寫題目那一則：原文＋一行結尾、按鈕拿掉；改不動就至少拿掉按鈕。永遠不丟錯（這只是收尾）。"""
        api, mid, shown = sent
        body = text or shown
        try:
            out = api.edit_message_text(chat_id, mid, (body + "\n\n" if body else "") + tail,
                                        reply_markup={"inline_keyboard": []}) if body else None
        except Exception:
            out = None
        if not (isinstance(out, dict) and out.get("ok")):
            try:
                api.remove_buttons(chat_id, mid)
            except Exception:
                logging.info("[AGENT] chat %s: could not tidy an old question (ignored)", chat_id)

    def claim_typed(self, api, chat_id: int, user, text) -> Optional[Tuple[str, str]]:
        """他沒按按鈕、直接打了號碼或某個選項的原字（ADR 0079）：同一個人、聊天、通道還開著的那一題＝拿走，
        回 (選項, 問題原文)；其他＝None（一般的新訊息，題目留著）。那一則改成「👉 你選了」、拿掉按鈕。"""
        owner = int(getattr(user, "tg_id", 0) or 0)
        surface = surface_of(api)
        with self._lock:
            self._prune(self.clock())
            hits = [(k, q) for k, q in self._questions.items()
                    if q.owner == owner and q.chat_id == int(chat_id) and q.surface == surface and q.options]
            if len(hits) != 1:
                return None
            token, q = hits[0]
            i = typed_choice(text, q.options)
            if i is None:
                return None
            del self._questions[token]                         # 用一次就沒了（跟按鈕一樣）
        label = q.options[i]
        if q.sent is not None:
            self._retire(q.chat_id, q.sent, CHOSE.format(label=label))
        logging.info("[AGENT] chat %s: question answered by typing option %d", chat_id, i + 1)
        return label, q.question

    def _prune(self, now: float) -> None:
        for key in [k for k, q in self._questions.items() if q.expires <= now]:
            del self._questions[key]
        for key in [k for k, w in self._listens.items() if w.expires <= now]:
            del self._listens[key]

    def waiting(self, owner: int) -> List[dict]:
        """這個人還沒回答的題目：[{ref, question, surface, chat_id, left_s}]（最快過期的在前）。"""
        import hashlib
        now = self.clock()
        with self._lock:
            self._prune(now)
            mine = [(k, q) for k, q in self._questions.items() if q.owner == owner]
        out = [{"ref": hashlib.sha256(("ask:" + k).encode("utf-8")).hexdigest()[:10], "question": q.question,
                "surface": q.surface, "chat_id": q.chat_id, "left_s": max(0.0, q.expires - now)} for k, q in mine]
        return sorted(out, key=lambda d: d["left_s"])

    def recall(self, api, owner: int, ref: str, chat_id: int) -> str:
        """再送一次同一題（同一組按鈕）：只在原本那個聊天＋通道。回 "sent"｜"elsewhere"（在別的地方問的）｜"gone"。"""
        import hashlib
        surface = surface_of(api)
        now = self.clock()
        with self._lock:
            self._prune(now)
            hit = next(((k, q) for k, q in self._questions.items()
                        if q.owner == owner and hashlib.sha256(("ask:" + k).encode("utf-8")).hexdigest()[:10] == ref),
                       None)
        if hit is None:
            return "gone"
        token, q = hit
        if q.chat_id != int(chat_id) or q.surface != surface:
            return "elsewhere"
        api.send_message(int(chat_id), "🔁 " + q.question, reply_markup=markup(token, q.options, q.recommended))
        return "sent"

    def pending(self) -> int:
        with self._lock:
            self._prune(self.clock())
            return len(self._questions) + len(self._listens)

    # ── 按鈕 ──
    def on_button(self, api, cb) -> None:
        parts = (cb.data or "")[len(PREFIX):].split(":")
        action, token = (parts + ["", ""])[:2]
        index = parts[2] if len(parts) > 2 else ""
        surface = surface_of(api)
        now = self.clock()
        with self._lock:
            self._prune(now)
            q = self._questions.get(token)
            if q is not None and (q.owner != cb.clicker_id or q.chat_id != cb.chat_id or q.surface != surface):
                mine = False
            else:
                mine = q is not None
            label = None
            if mine and action == "p":
                try:
                    i = int(index)
                    label = q.options[i] if 0 <= i < len(q.options) else None
                except ValueError:
                    label = None
            ok = mine and (action == "t" or (action == "p" and label is not None))
            if ok:
                del self._questions[token]                     # 用一次就沒了
        if q is not None and not mine:                         # 別人的（或別的聊天、別的通道）：不拿掉按鈕、不作廢
            api.answer_callback_query(cb.cq_id, NOT_YOURS)
            return
        if not ok:                                             # 過期、作廢、回答過、不認得：短短一句，不叫 AI
            api.answer_callback_query(cb.cq_id, EXPIRED)
            api.remove_buttons(cb.chat_id, cb.message_id)
            return
        api.answer_callback_query(cb.cq_id)
        user = self.app.users.get_or_create(cb.clicker_id)
        if action == "p":
            self._chosen(api, cb, label)
            logging.info("[AGENT] chat %s: question answered with a button (%d chars)", cb.chat_id, len(label))
            start_answer(self.app, api, cb.chat_id, user, label, q.question)
            return
        api.remove_buttons(cb.chat_id, cb.message_id)
        self._listen(api, cb.chat_id, user, q, surface)

    def _chosen(self, api, cb, label: str) -> None:
        """那則問題：網頁只拿掉按鈕（網頁自己記了「你按了…」）；其他改成原文＋「👉 你選了」、按鈕拿掉。"""
        if surface_of(api)[0] == "web" or not cb.text:
            api.remove_buttons(cb.chat_id, cb.message_id)
            return
        try:
            out = api.edit_message_text(cb.chat_id, cb.message_id, f"{cb.text}\n\n{CHOSE.format(label=label)}",
                                        reply_markup={"inline_keyboard": []})
        except Exception:
            out = None
        if not (isinstance(out, dict) and out.get("ok")):
            api.remove_buttons(cb.chat_id, cb.message_id)

    def _listen(self, api, chat_id: int, user, q: _Question, surface: Tuple[str, str]) -> None:
        """〔我自己輸入〕：送「我正在聽」（Telegram 帶 force reply），記下那一則的 id 等回覆。"""
        markup = {"force_reply": True, "input_field_placeholder": PLACEHOLDER}
        text = listen_text(api)
        try:
            out = api.send_message(chat_id, text, reply_markup=markup)
        except Exception:
            logging.exception("[AGENT] could not send the listening note (ignored)")
            return
        mid = _as_id(((out or {}).get("result") or {}).get("message_id")) if isinstance(out, dict) else None
        if mid is None:
            return
        with self._lock:
            self._listens[(surface[0], surface[1], q.owner, mid)] = _Listen(q.owner, q.chat_id, q.question,
                                                                            self.clock() + ASK_TTL)
        try:
            api.listen_reply = {"id": mid, "from": "bot", "text": text}     # 網頁：按鈕的回應帶回去，畫面接好回覆
        except Exception:
            pass
        logging.info("[AGENT] chat %s: waiting for a reply to the listening note", chat_id)

    # ── 回覆 ──
    def claim_reply(self, api, chat_id: int, user) -> Optional[str]:
        """這則訊息是在回覆「我正在聽」那一則（同一個人、聊天、通道、沒過期）：拿走、回問題原文。其他＝None（一般的新訊息）。"""
        mid = reply_to_of(api)
        if mid is None:
            return None
        owner = int(getattr(user, "tg_id", 0) or 0)
        surface = surface_of(api)
        key = (surface[0], surface[1], owner, mid)
        with self._lock:
            self._prune(self.clock())
            w = self._listens.get(key)
            if w is None or w.owner != owner or w.chat_id != chat_id:
                return None
            del self._listens[key]
        logging.info("[AGENT] chat %s: reply to the listening note taken as the answer", chat_id)
        return w.question


def desk_of(app) -> AskDesk:
    """app 的那一張（agent.install 建）；測試直接建的 loop 沒有就在這裡建（只是沒有綁按鈕）。"""
    extras = getattr(app, "extras", None)
    if not isinstance(extras, dict):
        return AskDesk(app)
    desk = extras.get("synox_ask_desk")
    if desk is None:
        desk = extras["synox_ask_desk"] = AskDesk(app)
    return desk


def quote_of(question: str):
    from synox.agent.quote import Quote, AI_MAX
    return Quote("ask", question[:AI_MAX])


def start_answer(app, api, chat_id: int, user, text: str, question: str) -> None:
    """按鈕的答案：跟私訊打字同一條路（AgentFallback.handle 的最後一段）——佔位、丟 app.tasks、run_turn 帶引用。"""
    from synox import policy
    from synox.agent import start_turn
    loop = app.extras.get("synox_agent") if isinstance(getattr(app, "extras", None), dict) else None
    if loop is None:
        api.send_message(chat_id, EXPIRED)
        return
    bot = policy.current_bot()
    quote = quote_of(question)
    ticket = loop.reserve(api, chat_id, user, text)
    tk = {"ticket": ticket} if ticket is not None else {}
    start_turn(app, loop, lambda: policy.run_as(bot, loop.run_turn, api, chat_id, user, text, quote=quote, **tk), tk)


__all__ = ["ASK_TTL", "AskDesk", "Asked", "EXPIRED", "LABEL_MAX", "LISTEN", "MAX_OPTIONS", "NOT_YOURS", "PREFIX",
           "QUESTION_MAX", "SUPERSEDED", "TYPE_LABEL", "button_label", "clean", "desk_of", "install_entry",
           "looks_like_code", "markup", "memory_text", "reply_to_of", "set_reply_to", "reset_reply_to", "start_answer",
           "typed_choice", "with_reply_to"]
