"""
本地與分享來源一次能讀多長（context window）：自動判斷、從錯誤學、縮小再送（docs/adr/0055）。

使用者不用、也看不到任何「context」參數：能問伺服器就問，問不到用保守的猜值；伺服器回「太長」就從內文學到
真正的上限、縮小再送一次；縮了還不行才講一句人話（請誰把模型的長度設定調到至少多少）。

    window = ContextWindow(detect)          detect() -> (確切值或 None, 猜值或 None)；唯讀、可能慢、可能丟例外
    window.detected()                       確切值（伺服器回報、從錯誤解析出的數字）；沒有＝None
    window.effective()                      這一輪用的上限：確切值，否則 clamp(猜值, 學到的下限, 學到的上限)
    window.learn_overflow(提示 tokens, 錯誤內文)   伺服器說太長 → 學到的新上限（學不到更小的＝None）
    window.learn_success(usage)             成功那次 input+output：上限至少這麼大

純函式：parse_limit（從錯誤內文拿數字）、tier_below（往下取到檔位）、shrink（llm 層自己的最小縮短：
丟最舊的對話、截最長的工具結果）、recommended_min（至少要多長）、too_small_text（人話）。

- 這一層**不認識 agent**（invariant 2）：不 import synox.agent；工具結果用 textproto.RESULT_PREFIX 認。
- 估 token 用 local.estimate_tokens（字元 ÷ 2.5，中文偏保守）。
- 偵測結果只放在記憶體（adapter 實例裡）、用鎖保護、不落地；換設定會建新的 adapter，自然清空。
- detect 在另一條執行緒跑，最多等 DETECT_WAIT 秒；晚到的結果下一次用（loop 每輪都會問，不能卡住）。
- 數字裡標【推測】的格式（LM Studio、llama.cpp 的錯誤字樣）待實測，見 HumanTestList.md。
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from dataclasses import replace
from typing import Callable, List, Optional, Sequence, Tuple

from synox.llm.base import SYSTEM, TOOL, USER, Message, ToolSpec
from synox.llm.local import CHARS_PER_TOKEN, estimate_tokens
from synox.llm.textproto import RESULT_PREFIX

GUESS_UNKNOWN = 8192              # 讀不到：4096 加 4096 的回覆 agent 跑不動；猜錯會收到明確的錯誤、自動學到
GUESS_LMSTUDIO_UNLOADED = 4096    # LM Studio 模型還沒載入：JIT 載入多半用它的預設；載入後 30 秒內就讀得到真的值
MAX_ASSUMED = 32768               # 沒偵測到時，猜的值不超過這個
LEARNED_TTL = 3600.0              # 學到的上下限一小時後失效（使用者在伺服器調大之後不用重開 SYNOX）
DETECT_TTL = 30.0                 # 本機伺服器：最多每 30 秒問一次（同 local.LOADED_CONTEXT_TTL）
LIST_TTL = 600.0                  # LLOP 的模型清單：10 分鐘
DETECT_WAIT = 3.0                 # 偵測最多等幾秒（之後的結果晚到就下一次用）
MIN_REPLY = 512                   # 回覆上限最少給這麼多
REPLY_MARGIN = 256                # 夾回覆上限時多留的空間
MIN_RECOMMENDED = 16384           # 「至少要多長」最少講這個
MESSAGE_OVERHEAD = 4              # 每則訊息的格式開銷（估）
CUT_FLOOR = 300                   # 工具結果最少留這麼多字
TIERS = (2048, 4096, 8192, 16384, 32768, 65536, 131072, 262144)

# 錯誤內文裡的確切上限。vLLM（OpenAI 風格）：「maximum context length is 4096 tokens」；
# LM Studio：「context length of only 4096」【推測】；llama.cpp：JSON 的 "n_ctx": 4096【推測】。
_LIMIT_PATTERNS = (
    re.compile(r"maximum context length is\s*(\d+)", re.I),
    re.compile(r"context length of only\s*(\d+)", re.I),
    re.compile(r'"n_ctx"\s*:\s*(\d+)'),
)
_MIN_SANE, _MAX_SANE = 256, 10_000_000

Detect = Callable[[], Tuple[Optional[int], Optional[int]]]


def parse_limit(text) -> Optional[int]:
    """錯誤內文裡寫的確切上限；沒有（或數字不合理）＝None。"""
    found = str(text or "")
    for pattern in _LIMIT_PATTERNS:
        m = pattern.search(found)
        if m:
            n = int(m.group(1))
            if _MIN_SANE <= n <= _MAX_SANE:
                return n
    return None


def tier_below(n: int) -> int:
    """不超過 n 的最大檔位（4096、8192…）；比最小的檔位還小＝最小的檔位。"""
    n = int(n or 0)
    found = TIERS[0]
    for t in TIERS:
        if t <= n:
            found = t
    return found


def _positive(value) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


# ── 估算 ──────────────────────────────────────────────────────────────

def message_tokens(m: Message) -> int:
    chars = len(m.content or "")
    for c in m.tool_calls or ():
        try:
            chars += len(c.name) + len(json.dumps(c.args or {}, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            chars += len(str(c.args))
    return estimate_tokens(chars) + MESSAGE_OVERHEAD


def tools_tokens(tools: Sequence[ToolSpec] = ()) -> int:
    if not tools:
        return 0
    text = json.dumps([{"name": t.name, "description": t.description, "parameters": t.parameters} for t in tools],
                      ensure_ascii=False, default=str)
    return estimate_tokens(len(text))


def prompt_tokens(messages: Sequence[Message], tools: Sequence[ToolSpec] = ()) -> int:
    """送出去的提示估計多少 tokens（訊息＋工具說明）。"""
    return sum(message_tokens(m) for m in messages) + tools_tokens(tools)


def is_result(m: Message) -> bool:
    """工具結果：原生的 role=tool，或文字協定以「〔工具結果〕」開頭的 user 訊息。"""
    return m.role == TOOL or (m.role == USER and (m.content or "").startswith(RESULT_PREFIX))


def turn_start(messages: Sequence[Message]) -> int:
    """這一輪使用者說的話：最後一則不是工具結果的 user（沒有＝最後一則）。"""
    return max((i for i, m in enumerate(messages) if m.role == USER and not is_result(m)),
               default=max(0, len(messages) - 1))


def fixed_tokens(messages: Sequence[Message], tools: Sequence[ToolSpec] = ()) -> int:
    """砍不掉的部分：系統提示＋工具說明＋這一輪使用者說的話。"""
    msgs = list(messages)
    if not msgs:
        return tools_tokens(tools)
    start = turn_start(msgs)
    total = message_tokens(msgs[start]) + tools_tokens(tools)
    if msgs[0].role == SYSTEM and start != 0:
        total += message_tokens(msgs[0])
    return total


def clamp_reply(want: int, window: Optional[int], prompt: int) -> int:
    """回覆上限夾在「上限 − 提示 − 256」以內，最少 MIN_REPLY；不知道上限＝照要求的。"""
    want = int(want or 0)
    if not window:
        return want
    room = int(window) - int(prompt) - REPLY_MARGIN
    return max(min(MIN_REPLY, want) if want else MIN_REPLY, min(want, room))


def _cut(text: str, keep: int) -> str:
    """保頭 2/3、尾 1/3，中間放一行說省略了幾個字。"""
    keep = max(CUT_FLOOR, int(keep))
    if len(text) <= keep:
        return text
    head = keep * 2 // 3
    tail = keep - head
    return f"{text[:head]}\n…（中間省略 {len(text) - head - tail} 字）…\n{text[-tail:]}"


def shrink(messages: Sequence[Message], window: int, reserve: int = 0) -> List[Message]:
    """縮到「window − reserve」放得下（回新的 list，不改原本的訊息）。順序：
    (1) 保留 messages[0]（系統提示）與這一輪使用者說的話之後的全部，從最舊的對話開始丟；
    (2) 還是太長：把這一輪最長的工具結果截成頭 2/3、尾 1/3（每個最少留 CUT_FLOOR 字）。
    這是 llm 層的安全網；agent 自己的裁法（agent/context.py）在送出之前就做了。"""
    msgs = list(messages)
    budget = int(window or 0) - max(0, int(reserve or 0))
    if not msgs or window <= 0 or sum(message_tokens(m) for m in msgs) <= budget:
        return msgs

    def total() -> int:
        return sum(message_tokens(m) for m in msgs)

    head = 1 if msgs[0].role == SYSTEM else 0
    start = turn_start(msgs)
    while total() > budget and start > head:
        del msgs[head]
        start -= 1
    # 對話要從使用者的話開始：丟掉開頭落單的 AI 回覆、工具結果（工具結果沒有對應的呼叫，伺服器會拒收）
    while start > head and (msgs[head].role != USER or is_result(msgs[head])):
        del msgs[head]
        start -= 1
    for _ in range(16):
        over = total() - budget
        if over <= 0:
            break
        results = [i for i in range(start + 1, len(msgs)) if is_result(msgs[i]) and len(msgs[i].content or "") > CUT_FLOOR]
        if not results:
            break
        i = max(results, key=lambda k: len(msgs[k].content or ""))
        text = msgs[i].content or ""
        keep = len(text) - int(math.ceil(over * CHARS_PER_TOKEN)) - 80
        msgs[i] = replace(msgs[i], content=_cut(text, keep))
    return msgs


# ── 給人看的字 ─────────────────────────────────────────────────────────

def recommended_min(fixed: int, max_tokens: int) -> int:
    """SYNOX 的助理至少需要多長：固定提示＋對話預留（local_advice.HISTORY_RESERVE）＋回覆上限，往上取到
    local_advice.OPTIONS 的檔位，最少 MIN_RECOMMENDED。"""
    from synox.llm.local_advice import HISTORY_RESERVE, OPTIONS
    need = int(fixed or 0) + HISTORY_RESERVE + int(max_tokens or 0)
    for option in OPTIONS:
        if option >= need:
            return max(option, MIN_RECOMMENDED)
    return max(int(math.ceil(need / 1024.0)) * 1024, MIN_RECOMMENDED)


def too_small_text(where: str, window: int, need: int, *, shared: bool = False) -> str:
    """模型一次能讀的長度太小（固定提示就放不下）。shared＝別人提供的 AI（LLOP）：請提供的人調。"""
    head = f"{where}：" if where else ""
    text = f"{head}這個模型一次能讀的長度太小（約 {int(window)}），SYNOX 的助理至少需要約 {int(need)}。"
    if shared:
        return text + f"請跟提供這個 AI 的人說，請他把模型的長度設定調到至少 {int(need)}。"
    return text + (f"請把伺服器上這個模型的長度設定調到至少 {int(need)}（LM Studio：載入模型時的 Context Length），"
                   "再試一次。")


def thinking_text(need: int, *, shared: bool = False) -> str:
    """回覆上限被長度夾小之後，模型想完就用光、還沒開始回答。"""
    text = "這個模型一次能讀的長度太小，思考的空間不夠，還沒開始回答。"
    if shared:
        return text + f"請跟提供這個 AI 的人說，請他把模型的長度設定調到至少 {int(need)}。"
    return text + f"請把伺服器上這個模型的長度設定調到至少 {int(need)} 再試。"


def history_text(where: str) -> str:
    """固定提示放得下，是這段對話太長（縮了還是放不下）：新開一段對話。"""
    head = f"{where}：" if where else ""
    return f"{head}這段對話太長，超過這個模型一次能讀的長度。請新開一段對話（/ai_reset）再試一次。"


# ── 偵測＋學習 ─────────────────────────────────────────────────────────

class ContextWindow:
    """一個來源一次能讀多長。執行緒安全；偵測結果與學到的上下限只在記憶體。"""

    def __init__(self, detect: Optional[Detect] = None, *, guess: int = GUESS_UNKNOWN, ttl: float = DETECT_TTL,
                 clock: Optional[Callable[[], float]] = None, wait: float = DETECT_WAIT):
        self._detect = detect
        self.guess = int(guess or GUESS_UNKNOWN)
        self.ttl = float(ttl)
        self.wait = float(wait)
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._probed_at: Optional[float] = None
        self._busy = False
        self._server_exact: Optional[int] = None
        self._server_guess: Optional[int] = None
        self._err_exact: Optional[Tuple[int, float]] = None     # (從錯誤解析出的數字, 什麼時候)
        self._max: Optional[Tuple[int, float]] = None           # 錯誤沒數字時學到的上限
        self._min: Optional[Tuple[int, float]] = None           # 成功那次學到的下限

    # ── 偵測 ──

    def refresh(self) -> None:
        """太久沒問就問一次（最多等 wait 秒；晚到的結果存起來下一次用）。絕不丟例外。"""
        if self._detect is None:
            return
        with self._lock:
            now = self._clock()
            if self._busy or (self._probed_at is not None and now - self._probed_at < self.ttl):
                return
            self._probed_at = now
            self._busy = True
        done = threading.Event()

        def run() -> None:
            try:
                exact, guess = self._detect()
            except Exception:
                exact, guess = None, None
            self._store(_positive(exact), _positive(guess))
            done.set()

        worker = threading.Thread(target=run, name="synox-context-detect", daemon=True)
        try:
            worker.start()
        except RuntimeError:                    # 開不了執行緒（直譯器要結束了）：這次當問不到
            with self._lock:
                self._busy = False
            return
        done.wait(self.wait)

    def _store(self, exact: Optional[int], guess: Optional[int]) -> None:
        with self._lock:
            self._busy = False
            if exact is not None and exact != self._server_exact:
                self._forget_locked()           # 伺服器的長度變了（重新載入過）：學到的都不算了
            self._server_exact = exact
            self._server_guess = guess

    def _forget_locked(self) -> None:
        self._err_exact = self._max = self._min = None

    def forget(self) -> None:
        """清掉偵測結果與學到的上下限（換了模型）。"""
        with self._lock:
            self._forget_locked()
            self._server_exact = self._server_guess = None
            self._probed_at = None

    def _expire_locked(self, now: float) -> None:
        for name in ("_err_exact", "_max", "_min"):
            item = getattr(self, name)
            if item is not None and now - item[1] >= LEARNED_TTL:
                setattr(self, name, None)

    # ── 讀 ──

    def _exact_locked(self) -> Optional[int]:
        exact = self._err_exact[0] if self._err_exact else self._server_exact
        if exact and self._max and self._max[0] < exact:
            return self._max[0]             # 報的數字送出去還是太長：照真的錯誤學到的
        return exact

    def _guess_locked(self) -> int:
        value = min(self._server_guess or self.guess, MAX_ASSUMED)
        if self._min:
            value = max(value, self._min[0])
        if self._max:
            value = min(value, self._max[0])
        return value

    def detected(self) -> Optional[int]:
        """確切值（伺服器回報、從錯誤解析出的數字）；沒有＝None。"""
        self.refresh()
        with self._lock:
            self._expire_locked(self._clock())
            return self._exact_locked()

    def known(self) -> Optional[int]:
        """確切值，或伺服器真的回過「太長」之後學到的上限；只有猜的＝None（拿來夾回覆上限、事先擋）。"""
        self.refresh()
        with self._lock:
            self._expire_locked(self._clock())
            return self._exact_locked() or (self._max[0] if self._max else None)

    def guessed(self) -> int:
        """猜的值，夾在學到的上下限之間。"""
        self.refresh()
        with self._lock:
            self._expire_locked(self._clock())
            return self._guess_locked()

    def effective(self) -> int:
        """這一輪用的上限：有確切值用確切值，否則 clamp(猜值, 學到的下限, 學到的上限)。"""
        self.refresh()
        with self._lock:
            self._expire_locked(self._clock())
            return self._exact_locked() or self._guess_locked()

    # ── 學 ──

    def learn_overflow(self, prompt: int, text: str = "") -> int:
        """伺服器說太長：內文有數字就記成確切值；沒有就把這次的提示估計往下取到檔位（已經不比現在小就再降一檔；
        之前成功過、比這次提示小的長度一定放得下，不會降到它以下）。回學完之後的上限（學不到更小的就是原本的）。"""
        n = parse_limit(text)
        prompt = int(prompt or 0)
        with self._lock:
            now = self._clock()
            self._expire_locked(now)
            if n:
                self._err_exact = (n, now)
                if self._max and self._max[0] > n:
                    self._max = None
                if self._min and self._min[0] > n:
                    self._min = None
                return n
            current = self._exact_locked() or self._guess_locked()
            if self._min and self._min[0] >= prompt > 0:
                self._min = None                 # 之前放得下更長的、這次卻不行：伺服器變小了，那次的不算
                current = self._exact_locked() or self._guess_locked()
            if prompt > current:
                cand = current                   # 這次送的本來就比現在認定的上限長：縮到上限就好，不用再降
            else:
                cand = tier_below(prompt) if prompt > 0 else current
                if cand >= current:
                    cand = tier_below(current - 1)
            if self._min and self._min[0] < prompt:
                cand = max(cand, self._min[0])
            if cand < current or self._exact_locked() is None:
                self._max = (min(cand, current), now)     # 伺服器真的回過「太長」：之後夾回覆上限、事先擋都照它
            return self._exact_locked() or self._guess_locked()

    def learn_success(self, usage) -> None:
        """成功那次的 input+output：上限至少這麼大（學到的上限比它小＝那個上限不對，丟掉）。"""
        usage = usage or {}
        try:
            total = int(usage.get("input", 0) or 0) + int(usage.get("output", 0) or 0)
        except (TypeError, ValueError, AttributeError):
            return
        if total <= 0:
            return
        with self._lock:
            now = self._clock()
            self._expire_locked(now)
            if not self._min or total > self._min[0]:
                self._min = (total, now)
            if self._max and self._max[0] < total:
                self._max = None
