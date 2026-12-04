"""
AI 對話記憶存檔（docs/adr/0049）：重開 SYNOX 之後 AI 還記得上一段。

    data/agent_memory/<人的 id>.json.enc     一個人一個檔、那個人自己的保管箱金鑰（vault.for_user(id).at(...)）

- **只在有保管箱時存**：沒有保管箱＝不建這個物件，記憶照舊只在記憶體（重開就忘）；不寫明文的退路。
- 存的跟記憶體裡的一樣：每段對話最近 `history_turns` 輪的「人話 → 最後回答」（只有 user／assistant、只有字），
  加上這些段還引用到的卡片結果（記號 → 給 AI 的結果）。圖、附件內容、引用原文、工具的中間過程本來就不在記憶裡，也不存。
- 每段的鍵在檔裡寫成名字：私訊＝`dm`；網頁的一段＝`thread:<段>`；群組＝`chat:<群組 id>`。頻道 AI（負號 id、很多人共用）不存。
- 裁切：讀與寫都照 `history_turns`（每段最多幾輪）、`days`（多少天沒動的段丟掉；0＝不丟）、`MAX_KEYS`（一個人最多幾段，丟最久沒動的）。
- 版本：`MEMORY` 鏈（ADR 0044）；讀的時候 `upgrade_file(..., VaultCodec(那個人的保管箱))`，寫的一律是目前格式。
  太新的檔＝這個人這次執行不讀也不寫（frozen）；真的解不開／不是 JSON／形狀不對＝改名 `.corrupt-<時間>` 留證據、從空的開始；
  別的程序正拿著升級的鎖（或升級步驟出錯）＝不改名、這次不讀，下次再讀（BUSY）。
- 不經記憶體改檔：`forget`（忘掉一段；存檔關著時 `/ai_reset` 也用它）、`prune`／`sweep`（memory_days 過期清理，
  連同 `.corrupt-` 證據檔與這個資料夾的升級前備份）。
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
from synox.datastore.migrate import CURRENT, FAILED, PLANNED, TOO_NEW, UPGRADED, Chain, VaultCodec, \
    inspect_file, upgrade_file
from synox.datastore.migrate import MISSING as MIGRATE_MISSING
from synox.datastore.versioned import BACKUP_DIR, atomic_write_bytes
from synox.vault.vault import SUFFIX
from synox.llm.base import ASSISTANT, USER, Message

FOLDER = "agent_memory"
MAX_KEYS = 64
DEFAULT_DAYS = int(AGENT_MEMORY_DEFAULTS["memory_days"])
DAYS_MAX = AGENT_MEMORY_DAYS_MAX
DM = "dm"
THREAD = "thread:"
CHAT = "chat:"
CORRUPT_MARK = ".corrupt-"
# MemoryStore.read／forget 的狀態
MISSING, OK, FROZEN, CORRUPT, BUSY = "missing", "ok", "frozen", "corrupt", "busy"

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


def join_messages(older: List[Message], newer: List[Message]) -> List[Message]:
    """檔裡的（較舊）＋記憶體裡的（較新）接起來：較舊的尾巴跟較新的開頭重疊的部分只留一份（存檔關了又開、剛好讀不到時
    同一段不會變兩份）。"""
    a = [(m.role, m.content) for m in older]
    b = [(m.role, m.content) for m in newer]
    for n in range(min(len(a), len(b)), 0, -1):
        if a[len(a) - n:] == b[:n]:
            return list(older) + list(newer)[n:]
    return list(older) + list(newer)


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

    def read(self, person: int) -> Tuple[str, Optional[dict]]:
        """這個人的檔（已經升到目前版本、解開的 JSON）。回 (狀態, 內容)：
        MISSING＝沒有檔；OK；FROZEN＝較新版本寫的（之後不讀不寫）；CORRUPT＝真的解不開或格式不對（已改名 .corrupt-<時間>）；
        BUSY＝別的程序正拿著升級的鎖、或升級步驟出錯（檔原封不動、不改名，下次再讀）。不往外丟。"""
        person = int(person)
        if not self.enabled:
            return MISSING, None
        if self.frozen(person):
            return FROZEN, None
        path = self.path(person)
        if not os.path.exists(path):
            return MISSING, None
        vault = self._user_vault(person)
        codec = VaultCodec(vault)
        try:
            seen = inspect_file(path, MEMORY, codec)       # 只看不改、不拿鎖：解不開／不是 JSON／太新
        except Exception as e:                              # 解得開但不是 JSON（VaultCodec 只把 VaultError 轉成 DataError）
            self._corrupt(path, type(e).__name__)
            return CORRUPT, None
        if seen.action == MIGRATE_MISSING:
            return MISSING, None
        if seen.action == TOO_NEW:
            self._freeze(person)
            logging.warning("[AGENT] AI memory of %s is from a newer SYNOX: not read, not written", person)
            return FROZEN, None
        if seen.action == FAILED:
            self._corrupt(path, "unreadable")
            return CORRUPT, None
        if seen.action == PLANNED:                          # 舊版：升級（有備份、有鎖）
            try:
                out = upgrade_file(path, MEMORY, codec)
            except Exception as e:
                logging.warning("[AGENT] AI memory of %s could not be upgraded now (%s); will try again later",
                                person, type(e).__name__)
                return BUSY, None
            if out.action == TOO_NEW:
                self._freeze(person)
                return FROZEN, None
            if out.action not in (UPGRADED, CURRENT):       # 鎖忙（BusyError）或步驟出錯：檔不動、不改名
                logging.warning("[AGENT] AI memory of %s could not be upgraded now; will try again later", person)
                return BUSY, None
        try:
            with open(path, "rb") as f:
                data = vault.decrypt(f.read(), where=os.path.basename(path))
            if not isinstance(data, dict) or not isinstance(data.get("keys"), dict):
                raise ValueError("not a memory file")
            if data.get("person") is not None and int(data.get("person")) != person:
                raise ValueError("person does not match the file name")
            if not isinstance(data.get("card_results", {}), dict):
                raise ValueError("card_results is not an object")
        except FileNotFoundError:
            return MISSING, None
        except Exception as e:
            self._corrupt(path, type(e).__name__)
            return CORRUPT, None
        data.setdefault("card_results", {})
        return OK, data

    def load_status(self, person: int):
        """(狀態, 每段的訊息, 每段最後寫入的時間, 卡片結果)。狀態見 read；不是 OK 時三個都是空的。讀完照 history_turns、days、MAX_KEYS 裁。"""
        try:
            status, data = self.read(person)
            if status != OK:
                return status, {}, {}, {}
            history, touched, cards = self._trim_loaded(int(person), data)
            return OK, history, touched, cards
        except Exception:
            logging.exception("[AGENT] could not load the AI memory (will try again later)")
            return BUSY, {}, {}, {}

    def load(self, person: int) -> Tuple[Dict[object, List[Message]], Dict[object, float], Dict[str, str]]:
        """(每段的訊息, 每段最後寫入的時間, 卡片結果)。沒有檔、壞檔（改名）、太新（frozen）、讀不到＝三個空的。"""
        _status, history, touched, cards = self.load_status(person)
        return history, touched, cards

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

    # ── 不經記憶體改檔：忘掉一段、過期清理（docs/adr/0049 實作備註）──────────────
    # 呼叫端（AgentLoop）拿著這個人的鎖；記憶存檔關著時 /ai_reset 也走 forget（檔在就一定刪掉那段）。

    def _rewrite(self, person: int, data: dict) -> None:
        """改過的內容寫回（只留還被引用的卡片結果）；一段都不剩＝刪檔。"""
        keys = data.get("keys") or {}
        used = set()
        for row in keys.values():
            for m in (row.get("messages") if isinstance(row, dict) else None) or ():
                if isinstance(m, dict) and isinstance(m.get("content"), str):
                    used.update(wake_mod.MARK_RE.findall(m["content"]))
        data["card_results"] = {t: v for t, v in (data.get("card_results") or {}).items() if t in used}
        path = self.path(person)
        if not keys:
            if os.path.exists(path):
                os.remove(path)
            return
        atomic_write_bytes(path, self._user_vault(person).encrypt(MEMORY.upgrade_data(data)))

    def forget(self, person: int, name: str) -> str:
        """從檔裡拿掉一段（名字見 key_name）。回 OK（拿掉了，或本來就沒有／沒有檔）、FROZEN（較新版本的檔，不動）、
        FAILED（現在讀不到或寫不進去，稍後再試）。不往外丟。"""
        try:
            person = int(person)
            status, data = self.read(person)
            if status in (MISSING, CORRUPT):
                return OK
            if status == FROZEN:
                return FROZEN
            if status != OK:
                return FAILED
            if name not in data["keys"]:
                return OK
            del data["keys"][name]
            self._rewrite(person, data)
            return OK
        except Exception:
            logging.exception("[AGENT] could not remove a segment from the AI memory file")
            return FAILED

    def prune(self, person: int) -> bool:
        """過期清理：檔裡超過 days 天沒動的段拿掉（全部過期＝刪檔）。days＝0＝不清。回有沒有改檔。"""
        if not self.days:
            return False
        try:
            person = int(person)
            status, data = self.read(person)
            if status != OK:
                return False
            cut = self._clock() - self.days * 86400
            old = []
            for name, row in data["keys"].items():
                try:
                    at = float(row.get("touched") or 0.0) if isinstance(row, dict) else 0.0
                except (TypeError, ValueError):
                    at = 0.0
                if at < cut:
                    old.append(name)
            if not old:
                return False
            for name in old:
                del data["keys"][name]
            self._rewrite(person, data)
            return True
        except Exception:
            logging.exception("[AGENT] could not prune the AI memory file")
            return False

    def sweep(self, lock_for: Callable[[int], object], *, segments: bool = True) -> int:
        """整個資料夾的過期清理（啟動時、之後每天一次，在背景）：每個人的檔照 days 拿掉過期的段（segments=False＝不動段：
        存檔關著時只清證據與備份）；
        壞檔留下的證據（.corrupt-<時間>）與這個資料夾的升級前備份（_migration_backups）超過 days 天的刪掉。回改了幾個人的檔。"""
        if not self.days or not os.path.isdir(self.folder):
            return 0
        cut = self._clock() - self.days * 86400
        changed = 0
        try:
            names = os.listdir(self.folder)
        except OSError:
            return 0
        for name in names:
            path = os.path.join(self.folder, name)
            base = name[:-len(SUFFIX)] if name.endswith(SUFFIX) else ""
            if base.isdigit():
                if not segments:
                    continue
                person = int(base)
                with lock_for(person):
                    changed += 1 if self.prune(person) else 0
            elif CORRUPT_MARK in name:
                _remove_if_older(path, cut)
        backups = os.path.join(self.folder, BACKUP_DIR)
        try:
            for name in os.listdir(backups):
                _remove_if_older(os.path.join(backups, name), cut)
        except OSError:
            pass
        return changed


def drop_backups(folder: str, person: int) -> None:
    """這個人的升級前備份（agent_memory/_migration_backups/<id>.json.enc.v…）全部刪掉：忘掉一段之後，舊版的備份裡
    還有那段的字。不往外丟。"""
    root = os.path.join(folder, BACKUP_DIR)
    prefix = f"{int(person)}{SUFFIX}."
    try:
        for name in os.listdir(root):
            if name.startswith(prefix):
                try:
                    os.remove(os.path.join(root, name))
                except OSError:
                    pass
    except OSError:
        pass


def _remove_if_older(path: str, cut: float) -> None:
    try:
        if os.path.isfile(path) and os.path.getmtime(path) < cut:
            os.remove(path)
    except OSError:
        pass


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


__all__ = ["BUSY", "CORRUPT", "FOLDER", "FROZEN", "MAX_KEYS", "MEMORY", "MISSING", "MemoryStore", "OK", "drop_backups",
           "join_messages", "clean_messages", "days_of", "enabled", "key_name", "key_of",
           "person_of"]
