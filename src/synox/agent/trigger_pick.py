"""
觸發詞撞到時，讓使用者選（docs/adr/0079）。

裝了好幾個工具，難免有兩個以上對同一個字有反應（例如系統的提醒寫了「提醒」，某個工具寫了「提醒我」）。以前 SYNOX
只把兩邊都排在前面、交給 AI 自己猜；現在：

    使用者在私訊打了一句話（不是指令、不是在回答問題、沒有附件或引用）
      → find(看得到的工具, 這句話)：有兩個以上工具的觸發字**在這句話裡互相重疊**（一樣，或一個包含另一個）
      → 他之前記住過這一組怎麼選 → 照記住的（用那個工具；或「讓 AI 判斷」＝照舊）
      → 沒記住 → 這句話先收著，送一則「這句話對到好幾個工具，要用哪一個？」＋按鈕：
           〔1. 工具 A〕〔📌 以後都用它〕
           〔2. 工具 B〕〔📌 以後都用它〕
           〔🤖 讓 AI 判斷〕〔📌 以後都讓 AI 判斷〕〔✕ 這句不用了〕
      → 按了 → **同一句話**開一輪人話（跟打字同一條路），只是這一輪：選的那個工具一定在清單裡、
        其他撞到的工具的觸發字這一輪不算，系統在這一輪的狀態寫一行「使用者選了〈A〉」。

只有一個工具對到、或對到的幾個字互不重疊（「記帳後提醒我」＝兩件事）＝照舊，不問。

規則：
- **選擇不是權限**：按了只是決定「這句話交給哪個工具」，工具的每一次呼叫照舊經 ai_decision／policy.decide、
  危險的照舊出核准卡；收著的那句話就是他自己打的字，不會變成別的。驗證碼在 intercept_code 就攔掉了，到不了這裡。
- 按鈕綁 agent.ai（跟打字給 AI 同一個權限）；callback_data 只有隨機代號與序號；別人按＝「這不是你的按鈕」；
  過期（PICK_TTL）、按過、作廢＝一句話、不叫 AI。收著的句子只在記憶體（重開＝過期，請他再打一次）。
- 記住的選擇：每人一份，存在 data/user_prefs/<id>.json(.enc) 的 "trigger_picks"（有保管箱＝加密）：
      {"version": 1, "picks": {"remind|tool_a": "tool_a", "tool_b|tool_c": "*"}}
  鍵＝撞到的那幾個工具名（排序、用 | 接）；值＝選的工具名，或 "*"＝讓 AI 判斷。裝了第三個也撞到的工具＝鍵不一樣＝再問一次。
  網頁「設定 → 我的指令」看得到、可以一筆一筆忘掉或全部忘掉（web/api_commands.py 的 trigger_picks_*）。
  比這支程式新的版本＝不讀成空的、不寫（TooNewError）。0 版（沒有 version）＝升成 1 版（upgrade）。
- 安裝或連接新工具時：安裝報告多一條提醒，列出它跟已裝的哪個工具的觸發字撞到（install_warnings；讀 data/agent_index.json）。
- log 只寫工具名與個數，不寫他說的話。
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

PREFIX = "agent_trig:"
PICK_TTL = 1800.0
MAX_CANDIDATES = 4                    # Discord 一則最多 5 列：4 個工具＋最後一列
KEEP_PER_OWNER = 10
KEY = "trigger_picks"
VERSION = 1
AI = "*"                              # 記住「讓 AI 判斷」
MAX_PICKS = 200
TITLE_MAX = 30
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")

TEXT = {
    "ask": "🔀 這句話對到好幾個工具（{words}），要用哪一個？\n「{said}」",
    "remember": "📌 以後都用它",
    "ai": "🤖 讓 AI 判斷",
    "ai_remember": "📌 以後都讓 AI 判斷",
    "drop": "✕ 這句不用了",
    "chose": "👉 你選了：{title}",
    "chose_ai": "👉 你選了：讓 AI 判斷",
    "remembered": "（記住了：之後一樣的情況直接這樣做；要改到網頁「設定 → 我的指令」。）",
    "dropped": "好，這句先不處理。",
    "not_yours": "這不是你的按鈕。",
    "expired": "⌛ 這個選擇已經過期了（或按過了）。要的話再打一次那句話。",
    "used": "（照你記住的選擇：這種情況用〈{title}〉。要改到網頁「設定 → 我的指令」。）",
    "note": ("〔觸發詞撞到〕使用者這句話同時對到好幾個工具，他親手選了〈{title}〉（工具名開頭 {group}__）來處理："
             "這件事用它的工具，不要改用{others}。"),
    "install": "觸發詞跟已裝的〈{other}〉撞到：「{mine}」／「{theirs}」。使用者說到這些字時，SYNOX 會先問他要用哪一個（可以記住選擇）。",
    "install_skill": "說明書的名字「{skill}」跟已裝的〈{other}〉一樣：AI 讀說明書時可能拿錯，建議請作者換一個名字。",
    "too_new": "這份「觸發詞的選擇」是較新版本的 SYNOX 寫的，這一版不讀也不改；請升級 SYNOX。",
}


class TooNewError(Exception):
    """存檔的版本比這支程式新：不讀成空的、不寫。"""


# ── 比對 ────────────────────────────────────────────────────────────

def norm(word) -> str:
    return unicodedata.normalize("NFKC", str(word or "")).strip().casefold()


def overlaps(a: str, b: str) -> bool:
    """兩個（正規化過的）觸發字算不算撞到：一樣，或一個包含另一個。"""
    return bool(a) and bool(b) and (a == b or a in b or b in a)


@dataclass
class Candidate:
    name: str
    title: str
    group: str


@dataclass
class Conflict:
    words: List[str]
    candidates: List[Candidate]

    @property
    def key(self) -> str:
        return key_of(c.name for c in self.candidates)


def key_of(names: Iterable[str]) -> str:
    return "|".join(sorted(set(names)))


def _title(entry) -> str:
    title = " ".join(str(getattr(entry, "title", "") or getattr(entry, "name", "")).split())
    return title if len(title) <= TITLE_MAX else title[:TITLE_MAX - 1] + "…"


def find(entries: Sequence, text: str) -> Optional[Conflict]:
    """這句話裡，有沒有兩個以上工具的觸發字互相重疊。entries：看得到的 index.Entry（要有 group 與 triggers）。
    回第一組（照 entries 的順序）；沒有＝None。"""
    said = norm(text)
    if not said:
        return None
    hits: List[Tuple[object, List[str], List[str]]] = []       # (entry, 正規化的字, 原字)
    for e in entries:
        if not getattr(e, "group", "") or not getattr(e, "triggers", None):
            continue
        pairs = [(norm(w), str(w).strip()) for w in e.triggers if norm(w) and norm(w) in said]
        if pairs:
            hits.append((e, [p[0] for p in pairs], [p[1] for p in pairs]))
    if len(hits) < 2:
        return None
    n = len(hits)
    linked = [[j for j in range(n) if j != i and any(overlaps(a, b) for a in hits[i][1] for b in hits[j][1])]
              for i in range(n)]
    for start in range(n):
        if not linked[start]:
            continue
        seen, todo = {start}, [start]
        while todo:
            for j in linked[todo.pop()]:
                if j not in seen:
                    seen.add(j)
                    todo.append(j)
        group = sorted(seen)[:MAX_CANDIDATES]
        words: List[str] = []
        for i in group:
            for w, raw in zip(hits[i][1], hits[i][2]):
                if any(overlaps(w, b) for j in group if j != i for b in hits[j][1]) and raw not in words:
                    words.append(raw)
        return Conflict(words, [Candidate(hits[i][0].name, _title(hits[i][0]), hits[i][0].group) for i in group])
    return None


def all_conflicts(entries: Sequence) -> List[dict]:
    """兩兩比：哪些工具的觸發字會撞到（不看句子；網頁設定頁、安裝報告用）。[{"a", "a_title", "b", "b_title", "words"}]"""
    out = []
    items = [e for e in entries if getattr(e, "group", "") and getattr(e, "triggers", None)]
    for i, a in enumerate(items):
        for b in items[i + 1:]:
            words = [(x, y) for x in a.triggers for y in b.triggers if overlaps(norm(x), norm(y))]
            if words:
                out.append({"a": a.name, "a_title": _title(a), "b": b.name, "b_title": _title(b),
                            "words": [f"{x}／{y}" if norm(x) != norm(y) else str(x) for x, y in words][:6]})
    return out


# ── 記住的選擇（每人一份）────────────────────────────────────────────

def upgrade(raw) -> dict:
    """存檔 → 目前的格式（ADR 0044：逐版升、比這支新的丟 TooNewError）。壞的部分當作沒寫。"""
    if raw is None:
        return {"version": VERSION, "picks": {}}
    if not isinstance(raw, dict):
        return {"version": VERSION, "picks": {}}
    version = raw.get("version", 0)
    if not isinstance(version, int) or isinstance(version, bool) or version < 0:
        version = 0
    if version > VERSION:
        raise TooNewError(TEXT["too_new"])
    data = dict(raw)
    if version == 0:                                  # 0 → 1：沒有 version 的（手寫、早期的）＝只留 picks
        data = {"version": 1, "picks": data.get("picks") if isinstance(data.get("picks"), dict) else {}}
    picks = {}
    for k, v in (data.get("picks") or {}).items():
        names = str(k).split("|")
        if (isinstance(k, str) and isinstance(v, str) and 2 <= len(names) <= 8
                and all(_NAME.match(n) for n in names) and key_of(names) == k and (v == AI or v in names)):
            picks[k] = v
    return {"version": VERSION, "picks": dict(list(picks.items())[:MAX_PICKS])}


class Picks:
    """UserPrefs 上的一個鍵（跟自訂指令同一個檔；有保管箱就加密）。讀不到（解不開、太新）一律丟錯，不當成空的蓋過去。"""

    def __init__(self, prefs):
        self.prefs = prefs
        self._lock = threading.Lock()

    def all(self, tg_id: int) -> Dict[str, str]:
        return dict(upgrade(self.prefs.get(int(tg_id), KEY))["picks"])

    def get(self, tg_id: int, key: str) -> Optional[str]:
        return self.all(tg_id).get(key)

    def _write(self, tg_id: int, picks: Dict[str, str]) -> None:
        self.prefs.set(int(tg_id), KEY, {"version": VERSION, "picks": picks} if picks else None)

    def remember(self, tg_id: int, key: str, value: str) -> None:
        with self._lock:
            picks = self.all(tg_id)
            picks[key] = value
            self._write(tg_id, upgrade({"version": VERSION, "picks": picks})["picks"])

    def forget(self, tg_id: int, key: Optional[str] = None) -> None:
        """key＝None：全部忘掉。"""
        with self._lock:
            picks: Dict[str, str] = {}
            if key is not None:
                picks = self.all(tg_id)
                picks.pop(key, None)
            self._write(tg_id, picks)


def picks_of(app) -> Optional[Picks]:
    """自訂指令的偏好檔（aliases.install 建）；沒有＝None（記不住，只能每次問）。"""
    extras = getattr(app, "extras", None)
    if not isinstance(extras, dict):
        return None
    hit = extras.get("synox_trigger_picks")
    if hit is not None:
        return hit
    from synox import aliases
    st = aliases.store(app)
    if st is None:
        return None
    hit = extras["synox_trigger_picks"] = Picks(st.prefs)
    return hit


def remembered(app, user, conflict: Conflict) -> Optional[str]:
    """這個人對這一組記住的選擇：工具名、AI（"*"）或 None（沒記住、讀不到）。"""
    store = picks_of(app)
    if store is None:
        return None
    try:
        value = store.get(int(getattr(user, "tg_id", 0) or 0), conflict.key)
    except Exception as e:
        logging.warning("[AGENT] trigger picks unreadable: %s", type(e).__name__)
        return None
    if value == AI or value in {c.name for c in conflict.candidates}:
        return value
    return None


# ── 這一輪：選了誰 ────────────────────────────────────────────────────

@dataclass
class Pick:
    chosen: Candidate
    others: List[Candidate] = field(default_factory=list)

    @property
    def keep(self) -> str:
        return f"{self.chosen.group}__"

    @property
    def drop(self) -> Tuple[str, ...]:
        return tuple(f"{c.group}__" for c in self.others if c.group != self.chosen.group)

    def note(self) -> str:
        others = "、".join(f"〈{c.title}〉" for c in self.others) or "其他工具"
        return TEXT["note"].format(title=self.chosen.title, group=self.chosen.group, others=others)


def pick_for(conflict: Conflict, name: str) -> Optional[Pick]:
    chosen = next((c for c in conflict.candidates if c.name == name), None)
    if chosen is None:
        return None
    return Pick(chosen, [c for c in conflict.candidates if c.name != name])


# ── 收著的句子與按鈕（只在記憶體）──────────────────────────────────────

@dataclass
class _Held:
    owner: int
    chat_id: int
    surface: Tuple[str, str]
    text: str
    conflict: Conflict
    expires: float


def markup(token: str, conflict: Conflict) -> dict:
    rows = [[{"text": f"{i + 1}. {c.title}", "callback_data": f"{PREFIX}c:{token}:{i}"},
             {"text": TEXT["remember"], "callback_data": f"{PREFIX}r:{token}:{i}"}]
            for i, c in enumerate(conflict.candidates)]
    rows.append([{"text": TEXT["ai"], "callback_data": f"{PREFIX}a:{token}"},
                 {"text": TEXT["ai_remember"], "callback_data": f"{PREFIX}A:{token}"},
                 {"text": TEXT["drop"], "callback_data": f"{PREFIX}x:{token}"}])
    return {"inline_keyboard": rows}


def ask_text(conflict: Conflict, said: str) -> str:
    said = " ".join(str(said or "").split())
    said = said if len(said) <= 60 else said[:59] + "…"
    return TEXT["ask"].format(words="、".join(f"「{w}」" for w in conflict.words[:4]), said=said)


class PickDesk:
    """app.extras["synox_trigger_desk"]；按鈕綁 agent.ai（agent.install）。"""

    def __init__(self, app, clock: Callable[[], float] = time.monotonic):
        self.app = app
        self.clock = clock
        self._lock = threading.Lock()
        self._held: Dict[str, _Held] = {}
        self._told: set = set()                       # 這次開機已經提過「照你記住的選擇」的（人、鍵）

    def _prune(self, now: float) -> None:
        for k in [k for k, h in self._held.items() if h.expires <= now]:
            del self._held[k]

    def open(self, owner: int, chat_id: int, surface: Tuple[str, str], text: str, conflict: Conflict) -> str:
        token = secrets.token_hex(4)
        now = self.clock()
        with self._lock:
            self._prune(now)
            mine = [k for k, h in self._held.items() if h.owner == owner]
            for k in mine[:max(0, len(mine) - KEEP_PER_OWNER + 1)]:
                del self._held[k]
            self._held[token] = _Held(int(owner), int(chat_id), tuple(surface), str(text), conflict, now + PICK_TTL)
        return token

    def ask(self, api, chat_id: int, user, text: str, conflict: Conflict) -> None:
        from synox.agent.ask import surface_of
        token = self.open(int(getattr(user, "tg_id", 0) or 0), chat_id, surface_of(api), text, conflict)
        api.send_message(chat_id, ask_text(conflict, text), reply_markup=markup(token, conflict))
        logging.info("[AGENT] chat %s: trigger words matched %d tools, asked which one (%s)", chat_id,
                     len(conflict.candidates), ",".join(c.name for c in conflict.candidates))

    def first_use(self, owner: int, key: str) -> bool:
        """這次開機第一次照記住的選擇用這一組：True（要說一句）。"""
        with self._lock:
            if (owner, key) in self._told:
                return False
            self._told.add((owner, key))
            return True

    def pending(self) -> int:
        with self._lock:
            self._prune(self.clock())
            return len(self._held)

    def on_button(self, api, cb) -> None:
        from synox.agent.ask import surface_of
        parts = (cb.data or "")[len(PREFIX):].split(":")
        action, token = (parts + ["", ""])[:2]
        index = parts[2] if len(parts) > 2 else ""
        surface = surface_of(api)
        with self._lock:
            self._prune(self.clock())
            held = self._held.get(token)
            mine = held is not None and held.owner == cb.clicker_id and held.chat_id == cb.chat_id \
                and held.surface == surface
            chosen = None
            if mine and action in ("c", "r"):
                try:
                    i = int(index)
                    chosen = held.conflict.candidates[i] if 0 <= i < len(held.conflict.candidates) else None
                except ValueError:
                    chosen = None
            ok = mine and (action in ("a", "A", "x") or chosen is not None)
            if ok:
                del self._held[token]
        if held is not None and not mine:
            api.answer_callback_query(cb.cq_id, TEXT["not_yours"])
            return
        if not ok:
            api.answer_callback_query(cb.cq_id, TEXT["expired"])
            api.remove_buttons(cb.chat_id, cb.message_id)
            return
        api.answer_callback_query(cb.cq_id)
        user = self.app.users.get_or_create(cb.clicker_id)
        if action == "x":
            self._mark(api, cb, TEXT["dropped"])
            return
        remember = action in ("r", "A")
        if remember:
            store = picks_of(self.app)
            try:
                if store is None:
                    raise RuntimeError("no prefs")
                store.remember(cb.clicker_id, held.conflict.key, chosen.name if chosen is not None else AI)
            except Exception as e:
                remember = False
                logging.warning("[AGENT] could not remember a trigger pick: %s", type(e).__name__)
        tail = TEXT["chose"].format(title=chosen.title) if chosen is not None else TEXT["chose_ai"]
        self._mark(api, cb, tail + ("\n" + TEXT["remembered"] if remember else ""))
        pick = pick_for(held.conflict, chosen.name) if chosen is not None else None
        logging.info("[AGENT] chat %s: trigger pick %s%s", cb.chat_id, chosen.name if chosen else "ai",
                     " (remembered)" if remember else "")
        start(self.app, api, cb.chat_id, user, held.text, pick)

    @staticmethod
    def _mark(api, cb, tail: str) -> None:
        try:
            out = api.edit_message_text(cb.chat_id, cb.message_id, (f"{cb.text}\n\n" if cb.text else "") + tail,
                                        reply_markup={"inline_keyboard": []})
        except Exception:
            out = None
        if not (isinstance(out, dict) and out.get("ok")):
            api.remove_buttons(cb.chat_id, cb.message_id)
            api.send_message(cb.chat_id, tail)


def desk_of(app) -> PickDesk:
    extras = getattr(app, "extras", None)
    if not isinstance(extras, dict):
        return PickDesk(app)
    desk = extras.get("synox_trigger_desk")
    if desk is None:
        desk = extras["synox_trigger_desk"] = PickDesk(app)
    return desk


def start(app, api, chat_id: int, user, text: str, pick: Optional[Pick]) -> None:
    """收著的那句話開一輪人話（跟 ask.start_answer、私訊打字同一條路）；pick＝None＝照舊讓 AI 判斷。"""
    from synox import policy
    from synox.agent import start_turn
    loop = app.extras.get("synox_agent") if isinstance(getattr(app, "extras", None), dict) else None
    if loop is None:
        api.send_message(chat_id, TEXT["expired"])
        return
    bot = policy.current_bot()
    ticket = loop.reserve(api, chat_id, user, text)
    tk = {"ticket": ticket} if ticket is not None else {}
    kw = {"pick": pick} if pick is not None else {}
    start_turn(app, loop, lambda: policy.run_as(bot, loop.run_turn, api, chat_id, user, text, **kw, **tk), tk)


def check(app, loop, api, chat_id: int, user, text: str):
    """AgentFallback 用：回 ("ask", None)＝已經送出選擇、這句收著；("go", Pick|None)＝照舊開一輪（帶 pick 或不帶）。
    關著（agent.trigger_pick=false）、不是私訊、沒撞到＝("go", None)。任何錯誤都當作沒撞到（不擋他的字）。"""
    try:
        if not loop.opt("trigger_pick") or int(chat_id) != int(getattr(user, "tg_id", 0) or 0):
            return "go", None
        from synox.agent import index
        conflict = find(index.visible_entries(app, user, loop.visible_packs(user)), text)
        if conflict is None:
            return "go", None
        value = remembered(app, user, conflict)
        if value == AI:
            return "go", None
        if value:
            pick = pick_for(conflict, value)
            desk = desk_of(app)
            if pick is not None and desk.first_use(int(user.tg_id), conflict.key):
                api.send_message(chat_id, TEXT["used"].format(title=pick.chosen.title))
            return "go", pick
        desk_of(app).ask(api, chat_id, user, text, conflict)
        return "ask", None
    except Exception:
        logging.exception("[AGENT] trigger pick check failed (ignored)")
        return "go", None


# ── 安裝、連接時的提醒 ────────────────────────────────────────────────

def installed_entries(data_dir: str) -> List[dict]:
    """data/agent_index.json 的 entries（上次啟動或載入時寫的）；讀不到＝[]。"""
    try:
        with open(os.path.join(data_dir, "agent_index.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    items = data.get("entries") if isinstance(data, dict) else None
    return [e for e in items or [] if isinstance(e, dict)]


def skill_name(manifest) -> str:
    """SKILL.md frontmatter 的 name（沒有、讀不了＝""）。"""
    if getattr(manifest, "kind", "") == "theme" or not getattr(manifest, "skill", None):
        return ""
    try:
        from synox.agent.skills import parse, read_text
        meta, _body = parse(read_text(manifest.skill_path))
    except Exception:
        return ""
    return str((meta or {}).get("name") or "").strip()


def install_warnings(manifest, data_dir: Optional[str]) -> List[str]:
    """新裝（或連接）的工具跟已裝的哪些撞到觸發字或說明書名字：安裝報告的提醒（白話，一條一句）。同名的（升級）不算。"""
    if not data_dir:
        return []
    agent = getattr(manifest, "agent", None) or {}
    mine = [str(t) for t in agent.get("triggers") or [] if str(t).strip()]
    skill = skill_name(manifest)
    out: List[str] = []
    for other in installed_entries(data_dir):
        name = str(other.get("name") or "")
        if not name or name == getattr(manifest, "name", ""):
            continue
        title = " ".join(str(other.get("title") or name).split())[:TITLE_MAX]
        theirs = [str(t) for t in other.get("triggers") or []]
        pairs = [(x, y) for x in mine for y in theirs if overlaps(norm(x), norm(y))]
        if pairs:
            out.append(TEXT["install"].format(other=title, mine="、".join(dict.fromkeys(x for x, _ in pairs)),
                                              theirs="、".join(dict.fromkeys(y for _, y in pairs))))
        if skill and norm(skill) == norm(other.get("skill") or ""):
            out.append(TEXT["install_skill"].format(skill=skill, other=title))
    return out[:10]


__all__ = ["AI", "Candidate", "Conflict", "KEY", "PICK_TTL", "PREFIX", "Pick", "PickDesk", "Picks", "TEXT",
           "TooNewError", "VERSION", "all_conflicts", "check", "desk_of", "find", "install_warnings", "key_of",
           "markup", "norm", "overlaps", "pick_for", "picks_of", "remembered", "start", "upgrade"]
