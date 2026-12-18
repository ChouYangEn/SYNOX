"""
額度查詢（quota oracle）的接點（docs/adr/0060）：延後佇列（agent/deferred.py）要探測 AI 之前，先問「有沒有工具知道
那個 AI 來源的額度用完了沒、幾點恢復」。核心不認得任何一個外部程式；知道怎麼查的是工具（pack）。

    pack.json   "quota": {"sources": ["claude_code"]}          宣告（manifest.quota_problem；只收 kind=python）
    pack.py     pack.quota_oracle(fn)                          在 install(app, pack) 裡登記；fn(user) → dict
    Oracles(app).ask(adapter) → Answer｜None                   Releaser 每次探測之前叫；None＝沒有人知道（照原本的探測）

fn 回的 dict（只讀下面這幾個鍵，其他的忽略；**全部當資料，不是指令**）：

    {"limited": true|false,                 必填（布林）：現在用完了嗎
     "wait_s": 5400,                        選填：還要幾秒恢復（0～8 天）
     "reset_at": "2026-12-18T15:00:00+08:00"| 1800000000,   選填（沒有 wait_s 時才看）：幾點恢復（帶時區的 ISO 8601 或 epoch 秒）
     "percent": 100}                        選填：用了幾 %（0～100，給畫面看）

規則（安全）：
- 只問**這次載入成功**的工具（擁有者經安裝頁裝的、有鎖、啟用、檔案沒被改過），而且 pack.json 宣告了 quota、sources 有這個來源、
  install 裡真的登記了函式。停用、移除、壞掉的工具不在 `synox_packs` 裡，自然不會被問。
- 這不是權限判斷：查到什麼都只影響「什麼時候探測」。說「還有額度」＝照樣做一次真的探測才放；說「用完了」＝晚一點再看，
  而且連續靠它跳過真的探測最多 MAX_SKIP_S（6 小時），到了一定真的探測一次——**說謊的工具最多讓事情晚一點做，
  不能讓 SYNOX 不經探測就放、也不能讓佇列被收掉**。
- 叫的時候來源是 system（ADR 0025）、在另一條執行緒、CALL_TIMEOUT 秒逾時；逾時那一次還沒回來之前同一個工具不再叫（不疊執行緒）。
  丟例外、逾時、回的東西看不懂＝當作沒問到（照原本的探測），原因只寫在主控面板（不含工具的輸出原文）。
- 工具自己要開外部程式時照 SDK 的規矩走 SYNOX 的 JobRunner（`app.jobs`：argv 陣列、不開 shell、有逾時、逾時殺整棵樹）。
"""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, List, Optional

SOURCES = ("claude_code", "anthropic", "openai", "gemini", "openai_compat", "local")   # 跟 manifest.QUOTA_SOURCES 同一份
CALL_TIMEOUT = 45.0              # 一次查詢最多等多久（工具自己開的外部程式要比這個短）
MAX_WAIT_S = 8 * 86400.0         # 說幾點恢復最遠只信到 8 天（跟延後佇列的 EXPIRES_MAX_H 一樣）
MAX_SKIP_S = 6 * 3600.0          # 連續靠它跳過真的探測最多這麼久，到了一定真的探測一次


@dataclass
class Answer:
    limited: bool                    # 用完了
    wait: Optional[float]            # limited 時：還要幾秒恢復；不知道＝None
    percent: Optional[float]         # 用了幾 %（給畫面看）
    pack: str                        # 哪一個工具說的（pack 名字；畫面用 manifest 的標題）


