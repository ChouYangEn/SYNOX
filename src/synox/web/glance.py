"""
工具摘要卡的網頁那一層（ADR 0060；格式與截斷在 packs/glance.py）。

    GET  /api/glances                {"cards": [...]}：這個人看得到、有宣告 web.glance 的每個工具一張卡
    POST /api/glances/<pack>/do      {"command", "args"}：按了卡片上的動作 → 跟工具頁一樣送進「🧰 工具頁」那段對話

讀：
- 只看已經載入的工具（沒有鎖、警告沒確認、被拒的根本不在 synox_packs）；群組這個人看得到（registry.visible＝policy.decide）、
  cli 的那個 command 再問一次 policy.decide(via=TYPED)；載入後檔案被改過＝不叫。
- 每個工具在 app.tasks 的執行緒裡叫 fn(user)（cli 帶 timeout），全部共用一個期限 TIMEOUT_S；到期、丟例外、格式不對＝那一張
  「暫時讀不到」，其他照常。同一個人同一個工具上一次還沒回＝不再開新的（不會越堆越多）。
- 作者回的錯誤訊息不顯示、不寫 log（只記工具名與例外型別）。摘要是資料，不是指令：不進對話、不給 AI。

動作：
- 只能是這個工具自己群組底下的指令（packs/glance.COMMAND_RE：沒有點、沒有斜線）；要驗證碼、要 /sudo、interactive、
  包別的指令、DANGER＝不給。args 的鍵要是那個指令宣告的欄位、值過 packs/glance.arg_problem。
- 列出來之前先問 policy.decide(via=TYPED)；按下去伺服器重新驗一次（不信網頁送來的），再經 WebUI.send → dispatcher.handle
  （同一個 authorize、工具的 needs_confirm 照樣出確認卡）。
- 核心不存任何東西（沒有快取、沒有檔案；ADR 0044 不用加遷移）。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Dict, List, Set, Tuple

from isdtelekit.core.registry import DANGER, READ, TYPED

from synox.packs import glance as pack_glance
from synox.packs import packwarn

TIMEOUT_S = 4.0                       # 所有卡共用的期限（秒）；cli 子程序也帶這個逾時


class Glances:
    def __init__(self, ui, *, timeout: float = TIMEOUT_S):
        self.ui = ui
        self.app = ui.app
        self.timeout = timeout
        self._busy: Set[Tuple[str, int]] = set()          # (pack, tg_id)：還在跑的
        self._lock = threading.Lock()

    # ── 誰有、看不看得到 ──────────────────────────────────────────────

    def _packs(self) -> list:
        packs = [p for p in self.app.extras.get("synox_packs", []) if (p.manifest.web or {}).get("glance")]
        return sorted(packs, key=lambda p: (p.manifest.title or p.name, p.name))

    def _allowed(self, user, node) -> bool:
        from synox import policy
        try:
            return bool(policy.decide(self.app, user, node, via=TYPED, chat_id=user.tg_id).allowed)
        except Exception:
            logging.exception("[GLANCE] decide failed for %s", getattr(node, "path", "?"))
            return False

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
        """這個人看得到、有宣告 web.glance 的工具（工具列的〔＋〕清單）：[{"pack", "tool", "icon"}]。不叫任何工具。"""
        from synox.web.toolbar import icon_of
        return [{"pack": p.name, "tool": p.manifest.title or p.name, "icon": icon_of(p.manifest.title or p.name)}
                for p in self._packs() if self._visible(user, p)]

    def cards(self, user, only=None) -> List[dict]:
        """only：只讀這幾個工具（工具列的釘選、點某一個標籤）；None＝全部。"""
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
                for item in shown["items"]:
                    item["actions"] = self._usable_actions(user, pack, item["actions"])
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

    # ── 動作 ─────────────────────────────────────────────────────────

    def _action_node(self, user, pack, command: str, args: Dict[str, str]):
        """(節點, 問題)。問題是 SYNOX 自己的一句話；沒問題＝""。"""
        if not isinstance(command, str) or not pack_glance.COMMAND_RE.match(command):
            return None, "這個動作不是這個工具的指令。"
        group = self.app.registry.node(pack.manifest.group)
        node = group.children.get(command) if group is not None else None
        if node is None or node.is_group:
            return None, "這個動作不是這個工具的指令。"
        if (node.interactive or node.wraps is not None or node.policy.elevated
                or any(getattr(f, "fresh_code", False) for f in node.fields) or node.effect_of(()) == DANGER):
            return None, "這個動作要到工具頁或對話裡做。"
        names = [f.name for f in node.fields]
        if not isinstance(args, dict) or len(args) > pack_glance.MAX_ARGS:
            return None, "這個動作的參數不對。"
        for k, v in args.items():
            if k not in names or pack_glance.arg_problem(v, names):
                return None, "這個動作的參數不對。"
        if not self._allowed(user, node):
            return None, "你不能用這個指令。"
        return node, ""

    def _usable_actions(self, user, pack, actions: List[dict]) -> List[dict]:
        out = []
        for a in actions:
            node, problem = self._action_node(user, pack, a["command"], a["args"])
            if node is None:
                continue
            out.append({"label": a["label"], "command": a["command"], "args": a["args"],
                        "text": command_text(node, a["args"]), "write": node.effect != READ})
        return out

    def prepare(self, user, name: str, data: dict) -> Tuple[str, int, str]:
        """按了動作 → (要送的指令文字, 0, "")；不行 → ("", 狀態碼, SYNOX 的一句話)。
        重新驗一次全部的規則（不信網頁送來的）；送出由 WebUI 做（跟工具頁同一條路）。"""
        pack = next((p for p in self._packs() if p.name == name), None)
        if pack is None or not self._visible(user, pack):
            return "", 404, "沒有這個工具的摘要。"
        args = data.get("args")
        args = {} if args is None else args
        if isinstance(args, dict):
            args = {k: (str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in args.items()}
        node, problem = self._action_node(user, pack, data.get("command"), args)
        if node is None:
            return "", 400, problem
        if pack.tampered_since_load():
            return "", 409, "這個工具的檔案被改過，先不執行。"
        logging.info("[GLANCE] %s pressed %s", user.tg_id, node.path)
        return command_text(node, args), 0, ""


def command_text(node, args: Dict[str, str]) -> str:
    """節點＋參數 → 人打的那一行（工具頁也是 key=value；kit.parse_args／SDK Forms 都收）。"""
    return " ".join([node.command] + [f"{k}={v}" for k, v in args.items()])
