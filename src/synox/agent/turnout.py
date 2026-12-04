"""
一輪的送出匣（docs/adr/0050 §1、§5）：agent.status_card 開著、而且這一輪的通道撐得住狀態卡時，一輪產生的東西先放進來，
輪結束時（狀態卡收掉之後）照固定的順序送：

    答案 → 面板 → 核准卡 → 提醒 → 錯誤

- 響不響（§6）：面板與提醒一律不響；錯誤一律響；答案與核准卡＝這一輪還沒有響過的那一則才響（只有核准卡、沒有答案時核准卡照舊響）。
  一輪正常只有一則響。
- 每一則的字跟沒有送出匣時一模一樣：送出匣只改順序與響不響。
- 已經送過（flush 之後）才登記的（例如工具丟到背景執行緒、輪已經結束）＝當場送，不會掉。
- 一項送不出去（丟例外）＝記 log、不擋後面的。

notify/outbox.py 的 FileOutbox 是通知的佇列，跟這個「一輪的送出匣」不是同一個東西。

quiet_send／sender：不響地送一則（Telegram 走 post("sendMessage") 帶 disable_notification——vendor 的 send_message 的 quiet
是「失敗不記 ERROR」，不是不響；Discord 走 send_message(quiet=True)＝SUPPRESS_NOTIFICATIONS；網頁本來就不響）。
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Callable, List, Optional, Tuple

ANSWER, PANEL, APPROVAL, NOTE, ERROR = "answer", "panel", "approval", "note", "error"
ORDER = {ANSWER: 10, PANEL: 20, APPROVAL: 30, NOTE: 40, ERROR: 50}
QUIET_KINDS = (PANEL, NOTE)              # 永遠不響
LOUD_KINDS = (ERROR,)                    # 永遠響（出錯只響這一則）


class TurnOutbox:
    """一輪一個（ctx.outbox）。add(kind, send)：send 是 send(quiet: bool) 的函式，真的送出由它做（quiet＝這一則要不要不響）。"""

    def __init__(self, turn_id: str = ""):
        self.turn_id = turn_id
        self._lock = threading.Lock()
        self._items: List[Tuple[str, int, Callable[[bool], Any]]] = []
        self._seq = 0
        self._flushed = False
        self._loud = False                  # 這一輪已經響過一則了（答案或核准卡）

    def add(self, kind: str, send: Callable[[bool], Any]) -> None:
        """登記一個要在輪結束時送的動作。已經 flush 過＝當場送（輪結束之後才來的，例如背景執行緒；不要掉）。"""
        if kind not in ORDER:
            raise ValueError(f"unknown outbox kind: {kind}")
        with self._lock:
            if not self._flushed:
                self._items.append((kind, self._seq, send))
                self._seq += 1
                return
        self._send(kind, send)

    def flush(self) -> List[str]:
        """照 ORDER 送（同一種照登記順序）；一項丟例外＝記 log、不擋後面的；只做一次。回送了哪幾種（照送的順序）。"""
        with self._lock:
            if self._flushed:
                return []
            self._flushed = True
            items = sorted(self._items, key=lambda item: (ORDER[item[0]], item[1]))
            self._items = []
        sent = []
        for kind, _seq, send in items:
            self._send(kind, send)
            sent.append(kind)
        return sent

    def _quiet_for(self, kind: str) -> bool:
        with self._lock:
            if kind in QUIET_KINDS:
                return True
            if kind in LOUD_KINDS:
                self._loud = True
                return False
            quiet = self._loud
            self._loud = True
            return quiet

    def _send(self, kind: str, send: Callable[[bool], Any]) -> None:
        try:
            send(self._quiet_for(kind))
        except Exception:
            logging.exception("[AGENT] turn outbox: sending a %s failed (ignored)", kind)

    @property
    def flushed(self) -> bool:
        return self._flushed

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


# ── 不響的送法 ────────────────────────────────────────────────────────

def _real_chat(app, api, chat_id):
    """Telegram 配對過的擁有者（telegram_link）：內部 id 換成真的聊天 id——post 不經 telegram_link 換過的方法。"""
    link = (getattr(app, "extras", None) or {}).get("telegram_link") if app is not None else None
    if link is None:
        return chat_id
    try:
        return link.real(chat_id)
    except Exception:
        return chat_id


def message_id_of(out) -> Optional[int]:
    """送出的結果（dict）→ message id；沒有／失敗＝None。"""
    if not isinstance(out, dict) or not out.get("ok"):
        return None
    try:
        return int((out.get("result") or {}).get("message_id") or 0) or None
    except (TypeError, ValueError, AttributeError):
        return None


def _loud(api, chat_id, text, reply_markup=None, **kw):
    if reply_markup is not None:
        return api.send_message(chat_id, text, reply_markup=reply_markup, **kw)
    return api.send_message(chat_id, text, **kw)


def quiet_send(app, api, chat_id, text, reply_markup=None):
    """一則不響的訊息；回送出的結果（dict）。送不出去不丟例外（回 {"ok": False}）。
    Telegram：post("sendMessage") 帶 disable_notification（Html 帶 parse_mode、reply_markup 轉 JSON）；post 沒有、回 ok false
    或丟例外＝退回一般的 send_message（訊息送到比不響重要）。Discord：send_message(quiet=True)。其他（網頁…）：照常送（本來就不響）。"""
    name = str(getattr(api, "channel_name", "") or "")
    try:
        if name == "telegram":
            post = getattr(api, "post", None)
            if callable(post):
                from isdtelekit.core.richtext import Html
                data = {"chat_id": _real_chat(app, api, chat_id), "text": text, "disable_notification": "true"}
                if isinstance(text, Html):
                    data["parse_mode"] = "HTML"
                if reply_markup is not None:
                    data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
                try:
                    out = post("sendMessage", data)
                except Exception:
                    logging.info("[AGENT] quiet send failed on Telegram; sending normally")
                    out = None
                if isinstance(out, dict) and out.get("ok"):
                    return out
            return _loud(api, chat_id, text, reply_markup)
        if name == "discord":
            return _loud(api, chat_id, text, reply_markup, quiet=True)
        return _loud(api, chat_id, text, reply_markup)
    except Exception:
        logging.exception("[AGENT] quiet send failed (ignored)")
        return {"ok": False}


def sender(app, api, chat_id, text, reply_markup=None, **kw) -> Callable[[bool], Any]:
    """送出匣用的 send(quiet)：quiet＝不響（quiet_send），否則跟原本一樣的 api.send_message（同樣的參數）。"""
    def send(quiet: bool):
        if quiet:
            return quiet_send(app, api, chat_id, text, reply_markup)
        return _loud(api, chat_id, text, reply_markup, **kw)
    return send


__all__ = ["ANSWER", "APPROVAL", "ERROR", "NOTE", "ORDER", "PANEL", "TurnOutbox", "message_id_of", "quiet_send",
           "sender"]
