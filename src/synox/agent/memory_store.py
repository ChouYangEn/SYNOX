"""
AI 對話記憶存檔（docs/adr/0049）：重開 SYNOX 之後 AI 還記得上一段。

    data/agent_memory/<人的 id>.json.enc     一個人一個檔、那個人自己的保管箱金鑰（vault.for_user(id).at(...)）

- **只在有保管箱時存**：沒有保管箱＝不建這個物件，記憶照舊只在記憶體（重開就忘）；不寫明文的退路。
- 存的跟記憶體裡的一樣：每段對話最近 `history_turns` 輪的「人話 → 最後回答」（只有 user／assistant、只有字），
  加上這些段還引用到的卡片結果（記號 → 給 AI 的結果）。圖、附件內容、引用原文、工具的中間過程本來就不在記憶裡，也不存。
- 每段的鍵在檔裡寫成名字：私訊＝`dm`；網頁的一段＝`thread:<段>`；群組＝`chat:<群組 id>`。頻道 AI（負號 id、很多人共用）不存。
- 裁切：讀與寫都照 `history_turns`（每段最多幾輪）、`days`（多少天沒動的段丟掉；0＝不丟）、`MAX_KEYS`（一個人最多幾段，丟最久沒動的）。
- 版本：`MEMORY` 鏈（ADR 0044）；讀的時候 `upgrade_file(..., VaultCodec(那個人的保管箱))`，寫的一律是目前格式。
  太新的檔＝這個人這次執行不讀也不寫（frozen）；解不開／不是 JSON／形狀不對＝改名 `.corrupt-<時間>` 留證據、從空的開始。
  **任何錯誤都不往外丟**：存檔只是讓重開還記得，絕不讓一輪壞掉、絕不讓 SYNOX 起不來。
- 不放進 `datastore/core.py` 的 `DATA_FILES`：每個人用自己的金鑰，啟動時的整批升級拿不到；改在讀的時候升（同一個 `upgrade_file`）。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

from synox.agent import wake as wake_mod
from synox.config import AGENT_MEMORY_DAYS_MAX, AGENT_MEMORY_DEFAULTS
from synox.datastore.migrate import FAILED, TOO_NEW, Chain, VaultCodec, upgrade_file
from synox.datastore.versioned import atomic_write_bytes
from synox.llm.base import ASSISTANT, USER, Message

FOLDER = "agent_memory"
MAX_KEYS = 64
DEFAULT_DAYS = int(AGENT_MEMORY_DEFAULTS["memory_days"])
DAYS_MAX = AGENT_MEMORY_DAYS_MAX
DM = "dm"
THREAD = "thread:"
CHAT = "chat:"

MEMORY = Chain("agent_memory", current=1, title="AI 對話記憶 agent_memory")


@MEMORY.step(0)
def _memory_0_to_1(data: dict) -> dict:
    """1 版＝0 版加上 schema_version。keys／card_results 不是物件的當作空的。"""
    if not isinstance(data.get("keys"), dict):
        data["keys"] = {}
    if not isinstance(data.get("card_results"), dict):
        data["card_results"] = {}
    return data


# ── 記憶鍵 ↔ 檔裡的名字 ─────────────────────────────────────────────────

def person_of(key) -> Optional[int]:
    """這份記憶屬於誰：int → 它自己；(chat, "thread:…") → chat；(chat, uid) → uid。
    頻道（負號 int）與看不懂的鍵 → None（不存檔）。"""
    if isinstance(key, bool):
        return None
    if isinstance(key, int):
        return key if key > 0 else None
    if isinstance(key, tuple) and len(key) == 2:
        chat, second = key
        if isinstance(second, str) and second.startswith(THREAD):
            return chat if isinstance(chat, int) and not isinstance(chat, bool) and chat > 0 else None
        if isinstance(second, int) and not isinstance(second, bool) and second > 0 and isinstance(chat, int) \
                and not isinstance(chat, bool):
            return second
    return None


def key_name(key, person: int) -> str:
    """記憶鍵 → 檔裡的名字：key == person → "dm"；(person, "thread:<段>") → "thread:<段>"；(chat, person) → "chat:<chat>"。
    其他（頻道的負號 id、對不上 person 的）→ ValueError（不存）。"""
    if person_of(key) != person:
        raise ValueError("memory key does not belong to this person")
    if key == person:
        return DM
    chat, second = key
    if isinstance(second, str):
        if chat != person or len(second) <= len(THREAD):
            raise ValueError("thread key does not belong to this person")
        return second
    return f"{CHAT}{int(chat)}"


def key_of(name: str, person: int):
    """反過來；看不懂的名字 → None（讀檔時跳過那一段）。"""
    if not isinstance(name, str):
        return None
    if name == DM:
        return person
    if name.startswith(THREAD) and len(name) > len(THREAD):
        return (person, name)
    if name.startswith(CHAT):
        raw = name[len(CHAT):]
        if raw.lstrip("-").isdigit() and raw not in ("", "-"):
            chat = int(raw)
            if chat != person:
                return (chat, person)
    return None


# ── 訊息的清洗與裁切 ───────────────────────────────────────────────────

def clean_messages(raw, history_turns: int) -> List[Message]:
    """檔裡的訊息 → 記憶體的 Message：角色只收 user／assistant（其他那一則丟掉）、content 要是字串；
    只留最後完整的一問一答那幾對，再照 history_turns 裁。"""
    items: List[Message] = []
    for m in raw if isinstance(raw, list) else ():
        if not isinstance(m, dict):
            continue
        role, content = m.get("role"), m.get("content")
        if role in (USER, ASSISTANT) and isinstance(content, str):
            items.append(Message(role, content))
    pairs: List[Message] = []
    i = 0
    while i < len(items):
        if i + 1 < len(items) and items[i].role == USER and items[i + 1].role == ASSISTANT:
            pairs += [items[i], items[i + 1]]
            i += 2
            continue
        if i + 1 < len(items):                      # 中間斷掉（不是一問一答交錯）：只留斷掉之後的
            pairs = []
        i += 1                                      # 最後一則沒有回答：丟掉
    keep = 2 * max(0, int(history_turns))
    return pairs[len(pairs) - keep:] if keep and len(pairs) > keep else (pairs if keep else [])


def _dump_messages(messages: List[Message]) -> List[dict]:
    """存的時候只取兩欄（images、tool_calls、tool_call_id、name 一律不存）。"""
    return [{"role": m.role, "content": m.content} for m in messages
            if m.role in (USER, ASSISTANT) and isinstance(m.content, str)]


def _tokens(messages) -> List[str]:
    out: List[str] = []
    for m in messages or ():
        out += wake_mod.MARK_RE.findall(getattr(m, "content", "") or "")
    return out


class MemoryStore:
    """一個 AgentLoop 一個（有保管箱、agent.persist_memory 開著才建）。執行緒安全的部分只有 frozen 名單；
    同一個人的讀寫由 AgentLoop 用那個人的鎖排開。"""

    def __init__(self, data_dir: str, vault, *, history_turns: int, days: int = DEFAULT_DAYS,
                 clock: Callable[[], float] = time.time):
        self.folder = os.path.join(data_dir, FOLDER)
        self._vault = vault
        self.history_turns = max(0, int(history_turns))
        self.days = max(0, int(days))
        self._clock = clock
        self._frozen: set = set()
        self._guard = threading.Lock()

    @property
    def enabled(self) -> bool:
        """有保管箱才是 True（沒有保管箱的 loop 根本不建這個物件；這裡是第二道）。"""
        return self._vault is not None

    def _user_vault(self, person: int):
        return self._vault.for_user(int(person)).at(self.folder)

    def path(self, person: int) -> str:
        return self._user_vault(person).path(str(int(person)))

    def frozen(self, person: int) -> bool:
        with self._guard:
            return int(person) in self._frozen

    def _freeze(self, person: int) -> None:
        with self._guard:
            self._frozen.add(int(person))

    # ── 讀 ───────────────────────────────────────────────────────────

    def _corrupt(self, path: str, why: str) -> None:
        stamp = datetime.fromtimestamp(self._clock()).strftime("%Y%m%d-%H%M%S")
        try:
            os.replace(path, f"{path}.corrupt-{stamp}")
        except OSError:
            pass
        logging.warning("[AGENT] AI memory file %s could not be read (%s); starting with an empty memory",
                        os.path.basename(path), why)

    def load(self, person: int) -> Tuple[Dict[object, List[Message]], Dict[object, float], Dict[str, str]]:
        """(每段的訊息, 每段最後寫入的時間, 卡片結果)。沒有檔＝三個空的。壞檔＝改名、記 log、三個空的。
        太新＝記 log、三個空的，而且這個人這次執行不寫（frozen）。讀完照 history_turns、days、MAX_KEYS 裁。"""
        empty: Tuple[Dict[object, List[Message]], Dict[object, float], Dict[str, str]] = ({}, {}, {})
        try:
            person = int(person)
            if not self.enabled or self.frozen(person):
                return empty
            path = self.path(person)
            if not os.path.exists(path):
                return empty
            vault = self._user_vault(person)
            try:
                out = upgrade_file(path, MEMORY, VaultCodec(vault))
            except Exception as e:                      # 解得開但不是 JSON 之類（VaultCodec 只把 VaultError 轉成 DataError）
                self._corrupt(path, type(e).__name__)
                return empty
            if out.action == TOO_NEW:
                self._freeze(person)
                logging.warning("[AGENT] AI memory of %s is from a newer SYNOX: not read, not written", person)
                return empty
            if out.action == FAILED:
                self._corrupt(path, "unreadable")
                return empty
            try:
                with open(path, "rb") as f:
                    data = vault.decrypt(f.read(), where=os.path.basename(path))
                if not isinstance(data, dict) or not isinstance(data.get("keys"), dict):
                    raise ValueError("not a memory file")
                if data.get("person") is not None and int(data.get("person")) != person:
                    raise ValueError("person does not match the file name")
                if not isinstance(data.get("card_results", {}), dict):
                    raise ValueError("card_results is not an object")
            except Exception as e:
                self._corrupt(path, type(e).__name__)
                return empty
            return self._trim_loaded(person, data)
        except Exception:
            logging.exception("[AGENT] could not load the AI memory (starting empty)")
            return empty

    def _trim_loaded(self, person: int, data: dict):
        history: Dict[object, List[Message]] = {}
        touched: Dict[object, float] = {}
        now = self._clock()
        for name, row in (data.get("keys") or {}).items():
            key = key_of(name, person)
            if key is None or not isinstance(row, dict):
                continue
            try:
                at = float(row.get("touched") or 0.0)
            except (TypeError, ValueError):
                at = 0.0
            if self.days and at < now - self.days * 86400:
                continue
            messages = clean_messages(row.get("messages"), self.history_turns)
            if messages:
                history[key], touched[key] = messages, at
        for key in sorted(touched, key=lambda k: touched[k], reverse=True)[MAX_KEYS:]:
            history.pop(key, None)
            touched.pop(key, None)
        used = set(_tokens(m for msgs in history.values() for m in msgs))
        cards = {str(t): str(v) for t, v in (data.get("card_results") or {}).items()
                 if t in used and isinstance(v, str)}
        return history, touched, cards

    # ── 寫 ───────────────────────────────────────────────────────────

    def snapshot(self, person: int, history: Dict[object, List[Message]], touched: Dict[object, float],
                 card_results: Dict[str, str]) -> dict:
        """要寫進檔的內容（目前版本）：只有屬於 person 的段，照 history_turns、days、MAX_KEYS 裁；卡片結果只放還引用到的。"""
        now = self._clock()
        rows: Dict[str, dict] = {}
        stamps: Dict[str, float] = {}
        for key, messages in list(history.items()):
            if person_of(key) != person or not messages:
                continue
            try:
                name = key_name(key, person)
            except (ValueError, TypeError):
                continue
            at = float(touched.get(key) or now)
            if self.days and at < now - self.days * 86400:
                continue
            msgs = list(messages)
            keep = 2 * self.history_turns
            msgs = msgs[len(msgs) - keep:] if keep and len(msgs) > keep else (msgs if keep else [])
            dumped = _dump_messages(msgs)
            if dumped:
                rows[name], stamps[name] = {"touched": round(at, 3), "messages": dumped}, at
        for name in sorted(stamps, key=lambda n: stamps[n], reverse=True)[MAX_KEYS:]:
            rows.pop(name, None)
        used = set()
        for row in rows.values():
            for m in row["messages"]:
                used.update(wake_mod.MARK_RE.findall(m["content"]))
        cards = {t: card_results[t] for t in sorted(used) if t in card_results}
        return MEMORY.upgrade_data({"schema_version": MEMORY.current, "person": int(person), "keys": rows,
                                    "card_results": cards})

    def save(self, person: int, history: Dict[object, List[Message]], touched: Dict[object, float],
             card_results: Dict[str, str]) -> bool:
        """只寫屬於 person 的段。frozen 的人、沒有保管箱 → 不寫回 False。寫失敗 → 記 log 回 False（不往外丟）。
        全部段都空了＝刪掉檔（沒有檔就什麼都不做，不建資料夾）。"""
        try:
            person = int(person)
            if not self.enabled or self.frozen(person):
                return False
            data = self.snapshot(person, history, touched, card_results)
            path = self.path(person)
            if not data["keys"]:
                if os.path.exists(path):
                    os.remove(path)
                return True
            atomic_write_bytes(path, self._user_vault(person).encrypt(data))
            return True
        except Exception:
            logging.exception("[AGENT] could not save the AI memory (kept in memory)")
            return False


def days_of(agent) -> int:
    """config 的 agent.memory_days（沒寫或寫錯＝預設 30；0＝不丟）。"""
    value = (agent or {}).get("memory_days", DEFAULT_DAYS) if isinstance(agent, dict) else DEFAULT_DAYS
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= DAYS_MAX:
        return DEFAULT_DAYS
    return int(value)


def enabled(agent) -> bool:
    """config 的 agent.persist_memory：None／{}（測試、評測、臨時建的 loop）＝關；有 agent 區塊而沒寫＝開（預設）。"""
    if not isinstance(agent, dict) or not agent:
        return False
    return agent.get("persist_memory", AGENT_MEMORY_DEFAULTS["persist_memory"]) is True


__all__ = ["FOLDER", "MAX_KEYS", "MEMORY", "MemoryStore", "clean_messages", "days_of", "enabled", "key_name", "key_of",
           "person_of"]
