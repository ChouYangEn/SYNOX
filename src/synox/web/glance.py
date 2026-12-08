"""
工具摘要卡的網頁那一層（ADR 0060；合約、截斷、輸入欄的形狀在 packs/glance.py）。

    GET  /api/glances                {"cards": [...]}：這個人看得到、有宣告 web.glance 的每個工具一張卡
    POST /api/glances/<pack>/do      {"action": 代號, "command": 指令名, "values": {欄位: 值}, "confirm": bool}
                                     按了卡片上的動作 → 跟工具頁一樣送進「🧰 工具頁」那段對話

讀：
- 只看已經載入的工具（沒有鎖、警告沒確認、被拒的根本不在 synox_packs）；群組這個人看得到（registry.visible＝policy.decide）、
  cli 的那個 command 再問一次 policy.decide(via=TYPED)；載入後檔案被改過＝不叫。
- 每個工具在 app.tasks 的執行緒裡叫 fn(user)（cli 帶 timeout），全部共用一個期限 TIMEOUT_S；到期、丟例外、格式不對＝那一張
  「暫時讀不到」，其他照常。同一個人同一個工具上一次還沒回＝不再開新的（不會越堆越多）。
- 作者回的錯誤訊息不顯示、不寫 log（只記工具名與例外型別）。摘要是資料，不是指令：不進對話、不給 AI。

動作（ADR 0060 §5）：
- 畫卡片時每個動作都要過 action_problem：指令列在 pack.json 的 web.glance.actions（**現在的**宣告）、是這個工具群組底下的節點、
  不是 interactive／包別的指令／要 /sudo／要驗證碼；args 的鍵是那個指令的欄位、值過 arg_problem；輸入欄的 field 是那個指令的欄位、
  kind 跟欄位的種類合得來（choice 的每個選項都過欄位自己的檢查）；必填欄位都有（固定的或要人填的）；policy.decide 放行。
  不合的那一個按鈕不出現（卡片照畫）。
- 過了的動作換成一個代號（記在記憶體，綁這個人、這個工具、這個指令、固定的值、輸入欄；TOKEN_TTL 後失效）：網頁拿不到也改不了
  固定的值，只送代號＋指令名＋輸入欄的值。
- 按下去（prepare）：每人每分鐘 PRESS_LIMIT 次；代號是這個人、這個工具的；指令名對得上；**再跑一次 action_problem**（宣告或權限
  改了就不行）；每個值過輸入欄的規則（input_problem）、arg_problem、欄位自己的檢查（Field.check）、第 4 關（agent/validate.check_call）；
  檔案被改過＝不執行。DANGER 或工具要求確認（commands[].confirm、stepup）＝先回 confirm，網頁畫 SYNOX 自己的確認框，
  人按了「確定」才帶 confirm: true 再送一次（不會自己跑）。
- 送出走 WebUI.send → dispatcher.handle（同一個 authorize、工具自己的 needs_confirm 照樣出確認卡）。結果是對話裡的訊息。
- 核心不存任何東西到磁碟（代號只在記憶體；重開＝重新整理卡片；ADR 0044 不用加遷移）。
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections import OrderedDict, deque
from typing import Deque, Dict, List, Optional, Set, Tuple

from isdtelekit.core.registry import DANGER, READ, TYPED

from synox.packs import glance as pack_glance
from synox.packs import packwarn

TIMEOUT_S = 4.0                       # 所有卡共用的期限（秒）；cli 子程序也帶這個逾時
TOKEN_TTL = 30 * 60                   # 動作代號多久失效（秒）
MAX_TOKENS = 4000                     # 全部的代號最多幾個（舊的先丟）
PRESS_LIMIT = 20                      # 每個人每 PRESS_WINDOW 秒最多按幾次
PRESS_WINDOW = 60.0

# 輸入欄的 kind → 合得來的欄位種類（pack.json fields[].kind；python pack 沒寫＝text）
INPUT_FIELDS = {"text": ("text",), "number": ("int", "number", "text"), "choice": ("choice", "text", "bool"),
                "date": ("text",), "time": ("text",)}

TEXT = {
    "no_pack": "沒有這個工具的摘要。",
    "stale": "這張卡已經更新了，重新整理再按一次。",
    "not_own": "這個動作不是這個工具的指令。",
    "elsewhere": "這個動作要到工具頁或對話裡做。",
    "bad_args": "這個動作的參數不對。",
    "denied": "你不能用這個指令。",
    "tampered": "這個工具的檔案被改過，先不執行。",
    "too_fast": "按太快了，等一下再按。",
    "values": "輸入的欄位不對。",
    "confirm": "確定要執行「{label}」嗎？",
    "danger": "這是「危險」的動作，做了可能改不回來。",
}


class Glances:
    def __init__(self, ui, *, timeout: float = TIMEOUT_S):
        self.ui = ui
        self.app = ui.app
        self.timeout = timeout
        self._busy: Set[Tuple[str, int]] = set()          # (pack, tg_id)：還在跑的
        self._lock = threading.Lock()
        self._tokens: "OrderedDict[str, dict]" = OrderedDict()
        self._presses: Dict[int, Deque[float]] = {}

    # ── 誰有、看不看得到 ──────────────────────────────────────────────

    def _packs(self) -> list:
        packs = [p for p in self.app.extras.get("synox_packs", []) if (p.manifest.web or {}).get("glance")]
        return sorted(packs, key=lambda p: (p.manifest.title or p.name, p.name))

    def _decide(self, user, node):
        from synox import policy
        try:
            return policy.decide(self.app, user, node, via=TYPED, chat_id=user.tg_id)
        except Exception:
            logging.exception("[GLANCE] decide failed for %s", getattr(node, "path", "?"))
            return None

    def _allowed(self, user, node) -> bool:
        d = self._decide(user, node)
        return bool(d is not None and d.allowed)

    def _visible(self, user, pack) -> bool:
        registry = self.app.registry
        group = registry.node(pack.manifest.group)
        if group is None or not registry.visible(user, group):
            return False
        route = pack.manifest.web["glance"]
        target = (pack.manifest.web.get("routes") or {}).get(route)
        if target is not None:                              # cli：那個 command 自己再問一次
            node = group.children.get(target)
            if node is None or node.is_group or not self._allowed(user, node):
                return False
        return True

    # ── 讀 ───────────────────────────────────────────────────────────

    def capable(self, user) -> List[dict]:
        """這個人看得到、有宣告 web.glance 的工具（分頁、工具列的〔＋〕清單）：[{"pack", "tool", "icon"}]。不叫任何工具。"""
        from synox.web.toolbar import icon_of
        return [{"pack": p.name, "tool": p.manifest.title or p.name, "icon": icon_of(p.manifest.title or p.name)}
                for p in self._packs() if self._visible(user, p)]

    def cards(self, user, only=None) -> List[dict]:
        """only：只讀這幾個工具（釘選的分頁、點某一個標籤）；None＝全部。"""
        from synox.web.toolbar import icon_of
        jobs, cards = [], []
        for pack in self._packs():
            if only is not None and pack.name not in only:
                continue
            if not self._visible(user, pack):
                continue
            card = {"pack": pack.name, "tool": pack.manifest.title or pack.name,     # 工具名稱：SYNOX 的，作者的 title 蓋不掉
                    "icon": icon_of(pack.manifest.title or pack.name),
                    "warning_badge": packwarn.badge(pack.manifest.warnings), "state": pack_glance.UNAVAILABLE}
            cards.append(card)
            fn = pack.web_routes.get(pack.manifest.web["glance"])
            if fn is None or pack.tampered_since_load():
                continue
            key = (pack.name, user.tg_id)
            with self._lock:
                if key in self._busy:                       # 上一次還沒回：不再開新的
                    continue
                self._busy.add(key)
            box: dict = {}
            done = threading.Event()
            jobs.append((pack, card, box, done))
            self.app.tasks.run(self._worker(pack, fn, user, key, box, done), name=f"glance-{pack.name}")
        deadline = time.monotonic() + self.timeout
        for pack, card, box, done in jobs:
            if not done.wait(max(0.0, deadline - time.monotonic())):
                logging.info("[GLANCE] %s: no answer in %.1fs", pack.name, self.timeout)
                continue
            if "error" in box:
                logging.info("[GLANCE] %s: %s", pack.name, box["error"])
                continue
            shown = pack_glance.normalize(box.get("data"))
            if shown["state"] == pack_glance.OK:
                shown["actions"] = self._usable(user, pack, shown["actions"])
                for item in shown["items"]:
                    item["actions"] = self._usable(user, pack, item["actions"])
            card.update(shown)
        return cards

    def _worker(self, pack, fn, user, key, box: dict, done: threading.Event):
        timeout = self.timeout

        def run():
            try:
                if getattr(fn, "synox_takes_timeout", False):
                    box["data"] = fn(user, timeout=timeout)
                else:
                    box["data"] = fn(user)
            except Exception as e:                           # 作者的錯誤訊息不寫 log（可能有使用者資料）
                box["error"] = type(e).__name__
            finally:
                with self._lock:
                    self._busy.discard(key)
                done.set()
        return run

    # ── 動作：規則 ───────────────────────────────────────────────────

    def action_problem(self, user, pack, command, args, inputs) -> Tuple[Optional[object], str, int]:
        """(節點, 問題, 狀態碼)。問題是 SYNOX 自己的一句話；沒問題＝(節點, "", 0)。畫卡片與按下去都跑這一個。"""
        if not isinstance(command, str) or not pack_glance.COMMAND_RE.match(command) or \
                command not in ((pack.manifest.web or {}).get("glance_actions") or []):
            return None, TEXT["not_own"], 400               # 沒列在現在的 pack.json web.glance.actions
        group = self.app.registry.node(pack.manifest.group)
        node = group.children.get(command) if group is not None else None
        if node is None or node.is_group:
            return None, TEXT["not_own"], 400
        if node.interactive or node.wraps is not None or node.policy.elevated \
                or any(getattr(f, "fresh_code", False) for f in node.fields):
            return None, TEXT["elsewhere"], 400
        by_name = {f.name: f for f in node.fields}
        if not isinstance(args, dict) or len(args) > pack_glance.MAX_ARGS:
            return None, TEXT["bad_args"], 400
        for k, v in args.items():
            if k not in by_name or pack_glance.arg_problem(v, list(by_name)) or self._field_problem(by_name[k], v):
                return None, TEXT["bad_args"], 400
        kinds = self._kinds(node)
        for spec in inputs:
            f = by_name.get(spec["field"])
            if f is None or spec["field"] in args or kinds.get(f.name, "text") not in INPUT_FIELDS[spec["kind"]]:
                return None, TEXT["bad_args"], 400
            if spec["kind"] == "choice" and any(self._field_problem(f, o) for o in spec["options"]):
                return None, TEXT["bad_args"], 400
        covered = set(args) | {s["field"] for s in inputs}
        if any(f.required and f.name not in covered for f in node.fields):
            return None, TEXT["bad_args"], 400
        d = self._decide(user, node)
        if d is None or not d.allowed:
            from synox import policy
            text = d.message if d is not None and d.reason not in policy.HIDDEN_REASONS and d.message else TEXT["denied"]
            return None, text, 403
        return node, "", 0

    def _kinds(self, node) -> Dict[str, str]:
        meta = (self.app.extras.get("synox_tool_meta") or {}).get(node.path) or {}
        return dict(meta.get("kinds") or {})

    @staticmethod
    def _field_problem(f, value: str) -> str:
        if f.choices and value.lower() not in {str(c).lower() for c in f.choices}:
            return "choice"
        if f.check is None:
            return ""
        try:
            return f.check(value) or ""
        except Exception:
            return "check"                                   # 檢查出錯＝不收（fail closed）

    def _needs_confirm(self, node) -> bool:
        if node.effect_of(()) == DANGER:
            return True
        try:
            from synox.agent.validate import wants_confirm
            return wants_confirm(self.app, node)
        except Exception:
            return True

    # ── 動作：代號 ───────────────────────────────────────────────────

    def _usable(self, user, pack, actions: List[dict]) -> List[dict]:
        out = []
        for a in actions:
            node, problem, _s = self.action_problem(user, pack, a["command"], a["args"], a["inputs"])
            if node is None:
                continue
            token = self._mint(user, pack, a)
            out.append({"label": a["label"], "command": a["command"], "action": token, "inputs": a["inputs"],
                        "write": node.effect != READ, "confirm": self._needs_confirm(node)})
        return out

    def _mint(self, user, pack, a: dict) -> str:
        token = secrets.token_urlsafe(16)
        now = time.monotonic()
        with self._lock:
            for k in [k for k, v in self._tokens.items() if now - v["made"] > TOKEN_TTL]:
                del self._tokens[k]
            while len(self._tokens) >= MAX_TOKENS:
                self._tokens.popitem(last=False)
            self._tokens[token] = {"tg_id": user.tg_id, "pack": pack.name, "command": a["command"],
                                   "label": a["label"], "args": dict(a["args"]), "inputs": list(a["inputs"]), "made": now}
        return token

    def _take(self, user, name: str, token) -> Optional[dict]:
        if not isinstance(token, str) or len(token) > 64:
            return None
        with self._lock:
            held = self._tokens.get(token)
        if held is None or held["tg_id"] != user.tg_id or held["pack"] != name or \
                time.monotonic() - held["made"] > TOKEN_TTL:
            return None
        return held

    def _press_ok(self, user) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._presses.setdefault(user.tg_id, deque())
            while q and now - q[0] > PRESS_WINDOW:
                q.popleft()
            if len(q) >= PRESS_LIMIT:
                return False
            q.append(now)
            return True

    # ── 動作：按下去 ─────────────────────────────────────────────────

    def prepare(self, user, name: str, data: dict) -> dict:
        """按了動作 → {"text": 要送的指令文字} 或 {"confirm": 確認框的字, "command": 指令文字}
        或 {"status": 狀態碼, "error": SYNOX 的一句話}。重新驗一次全部的規則（不信網頁送來的）；送出由 WebUI 做。"""
        if not self._press_ok(user):
            return {"status": 429, "error": TEXT["too_fast"]}
        pack = next((p for p in self._packs() if p.name == name), None)
        if pack is None or not self._visible(user, pack):
            return {"status": 404, "error": TEXT["no_pack"]}
        held = self._take(user, name, data.get("action"))
        if held is None:
            return {"status": 409, "error": TEXT["stale"]}
        if data.get("command") != held["command"]:
            return {"status": 400, "error": TEXT["not_own"]}
        node, problem, status = self.action_problem(user, pack, held["command"], held["args"], held["inputs"])
        if node is None:
            return {"status": status, "error": problem}
        values = data.get("values")
        values = {} if values is None else values
        specs = {s["field"]: s for s in held["inputs"]}
        if not isinstance(values, dict) or set(values) != set(specs):
            return {"status": 400, "error": TEXT["values"]}
        by_name = {f.name: f for f in node.fields}
        filled = dict(held["args"])
        for field, value in values.items():
            spec = specs[field]
            bad = pack_glance.input_problem(spec, value)
            if bad:
                return {"status": 400, "error": bad}
            value = value.strip()
            if pack_glance.arg_problem(value, list(by_name), limit=pack_glance.MAX_TEXT_INPUT):
                return {"status": 400, "error": f"{spec['label']} 不能有換行、不能以 / 或 - 開頭、不能寫「欄位=」"}
            bad = self._field_problem(by_name[field], value)
            if bad:
                return {"status": 400, "error": f"{spec['label']}：{bad}" if bad not in ("choice", "check")
                        else f"{spec['label']} 的值不對"}
            filled[field] = value
        from synox.agent.validate import check_call            # 第 4 關：跟 AI 呼叫同一套（密鑰、路徑、長度）
        gate4 = check_call(self.app, node, filled, user, node.path.replace(".", "__"))
        if gate4:
            return {"status": 400, "error": _gate4_text(gate4)}
        if pack.tampered_since_load():
            return {"status": 409, "error": TEXT["tampered"]}
        text = command_text(node, filled)
        if self._needs_confirm(node) and data.get("confirm") is not True:
            note = TEXT["confirm"].format(label=held["label"])
            if node.effect_of(()) == DANGER:
                note += TEXT["danger"]
            return {"confirm": note, "command": text}
        logging.info("[GLANCE] %s pressed %s", user.tg_id, node.path)
        return {"text": text}


def _gate4_text(message: str) -> str:
    """check_call 給 AI 的那句話 → 給人看的（拿掉「沒有執行 x：」與「改好再呼叫一次」）。"""
    body = message.split("：", 1)[1] if "：" in message else message
    return body.replace("。改好再呼叫一次。", "").rstrip("。") + "。"


def command_text(node, args: Dict[str, str]) -> str:
    """節點＋參數 → 人打的那一行（工具頁也是 key=value；kit.parse_args／SDK Forms 都收）。"""
    return " ".join([node.command] + [f"{k}={v}" for k, v in args.items()])
