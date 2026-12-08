"""
pack 宣告的排程與自動化（pack.json 的 `schedule`、`on`；docs/adr/0061、docs/sdk.md「排程與自動化」）。

    auto = Automations(app, loop, activator)      runtime.install 建（rt.automations），接著 auto.sync()
    runtime.sync_automations(app)                  loader.load_all 結束時叫（重新載入工具之後重排；沒有 runtime＝什麼都不做）
    auto.view()                                    agenda（runtime/agenda.py）讀
    auto.run_schedule / pause / resume / run_pending / dismiss     網頁「排程與自動化」的按鈕（runtime/agenda_api.py）

**不是第三個排程器**：
- `schedule`（時間觸發）＝一個 RuntimeLoop 任務 `pack.<名字>.<id>`（owner＝pack 名字）。下一次的時間自己算（本機時間，
  加上宣告的 jitter），用 register 的 first_delay 與 next_hint 交給 loop；失敗不照 loop 的退避重試（下一個時段再跑）。
  電腦沒開的那幾次不補跑。
- `on`（事件觸發）＝一條 activator 規則 `pack.<名字>.<id>`（owner＝pack 名字，do＝下面的 fire）：
  ADR 0004 的防護全部照舊（靜態找循環、同一串、層數、冷卻、每小時上限、連續失敗暫停、全部的預算）。

到點／事件來了（fire）：一律以**擁有者**的身分、經 policy.decide（via=ROUTINE；人按「現在執行」等你處理的那一件＝BUTTON），
再過第 4 關（agent/validate.check_call、kit.parse_args）——跟 AI 叫工具同一套，不是另一套權限。
- 工具沒載入、停用、檔案在載入後被改過、指令不見了、DANGER、要一問一答、在隔離清單上、權限不給＝不跑（blocked，看得到原因）。
- mode＝pending、或指令要確認卡（DANGER／要 /sudo／要驗證碼〔needs_card〕、confirm:true 或 stepup 列了〔wants_confirm〕）
  ＝**不跑**，排進「等你處理」並通知擁有者一次；人在網頁按「現在執行」才以 BUTTON 跑（要解鎖的照樣要解鎖）。
- 跑的時候用 CardRunApi（跟核准卡按 ✅ 之後一樣）：輸出照常送到擁有者的對話（app.home），同步跑完才拿得到結果。

存檔 data/runtime/automation.json（ADR 0044：schema_version、Chain、讀時升級、壞檔改名、太新＝不讀不寫）：
每一條的暫停、上一次的時間與結果代碼、等你處理的清單（pack、哪一條、時間、原因代碼）。**沒有工具的輸出**（可能有個人資料，只在記憶體）。
"""

from __future__ import annotations

import json
import logging
import os
import random
import secrets as _secrets
import threading
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from synox.datastore.migrate import FAILED, TOO_NEW, Chain, JsonCodec, upgrade_file
from synox.datastore.versioned import atomic_write_bytes

FILE = os.path.join("runtime", "automation.json")
STATE = Chain("runtime_automation", current=1, title="排程與自動化 runtime/automation.json")
RESULTS = ("ok", "failed", "pending", "blocked", "skipped")
PENDING_MAX = 50
PENDING_TTL = 24 * 3600.0
NOTE_MAX = 200
UPPER_S = 8 * 24 * 3600.0             # loop 的 interval（上限）：下一次一定由 next_hint 給（時段一定在 8 天內）
PY_TIMEOUT = 120.0
CLI_EXTRA = 30.0
OUTPUT_LIMIT = 600

WHY = {
    "mode": "工具把這一條寫成「等你按」",
    "confirm": "這個指令要你確認才能執行",
    "elevated": "這個指令要先解鎖（/sudo）",
    "code": "這個指令要當場輸入驗證碼",
}
NOT_LOADED = {
    "disabled": "工具停用了",
    "unapproved": "工具還沒經過安裝頁核准",
    "unaccepted": "工具的標記警告還沒確認",
    "tampered": "工具的檔案被改過，沒有載入",
}


class AutomationFailed(RuntimeError):
    """這一次沒跑成（loop／activator 記成失敗）。訊息是給人看的一句話。"""


@STATE.step(0)
def _state_v0(data):
    """0 → 1：沒有版本號的舊檔（這個檔一開始就是 v1；步驟是給 ADR 0044 的規則：每個版本都升得上來）。"""
    for key in ("schedules", "on"):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    if not isinstance(data.get("pending"), list):
        data["pending"] = []
    return data


