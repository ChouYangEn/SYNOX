"""
命令列工具邊跑邊印的「進度事件」（CLI 契約的選配部分；ADR 0067「長工作」）。

這個檔只做一件事：認一行輸出是不是進度事件、把結果信封跟事件分開。協定細節（欄位名、兩種寫法）都在這裡，
之後要換（例如研究線改成別的格式）只改這個檔與它的測試，長工作的計時與收程序（packs/link_jobs.py）不用動。

一行一個 JSON（NDJSON，UTF-8、`\\n` 結尾），欄位照 MCP 的 notifications/progress（progress 遞增、total／message 選填）：

    {"synox": "progress", "progress": 3, "total": 10, "message": "轉第 3 段"}
    {"synox": "heartbeat"}                                                       只說「還活著」
    {"jsonrpc": "2.0", "method": "notifications/progress",
     "params": {"progress": 3, "total": 10, "message": "轉第 3 段"}}            MCP 的寫法也收（同一個意思）

- 只有宣告成長工作（commands[].long）的指令才解析事件；其他指令一行都不看（舊工具剛好印出長得像的行也不受影響）。
- 結果＝最後一個「不是事件」的 JSON 行（結束碼 0＋JSON；失敗信封 v1）。帶 "synox" 鍵或 JSON-RPC 通知的行一律是事件行，
  不會被當成結果（result_of 跳過它們，認不認得那個種類都一樣）。
- 進度的 progress 要比上一次大才算「有進度」（MCP：MUST increase）；倒退或一樣的不算（避免卡住的程式一直印同一行拖時間）。
  心跳一律算。不管怎樣，硬上限不會因為事件延長（link_jobs 負責）。
- message 是給人看的資料，不是指令：截長、拿掉控制字元；不進 AI。太長的行（> MAX_LINE）直接忽略。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Optional

MAX_LINE = 4096            # 一行事件最多幾個字元（超過＝不是事件）
MAX_MESSAGE = 200          # message 截到幾個字
PROGRESS, HEARTBEAT = "progress", "heartbeat"
_MCP_METHOD = "notifications/progress"


@dataclass(frozen=True)
class Event:
    kind: str                         # progress｜heartbeat
    progress: Optional[float] = None
    total: Optional[float] = None
    message: str = ""


def _number(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value >= 0 else None


def _clean(text) -> str:
    if not isinstance(text, str):
        return ""
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    text = " ".join(text.split())
    return text[:MAX_MESSAGE] + ("…" if len(text) > MAX_MESSAGE else "")


def _obj(line: str) -> Optional[dict]:
    line = (line or "").strip()
    if not line.startswith("{") or len(line) > MAX_LINE:
        return None
    try:
        data = json.loads(line)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _from_obj(data: dict) -> Optional[Event]:
    if data.get("synox") == HEARTBEAT:
        return Event(HEARTBEAT)
    if data.get("synox") == PROGRESS:
        params = data
    elif data.get("jsonrpc") == "2.0" and data.get("method") == _MCP_METHOD and isinstance(data.get("params"), dict):
        params = data["params"]
    else:
        return None
    progress = _number(params.get("progress"))
    if progress is None:
        return None
    return Event(PROGRESS, progress, _number(params.get("total")), _clean(params.get("message")))


def parse(line: str) -> Optional[Event]:
    """一行輸出 → Event；不是事件＝None（一般的雜訊行、結果信封都是 None）。"""
    data = _obj(line)
    return _from_obj(data) if data is not None else None


def _marked(data: dict) -> bool:
    """帶事件標記的物件：有 "synox" 鍵（不管認不認得那個種類），或 JSON-RPC 通知（有 method、沒有 id）。
    這種行永遠不是結果信封。"""
    if "synox" in data:
        return True
    return data.get("jsonrpc") == "2.0" and isinstance(data.get("method"), str) and "id" not in data


def is_event_line(line: str) -> bool:
    """這一行是事件行（認得或不認得的種類都算）＝不是結果、也不是給人看的雜訊。"""
    line = (line or "").strip()
    if not line.startswith("{"):
        return False
    try:
        data = json.loads(line)
    except ValueError:
        return False
    return isinstance(data, dict) and _marked(data)


def result_of(text: str) -> Optional[dict]:
    """輸出裡**最後一個不是事件的 JSON 行**＝結果信封；沒有就 None。
    跟 JsonCli 的 last_json 一樣取最後一個，只是跳過帶事件標記的行（"synox" 鍵、JSON-RPC 通知；認不認得都跳）——
    被收掉的長工作最後一行常常是進度，不能當結果。結果信封本身不要有 "synox" 這個鍵。"""
    for line in reversed([ln.strip() for ln in (text or "").strip().splitlines() if ln.strip()]):
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and not _marked(data):
            return data
    return None


class Tracker:
    """記住目前的進度；feed(event) 回 True＝算「有進度」（要把閒置計時歸零）。"""

    def __init__(self):
        self.progress: Optional[float] = None
        self.total: Optional[float] = None
        self.message: str = ""
        self.events = 0

    def feed(self, event: Event) -> bool:
        self.events += 1
        if event.kind == HEARTBEAT:
            return True
        if self.progress is not None and event.progress is not None and event.progress <= self.progress:
            return False
        self.progress = event.progress
        if event.total is not None:
            self.total = event.total
        if event.message:
            self.message = event.message
        return True

    def text(self) -> str:
        """給人看的一行：「3/10（30%）轉第 3 段」；還沒有進度＝""。"""
        if self.progress is None:
            return ""
        n = f"{self.progress:g}"
        if self.total:
            pct = min(100, int(self.progress * 100 / self.total))
            n = f"{n}/{self.total:g}（{pct}%）"
        return f"{n} {self.message}".strip()