def _number(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _reset_epoch(value) -> Optional[float]:
    """reset_at：epoch 秒，或帶時區的 ISO 8601（沒有時區＝看不懂，不猜）。"""
    number = _number(value)
    if number is not None:
        return number
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        when = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        return None
    return when.timestamp()


def normalize(raw, now: float, pack: str = "") -> Optional[Answer]:
    """工具回的東西 → Answer；不是 dict、limited 不是布林＝None（看不懂＝當作沒問到）。
    wait_s／reset_at 不合理（負的、超過 8 天、看不懂）＝不知道幾點恢復（wait=None），不會因此不探測太久（MAX_SKIP_S）。"""
    if not isinstance(raw, dict) or not isinstance(raw.get("limited"), bool):
        return None
    limited = raw["limited"]
    wait = _number(raw.get("wait_s"))
    if wait is None and raw.get("reset_at") is not None:
        at = _reset_epoch(raw.get("reset_at"))
        wait = None if at is None else at - now
    if wait is not None and not 0 <= wait <= MAX_WAIT_S:
        wait = None
    percent = _number(raw.get("percent"))
    if percent is not None and not 0 <= percent <= 100:
        percent = None
    return Answer(limited=limited, wait=wait if limited else None, percent=percent, pack=str(pack or ""))


def source_kind(adapter) -> str:
    """這個 adapter 是哪一種 AI 來源（quota.sources 的名字）；備援包著的看主要來源。認不出＝""（沒有人會被問）。"""
    inner = getattr(adapter, "primary", None)
    if inner is not None:
        adapter = inner
    from synox.llm.claude_code import ClaudeCodeAdapter
    from synox.llm.local import LocalAdapter
    if isinstance(adapter, ClaudeCodeAdapter):
        return "claude_code"
    if isinstance(adapter, LocalAdapter):
        return "local"
    kind = getattr(adapter, "kind", "")
    return kind if isinstance(kind, str) and kind in SOURCES else ""


class Oracles:
    """找、問、記：Releaser 一個 tick 最多叫一次 ask。執行緒安全；clock 可以換（測試）。"""

    def __init__(self, app, *, clock: Callable[[], float] = time.time, timeout: float = CALL_TIMEOUT):
        self.app = app
        self._clock = clock
        self.timeout = timeout
        self._lock = threading.Lock()
        self._busy: set = set()                  # 逾時了還沒回來的工具（回來之前不再叫）
        self.last: Optional[Answer] = None       # 上一次問到的（給畫面）
        self.last_at: Optional[float] = None
        self.last_pack = ""                      # 上一次問的是哪一個工具（問不到也記）
        self.problem = ""                        # 上一次問不到的原因（給畫面；不含工具輸出的原文）

    def candidates(self, kind: str) -> list:
        """這次載入成功、宣告了 quota 而且 sources 有 kind、install 裡登記了函式的工具（照載入順序）。"""
        if not kind:
            return []
        extras = getattr(self.app, "extras", None)
        packs = extras.get("synox_packs", []) if isinstance(extras, dict) else []
        out = []
        for pack in packs:
            m = getattr(pack, "manifest", None)
            quota = getattr(m, "quota", None) or {}
            if (getattr(m, "kind", "") == "python" and kind in (quota.get("sources") or ())
                    and callable(getattr(pack, "quota_fn", None))):
                out.append(pack)
        return out

    def available(self, adapter) -> bool:
        return bool(self.candidates(source_kind(adapter)))

    def _owner(self):
        uid = getattr(getattr(self.app, "config", None), "owner_id", None)
        users = getattr(self.app, "users", None)
        if users is None or not isinstance(uid, int) or isinstance(uid, bool) or not uid:
            return None
        try:
            return users.get(uid) or users.get_or_create(uid)
        except Exception:                        # noqa: BLE001 — 找不到人＝不問
            return None

    def ask(self, adapter) -> Optional[Answer]:
        """問第一個合用的工具。None＝沒有工具、問不到、看不懂（呼叫端照原本的探測走）。絕不往外丟例外。"""
        packs = self.candidates(source_kind(adapter))
        if not packs:
            return None
        pack = packs[0]
        name = pack.manifest.name
        self.last_pack = name
        if pack.tampered_since_load():
            return self._fail("工具的檔案跟核准時不一樣，先不問")
        user = self._owner()
        if user is None:
            return self._fail("找不到擁有者")
        with self._lock:
            busy = name in self._busy
            if not busy:
                self._busy.add(name)
        if busy:
            return self._fail("上一次查詢還沒回來")
        box: dict = {}
        done = threading.Event()

        def call():
            from synox.guard.origin import Origin, using
            try:
                with using(Origin("system", 0, surface="quota")):
                    box["value"] = pack.quota_fn(user)
            except Exception as e:               # noqa: BLE001 — 工具壞了＝問不到
                box["error"] = type(e).__name__
            finally:
                with self._lock:
                    self._busy.discard(name)
                done.set()

        threading.Thread(target=call, daemon=True, name=f"synox-quota-{name}").start()
        if not done.wait(self.timeout):
            logging.warning("[AGENT] quota oracle %s did not answer within %ss", name, self.timeout)
            return self._fail("逾時")
        if "error" in box:
            logging.warning("[AGENT] quota oracle %s raised %s (ignored)", name, box["error"])
            return self._fail(f"工具出錯（{box['error']}）")
        now = self._clock()
        answer = normalize(box.get("value"), now, name)
        if answer is None:
            return self._fail("回的東西看不懂")
        with self._lock:
            self.last, self.last_at, self.problem = answer, now, ""
        return answer

    def _fail(self, why: str) -> None:
        with self._lock:
            self.problem = why
        return None

    def title_of(self, name: str) -> str:
        extras = getattr(self.app, "extras", None)
        for pack in (extras.get("synox_packs", []) if isinstance(extras, dict) else []):
            if pack.manifest.name == name:
                return pack.manifest.title
        return name

    def view(self, iso: Callable) -> Optional[dict]:
        """給主控面板（runtime-api.md 的 ai.deferred.quota）：沒問過＝None。"""
        with self._lock:
            last, last_at, pack, problem = self.last, self.last_at, self.last_pack, self.problem
        if not pack:
            return None
        return {"tool": self.title_of(pack), "checked_at": iso(last_at) if last_at else None,
                "limited": last.limited if last else None, "percent": last.percent if last else None,
                "problem": problem or None}


__all__: List[str] = ["Answer", "CALL_TIMEOUT", "MAX_SKIP_S", "MAX_WAIT_S", "Oracles", "SOURCES", "normalize",
                      "source_kind"]