def next_slot(entry: dict, now: float, *, last_at: Optional[float] = None, jitter: float = 0.0) -> float:
    """下一次的時間（epoch 秒，一定 > now）。時段＝本機時間；間隔＝上一次＋間隔（沒跑過或已經過了＝現在＋間隔）。"""
    interval = entry.get("interval_s")
    if interval:
        base = now + interval
        if last_at is not None and now < last_at + interval < base:
            base = last_at + interval
        return base + jitter
    hour, minute = (int(x) for x in str(entry.get("at") or "00:00").split(":"))
    days = set(entry.get("days") or range(7))
    start = datetime.fromtimestamp(now)
    for add in range(0, 9):
        day = (start + timedelta(days=add)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if day.weekday() in days and day.timestamp() > now:
            return day.timestamp() + jitter
    return now + UPPER_S                          # 不會走到這裡（days 至少一天）


def _note(text) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= NOTE_MAX else text[:NOTE_MAX] + "…"


def _run_api(app, owner: int):
    """跟核准卡按 ✅ 之後一樣的 Channel：每一則照常送到擁有者的對話，同時記下結果；sync_result＝cli 同步跑完。"""
    from synox.agent.capture import CardRunApi

    class AutomationApi(CardRunApi):
        carded = False

        def send_message(self, chat_id, text, reply_markup=None, quiet=False, **kw):
            if reply_markup is not None:
                self.carded = True               # 工具自己要確認（needs_confirm）：卡已經送到對話裡
            return super().send_message(chat_id, text, reply_markup=reply_markup, quiet=quiet, **kw)

    return AutomationApi(app.home, owner)


class Automations:

    def __init__(self, app, loop, activator, *, data_dir: Optional[str] = None,
                 rand: Optional[Callable[[float, float], float]] = None):
        self.app = app
        self.loop = loop
        self.activator = activator
        if data_dir is None:
            data_dir = getattr(getattr(app, "config", None), "data_dir", "") or ""
        self.path = os.path.join(data_dir, FILE) if data_dir else ""
        self._rand = rand or random.uniform
        self._lock = threading.RLock()
        self._frozen = False
        self._data = {"schedules": {}, "on": {}, "pending": []}
        self._notes: Dict[str, str] = {}            # 上一次的那句話（只在記憶體：可能有個人資料）
        self._entries: Dict[str, Tuple[str, str, dict]] = {}     # key → (pack, kind, entry)
        self._tasks: Dict[str, str] = {}            # 任務 id → key（schedule）
        self._rules: Dict[str, str] = {}            # 規則 id → key（on）
        self._due: Dict[str, float] = {}            # key → 下一次（schedule）
        self._blocked: Dict[str, str] = {}          # key → 為什麼沒排（載入了但對不上的那幾條）
        self._declared: Dict[str, tuple] = {}       # 沒載入的工具：folder → (mtime, name, spec)
        self._load()
        loop.listeners.append(self._on_change)

    # ── 存檔 ─────────────────────────────────────────────────────────

    def _load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        out = upgrade_file(self.path, STATE, JsonCodec())
        if out.action == TOO_NEW:
            self._frozen = True
            logging.warning("[AUTOMATION] %s is from a newer SYNOX: not read, not written", FILE)
            return
        if out.action == FAILED:
            self._corrupt("unreadable")
            return
        try:
            with open(self.path, "rb") as f:
                data = JsonCodec().decode(f.read(), FILE)
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except Exception as e:
            self._corrupt(type(e).__name__)
            return
        for key in ("schedules", "on"):
            rows = data.get(key) if isinstance(data.get(key), dict) else {}
            self._data[key] = {str(k): self._row(v) for k, v in rows.items() if isinstance(v, dict)}
        self._data["pending"] = [p for p in (data.get("pending") or []) if self._pending_ok(p)][:PENDING_MAX]

    @staticmethod
    def _row(v: dict) -> dict:
        out = {"paused": v.get("paused") is True}
        if isinstance(v.get("last_at"), (int, float)) and not isinstance(v.get("last_at"), bool):
            out["last_at"] = float(v["last_at"])
        if v.get("last_result") in RESULTS:
            out["last_result"] = v["last_result"]
        return out

    @staticmethod
    def _pending_ok(p) -> bool:
        return (isinstance(p, dict) and isinstance(p.get("id"), str) and isinstance(p.get("pack"), str)
                and p.get("kind") in ("schedule", "on") and isinstance(p.get("ref"), str)
                and isinstance(p.get("at"), (int, float)) and p.get("why") in WHY)

    def _corrupt(self, why: str) -> None:
        stamp = datetime.fromtimestamp(self.loop._clock()).strftime("%Y%m%d-%H%M%S")
        try:
            os.replace(self.path, f"{self.path}.corrupt-{stamp}")
        except OSError:
            pass
        logging.warning("[AUTOMATION] %s could not be read (%s); starting empty", FILE, why)

    def _save(self) -> None:
        if not self.path or self._frozen:
            return
        with self._lock:
            data = STATE.upgrade_data({"schema_version": STATE.current,
                                       "schedules": json.loads(json.dumps(self._data["schedules"])),
                                       "on": json.loads(json.dumps(self._data["on"])),
                                       "pending": json.loads(json.dumps(self._data["pending"]))})
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            atomic_write_bytes(self.path, JsonCodec().encode(data))
        except Exception:
            logging.exception("[AUTOMATION] cannot write %s", FILE)

    # ── 登記（工具載入、重新載入之後）──────────────────────────────────

    def _packs(self) -> Dict[str, object]:
        return {p.name: p for p in list(self.app.extras.get("synox_packs") or [])}

    def _config(self):
        return self.app.extras.get("synox_config") or getattr(self.app, "config", None)

    def sync(self) -> None:
        """照目前載入的工具重排：新的登記、改了的換掉、不見的拿掉。"""
        from synox.runtime.activator import Rule, RuleError
        from synox.packs import automation as spec_mod
        want_tasks: Dict[str, str] = {}
        want_rules: Dict[str, Rule] = {}
        entries: Dict[str, Tuple[str, str, dict]] = {}
        blocked: Dict[str, str] = {}
        for name, pack in sorted(self._packs().items()):
            spec = getattr(pack.manifest, "automation", None) or {}
            for entry in spec.get("schedule") or []:
                key = f"{name}/{entry['id']}"
                entries[key] = (name, "schedule", entry)
                why = self._static_problem(pack, entry)
                if why:
                    blocked[key] = why
                    continue
                want_tasks[spec_mod.rule_id(name, entry)] = key
            for entry in spec.get("on") or []:
                key = f"{name}/{entry['id']}"
                entries[key] = (name, "on", entry)
                why = self._static_problem(pack, entry)
                if why:
                    blocked[key] = why
                    continue
                emits = tuple(f"pack.{name}#{t}" if t is not None else f"pack.{name}"
                              for _task, t in spec_mod.emitted(name, entry))
                want_rules[spec_mod.rule_id(name, entry)] = Rule(
                    id=spec_mod.rule_id(name, entry), on=entry["task"], states=tuple(entry["states"]),
                    from_states=tuple(entry["from"]), tag=entry["tag"], do=self._rule_do(name, entry["id"]),
                    emits=emits, timing="now", cooldown_s=entry["cooldown_s"], max_per_hour=entry["max_per_hour"],
                    owner=name, name=self._title(pack, entry))
        with self._lock:
            old_tasks, old_rules = dict(self._tasks), dict(self._rules)
            self._entries, self._blocked = entries, blocked
            self._tasks = want_tasks
            self._rules = {}
        for task_id in old_tasks:
            if task_id not in want_tasks:
                self.loop.unregister(task_id)
                self._due.pop(old_tasks[task_id], None)
        for rule_id in old_rules:
            if rule_id not in want_rules and self.activator is not None:
                self.activator.remove(rule_id)
        for task_id, key in want_tasks.items():
            self._register(task_id, key)
        for rule_id, rule in want_rules.items():
            if self.activator is None:
                continue
            try:
                added = self.activator.add(rule, strict=False)
            except RuleError as e:
                with self._lock:
                    self._blocked[self._key_of_rule(rule_id)] = str(e)
                continue
            with self._lock:
                if added is None:
                    self._blocked[self._key_of_rule(rule_id)] = self.activator.rejected.get(rule_id, "沒收")
                else:
                    self._rules[rule_id] = self._key_of_rule(rule_id)
        with self._lock:                            # 工具不見了：它的「等你處理」也丟掉
            self._data["pending"] = [p for p in self._data["pending"] if f"{p['pack']}/{p['ref']}" in entries]

    def resync(self) -> None:
        """時鐘換了（測試的 use_fakes）：每一條重算下一次。"""
        with self._lock:
            items = list(self._tasks.items())
        for task_id, key in items:
            self._register(task_id, key)

    @staticmethod
    def _key_of_rule(rule_id: str) -> str:
        _pack, name, rid = rule_id.split(".", 2)
        return f"{name}/{rid}"

    def _static_problem(self, pack, entry: dict) -> str:
        """載入後才對得到的（kind=python 的指令寫在程式裡）：對不到、DANGER、一問一答＝不排。"""
        from isdtelekit.core.registry import DANGER
        node = self._node(pack, entry["command"])
        if node is None:
            return f"工具沒有 {entry['command']} 這個指令"
        if node.effect == DANGER:
            return f"{node.command} 是危險的指令，不能自動跑"
        if node.interactive:
            return f"{node.command} 要一問一答，不能自動跑"
        if not node.fields and set(entry.get("args") or {}) - {"args"}:
            return f"{node.command} 沒有宣告欄位：args 只能寫 {{\"args\": \"…\"}}"
        return ""

    def _node(self, pack, command: str):
        try:
            node = self.app.registry.node(f"{pack.manifest.group}.{command}")
        except Exception:
            return None
        return None if node is None or node.is_group else node

    @staticmethod
    def _title(pack, entry: dict) -> str:
        return entry.get("title") or f"{pack.manifest.title}：{entry['command']}"

    def _timeout(self, pack, entry: dict) -> float:
        if pack.manifest.kind == "cli":
            for c in (pack.manifest.cli or {}).get("commands") or []:
                if isinstance(c, dict) and c.get("name") == entry["command"]:
                    t = c.get("timeout")
                    if isinstance(t, (int, float)) and not isinstance(t, bool) and t > 0:
                        return float(t) + CLI_EXTRA
            return PY_TIMEOUT + CLI_EXTRA
        return PY_TIMEOUT

    def _register(self, task_id: str, key: str) -> None:
        found = self._entries.get(key)
        pack = self._packs().get(found[0]) if found else None
        if pack is None:
            return
        entry = found[2]
        with self._lock:
            row = self._data["schedules"].get(key) or {}
            paused = row.get("paused") is True
        now = self.loop._clock()
        if paused:
            self._due.pop(key, None)
            self.loop.register(task_id, self._title(pack, entry), owner=found[0], fn=self._task_fn(key),
                               interval=None, timeout=self._timeout(pack, entry), schedule=f"暫停中（{entry['every']}）")
            return
        due = next_slot(entry, now, last_at=row.get("last_at"), jitter=self._jitter(entry))
        self._due[key] = due
        self.loop.register(task_id, self._title(pack, entry), owner=found[0], fn=self._task_fn(key),
                           interval=UPPER_S, timeout=self._timeout(pack, entry), first_delay=max(0.0, due - now),
                           schedule=entry["every"], next_hint=lambda now, key=key: self._advance(key, now))

    def _jitter(self, entry: dict) -> float:
        j = float(entry.get("jitter_s") or 0)
        return self._rand(0.0, j) if j > 0 else 0.0

    def _advance(self, key: str, now: float) -> Optional[float]:
        found = self._entries.get(key)
        if found is None:
            return None
        due = next_slot(found[2], now, jitter=self._jitter(found[2]))
        self._due[key] = due
        return due

    def _on_change(self, change: dict) -> None:
        """loop 的 listener：排程任務失敗（含逾時）不照 loop 的退避重試，改排到下一個時段。"""
        key = self._tasks.get(str(change.get("task") or ""))
        if key is None or change.get("state") != "failed":
            return
        task = self.loop.task(change["task"])
        if task is None or not task.interval:
            return
        due = self._advance(key, self.loop._clock())
        if due is None:
            return
        with task.lock:
            if task.running_since is None:
                task.next_due = due
        self.loop._wake.set()

    # ── 觸發 ─────────────────────────────────────────────────────────

    def _task_fn(self, key: str):
        def fn(ctx):
            result, text = self.fire(key, manual=bool(getattr(ctx, "manual", False)))
            if result in ("failed", "blocked"):
                raise AutomationFailed(text)
            return text
        return fn

    def _rule_do(self, pack_name: str, entry_id: str):
        key = f"{pack_name}/{entry_id}"

        def do(event):
            trigger = event.task + (f"#{event.tag}" if event.tag else "")
            result, text = self.fire(key, trigger=trigger)
            if result in ("failed", "blocked"):
                raise AutomationFailed(text)        # activator 記失敗；連續 5 次＝暫停這條規則
        return do

    def _owner(self):
        owner = int(getattr(self.app, "owner_id", 0) or 0)
        user = self.app.dispatcher.user_manager.get_or_create(owner)
        return owner, user

    def prepare(self, key: str, *, human: bool = False):
        """跑之前的每一關。回 ("blocked", 原因) ／ ("pending", why 代碼) ／ ("run", (pack, node, argv, owner, user))。"""
        from isdtelekit.core.registry import BUTTON, DANGER, ROUTINE
        from synox import health, policy
        from synox.agent import tools as tools_mod, validate as gate4
        from synox.agent.loop import needs_card
        from synox.packs import kit
        found = self._entries.get(key)
        if found is None:
            return "blocked", "工具已經沒有這一條了"
        name, kind, entry = found
        pack = self._packs().get(name)
        config = self._config()
        if pack is None:
            return "blocked", "工具沒有載入"
        if config is not None and hasattr(config, "pack_enabled") and not config.pack_enabled(name):
            return "blocked", NOT_LOADED["disabled"]
        if pack.tampered_since_load():
            return "blocked", "工具的檔案在載入之後被改過（重新載入或重新安裝之前不會跑）"
        why = self._static_problem(pack, entry)
        if why:
            return "blocked", why
        node = self._node(pack, entry["command"])
        owner, user = self._owner()
        args = dict(entry.get("args") or {})
        argv = tools_mod.to_argv(node, args)
        if node.effect_of(argv) == DANGER:
            return "blocked", f"{node.command} 這一次會做危險的事，不能自動跑"
        if health.hidden(self.app, node.path, user) is not None:
            return "blocked", f"{node.command} 在工具隔離清單上（最近一直失敗），先到「工具健康」處理"
        decision = policy.decide(self.app, user, node, via=BUTTON if human else ROUTINE, chat_id=owner)
        if not decision.allowed:
            return "blocked", _note(decision.message)
        problem = gate4.check_call(self.app, node, args, user, node.path.replace(".", "__"))
        if problem:
            return "blocked", _note(problem)
        if node.fields:
            _values, missing, errors = kit.parse_args(node.fields, argv, positional=0)
            if errors:
                return "blocked", _note("參數不對：" + "；".join(errors))
            missing = [f for f in missing if not f.fresh_code]
            if missing:
                return "blocked", _note("缺必填參數：" + "、".join(f.name for f in missing))
        code = any(f.fresh_code for f in node.fields or ())
        if human:
            if code:
                return "blocked", f"{node.command} 要當場輸入驗證碼：請你自己在對話裡打 {node.command}"
            return "run", (pack, node, argv, owner, user)
        if entry.get("mode") == "pending":
            return "pending", "mode"
        if code:
            return "pending", "code"
        if node.policy.elevated:
            return "pending", "elevated"
        if needs_card(node, argv) or gate4.wants_confirm(self.app, node):
            return "pending", "confirm"
        return "run", (pack, node, argv, owner, user)

    def fire(self, key: str, *, manual: bool = False, trigger: str = "", human: bool = False) -> Tuple[str, str]:
        """到點／事件來了／人按了：回 (結果代碼, 給人看的一句話)。不丟例外（呼叫的一方決定算不算失敗）。"""
        try:
            verdict, detail = self.prepare(key, human=human)
        except Exception as e:
            logging.exception("[AUTOMATION] %s: check failed", key)
            verdict, detail = "blocked", _note(f"檢查失敗：{type(e).__name__}: {e}")
        if verdict == "blocked":
            return self._record(key, "blocked", detail)
        if verdict == "pending":
            self._add_pending(key, detail, trigger)
            return self._record(key, "pending", "等你處理：" + WHY[detail])
        pack, node, argv, owner, user = detail
        return self._execute(key, pack, node, argv, owner, user, human=human)

    def _execute(self, key, pack, node, argv, owner, user, *, human: bool) -> Tuple[str, str]:
        from synox.guard.origin import Origin, current, using
        api = _run_api(self.app, owner)
        origin = current() if human else Origin("schedule", owner, surface="automation:" + pack.name[:32])
        try:
            with using(origin):
                node.fn(api, owner, user, list(argv))
        except Exception as e:
            logging.exception("[AUTOMATION] %s: %s failed", key, node.path)
            api.close()
            return self._record(key, "failed", _note(f"{type(e).__name__}: {e}"))
        ok, text = api.outcome(OUTPUT_LIMIT)
        if not ok:
            return self._record(key, "failed", _note(text))
        if api.carded:
            return self._record(key, "pending", "工具要你確認：卡片已經送到你的對話裡")
        return self._record(key, "ok", _note(text))

    def _record(self, key: str, result: str, text: str) -> Tuple[str, str]:
        found = self._entries.get(key)
        bucket = "schedules" if found is None or found[1] == "schedule" else "on"
        with self._lock:
            row = self._data[bucket].setdefault(key, {"paused": False})
            row["last_at"] = self.loop._clock()
            row["last_result"] = result
            self._notes[key] = text
        self._save()
        return result, text

    # ── 等你處理 ─────────────────────────────────────────────────────

    def _prune(self, now: float) -> None:
        self._data["pending"] = [p for p in self._data["pending"] if now - float(p["at"]) <= PENDING_TTL]

    def _add_pending(self, key: str, why: str, trigger: str = "") -> None:
        found = self._entries.get(key)
        if found is None:
            return
        name, kind, entry = found
        now = self.loop._clock()
        new = None
        with self._lock:
            self._prune(now)
            for p in self._data["pending"]:
                if p["pack"] == name and p["ref"] == entry["id"]:
                    p["at"], p["why"] = now, why          # 同一條還在等：更新時間，不再通知
                    if trigger:
                        p["event"] = trigger[:80]
                    break
            else:
                if len(self._data["pending"]) >= PENDING_MAX:
                    self._data["pending"].pop(0)
                new = {"id": _secrets.token_hex(4), "pack": name, "kind": kind, "ref": entry["id"], "at": now,
                       "why": why}
                if trigger:
                    new["event"] = trigger[:80]
                self._data["pending"].append(new)
        self._save()
        if new is not None:
            pack = self._packs().get(name)
            title = self._title(pack, entry) if pack is not None else entry["id"]
            try:
                from synox import notify
                notify.owner(self.app, f"🗓 「{title}」等你處理：{WHY[why]}。\n"
                                       "到網頁「主控 → 排程與自動化」按「現在執行」；不用了按「略過」。",
                             kind="automation", key=f"automation:{name}:{entry['id']}")
            except Exception:
                logging.exception("[AUTOMATION] notify failed")

    def pending(self) -> List[dict]:
        with self._lock:
            self._prune(self.loop._clock())
            return [dict(p) for p in self._data["pending"]]

    def dismiss(self, pending_id: str) -> bool:
        with self._lock:
            before = len(self._data["pending"])
            self._data["pending"] = [p for p in self._data["pending"] if p["id"] != pending_id]
            gone = len(self._data["pending"]) != before
        if gone:
            self._save()
        return gone

    def run_pending(self, pending_id: str) -> Optional[Tuple[str, str]]:
        """人按「現在執行」（在網頁的請求裡、以按的人的來源）：以 BUTTON 跑一次；做完那一件就拿掉。沒有這件＝None。"""
        with self._lock:
            item = next((p for p in self._data["pending"] if p["id"] == pending_id), None)
        if item is None:
            return None
        key = f"{item['pack']}/{item['ref']}"
        result, text = self.fire(key, human=True)
        if result != "blocked":
            self.dismiss(pending_id)
        return result, text

    # ── 排程的按鈕 ───────────────────────────────────────────────────

    def task_of(self, key: str) -> Optional[str]:
        with self._lock:
            return next((t for t, k in self._tasks.items() if k == key), None)

    def run_schedule(self, key: str) -> bool:
        task_id = self.task_of(key)
        return bool(task_id) and self.loop.run_now(task_id, manual=True)

    def set_paused(self, key: str, paused: bool) -> bool:
        task_id = self.task_of(key)
        if task_id is None:
            return False
        with self._lock:
            row = self._data["schedules"].setdefault(key, {"paused": False})
            if row.get("paused") is paused:
                return False
            row["paused"] = paused
        self._save()
        self._register(task_id, key)
        return True

    # ── 給 agenda 看的 ───────────────────────────────────────────────

    def view(self) -> dict:
        """{"schedules": [...], "on": [...], "pending": [...], "declared": [...]}（runtime/agenda.py 轉成 agenda 項目）。"""
        from synox.runtime.loop import iso
        packs = self._packs()
        with self._lock:
            entries = dict(self._entries)
            tasks = {k: t for t, k in self._tasks.items()}
            rules = {k: r for r, k in self._rules.items()}
            blocked = dict(self._blocked)
            rows = {b: dict(self._data[b]) for b in ("schedules", "on")}
            notes = dict(self._notes)
            due = dict(self._due)
        out: dict = {"schedules": [], "on": [], "pending": [], "declared": []}
        for key, (name, kind, entry) in sorted(entries.items()):
            pack = packs.get(name)
            row = rows["schedules" if kind == "schedule" else "on"].get(key) or {}
            item = {"key": key, "pack": name, "id": entry["id"], "command": entry["command"],
                    "title": self._title(pack, entry) if pack is not None else entry["id"],
                    "mode": entry["mode"], "blocked": blocked.get(key, ""),
                    "last_at": iso(row.get("last_at")), "last_result": row.get("last_result"),
                    "note": notes.get(key, "")}
            if kind == "schedule":
                task = self.loop.task(tasks[key]) if key in tasks else None
                item.update(every=entry["every"], paused=row.get("paused") is True, task=tasks.get(key),
                            next_at=iso(due.get(key)) if task is not None and task.interval else None,
                            running=bool(task is not None and task.running_since is not None))
                out["schedules"].append(item)
            else:
                rule = rules.get(key)
                rv = None
                if rule is not None and self.activator is not None:
                    rv = next((r for r in self.activator.view()["rules"] if r["id"] == rule), None)
                item.update(rule=rule, task=entry["task"], tag=entry["tag"], states=list(entry["states"]),
                            status=(rv or {}).get("status"), reason=(rv or {}).get("reason"))
                out["on"].append(item)
        for p in self.pending():
            found = entries.get(f"{p['pack']}/{p['ref']}")
            pack = packs.get(p["pack"])
            title = self._title(pack, found[2]) if found and pack is not None else p["ref"]
            out["pending"].append({"id": p["id"], "pack": p["pack"], "kind": p["kind"], "ref": p["ref"],
                                   "title": title, "at": iso(p["at"]), "why": WHY[p["why"]],
                                   "event": p.get("event") or ""})
        out["declared"] = self._declared_view(packs)
        return out

    def _declared_view(self, packs: dict) -> List[dict]:
        """宣告了、但工具沒有載入（停用、還沒核准…）的那幾條：看得到、不會跑。pack.json 照修改時間快取。"""
        from synox.packs import automation as spec_mod
        from synox.packs.manifest import NAME_RE
        report = self.app.extras.get("synox_pack_report")
        out: List[dict] = []
        for item in list(getattr(report, "items", None) or []):
            if item.status in ("loaded", "connector") or item.name in packs:
                continue
            path = os.path.join(item.folder, "pack.json")
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            cached = self._declared.get(item.folder)
            if cached is None or cached[0] != mtime:
                spec, name, title = {"schedule": [], "on": []}, "", ""
                try:
                    with open(path, encoding="utf-8") as f:
                        raw = json.load(f)
                    name = raw.get("name") if isinstance(raw, dict) else ""
                    if isinstance(name, str) and NAME_RE.match(name):
                        spec, _bad = spec_mod.parse(raw, raw.get("kind"), raw.get("cli") or {}, name=name)
                        title = str(raw.get("title") or name)[:60]
                except Exception:
                    spec = {"schedule": [], "on": []}
                cached = (mtime, name, title, spec)
                self._declared[item.folder] = cached
            _mtime, name, title, spec = cached
            reason = NOT_LOADED.get(item.status, f"工具沒有載入（{item.status}）")
            for kind in ("schedule", "on"):
                for entry in spec.get(kind) or []:
                    out.append({"key": f"{name}/{entry['id']}", "pack": name, "kind": kind, "id": entry["id"],
                                "title": entry.get("title") or f"{title}：{entry['command']}",
                                "every": entry.get("every"), "task": entry.get("task"), "tag": entry.get("tag"),
                                "reason": reason, "status": item.status})
        return out


__all__ = ["Automations", "AutomationFailed", "FILE", "PENDING_MAX", "STATE", "WHY", "next_slot"]
