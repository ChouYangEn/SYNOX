"""
「外部入口發起的寫入要核准卡」那一條（ADR 0071 決定 6）。`agent/validate.wants_confirm` 叫 `wants_card`，
所以 AI 的一輪（A）與直接執行（B）用的是同一個判斷，繞不過去。

- 只看 effect＝WRITE（DANGER、要 /sudo、驗證碼欄位本來就一律出卡）。
- 「外部入口發起」：來源鏈（origin 與它的 on_behalf）上有 `hub`，或這個執行緒正在跑外部入口那一段對話的一輪
  （外部入口發起的、核准卡之後的叫醒輪；hub/tasks.HubTurnHook 標的）。
- 擁有者在網頁打開「外部呼叫可以直接寫入」才不出卡；讀不到設定＝出卡（治安優先）。
"""

from __future__ import annotations

from isdtelekit.core.registry import WRITE

from synox.guard import origin as guard_origin
from synox.hub import tasks as tasks_mod

EXTRAS_KEY = "synox_hub"


def from_hub(o) -> bool:
    seen = 0
    while o is not None and seen < 8:
        if getattr(o, "kind", "") == "hub":
            return True
        o = getattr(o, "on_behalf", None)
        seen += 1
    return False


def wants_card(app, node) -> bool:
    if node is None or getattr(node, "effect", None) != WRITE:
        return False
    if not (from_hub(guard_origin.current()) or tasks_mod.in_hub_turn()):
        return False
    service = (getattr(app, "extras", None) or {}).get(EXTRAS_KEY)
    try:
        return not (service is not None and service.write_allowed())
    except Exception:
        return True
