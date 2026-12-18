"""
釘選的工具（ADR 0060 §3）：🔔 面板「通知」「鬧鐘」後面多的分頁（前 MAX_TABS 個；其他收進「⋯」），
側欄 ⏰「下一個」旁邊也有對應的小標籤（圖示＋摘要的 badge，例如「✅ 3」；點了打開面板的那一頁）。

    GET  /api/toolbar            {"pins": [名字…], "packs": [{"pack", "tool", "icon"}], "hints": [名字…],
                                  "max_tabs": 4, "max_chips": 6, "writable": bool}
    POST /api/toolbar            {"pins": [名字…]}：整份換掉（順序就是畫面上的順序；只收看得到、有 web.glance 的工具）
    POST /api/toolbar/hint       {"pack", "pin": true|false}：安裝完成頁、工具頁的「這個工具可以放到 🔔 面板」按了〔放到面板〕或〔不用〕

- **不會自己釘**：新裝的工具只出一次提示（按了放或不用就不再出）。
- 每個人一份，存在網頁偏好（`web/toolpage.UserPrefs`，有保管箱＝那個人的金鑰）的 `toolbar` 鍵：
  `{"schema_version": 1, "pins": [...], "hinted": [...]}`；讀寫都過 `TOOLBAR`（datastore.migrate.Chain，ADR 0044）：
  沒有版本號＝0 版、有 0→1 的步驟；比這版新＝只讀、不覆蓋（存的時候回 409）。
- 拿掉的工具留在清單裡沒關係（畫面只畫現在看得到的）；寫的時候順手清掉看不到的。
"""

from __future__ import annotations

import logging
import unicodedata
from typing import List, Optional, Tuple

from synox.datastore.migrate import Chain, TooNewError

PREF_KEY = "toolbar"
MAX_PINS = 24                 # 存的上限
MAX_TABS = 4                  # 🔔 面板最多幾個工具分頁（其他收進「⋯」）
MAX_CHIPS = 6                 # 側欄的小標籤最多幾個（其他收進「⋯」）
MAX_HINTED = 200

TOOLBAR = Chain("web_toolbar", current=1, title="🔔 面板的工具分頁 web_prefs.toolbar")


@TOOLBAR.step(0)
def _toolbar_v0(data):
    """0 → 1：沒有版本號（不應該有人寫過，但讀到就照這個整理）：pins／hinted 不是字串清單＝空的。"""
    for key in ("pins", "hinted"):
        value = data.get(key)
        data[key] = [v for v in value if isinstance(v, str)] if isinstance(value, list) else []
    return data


def empty() -> dict:
    return {"schema_version": TOOLBAR.current, "pins": [], "hinted": []}


def read(prefs, tg_id: int) -> Tuple[dict, bool]:
    """(這個人的釘選, 寫不寫得回去)。比這版新＝(看得懂的部分, False)；壞掉＝(空的, True)。"""
    raw = prefs.get(tg_id, PREF_KEY)
    if raw is None:
        return empty(), True
    if not isinstance(raw, dict):
        logging.warning("[TOOLBAR] %s: not an object, starting empty", tg_id)
        return empty(), True
    try:
        data = TOOLBAR.upgrade_data(dict(raw), where=f"toolbar of {tg_id}")
    except TooNewError:
        pins = raw.get("pins") if isinstance(raw.get("pins"), list) else []
        return {"schema_version": raw.get("schema_version"), "pins": [p for p in pins if isinstance(p, str)],
                "hinted": []}, False
    except Exception:
        logging.exception("[TOOLBAR] %s: unreadable, starting empty", tg_id)
        return empty(), True
    return {"schema_version": TOOLBAR.current, "pins": list(data.get("pins") or []),
            "hinted": list(data.get("hinted") or [])}, True


def write(prefs, tg_id: int, pins: List[str], hinted: List[str]) -> dict:
    data = {"schema_version": TOOLBAR.current, "pins": list(pins)[:MAX_PINS], "hinted": list(hinted)[-MAX_HINTED:]}
    data = TOOLBAR.upgrade_data(data)                       # 寫檔一律目前的格式與版本號
    prefs.set(tg_id, PREF_KEY, data)
    return data


def icon_of(title: str) -> str:
    """工具名稱開頭的圖示（「✅ 待辦」→「✅」）；開頭不是圖示＝名稱的第一個字。"""
    title = (title or "").strip()
    if not title:
        return "•"
    head = title.split()[0]
    if len(head) <= 4 and not any(unicodedata.category(ch)[0] in "LN" for ch in head):
        return head
    return title[0]


def clean_pins(value, allowed: List[str]) -> Optional[List[str]]:
    """POST 來的 pins → 乾淨的清單（只留 allowed 裡的、去重、照順序）；形狀不對＝None。"""
    if not isinstance(value, list) or len(value) > MAX_PINS * 2:
        return None
    out: List[str] = []
    for v in value:
        if not isinstance(v, str):
            return None
        if v in allowed and v not in out:
            out.append(v)
    return out[:MAX_PINS]
