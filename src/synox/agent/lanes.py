"""
每段對話一條先進先出的佇列（docs/adr/0051 §2）：`agent.steering` 開著時取代「每段對話一把 threading.Lock」。

    TurnLane      一個 AgentLoop 一個；鍵是對話鍵（memory_key）。佇列裡是「在等的那條執行緒」的票，輪到它才往下跑。
    LaneTicket    一張票：哪段對話、哪一種（人話｜叫醒｜上一輪剩下的插話｜延後工作的重跑）、誰的、到達序號。

- 鎖的等待者誰先拿到沒有定義；這裡照**到達序號**（seq）排，所以連打三句一定照順序處理。
- seq 是全域遞增的計數器，插話也拿同一個（steer.offer），所以「上一輪剩下的插話」能排回它原本的位置。
- 收訊端可以先 `enqueue` 佔位（在收訊的執行緒裡、開執行緒之前），執行緒之後拿那張票進 `slot`：
  執行緒誰先起來都不影響順序。
- 停（agent/stop.py）＝`cancel_waiting`：排在後面的全部取消；它們的執行緒在 `slot` 拿到 False，什麼都不送、直接結束。
- 執行緒還是 app.tasks 開的（跟以前一樣多）；這裡不開執行緒、不叫 AI、不送訊息。
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional

LANE_USER, LANE_WAKE, LANE_LEFTOVER, LANE_RERUN = "user", "wake", "leftover", "rerun"
LANE_KINDS = (LANE_USER, LANE_WAKE, LANE_LEFTOVER, LANE_RERUN)
SPOKEN = (LANE_USER, LANE_LEFTOVER, LANE_RERUN)     # 人話的票（停的時候要列出來、記進記憶的）
LABEL_MAX = 24
WAIT_TICK = 5.0                                      # 等的時候每隔幾秒醒來再看一次（保險；正常靠 notify）
UNCLAIMED_MAX = 120.0                                # 佔了位、這麼久都沒有執行緒來拿（開執行緒失敗之類）＝放掉，不讓整段對話卡住


def label_of(text: str) -> str:
    """「停掉了哪些」用：記憶那句的前 24 字（一行）。不寫 log。"""
    text = " ".join(str(text or "").split())
    return text if len(text) <= LABEL_MAX else text[:LABEL_MAX] + "…"


@dataclass
class LaneTicket:
    key: object
    kind: str                   # LANE_*
    user_id: int
    seq: int                    # 全域遞增的到達序號
    label: str = ""             # 記進記憶那句的前 24 字（停的回報用；不寫 log）
    created: float = 0.0
    cancelled: str = ""         # 被取消的原因（""＝沒有）
    text: str = ""              # 記憶那一整句（停的時候記進記憶用；不寫 log）
    claimed: bool = False       # 執行緒已經拿著這張票進 slot 了（沒拿的頭票太久＝放掉）


class TurnLane:
    """每段對話一條先進先出的佇列。佇列裡是「在等的那條執行緒」的票；輪到它才往下跑。執行緒安全。"""

    def __init__(self):
        self._cond = threading.Condition()
        self._counter = itertools.count(1)
        self._waiting: Dict[object, List[LaneTicket]] = {}
        self._running: Dict[object, LaneTicket] = {}

    def next_seq(self) -> int:
        with self._cond:
            return next(self._counter)

    def _add(self, key, kind: str, user_id: int, label: str, seq: Optional[int], text: str) -> LaneTicket:
        ticket = LaneTicket(key=key, kind=kind, user_id=int(user_id or 0),
                            seq=int(seq) if seq is not None else next(self._counter),
                            label=label, created=time.time(), text=text)
        queue = self._waiting.setdefault(key, [])
        at = len(queue)
        while at > 0 and queue[at - 1].seq > ticket.seq:
            at -= 1
        queue.insert(at, ticket)
        return ticket

    def enqueue(self, key, kind: str, *, user_id: int, label: str = "", seq: Optional[int] = None,
                text: str = "") -> LaneTicket:
        """先佔位（收訊的執行緒、開執行緒之前）：回票，執行緒之後拿它進 slot(ticket=…)。"""
        with self._cond:
            ticket = self._add(key, kind, user_id, label, seq, text)
            self._cond.notify_all()
            return ticket

    @contextmanager
    def slot(self, key, kind: str, *, user_id: int, label: str = "", seq: Optional[int] = None,
             ticket: Optional[LaneTicket] = None, text: str = "") -> Iterator[bool]:
        """排進去、等到輪到自己；yield True＝可以跑，False＝排隊時被取消了（呼叫端直接 return，什麼都不送）。
        離開時（含例外）叫醒下一張。ticket：enqueue 先佔好的位；沒給＝現在排（seq 沒給＝next_seq()）。票照 seq 排。"""
        with self._cond:
            if ticket is None:
                ticket = self._add(key, kind, user_id, label, seq, text)
                self._cond.notify_all()
            ticket.claimed = True
            while not ticket.cancelled:
                queue = self._waiting.get(key) or []
                if key not in self._running and queue and queue[0] is ticket:
                    break
                if key not in self._running and queue and self._stale(queue[0]):
                    queue[0].cancelled = "unclaimed"             # 沒人來拿的頭票：放掉，換下一張
                    logging.warning("[AGENT] lane: dropped an unclaimed ticket (seq %s, kind %s) after %.0fs",
                                    queue[0].seq, queue[0].kind, UNCLAIMED_MAX)   # 只記原因與序號，不記內容
                    self._drop(key, queue[0])
                    self._cond.notify_all()
                    continue
                self._cond.wait(WAIT_TICK)
            if ticket.cancelled:
                self._drop(key, ticket)
                self._cond.notify_all()
                ok = False
            else:
                self._waiting[key].pop(0)
                if not self._waiting[key]:
                    del self._waiting[key]
                self._running[key] = ticket
                ok = True
        try:
            yield ok
        finally:
            if ok:
                with self._cond:
                    if self._running.get(key) is ticket:
                        del self._running[key]
                    self._cond.notify_all()

    @staticmethod
    def _stale(ticket: LaneTicket) -> bool:
        return not ticket.claimed and (time.time() - ticket.created) > UNCLAIMED_MAX

    def drop(self, ticket: Optional[LaneTicket]) -> None:
        """佔了位卻不會有執行緒來拿（開執行緒失敗、進 slot 之前出錯）：放掉這張票、叫醒下一張。"""
        if ticket is None:
            return
        with self._cond:
            if not ticket.cancelled:
                ticket.cancelled = "dropped"
            self._drop(ticket.key, ticket)
            self._cond.notify_all()

    def _drop(self, key, ticket: LaneTicket) -> None:
        queue = self._waiting.get(key)
        if queue and ticket in queue:
            queue.remove(ticket)
            if not queue:
                del self._waiting[key]

    def running(self, key) -> Optional[LaneTicket]:
        with self._cond:
            return self._running.get(key)

    def waiting(self, key) -> List[LaneTicket]:
        """排在後面的（照順序）。"""
        with self._cond:
            return list(self._waiting.get(key) or [])

    def cancel_waiting(self, key, reason: str) -> List[LaneTicket]:
        """停：取消排在後面的全部，回被取消的（照順序）。它們的執行緒在 slot 拿到 False。"""
        with self._cond:
            gone = list(self._waiting.pop(key, None) or [])
            for t in gone:
                t.cancelled = str(reason or "cancelled")
            self._cond.notify_all()
            return gone

    def busy(self, key) -> bool:
        """這段對話有輪在跑或在排隊。"""
        with self._cond:
            return key in self._running or bool(self._waiting.get(key))


__all__ = ["LANE_KINDS", "LANE_LEFTOVER", "LANE_RERUN", "LANE_USER", "LANE_WAKE", "LaneTicket", "SPOKEN", "TurnLane",
           "label_of"]
