"""
網頁對話頁的紀錄：每個人一份，裡面好幾段對話，每段只留最近 KEEP 則。

    {"rev": 12, "next_id": 9, "chats": [
        {"id": "c3", "title": "幫我記一筆…", "created": …, "updated": …,
         "messages": [{"id": 7, "rev": 11, "from": "me"|"bot"|"note", "text": "…",
                       "buttons": [[{"text": "✅ 執行", "data": "agent_ok:go:…"}]], "at": …}]}]}

- "reply_to"（選配）：這則是在回覆哪一則（像 Telegram／LINE 的「回覆」）：{"id": 7, "from": "bot", "excerpt": "…"}。
  excerpt 是送出當下從原訊息截的一小段（最多 EXCERPT_MAX 字），原訊息被擠出 KEEP 則之後畫面照樣顯示得出引用。
  只能回覆同一段對話裡的訊息（web/server.py 的 send 檢查：reply_target）。
- "images"（選配）：工具回覆帶的圖（synox/web/chatmedia.py）：[{"id", "type", "w", "h", "alt"}]；圖本身存在
  data/web_chats/media/<tg_id>/，網頁用 GET /api/chat/<段>/image/<id> 拿。訊息被擠掉、清空、刪掉時圖一起刪（self.media）。
- "files"（選配）：工具回傳的檔案（ADR 0074，packs/outfiles.py）：[{"id", "name", "type", "size"}]；檔本身跟圖存在同一個
  資料夾，網頁用 GET /api/chat/<段>/file/<id> 下載（一律當附件）。訊息被擠掉、清空、刪掉時一起刪。舊的紀錄沒有這一欄＝沒有檔。
- "blocks"（選配）：呈現層的區塊（synox/present/web.py 的 wire；config presentation.enabled 開著時 AI 回覆才有），
  網頁用 static/blocks.js 畫；text 仍是原本的文字（預覽、常駐助理讀的都是它）。改字或刪掉時一起拿掉。

- 檔案：有保管箱 → data/web_chats/<tg_id>.json.enc（那個人的金鑰，vault.for_user(id).at(...)）；
  沒有保管箱 → data/web_chats/<tg_id>.json。
- 封存：chat 多一個 "archived"（封存的時間）。封存的對話不出現在側欄、不算在 MAX_CHATS 裡（不會被擠掉）、不能再傳訊息；
  可以還原，或到「已封存」頁徹底刪除（只有封存過的才能刪；刪掉就沒了）。固定的兩段（工具頁、常駐助理）不能封存。
- 段的 id（c1、c2…）不重複使用：計數只往上加，撞到現有的就跳過。整段不見了（被 MAX_CHATS 擠掉、徹底刪除）叫 on_drop，
  伺服器拿去把 AI 對那段的記憶一起忘掉（agent/loop.py reset）。
- message id 在這個人的所有對話裡唯一（按鈕送回來時用它找回那則訊息）。
- rev：每次新增或改一則訊息就 +1，那則訊息記下新的 rev；網頁每 2 秒問「rev 比 N 新的有哪些」（events）。
- 拿掉（edit(hidden=True)，AI 的狀態卡收卡用，docs/adr/0050）：那一則直接從紀錄刪掉、不留「已刪除」；開著的網頁從 events
  收到 {"id", "rev", "hidden": true} 把泡泡拿掉（這份清單只在記憶體；檔案格式不變）。
- 記憶體快取一份，寫入時同步存檔（每 2 秒的輪詢不用每次解密）。
- 隱私瀏覽（ADR 0078）：append(private=<段的代號>) 的訊息標 "private"，**只在記憶體**——存檔時拿掉（_save 寫的是過濾過的
  複本）、不改段的標題與 updated、不出現在側欄的預覽；只有 private_ok 對得上（開那一段的那個登入）的 events／按鈕／回覆看得到。
  那一段已經結束（private_alive 回 False）＝那一則直接不收（不會變成一般訊息存進檔）。結束時 purge_private 整批拿掉。
  TRANSIENT：不存、誰都看得到的一句（「隱私瀏覽結束了」）。
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from isdtelekit.core import jsonstore

KEEP = 50
HIDDEN_KEEP = 100                  # 拿掉的訊息（hidden）記最近幾筆給開著的網頁收
EXCERPT_MAX = 120                  # reply_to 存的那一小段（畫面上的引用）
MAX_CHATS = 30
TOOLS_CHAT = "tools"
MOTHER_CHAT = "mother"             # 跟常駐助理（母 session）聊天的固定那一段（只有擁有者；不算一般對話、不會被擠掉）
PINNED = (TOOLS_CHAT, MOTHER_CHAT)
_KEEP_BUTTONS = object()
TRANSIENT = "transient"            # 不存檔、這個人的每個登入都看得到的一句（隱私瀏覽結束的通知）


def _private(msg) -> str:
    value = msg.get("private") if isinstance(msg, dict) else None
    return value if isinstance(value, str) else ""


def visible(msg, private_ok: Optional[str] = None) -> bool:
    """這一則給不給這個請求看：一般的、TRANSIENT、或標的段＝private_ok（開那一段的那個登入）。"""
    tag = _private(msg)
    return not tag or tag == TRANSIENT or (bool(private_ok) and tag == private_ok)


def markup_rows(reply_markup) -> List[List[dict]]:
    """Telegram 形狀的 reply_markup → [[{"text", "data"} 或 {"text", "url"}]]（只收 http/https 網址）。"""
    rows = []
    for row in (reply_markup or {}).get("inline_keyboard") or []:
        out = []
        for b in row or []:
            if not isinstance(b, dict):
                continue
            text = str(b.get("text", ""))[:64]
            if b.get("callback_data"):
                out.append({"text": text, "data": str(b["callback_data"])[:256]})
            elif str(b.get("url", "")).startswith(("http://", "https://")):
                out.append({"text": text, "url": str(b["url"])[:2000]})
        if out:
            rows.append(out)
    return rows


class ChatStore:

    def __init__(self, folder: str, vault=None, clock: Callable[[], float] = time.time, keep: int = KEEP):
        self.folder = folder
        self._vault = vault
        self._clock = clock
        self.keep = keep
        self._lock = threading.RLock()
        self._cache: Dict[int, dict] = {}
        self.media = None                  # chatmedia.ChatMedia（伺服器設）：訊息不見了，圖一起刪
        self.on_drop: Optional[Callable[[int, str], None]] = None   # 一段對話整段不見了（被擠掉、徹底刪除）：(tg_id, 段)
        self._hidden: Dict[int, List[Tuple[str, int, int]]] = {}   # 拿掉的訊息（段, id, rev）：給開著的網頁收（只在記憶體）
        self.private_alive: Optional[Callable[[str], bool]] = None   # 隱私段還開著嗎（ADR 0078；伺服器設；None＝一律當作結束了）

    def _dropped(self, tg_id: int, chat_id: str) -> None:
        """整段對話沒了：通知伺服器（AI 對那段的記憶一起忘掉，web/server.py）。通知出錯不影響刪除本身。"""
        if self.on_drop is None:
            return
        try:
            self.on_drop(int(tg_id), chat_id)
        except Exception:
            import logging
            logging.exception("[WEB] on_drop failed (ignored)")

    def _forget(self, tg_id: int, messages, files: bool = True) -> None:
        """訊息不見了：它的圖（與檔，files=True）一起刪。只換圖（edit images）時 files=False。"""
        if self.media is None:
            return
        from synox.web.chatmedia import file_ids, image_ids
        ids = image_ids(messages) + (file_ids(messages) if files else [])
        if ids:
            self.media.drop(tg_id, ids)

    # ── 檔案 ─────────────────────────────────────────────────────────

    def _user_vault(self, tg_id: int):
        return self._vault.for_user(tg_id).at(self.folder) if self._vault is not None else None

    def path(self, tg_id: int) -> str:
        vault = self._user_vault(tg_id)
        return vault.path(str(int(tg_id))) if vault is not None else os.path.join(self.folder, f"{int(tg_id)}.json")

    def _data(self, tg_id: int) -> dict:
        tg_id = int(tg_id)
        data = self._cache.get(tg_id)
        if data is None:
            vault = self._user_vault(tg_id)
            if vault is not None:
                data = vault.load_json(str(tg_id), None)
            else:
                data = jsonstore.load_json(self.path(tg_id), None)
            if not isinstance(data, dict):
                data = {"rev": 0, "next_id": 1, "chats": []}
            self._cache[tg_id] = data
        return data

    def _save(self, tg_id: int) -> None:
        data = self._cache[int(tg_id)]
        if any(_private(m) for c in data.get("chats") or [] for m in c.get("messages") or []):
            # 隱私瀏覽（ADR 0078）：標了的訊息只在記憶體——寫的是拿掉它們的複本
            data = {**data, "chats": [{**c, "messages": [m for m in c.get("messages") or [] if not _private(m)]}
                                      for c in data.get("chats") or []]}
        os.makedirs(self.folder, exist_ok=True)
        vault = self._user_vault(tg_id)
        if vault is not None:
            vault.save_json(str(int(tg_id)), data)
        else:
            jsonstore.save_json(self.path(tg_id), data)

    # ── 對話 ─────────────────────────────────────────────────────────

    def list_chats(self, tg_id: int, archived: bool = False) -> List[dict]:
        """archived=False：側欄的對話（沒封存的）；True：已封存的（最近封存的在前面）。"""
        with self._lock:
            chats = [c for c in self._data(tg_id)["chats"] if bool(c.get("archived")) == archived]
            key = (lambda c: -c.get("archived", 0)) if archived else (lambda c: -c.get("updated", 0))
            out = []
            for c in sorted(chats, key=key):
                shown = [m for m in c["messages"] if not _private(m)]       # 隱私瀏覽的訊息不進側欄的預覽（ADR 0078）
                last = shown[-1]["text"][:60] if shown else ""
                row = {"id": c["id"], "title": c["title"], "updated": c.get("updated", 0),
                       "count": len(shown), "last": last}
                if archived:
                    row["archived"] = c.get("archived", 0)
                out.append(row)
            return out

    def archived_count(self, tg_id: int) -> int:
        with self._lock:
            return sum(1 for c in self._data(tg_id)["chats"] if c.get("archived"))

    def archive(self, tg_id: int, chat_id: str) -> bool:
        """封存一段對話（從側欄拿掉，資料還在）。固定的段、不存在的、已經封存的＝False。"""
        with self._lock:
            chat = self.get(tg_id, chat_id)
            if chat is None or chat_id in PINNED or chat.get("archived"):
                return False
            chat["archived"] = self._clock()
            self._save(tg_id)
            return True

    def restore(self, tg_id: int, chat_id: str) -> bool:
        """把封存的對話放回側欄。不存在或沒封存＝False。"""
        with self._lock:
            chat = self.get(tg_id, chat_id)
            if chat is None or not chat.get("archived"):
                return False
            del chat["archived"]
            chat["updated"] = self._clock()                 # 放回去就是最近用的
            self._save(tg_id)
            return True

    def delete_archived(self, tg_id: int, chat_id: str) -> bool:
        """徹底刪除：只有已封存的才刪（要先封存），刪了就沒了。"""
        with self._lock:
            chat = self.get(tg_id, chat_id)
            if chat is None or not chat.get("archived"):
                return False
            self._data(tg_id)["chats"].remove(chat)
            self._forget(tg_id, chat["messages"])
            self._save(tg_id)
            self._dropped(tg_id, chat_id)
            return True

    def get(self, tg_id: int, chat_id: str) -> Optional[dict]:
        with self._lock:
            return next((c for c in self._data(tg_id)["chats"] if c["id"] == chat_id), None)

    def new_chat(self, tg_id: int, title: str = "新對話", chat_id: Optional[str] = None) -> dict:
        with self._lock:
            data = self._data(tg_id)
            if chat_id is None:                  # 新的 id 一定沒人用過（舊檔沒有 next_chat、或計數被改過時也不撞號）
                taken = {c["id"] for c in data["chats"]}
                n = int(data.get("next_chat", 1) or 1)
                while f"c{n}" in taken:
                    n += 1
                data["next_chat"] = n + 1
                chat_id = f"c{n}"
            now = self._clock()
            chat = {"id": chat_id, "title": title, "created": now, "updated": now, "messages": []}
            data["chats"].append(chat)
            # 太多段就丟掉最久沒動的（工具頁那段不丟）
            normal = sorted((c for c in data["chats"] if c["id"] not in PINNED and not c.get("archived")),
                            key=lambda c: c.get("updated", 0))
            gone = normal[:max(0, len(normal) - MAX_CHATS)]
            for old in gone:
                data["chats"].remove(old)
                self._forget(tg_id, old["messages"])
            self._save(tg_id)
            for old in gone:
                self._dropped(tg_id, old["id"])
            return chat

    def ensure(self, tg_id: int, chat_id: str, title: str) -> dict:
        with self._lock:
            return self.get(tg_id, chat_id) or self.new_chat(tg_id, title, chat_id)

    def clear(self, tg_id: int, chat_id: str) -> None:
        """清空這一段的訊息（段本身留著）。"""
        with self._lock:
            chat = self.get(tg_id, chat_id)
            if chat is not None and chat["messages"]:
                data = self._data(tg_id)
                data["rev"] = int(data.get("rev", 0)) + 1
                self._forget(tg_id, chat["messages"])
                chat["messages"] = []
                self._save(tg_id)

    def rev(self, tg_id: int) -> int:
        with self._lock:
            return int(self._data(tg_id).get("rev", 0))

    # ── 訊息 ─────────────────────────────────────────────────────────

    def append(self, tg_id: int, chat_id: str, who: str, text: str, buttons=None, blocks=None, reply_to=None, images=None,
               files=None, private: Optional[str] = None) -> dict:
        """private（ADR 0078）：隱私段的代號（或 TRANSIENT）＝這一則只在記憶體；那一段已經結束＝不收，回 id 0 的假訊息。"""
        with self._lock:
            data = self._data(tg_id)
            chat = self.get(tg_id, chat_id)
            if chat is None:
                raise KeyError(chat_id)
            if private and private != TRANSIENT and (self.private_alive is None or not self.private_alive(private)):
                return {"id": 0, "rev": int(data.get("rev", 0)), "from": who, "text": "", "buttons": [], "at": 0}
            data["rev"] = int(data.get("rev", 0)) + 1
            msg = {"id": int(data.get("next_id", 1)), "rev": data["rev"], "from": who, "text": str(text),
                   "buttons": buttons or [], "at": self._clock()}
            if blocks:
                msg["blocks"] = list(blocks)
            if reply_to:
                msg["reply_to"] = dict(reply_to)
            if images:
                msg["images"] = [dict(i) for i in images]
            if files:
                msg["files"] = [dict(i) for i in files]
            if private:
                msg["private"] = str(private)
            data["next_id"] = msg["id"] + 1
            chat["messages"].append(msg)
            gone = chat["messages"][:max(0, len(chat["messages"]) - self.keep)]
            self._forget(tg_id, gone)
            del chat["messages"][:len(gone)]
            if private:                                  # 隱私瀏覽：不改標題、不改 updated、不寫檔（檔裡本來就沒有它）
                if any(not _private(m) for m in gone):
                    self._save(tg_id)
                return dict(msg)
            chat["updated"] = msg["at"]
            if who == "me" and chat.get("title") == "新對話" and text.strip():
                chat["title"] = text.strip().splitlines()[0][:24]
            self._save(tg_id)
            return dict(msg)

    def purge_private(self, tg_id: int, chat_id: str, tag: str) -> int:
        """隱私段結束（ADR 0078）：那一段的訊息全部拿掉（開著的網頁經 events 收到 hidden 把泡泡拿掉）。回拿掉幾則。"""
        if not tag:
            return 0
        with self._lock:
            data = self._data(tg_id)
            chat = self.get(tg_id, chat_id)
            if chat is None:
                return 0
            gone = [m for m in chat["messages"] if _private(m) == tag]
            if not gone:
                return 0
            chat["messages"] = [m for m in chat["messages"] if _private(m) != tag]
            self._forget(tg_id, gone)
            hidden = self._hidden.setdefault(int(tg_id), [])
            for m in gone:
                data["rev"] = int(data.get("rev", 0)) + 1
                hidden.append((chat_id, int(m["id"]), data["rev"]))
            del hidden[:-HIDDEN_KEEP]
            return len(gone)

    def find(self, tg_id: int, message_id: int) -> Tuple[Optional[dict], Optional[dict]]:
        with self._lock:
            for chat in self._data(tg_id)["chats"]:
                for msg in chat["messages"]:
                    if msg["id"] == message_id:
                        return chat, msg
            return None, None

    def reply_target(self, tg_id: int, chat_id: str, message_id, private_ok: Optional[str] = None) -> Optional[dict]:
        """要回覆的那一則：一定要在這個人的「這一段」對話裡、還沒刪掉；不是 → None。回那則訊息的複本。"""
        if isinstance(message_id, bool) or not isinstance(message_id, (int, str)):
            return None                  # True、1.5、清單…不收（int(True)＝1、int(1.9)＝1 會默默變成別則）
        if isinstance(message_id, str):
            if not message_id.strip().isdigit() or not message_id.strip().isascii():
                return None
            message_id = int(message_id.strip())
        with self._lock:
            chat, msg = self.find(tg_id, message_id)
            if chat is None or chat["id"] != chat_id or msg.get("deleted") or not visible(msg, private_ok):
                return None
            return dict(msg)

    def edit(self, tg_id: int, message_id: int, text: Optional[str] = None, buttons=_KEEP_BUTTONS,
             deleted: bool = False, blocks=None, images=None, hidden: bool = False) -> bool:
        """images：None＝圖不變；清單（可以是空的）＝換成這幾張（舊的圖刪掉）。
        hidden（docs/adr/0050，WebChannel.retract_message）：那一則從紀錄裡拿掉、**不留**「（這則訊息已刪除）」，
        收掉之後不佔 KEEP 則的位子（顯示期間它是一則真的訊息，佔一格）；開著的網頁經 events 收到 {"id", "rev", "hidden": true} 就把那個泡泡拿掉（只在記憶體記，
        重開之後那一則本來就不在紀錄裡了）。"""
        with self._lock:
            data = self._data(tg_id)
            chat, msg = self.find(tg_id, message_id)
            if msg is None:
                return False
            if hidden:
                chat["messages"].remove(msg)
                self._forget(tg_id, [msg])
                data["rev"] = int(data.get("rev", 0)) + 1
                gone = self._hidden.setdefault(int(tg_id), [])
                gone.append((chat["id"], int(message_id), data["rev"]))
                del gone[:-HIDDEN_KEEP]
                if not _private(msg):
                    self._save(tg_id)
                return True
            if text is not None:
                msg["text"] = str(text)
                msg.pop("blocks", None)                  # 字換了，舊的區塊就不對了（新的字有自己的區塊就換上）
                if blocks:
                    msg["blocks"] = list(blocks)
            if buttons is not _KEEP_BUTTONS:
                msg["buttons"] = buttons or []
            if images is not None or deleted:
                self._forget(tg_id, [msg], files=deleted)
                msg.pop("images", None)
                if deleted:
                    msg.pop("files", None)
                if images and not deleted:
                    msg["images"] = [dict(i) for i in images]
            if deleted:
                msg["text"], msg["buttons"], msg["deleted"] = "（這則訊息已刪除）", [], True
                msg.pop("blocks", None)
            data["rev"] = int(data.get("rev", 0)) + 1
            msg["rev"] = data["rev"]
            if not _private(msg):                        # 隱私瀏覽的訊息只在記憶體（ADR 0078）
                self._save(tg_id)
            return True

    def events(self, tg_id: int, chat_id: str, since: int = 0, private_ok: Optional[str] = None) -> Tuple[List[dict], int]:
        """rev 比 since 新的訊息；since > 0 時另外附上這段之後被拿掉的（hidden）：{"id", "rev", "hidden": true}。
        private_ok（ADR 0078）：隱私瀏覽的訊息只給開那一段的那個登入（其他的當作沒有；送出去的不帶 private 標記）。"""
        with self._lock:
            chat = self.get(tg_id, chat_id)
            rev = self.rev(tg_id)
            if chat is None:
                return [], rev
            out = [{k: v for k, v in m.items() if k != "private"} for m in chat["messages"]
                   if m.get("rev", 0) > since and visible(m, private_ok)]
            if since > 0:
                out += [{"id": mid, "rev": r, "hidden": True}
                        for c, mid, r in self._hidden.get(int(tg_id), ()) if c == chat_id and r > since]
            return out, rev

    def has_button(self, tg_id: int, chat_id: str, message_id: int, data: str,
                   private_ok: Optional[str] = None) -> Optional[dict]:
        """這段對話裡的這則訊息上真的有這顆按鈕嗎（有 → 回那則訊息）。偽造的按鈕在這裡就擋掉。
        隱私瀏覽的訊息（ADR 0078）只有開那一段的那個登入按得到。"""
        with self._lock:
            chat, msg = self.find(tg_id, message_id)
            if chat is None or chat["id"] != chat_id or not visible(msg, private_ok):
                return None
            for row in msg.get("buttons") or []:
                for b in row:
                    if b.get("data") == data:
                        return dict(msg)
            return None


def excerpt(text: str, limit: int = EXCERPT_MAX) -> str:
    """一則訊息的一小段：Markdown 的排版記號拿掉（字留著）、空白摺成一個空格，超過 limit 字就截掉加「…」。
    跟 static/reply.js 的 excerpt 同一套規則。"""
    text = re.sub(r"`{3,}[^\n]*", " ", str(text or ""))
    text = re.sub(r"\*\*|`", "", text)
    text = re.sub(r"^[ \t]*(?:#{1,6}|>|[-*+])[ \t]+", "", text, flags=re.MULTILINE)
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:max(1, limit - 1)].rstrip() + "…"
