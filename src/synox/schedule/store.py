"""
排程的資料：一份清單。有保管箱就存 data/schedule.json.enc（提醒的文字也是私人的），沒有就 data/schedule.json。

伺服器版（per_user=True）：每個人一份 data/users/<id>/schedule.json(.enc)，金鑰是那個人的（vault.for_user）。
  store.of(user) 拿那個人的；runner 用 all_stores() 掃全部人。個人版 of() 就是共用的那一份（照舊）。

資料版本（ADR 0044、0076；docs/data-migrations.md）：`SCHEDULE` 鏈。
  0 版（以前）：最外層是清單 [項目, …]，沒有版本號。
  1 版：{"schema_version": 1, "items": [項目, …]}；排程指令（kind=command）多了三個**選填**欄位：
        days（只在這些星期跑，0＝週一…6＝週日；沒有／空的＝每天）、fails（連續失敗幾次）、
        paused（自動暫停的原因；空字串或沒有＝沒暫停）、paused_at（暫停的時間，秒）。沒寫的一律當預設，所以 0→1 只包成物件、
        把壞掉的這幾欄清成預設，舊的項目內容一個字都不改（提醒照舊由 reminder.upgrade_item 另外轉 v2）。
  第一次讀這份清單時（每份檔、每個程序一次）用 upgrade_file 升級：有升級前備份、有鎖、寫回後重讀驗證。
  之後寫檔一律寫 1 版。檔案比這支程式新＝TooNewError：不讀成舊格式、不寫（讀與寫都丟，排程器記成失敗、會說）。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from isdtelekit.core import jsonstore

from synox.datastore.migrate import CURRENT, MISSING, PLANNED, TOO_NEW, UPGRADED, Chain, JsonCodec, VaultCodec, \
    inspect_file, upgrade_file
from synox.datastore.versioned import DataError, TooNewError, json_version, too_new_text
from synox.vault.vault import SUFFIX, USERS_DIR

NAME = "schedule"
SCHEDULE = Chain("schedule", current=1, title="排程與提醒 schedule")
DAY_RANGE = range(7)                    # 0＝週一 … 6＝週日（datetime.weekday()）


def clean_days(value) -> List[int]:
    """days 欄位 → 排好、不重複的 0..6；看不懂的值丟掉；沒有＝[]（每天）。"""
    if not isinstance(value, (list, tuple)):
        return []
    return sorted({int(d) for d in value if isinstance(d, int) and not isinstance(d, bool) and d in DAY_RANGE})


@SCHEDULE.step(0)
def _schedule_0_to_1(data: dict) -> dict:
    """0 版（清單，ListCodec 讀進來時先包成 {"items": 清單}）→ 1 版。內容不變：排程指令的新欄位都是選填（沒有＝預設），
    這一步只把「有寫但壞掉」的 days／fails／paused 清成預設（重跑一次結果一樣）。不是清單的 items 當作空的。"""
    items = data.get("items")
    if not isinstance(items, list):
        items = []
    for it in items:
        if not isinstance(it, dict) or it.get("kind") != "command":
            continue
        if "days" in it and it["days"] != clean_days(it["days"]):
            it["days"] = clean_days(it["days"])
        if "fails" in it and (isinstance(it["fails"], bool) or not isinstance(it["fails"], int) or it["fails"] < 0):
            it["fails"] = 0
        if "paused" in it and not isinstance(it["paused"], str):
            it["paused"] = ""
    data["items"] = items
    return data


class ListCodec:
    """0 版是清單：讀的時候包成 {"items": 清單}（沒有版本號＝0），寫的時候照原樣寫物件。給 upgrade_file 用。"""

    def __init__(self, inner):
        self.inner = inner

    def decode(self, blob: bytes, where: str):
        data = self.inner.decode(blob, where)
        return {"items": data} if isinstance(data, list) else data

    def encode(self, data) -> bytes:
        return self.inner.encode(data)


def is_todo(it: dict) -> bool:
    return it.get("v") == 2 and it.get("repeat") == "none"


def visible(it: dict) -> bool:
    """清單上看得到嗎（舊格式、/schedule_* 的一律看得到）。"""
    if not isinstance(it, dict) or it.get("v") != 2 or it.get("kind") != "remind":
        return True
    status = it.get("status")
    if status in ("done", "dismissed", "missed", "cancelled", "expired"):
        return False
    if it.get("repeat") == "once" and status == "ringing":
        return False                     # 響過了、等人按（或還在重送）：以前這時候就從清單刪掉了
    return True


class ScheduleStore:

    def __init__(self, data_dir: str, vault=None, *, per_user: bool = False, tg_id: Optional[int] = None):
        self._vault = vault
        self._data_dir = data_dir
        self._path = os.path.join(data_dir, NAME + ".json")
        self._lock = threading.RLock()
        self.per_user = per_user
        self.tg_id = tg_id                     # 伺服器版每人一份時：這份是誰的
        self._scoped: Dict[int, "ScheduleStore"] = {}
        self._listeners: List[Callable[[], None]] = []   # 清單存檔之後叫（排程馬上重看：新提醒、延後）；每人一份的共用同一串
        self._checked = False                  # 這個程序升級過這份檔了嗎（第一次讀時做一次，ADR 0044）
        self.too_new = ""                      # 檔案是較新版本寫的：原因（之後不讀不寫）

    def add_listener(self, fn: Callable[[], None]) -> None:
        """清單有寫入（新增、改、刪、延後…）之後叫 fn()（在寫入的那條執行緒、還拿著清單的鎖時叫：要快，不要等別的執行緒來讀這份清單；例外只記 log）。"""
        self._listeners.append(fn)

    def _changed(self) -> None:
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:
                logging.exception("[SCHEDULE] change listener failed")

    # ── 每人一份 ─────────────────────────────────────────────────────

    def of(self, user) -> "ScheduleStore":
        if not self.per_user:
            return self
        tg_id = user if isinstance(user, int) and not isinstance(user, bool) else getattr(user, "tg_id", None)
        if not isinstance(tg_id, int) or isinstance(tg_id, bool):
            raise ValueError("schedule store .of(user) needs a user with an integer tg_id")
        with self._lock:
            found = self._scoped.get(tg_id)
            if found is None:
                folder = os.path.join(self._data_dir, USERS_DIR, str(tg_id))
                vault = self._vault.for_user(tg_id) if self._vault is not None else None
                found = self._scoped[tg_id] = ScheduleStore(folder, vault, tg_id=tg_id)
                found._listeners = self._listeners
            return found

    def all_stores(self) -> List["ScheduleStore"]:
        """runner 掃的那些：個人版＝自己；伺服器版＝data/users/<id>/ 底下有排程檔的每個人。"""
        if not self.per_user:
            return [self]
        base = os.path.join(self._data_dir, USERS_DIR)
        found = set()
        if os.path.isdir(base):
            for name in os.listdir(base):
                if not name.isdigit():
                    continue
                folder = os.path.join(base, name)
                if os.path.exists(os.path.join(folder, NAME + SUFFIX)) or \
                        os.path.exists(os.path.join(folder, NAME + ".json")):
                    found.add(int(name))
        with self._lock:
            found |= set(self._scoped)
        return [self.of(tg_id) for tg_id in sorted(found)]

    # ── 清單 ─────────────────────────────────────────────────────────

    @property
    def path(self) -> str:
        return self._vault.path(NAME) if self._vault is not None else self._path

    def _codec(self):
        return ListCodec(VaultCodec(self._vault) if self._vault is not None else JsonCodec(indent=2))

    def _upgrade_once(self) -> None:
        """第一次讀：檔案是舊版就升級（備份、鎖、驗證都在 upgrade_file 裡）；太新就記下來（之後不讀不寫）。
        升級失敗（鎖忙、步驟出錯）不擋：這次在記憶體裡升著讀，下次再試寫回。"""
        if self._checked:
            return
        self._checked = True
        path = self.path
        if not os.path.exists(path):
            return
        try:
            seen = inspect_file(path, SCHEDULE, self._codec())
        except Exception:
            logging.exception("[SCHEDULE] cannot inspect the schedule file version")
            return
        if seen.action == TOO_NEW:
            self.too_new = seen.message or too_new_text(SCHEDULE.label, seen.before or 0, SCHEDULE.current)
            logging.warning("[SCHEDULE] %s is from a newer SYNOX: not read, not written", os.path.basename(path))
            return
        if seen.action != PLANNED:
            return
        out = upgrade_file(path, SCHEDULE, self._codec())
        if out.action == UPGRADED:
            logging.info("[SCHEDULE] %s upgraded %s -> %s (backup %s)", os.path.basename(path), out.before, out.after,
                         os.path.basename(out.backup))
        elif out.action == TOO_NEW:
            self.too_new = out.message
        elif out.action not in (CURRENT, MISSING):
            self._checked = False                       # 鎖忙、步驟出錯：下次再試（這次在記憶體裡升著讀）
            logging.warning("[SCHEDULE] %s could not be upgraded now: %s", os.path.basename(path), out.message)

    def _load(self) -> List[dict]:
        self._upgrade_once()
        if self.too_new:
            raise TooNewError(self.too_new)
        data = self._vault.load_json(NAME, None) if self._vault is not None else jsonstore.load_json(self._path, None)
        if data is None:
            return []
        if isinstance(data, list):                      # 0 版（還沒升級好，或舊版程式剛寫過）：在記憶體裡升
            data = {"items": data}
        if not isinstance(data, dict):
            return []
        try:
            version = json_version(data, SCHEDULE.version_key, NAME)
            if version > SCHEDULE.current:
                self.too_new = too_new_text(SCHEDULE.label, version, SCHEDULE.current)
                raise TooNewError(self.too_new)
            if version < SCHEDULE.current:
                data = SCHEDULE.upgrade_data(data, NAME)
        except TooNewError:
            raise
        except DataError:
            logging.warning("[SCHEDULE] schedule file version unreadable; treated as empty (file left as is)")
            return []
        items = data.get("items")
        return items if isinstance(items, list) else []

    def _save(self, items: List[dict]) -> None:
        if self.too_new:
            raise TooNewError(self.too_new)
        data = {SCHEDULE.version_key: SCHEDULE.current, "items": list(items)}
        if self._vault is not None:
            self._vault.save_json(NAME, data)
        else:
            os.makedirs(self._data_dir, exist_ok=True)
            jsonstore.save_json(self._path, data)
        self._changed()

    @property
    def lock(self):
        return self._lock

    def raw_items(self) -> List[dict]:
        """檔案裡的全部（含已經響過、等送達結果的提醒）：給提醒引擎。"""
        with self._lock:
            return self._load()

    def items(self, kind: Optional[str] = None) -> List[dict]:
        """清單上看得到的（/remind_list、/schedule_list、網頁鬧鐘、remove_nth 都照這個順序）：
        提醒＝有時間的在前、待辦在後；響過了等人按的一次性提醒、已經處理完的不列（以前「響過就刪」，看起來一樣）。"""
        with self._lock:
            shown = [it for it in self._load() if (kind is None or it.get("kind") == kind) and visible(it)]
        if kind == "remind":
            shown.sort(key=lambda it: 1 if is_todo(it) else 0)
        return shown

    def add_reminder(self, build: Callable[[int], "object"]) -> dict:
        """新的一筆提醒／待辦（v2）：build(新 id) → reminder.Reminder。回存進去的 dict。"""
        with self._lock:
            items = self._load()
            rem = build(max([int(it.get("id", 0) or 0) for it in items] + [0]) + 1)
            data = rem.to_dict()
            items.append(data)
            self._save(items)
            return data

    def upgrade_all(self) -> List[dict]:
        """讀檔、把舊格式的提醒轉成 v2（reminder.upgrade_item）存回去；讀不懂的原樣留著（記 log、不刪）。回全部。"""
        from synox.schedule import reminder
        with self._lock:
            items = self._load()
            out, changed = [], False
            for it in items:
                if isinstance(it, dict) and it.get("kind") == reminder.KIND and not reminder.is_v2(it):
                    up = reminder.upgrade_item(it)
                    if up is None:
                        logging.warning("[SCHEDULE] reminder %s: time unreadable, left as is", it.get("id"))
                        out.append(it)
                        continue
                    out.append(up)
                    changed = True
                else:
                    out.append(it)
            if changed:
                self._save(out)
            return out

    def update_reminder(self, rid: int, fn: Callable[["object"], "object"]) -> Tuple[bool, "object"]:
        """改一筆提醒（v2）：fn(Reminder) → Reminder（存回去）｜None（從清單拿掉）。回 (找到了嗎, fn 的回傳)。
        舊格式的先轉；讀不懂的不動（找不到）。"""
        from synox.schedule import reminder
        with self._lock:
            items = self._load()
            for i, it in enumerate(items):
                if not isinstance(it, dict) or it.get("kind") != reminder.KIND or it.get("id") != rid:
                    continue
                data = it if reminder.is_v2(it) else reminder.upgrade_item(it)
                if data is None:
                    return False, None
                try:
                    rem = reminder.Reminder.from_dict(data)
                except ValueError:
                    return False, None
                result = fn(rem)
                if result is None:
                    del items[i]
                else:
                    items[i] = result.to_dict()
                self._save(items)
                return True, result
            return False, None

    def add(self, kind: str, time_hhmm: str, owner: int, *, text: str = "", command: str = "",
            date: str = "", days: Optional[List[int]] = None) -> dict:
        """舊的加法（v1 格式；/schedule_add、通知中心的「5 分鐘後再提醒」）。提醒引擎讀到時自動轉成 v2。
        days（只有排程指令）：只在這些星期跑（0＝週一）；沒給／空的＝每天（不寫這一欄，跟以前一樣）。"""
        with self._lock:
            items = self._load()
            item = {"id": max([it.get("id", 0) for it in items] + [0]) + 1, "kind": kind, "time": time_hhmm,
                    "date": date, "text": text, "command": command, "owner": owner, "last_run": "",
                    "created": int(time.time())}
            if kind == "command" and clean_days(days):
                item["days"] = clean_days(days)
            items.append(item)
            self._save(items)
            return item

    def update_command(self, item_id: int, fn: Callable[[dict], Optional[dict]]) -> Optional[dict]:
        """改一筆排程指令：fn(那一筆的副本) → 新的那一筆（存回去）｜None（不改）。回存回去的那一筆；找不到＝None。"""
        with self._lock:
            items = self._load()
            for i, it in enumerate(items):
                if isinstance(it, dict) and it.get("kind") == "command" and it.get("id") == item_id:
                    new = fn(dict(it))
                    if new is None:
                        return None
                    items[i] = new
                    self._save(items)
                    return new
            return None

    def record_outcome(self, item_id: int, failed: bool, pause_after: int, why: str = "",
                       now: Optional[float] = None) -> Optional[dict]:
        """記下排程指令這一次跑得成不成功（ADR 0076）。成功＝fails 歸零；失敗＝fails+1，連續 pause_after 次就暫停。
        回「這一次剛被暫停的那一筆」（之前就暫停了、或沒暫停＝None）。"""
        paused: List[dict] = []

        def change(it: dict) -> Optional[dict]:
            before = int(it.get("fails") or 0)
            fails = before + 1 if failed else 0
            if fails == before and not failed:
                return None                              # 本來就是 0：不寫檔
            it["fails"] = fails
            if failed and fails >= pause_after and not it.get("paused"):
                it["paused"] = (why or "failed")[:120]
                it["paused_at"] = int(time.time() if now is None else now)
                paused.append(it)
            return it
        self.update_command(item_id, change)
        return paused[0] if paused else None

    def resume(self, item_id: int) -> Optional[dict]:
        """恢復一筆暫停的排程指令（連續失敗歸零）。回那一筆；找不到＝None；本來就沒暫停也回那一筆（不改）。"""
        found: List[dict] = []

        def change(it: dict) -> Optional[dict]:
            found.append(it)
            if not it.get("paused") and not it.get("fails"):
                return None
            it["paused"], it["fails"] = "", 0
            it.pop("paused_at", None)
            return it
        out = self.update_command(item_id, change)
        return out if out is not None else (found[0] if found else None)

    def remove_nth(self, kind: str, n: int) -> Optional[dict]:
        """這一類的第 n 個（照 *_list 顯示的順序，從 1 開始）。"""
        with self._lock:
            items = self._load()
            mine = self.items(kind)
            mine = [next(it for it in items if it == shown) for shown in mine]
            if not 0 < n <= len(mine):
                return None
            gone = mine[n - 1]
            self._save([it for it in items if it is not gone])
            return gone

    def remove_id(self, item_id: int) -> None:
        with self._lock:
            self._save([it for it in self._load() if it.get("id") != item_id])

    def mark_run(self, item_id: int, date: str) -> None:
        with self._lock:
            items = self._load()
            for it in items:
                if it.get("id") == item_id:
                    it["last_run"] = date
            self._save(items)
