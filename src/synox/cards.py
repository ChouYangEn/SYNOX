"""
摘要卡（ADR 0077）：工具回的 `card: 1` 在聊天裡畫成**一張**卡；同一件事（同一個人、同一個工具、同一個 key）之後再回，
**改那一張**，不另發。卡上的按鈕＝使用者自己下這個工具宣告過的指令。合約（形狀、截斷、宣告）在 packs/cards.py。

    desk = cards.desk_of(app)
    lines = desk.show(api, chat_id, user, pack, raw_card)      loader 在命令列工具的結果帶 "card" 時叫（commands[].card: true）

送卡、改卡：
- 只在私訊（chat_id 就是這個人）；只在網頁、Telegram、Discord、終端機（終端機只印、不改）。其他（外部入口、只記 log 的管子）不畫，
  回一句話。經 AI 呼叫（CaptureApi）時卡直接給人，AI 只拿到「〔已直接傳給使用者一張摘要卡〕」——**卡的內容不交給 AI**。
- 同一件事已經有一張卡、在同一個通道同一個聊天：edit_message_text 改那一則（按鈕換新的代號、舊的代號作廢）。
  改不動（通道不支援、訊息太舊、被刪了）＝退回「另送一張新的，舊的那一則拿掉按鈕」（盡量；拿不掉就算了）。
  在別的通道有一張（例如排程送到 Telegram、你在網頁按）＝新的送在這裡，舊的那一則拿掉按鈕（記憶體裡還有它的管子才做得到）。
- 卡放在哪一則（雜湊過的鍵 → 通道名、聊天、訊息編號、時間）存 data/cards.json（ADR 0044，datastore.core.CARDS）：
  重開 SYNOX 之後同一件事照樣改那一則。**不存卡的內容**；log 只記工具名與原因代碼（尊重 "log": false）。

按鈕（callback_data＝PREFIX＋動作＋隨機代號；代號只在記憶體，綁這個人、這個聊天、這個工具、這個指令、固定的值）：
- 畫卡時每一顆都過 packs/actions.problem（白名單＝**現在的** pack.json cards.actions、這個工具的群組、不是 interactive／wraps／
  elevated／驗證碼欄位、參數與欄位檢查、必填都有、policy.decide）；過不了的那一顆不畫。
- 按下去：每人每分鐘 PRESS_LIMIT 次；代號是這個人、這個聊天的、沒過期；**再跑一次全部的規則**＋第 4 關（agent/validate.check_call）；
  檔案被改過＝不執行。DANGER 或要求確認（commands[].confirm、stepup）＝先送 SYNOX 自己的確認（寫出真正會送出的那一行），
  按 ✅ 才送（再驗一次）。送出＝`dispatcher.handle(Inbound(那個通道, 按的人, 聊天, "/指令 欄位=值"))`，跟打字一模一樣：
  同一個 authorize（policy.decide、寫入權開關、驗證器、危險動作要解鎖），工具自己回 needs_confirm 照樣出確認卡；
  SYNOX 的 ✅ **不是**工具的確認（子程序照舊 SYNOX_CONFIRMED=0；工具按過 ✅ 之後又要確認＝照舊拒，packs/confirm.AGAIN）。
- 按鈕綁 /help 這個節點（人人用得到）：第一關只是「這個人用得了 SYNOX」；真正的權限是送出那一行時的 authorize。
- 代號在記憶體：重開 SYNOX＝舊卡的按鈕失效（按了說「過期」，要重新叫出那張卡）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import threading
import time
from collections import OrderedDict, deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from synox.packs import actions as pack_actions
from synox.packs import cards as pack_cards

PREFIX = "sxcard:"                      # callback_data 的開頭（sxcard:p:<代號> 按、sxcard:y:/n:<代號> 確認）
NODE = "help"                           # 按鈕綁的節點（第一關）；真正的權限在送出那一行時
STORE_FILE = "cards.json"
EDIT_SURFACES = ("telegram", "discord", "web")          # 改得了訊息的通道
SHOW_SURFACES = EDIT_SURFACES + ("console",)             # 會畫卡的通道（終端機只印、不改）
TOKEN_TTL = 12 * 3600.0                 # 卡上按鈕的代號多久失效（秒）；重開 SYNOX 也失效
CONFIRM_TTL = 300.0                     # SYNOX 的確認（✅／❌）多久失效
MAX_TOKENS = 4000
PRESS_LIMIT = 20
PRESS_WINDOW = 60.0
KEEP_S = 7 * 86400.0                    # cards.json 裡一筆多久沒動就丟
MAX_PLACES = 500

TEXT = {
    "group": "🗂 摘要卡只在私訊顯示。",
    "bad": "⚠️ 「{tool}」回的摘要卡格式不對，沒有顯示。",
    "too_new": "⚠️ 「{tool}」回的摘要卡要較新的 SYNOX 才看得懂，沒有顯示。",
    "surface": "🗂 摘要卡只在網頁、Telegram、Discord 顯示。",
    "failed": "⚠️ 摘要卡送不出去。",
    "ai_note": "〔已直接傳給使用者一張摘要卡（內容與按鈕只給使用者看）〕",
    "expired": "這張卡的按鈕過期了（或卡已經更新），重新叫出那張卡再按。",
    "not_yours": "這不是你的按鈕。",
    "too_fast": "按太快了，等一下再按。",
    "gone": "這個工具現在沒有載入。",
    "tampered": "這個工具的檔案被改過，先不執行。",
    "confirm": "⚠️ 確定要執行「{label}」嗎？\n會送出：{text}",
    "danger": "\n這是「危險」的動作，做了可能改不回來。",
    "yes": "✅ 確定",
    "no": "❌ 取消",
    "cancelled": "好，沒有執行。",
    "confirm_failed": "確認卡送不出去，沒有執行。",
}


def _ok(out) -> bool:
    if isinstance(out, dict):
        return bool(out.get("ok"))
    return out is not None


def _not_modified(out) -> bool:
    """Telegram 改成一模一樣的字會回「message is not modified」：當作改好了。"""
    return isinstance(out, dict) and "not modified" in str(out.get("description") or out.get("error") or "").lower()


def _message_id(out):
    if isinstance(out, dict) and isinstance(out.get("result"), dict):
        mid = out["result"].get("message_id")
        if isinstance(mid, (int, str)) and not isinstance(mid, bool) and str(mid) not in ("", "0"):
            return mid
    return None


def unwrap(api, chat_id) -> Tuple[Any, Optional[Callable[[str], None]], Any]:
    """(真的送訊息的管子, 給 AI 那一份的記一行, 這一輪的送出匣或 None)。CaptureApi（經 AI、核准卡之後、排程）：卡直接走裡面那一支，
    AI 那一份只記一行固定的字（不給內容）；開著狀態卡（ADR 0050）的那一輪有送出匣＝卡排到輪結束、不響（跟 cli 工具的面板一樣）。
    MultiHome：照收件人挑 Telegram 或 Discord 那一支（改卡要同一支）。"""
    note = None
    outbox = None
    from synox.agent.capture import CaptureApi
    seen = 0
    while isinstance(api, CaptureApi) and seen < 4:
        if note is None:
            capture = api
            note = lambda line, _c=capture: _c._note(chat_id, line)          # noqa: E731
            box = getattr(capture, "_outbox", None)
            if box is not None and getattr(capture, "_open", False) and getattr(capture, "_chat", None) == chat_id:
                outbox = box
        api = api._real
        seen += 1
    if getattr(api, "channel_name", "") == "multi":
        pick = getattr(type(api), "_pick", None)
        if callable(pick):
            try:
                api = pick(api, chat_id)
            except Exception:
                pass
    return api, note, outbox


def surface_of(api) -> str:
    return str(getattr(api, "channel_name", "") or "")


def entry_id(user_id, pack: str, key: str) -> str:
    """cards.json 的鍵：雜湊過（檔裡看不到作者取的 key）。"""
    return hashlib.sha256(f"{user_id}\0{pack}\0{key}".encode("utf-8")).hexdigest()[:32]


class Places:
    """data/cards.json：雜湊過的鍵 → {"surface", "chat", "mid", "at"}。讀寫都過 datastore.core.CARDS（ADR 0044）；
    檔比這版新＝只讀、不寫。"""

    def __init__(self, data_dir: Optional[str], clock: Callable[[], float] = time.time):
        self.path = os.path.join(data_dir, STORE_FILE) if data_dir else None
        self.clock = clock
        self._lock = threading.Lock()
        self._items: Dict[str, dict] = {}
        self._read_only = False
        self._load()

    def _load(self) -> None:
        if not self.path:
            return
        from synox.datastore import core
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            logging.warning("[CARDS] data/cards.json cannot be read; cards start fresh")
            self._read_only = True
            return
        if not isinstance(data, dict):
            self._read_only = True
            return
        try:
            data = core.CARDS.upgrade_data(data)
        except Exception as e:                       # 比較新的版本寫的：不讀也不寫
            logging.warning("[CARDS] data/cards.json: %s", type(e).__name__)
            self._read_only = True
            return
        for k, v in (data.get("places") or {}).items():
            if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("surface"), str) \
                    and v.get("mid") is not None:
                self._items[k] = {"surface": v["surface"], "chat": v.get("chat"), "mid": v["mid"],
                                  "at": float(v.get("at") or 0)}

    def _save_locked(self) -> None:
        if not self.path or self._read_only:
            return
        from synox.datastore import core
        from synox.datastore.versioned import atomic_write_bytes
        data = core.CARDS.upgrade_data({"schema_version": core.CARDS.current, "places": self._items})
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            atomic_write_bytes(self.path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        except OSError as e:
            logging.warning("[CARDS] data/cards.json not saved: %s", type(e).__name__)

    def _prune_locked(self) -> None:
        now = self.clock()
        for k in [k for k, v in self._items.items() if now - v["at"] > KEEP_S]:
            del self._items[k]
        if len(self._items) > MAX_PLACES:
            for k, _v in sorted(self._items.items(), key=lambda kv: kv[1]["at"])[:len(self._items) - MAX_PLACES]:
                del self._items[k]

    def get(self, eid: str) -> Optional[dict]:
        with self._lock:
            found = self._items.get(eid)
            return dict(found) if found else None

    def put(self, eid: str, surface: str, chat, mid) -> None:
        with self._lock:
            self._items[eid] = {"surface": surface, "chat": chat, "mid": mid, "at": self.clock()}
            self._prune_locked()
            self._save_locked()

    def touch(self, eid: str) -> None:
        with self._lock:
            if eid in self._items:
                self._items[eid]["at"] = self.clock()
                self._save_locked()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


class CardDesk:
    def __init__(self, app, data_dir: Optional[str] = None, *, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time):
        self.app = app
        self.clock = clock
        self.places = Places(data_dir, wall)
        self._lock = threading.Lock()
        self._entry_locks: Dict[str, threading.Lock] = {}
        self._tokens: "OrderedDict[str, dict]" = OrderedDict()
        self._by_entry: Dict[str, List[str]] = {}
        self._apis: Dict[str, Any] = {}              # 這一張卡上次是哪一支管子送的（只在記憶體；別的通道更新時拿掉它的按鈕）
        self._presses: Dict[int, Deque[float]] = {}

    # ── 送卡、改卡 ───────────────────────────────────────────────────

    def _pack(self, name: str):
        return next((p for p in self.app.extras.get("synox_packs", []) if p.name == name), None)

    def _entry_lock(self, eid: str) -> threading.Lock:
        with self._lock:
            return self._entry_locks.setdefault(eid, threading.Lock())

    def show(self, api, chat_id, user, pack, raw) -> List[str]:
        """畫（或改）一張卡。回要另外跟人說的話（格式不對、不在私訊…）；畫好了回 []。"""
        tool = pack.manifest.title or pack.name
        if chat_id != user.tg_id:
            return [TEXT["group"]]
        card = pack_cards.normalize(raw)
        if card["state"] != pack_cards.OK:
            logging.info("[CARDS] %s: card not shown (%s)", pack.name, card.get("why", card["state"]))
            return [TEXT["too_new" if card["state"] == pack_cards.TOO_NEW else "bad"].format(tool=tool)]
        real, note, outbox = unwrap(api, chat_id)
        surface = surface_of(real)
        if surface not in SHOW_SURFACES:
            logging.info("[CARDS] %s: card not shown on surface %r", pack.name, surface or "?")
            return [TEXT["surface"]]
        if note is not None:
            note(TEXT["ai_note"])
        if outbox is not None:                       # AI 的一輪開著送出匣：排到輪結束、不響（ADR 0050 的順序）
            from synox.agent import turnout
            outbox.add(turnout.PANEL, lambda quiet: self._draw(real, surface, chat_id, user, pack, card, tool, quiet))
            return []
        return self._draw(real, surface, chat_id, user, pack, card, tool, False)

    def _draw(self, real, surface: str, chat_id, user, pack, card: dict, tool: str, quiet: bool) -> List[str]:
        eid = entry_id(user.tg_id, pack.name, card["key"])
        with self._entry_lock(eid):
            buttons = []
            for b in card["buttons"]:
                node, _problem, _s = pack_actions.problem(self.app, user, pack, b["command"], b["args"], [],
                                                          self._allowed(pack), chat_id=chat_id)
                if node is None:
                    continue
                buttons.append((b["label"], self._mint(eid, user.tg_id, chat_id, pack.name, b)))
            text = pack_cards.render_text(card, tool)
            markup = pack_cards.markup([(label, f"{PREFIX}p:{tok}") for label, tok in buttons])
            shown = self._place(eid, real, surface, chat_id, text, markup if buttons else None, quiet=quiet)
            if not shown:                                       # 沒送出去：這次的代號不要（舊卡的照舊）
                for _l, tok in buttons:
                    self._drop(tok)
                logging.info("[CARDS] %s: card could not be sent", pack.name)
                return [TEXT["failed"]]
            self._revoke(eid, keep=[tok for _l, tok in buttons])
        return []

    def _allowed(self, pack) -> List[str]:
        return list((getattr(pack.manifest, "cards", None) or {}).get("actions") or [])

    def _place(self, eid: str, api, surface: str, chat_id, text: str, markup: Optional[dict], *,
               quiet: bool = False) -> bool:
        """改那一則或另送。回有沒有成功顯示。呼叫的人拿著這張卡的鎖。"""
        place = self.places.get(eid) if surface in EDIT_SURFACES else None
        clear = {"inline_keyboard": []}
        if place is not None and place["surface"] == surface and place["chat"] == chat_id \
                and callable(getattr(api, "edit_message_text", None)):
            try:
                out = api.edit_message_text(chat_id, place["mid"], text, reply_markup=markup or clear)
            except Exception as e:
                logging.info("[CARDS] edit failed: %s", type(e).__name__)
                out = None
            if _ok(out) or _not_modified(out):
                self.places.touch(eid)
                self._apis[eid] = api
                logging.info("[CARDS] card updated in place on %s", surface)
                return True
            self._clear_buttons(api, chat_id, place["mid"])         # 改不動：舊的拿掉按鈕，另送一張
        elif place is not None:
            old = self._apis.get(eid)                                # 別的通道（或聊天）有一張：拿掉它的按鈕
            if old is not None:
                self._clear_buttons(old, place["chat"], place["mid"])
        try:
            if quiet:
                from synox.agent import turnout
                out = turnout.quiet_send(self.app, api, chat_id, text, markup)
            else:
                out = api.send_message(chat_id, text, reply_markup=markup) if markup else api.send_message(chat_id, text)
        except Exception as e:
            logging.info("[CARDS] send failed: %s", type(e).__name__)
            return False
        if isinstance(out, dict) and out.get("ok") is False:
            return False
        mid = _message_id(out)
        if mid is not None and surface in EDIT_SURFACES:
            self.places.put(eid, surface, chat_id, mid)
            self._apis[eid] = api
        logging.info("[CARDS] card sent on %s", surface)
        return True

    @staticmethod
    def _clear_buttons(api, chat_id, mid) -> None:
        fn = getattr(api, "remove_buttons", None)
        if not callable(fn):
            return
        try:
            fn(chat_id, mid)
        except Exception:
            logging.info("[CARDS] old card buttons could not be removed (ignored)")

    # ── 代號 ─────────────────────────────────────────────────────────

    def _mint(self, eid: str, user_id, chat_id, pack: str, button: dict, *, kind: str = "press",
              ttl: float = TOKEN_TTL) -> str:
        token = secrets.token_urlsafe(16)
        now = self.clock()
        with self._lock:
            for k in [k for k, v in self._tokens.items() if now > v["until"]]:
                self._forget_locked(k)
            while len(self._tokens) >= MAX_TOKENS:
                oldest = next(iter(self._tokens))
                self._forget_locked(oldest)
            self._tokens[token] = {"kind": kind, "entry": eid, "user": user_id, "chat": chat_id, "pack": pack,
                                   "command": button["command"], "args": dict(button["args"]),
                                   "label": button["label"], "until": now + ttl}
            if kind == "press":
                self._by_entry.setdefault(eid, []).append(token)
        return token

    def _forget_locked(self, token: str) -> None:
        held = self._tokens.pop(token, None)
        if held is not None and held["kind"] == "press":
            lst = self._by_entry.get(held["entry"])
            if lst and token in lst:
                lst.remove(token)

    def _drop(self, token: str) -> None:
        with self._lock:
            self._forget_locked(token)

    def _revoke(self, eid: str, keep=()) -> None:
        """這張卡舊的按鈕代號全部作廢（卡已經換新了）。"""
        with self._lock:
            for tok in [t for t in self._by_entry.get(eid, []) if t not in keep]:
                self._forget_locked(tok)

    def _peek(self, token: str) -> Optional[dict]:
        with self._lock:
            held = self._tokens.get(token)
            if held is None or self.clock() > held["until"]:
                return None
            return dict(held)

    def _press_ok(self, user_id) -> bool:
        now = self.clock()
        with self._lock:
            q = self._presses.setdefault(user_id, deque())
            while q and now - q[0] > PRESS_WINDOW:
                q.popleft()
            if len(q) >= PRESS_LIMIT:
                return False
            q.append(now)
            return True

    def pending(self) -> int:
        with self._lock:
            return len(self._tokens)

    # ── 按鈕 ─────────────────────────────────────────────────────────

    def on_button(self, api, cb) -> None:
        parts = (cb.data or "")[len(PREFIX):].split(":", 1)
        action, token = (parts + [""])[:2]
        if not self._press_ok(cb.clicker_id):
            api.answer_callback_query(cb.cq_id, TEXT["too_fast"])
            return
        held = self._peek(token) if action in ("p", "y", "n") and len(token) <= 64 else None
        if held is not None and (held["user"] != cb.clicker_id or held["chat"] != cb.chat_id):
            api.answer_callback_query(cb.cq_id, TEXT["not_yours"])          # 別人的（或別的聊天）：不動卡
            return
        if held is None or (action == "p") != (held["kind"] == "press"):
            api.answer_callback_query(cb.cq_id, TEXT["expired"])
            if action in ("y", "n"):
                api.remove_buttons(cb.chat_id, cb.message_id)
            return
        if action == "n":
            self._drop(token)
            api.answer_callback_query(cb.cq_id)
            api.remove_buttons(cb.chat_id, cb.message_id)
            api.send_message(cb.chat_id, TEXT["cancelled"])
            return
        if action == "y":
            self._drop(token)                                                 # 確認只能用一次
            api.remove_buttons(cb.chat_id, cb.message_id)
        user = self.app.users.get_or_create(cb.clicker_id)
        found = self._check(user, held, cb.chat_id)
        if isinstance(found, str):
            api.answer_callback_query(cb.cq_id, found)
            return
        node, text = found
        if action == "p" and pack_actions.needs_confirm(self.app, node):
            self._ask(api, cb, user, node, held, text)
            return
        api.answer_callback_query(cb.cq_id)
        logging.info("[CARDS] %s pressed %s", cb.clicker_id, node.path)
        from isdtelekit.core.channel import Inbound
        channel = surface_of(api) or "button"
        self.app.dispatcher.handle(api, Inbound(channel, cb.clicker_id, cb.chat_id, text,
                                                username=getattr(user, "username", "") or "", sent_at=time.time()))

    def _check(self, user, held: dict, chat_id):
        """按下去的這一刻再驗一次全部的規則（宣告、權限、欄位可能改了）。回 (節點, 指令文字) 或給人看的一句話。"""
        pack = self._pack(held["pack"])
        if pack is None:
            return TEXT["gone"]
        node, problem, _s = pack_actions.problem(self.app, user, pack, held["command"], held["args"], [],
                                                 self._allowed(pack), chat_id=chat_id)
        if node is None:
            return problem
        from synox.agent.validate import check_call                       # 第 4 關：跟 AI 呼叫同一套
        gate4 = check_call(self.app, node, dict(held["args"]), user, node.path.replace(".", "__"))
        if gate4:
            return pack_actions.gate4_text(gate4)
        if pack.tampered_since_load():
            return TEXT["tampered"]
        return node, pack_actions.command_text(node, held["args"])

    def _ask(self, api, cb, user, node, held: dict, text: str) -> None:
        """DANGER／要確認的：SYNOX 自己的確認（寫出真正會送出的那一行），按 ✅ 才送。"""
        from isdtelekit.core.registry import DANGER
        tok = self._mint(held["entry"], cb.clicker_id, cb.chat_id, held["pack"],
                         {"command": held["command"], "args": held["args"], "label": held["label"]},
                         kind="confirm", ttl=CONFIRM_TTL)
        body = TEXT["confirm"].format(label=held["label"], text=text)
        if node.effect_of(()) == DANGER:
            body += TEXT["danger"]
        markup = {"inline_keyboard": [[{"text": TEXT["yes"], "callback_data": f"{PREFIX}y:{tok}"},
                                       {"text": TEXT["no"], "callback_data": f"{PREFIX}n:{tok}"}]]}
        api.answer_callback_query(cb.cq_id)
        try:
            out = api.send_message(cb.chat_id, body, reply_markup=markup)
        except Exception:
            out = None
        if out is None or (isinstance(out, dict) and out.get("ok") is False):
            self._drop(tok)
            api.send_message(cb.chat_id, TEXT["confirm_failed"])


def desk_of(app) -> Optional[CardDesk]:
    return app.extras.get("synox_cards")


def install(app, config=None) -> CardDesk:
    """app.build 在 helpui 之後叫：建 CardDesk、綁按鈕。"""
    found = desk_of(app)
    if found is not None:
        return found
    data_dir = getattr(config, "data_dir", None) if config is not None else None
    desk = CardDesk(app, data_dir)
    app.extras["synox_cards"] = desk
    if app.registry.node(NODE) is not None:
        app.registry.bind_callback(PREFIX, NODE, desk.on_button)
    return desk


def show(app, api, chat_id, user, pack, raw) -> List[str]:
    """loader 用：沒有 desk（沒經過 app.build 的測試）＝建一個只在記憶體的。"""
    desk = desk_of(app)
    if desk is None:
        desk = install(app)
    return desk.show(api, chat_id, user, pack, raw)


__all__ = ["CardDesk", "EDIT_SURFACES", "PREFIX", "Places", "SHOW_SURFACES", "TEXT", "desk_of", "entry_id",
           "install", "show", "surface_of", "unwrap"]
