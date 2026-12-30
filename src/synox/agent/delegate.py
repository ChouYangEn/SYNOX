"""
子 agent 派工（docs/adr/0052）：主控的 AI 把一件獨立的子任務交給「小幫手」（子輪）做，小幫手也可以再往下派（遞迴，有深度上限）。

    父輪叫 system__delegate(task, tools?, steps?)
      → offer（開關、深度、這一輪派過幾次、剩下的步數）→ check_args → narrow（工具只能收窄）
      → ctx.child(limits=ctx.limits.slice(...))：新的 turn id、depth＋1、取消連到父輪、追蹤帶 parent
      → 子輪（同一個 AgentLoop、同一條執行緒、循序）：全新 context＝子輪的系統提示＋一則任務說明
      → SubOutcome → result_text（SYSTEM 寫的事實＋限長的小幫手的話）→ 父輪照一般工具結果包分隔符
      → 子輪的證據併回父輪的帳本（Evidence.via＝子輪 id）；子輪用掉的步數算回父輪

規則（每一條都是程式保證，不靠提示）：
- 開關 `agent.subagents`（預設關）。關＝工具清單沒有派工工具、系統提示一字不變；AI 硬叫＝「沒有這個工具」。
- 頻道 AI（RoomAgent）、叫醒輪永遠不給；到了深度上限、這一輪派滿了、剩下的步數不到 2：從工具清單拿掉。
- **權限只能收窄**（SYNOX 自己保證；Claude Code 的子 agent 不保證這一點）：子輪的工具＝父輪這一輪拿到的全部 ∩ 指定的子集，
  再拿掉所有會出核准卡的；子輪的**每一個呼叫照樣過 ai_decision**（清單只是提示，權限只有 policy.decide 一個）。
- 子輪**不發核准卡**：會出卡的動作（含呼叫時才算出 DANGER 的、執行中才要確認的）攔下來、不做，變成「需要使用者確認」交回父輪；
  父輪要做就自己照常出卡。
- 子輪沒有送給人的管子：工具想直接送的字、按鈕、圖片、檔案一律攔下（SubCaptureApi）；子輪不 say、不寫對話記憶、
  叫不動 AI 時不送錯誤、不出備援卡、不進延後佇列（docs/adr/0053 只排人話主輪）。
- 結果是資料：小幫手的話最多 SUB_RESULT_MAX 字、前面是 SYSTEM 寫的事實（狀態、步數、實際做了哪些動作），整段照一般工具結果
  包在父輪的分隔符裡。小幫手說「記好了」不會變成證據——證據只看帳本。
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional, Sequence, Tuple

from isdtelekit.core.registry import DANGER
from isdtelekit.core.richtext import plain

from synox.agent import kernel
from synox.agent import skills as skills_mod
from synox.agent import tools as tools_mod
from synox.agent import validate as gate4
from synox.agent.capture import CaptureApi
from synox.config import AGENT_SUBAGENT_DEFAULTS, AGENT_SUBAGENT_RANGES
from synox.llm.base import ToolSpec

DELEGATE = tools_mod.DELEGATE
SUB_RESULT_MAX = 1500
TASK_MAX = tools_mod.DELEGATE_TASK_MAX
DEFAULT_SUB_STEPS = AGENT_SUBAGENT_DEFAULTS["subagent_steps"]
DEFAULT_SUB_SECONDS = AGENT_SUBAGENT_DEFAULTS["subagent_seconds"]
WANTED_MAX = 100                       # tools 參數最多收幾個名字
ACTS_MAX = 20                          # 「實際做了」最多列幾個
NAME_MAX = 60                          # 「實際做了」每個工具名最多幾個字
SUB_HEAD = "（主 AI 交給你的子任務，不是使用者本人說的：）\n"
CANNOT_NOW = "這一輪不能再派工了（次數或深度到上限，或這裡不能派）。自己做完，或照實告訴使用者。"
HELD = "（需要使用者確認，子任務不能做：{command}。回報給主 AI。）"
ARG_KEYS = ("task", "tools", "steps")
AGENT_ARG = "agent"                    # 有工作者（docs/adr/0069）才收這個參數；沒有＝跟 ADR 0052 一字不差

# SubOutcome.status
DONE, CANNOT, SUB_LIMIT, CANCELLED, FAILED, BUDGET = "done", "cannot_do", "sub_limit", "cancelled", "failed", "budget"
STATUS_TEXT = {DONE: "完成", CANNOT: "做不到", SUB_LIMIT: "步數或時間用完", CANCELLED: "被叫停", FAILED: "出錯",
               BUDGET: "額度用完"}


# ── 設定 ─────────────────────────────────────────────────────────────

def _number(agent, key: str) -> int:
    low, high = AGENT_SUBAGENT_RANGES[key]
    value = (agent or {}).get(key, AGENT_SUBAGENT_DEFAULTS[key]) if isinstance(agent, dict) else None
    if not isinstance(value, int) or isinstance(value, bool):
        value = AGENT_SUBAGENT_DEFAULTS[key]
    return min(max(int(value), low), high)


def depth_limit(agent) -> int:
    """subagent_depth，夾在 1..3，預設 2：深度 d 的輪（根輪是 0）在 d < 這個值時才拿得到派工工具。"""
    return _number(agent, "subagent_depth")


def per_turn(agent) -> int:
    """subagents_per_turn，夾在 1..5，預設 3：每一輪最多派幾次。"""
    return _number(agent, "subagents_per_turn")


def sub_steps(agent) -> int:
    """subagent_steps：沒指定 steps 時每個子輪最多幾步（還會被父輪剩下的砍）。"""
    return _number(agent, "subagent_steps")


def sub_seconds(agent) -> float:
    """subagent_seconds：每個子輪最多幾秒（0＝不限；還會被父輪剩下的砍）。"""
    return float(_number(agent, "subagent_seconds"))


def parallel_limit(agent) -> int:
    """subagent_parallel（擁有者 2026-12-29 決定）：小幫手同時跑幾個。0＝不限（預設）；1＝一次一個（低效能電腦：
    同一輪循序、整個 SYNOX 的小幫手排隊）；2–5＝上限。"""
    return _number(agent, "subagent_parallel")


class Gate:
    """整個 SYNOX 同時在跑的小幫手（根輪派出去的那一層）不超過 subagent_parallel 個；0＝不限＝不擋。
    只有深度 1（根輪直接派的）會來拿位子：子輪再派的孫輪用父輪的位子，不會自己卡住自己。
    等的時候父輪被叫停＝不等了（子輪一開始就會看到停，馬上結束）。"""

    WAIT_S = 0.5

    def __init__(self):
        self._cv = threading.Condition()
        self.running = 0

    @contextlib.contextmanager
    def slot(self, limit: int, cancel=None):
        if limit <= 0:
            yield
            return
        with self._cv:
            while self.running >= limit and not (cancel is not None and getattr(cancel, "requested", False)):
                self._cv.wait(self.WAIT_S)
            self.running += 1
        try:
            yield
        finally:
            with self._cv:
                self.running -= 1
                self._cv.notify_all()


_GATE_MU = threading.Lock()


def gate_of(app) -> Gate:
    with _GATE_MU:
        extras = getattr(app, "extras", None)
        if not isinstance(extras, dict):
            return Gate()
        gate = extras.get("synox_subagent_gate")
        if gate is None:
            gate = extras["synox_subagent_gate"] = Gate()
        return gate


THREAD_KEYS = ("turn", "ledger", "receipts", "outcome", "budget", "speak", "thread")


def carry_thread_state(loop) -> Callable[[Callable[[], Any]], Any]:
    """在**父輪的執行緒**上叫：抓下「這一輪是誰、從哪裡來」的執行緒狀態，回一個 run(fn)，在別的執行緒照樣放好再跑 fn。
    同一輪的小幫手平行跑時用（擁有者 2026-12-29 決定預設不限）：權限與來源的判斷要跟在父輪的執行緒上一模一樣——
    contextvars（來源 guard.origin、policy 的角色、ask／steer、llm 的中斷）整份複製；loop 的 _ctx、外部交辦（hub.tasks）、
    runtime 的起因、router 的指定來源（ask 重送）照抄。**每個執行緒各叫一次**（contextvars 的 Context 不能兩條執行緒同時用）。
    頻道 AI（room 的發話者）不會派工（enabled 擋），所以不在這裡。"""
    import contextvars
    from synox.hub import tasks as hub_tasks
    from synox.runtime import loop as rt_loop
    ctxvars = contextvars.copy_context()
    local = getattr(loop, "_ctx", None)
    saved = {k: getattr(local, k) for k in THREAD_KEYS if local is not None and hasattr(local, k)}
    hub_task = getattr(hub_tasks._local, "task", None)
    cause = getattr(rt_loop._CAUSE, "value", None)
    router_local = getattr(getattr(loop, "adapter", None), "_local", None)
    pin = getattr(router_local, "pin", None) if router_local is not None else None

    def run(fn: Callable[[], Any]) -> Any:
        def inner():
            for k, v in saved.items():
                setattr(local, k, v)
            hub_tasks._local.task = hub_task
            rt_loop._CAUSE.value = cause
            if router_local is not None and pin is not None:
                router_local.pin = pin
            return fn()
        return ctxvars.run(inner)
    return run


def enabled(loop) -> bool:
    """這個 loop 有沒有派工這件事：agent.subagents 為 true，而且不是頻道 AI。關＝工具清單、提示、執行都跟以前一樣。"""
    agent = getattr(loop, "agent", None)
    return (isinstance(agent, dict) and agent.get("subagents") is True
            and getattr(loop, "turn_kind", "") != kernel.TURN_ROOM)


def offer(loop, ctx, step: int = 0) -> bool:
    """這一步要不要給派工工具（ADR 0052 §1）：開著、不是頻道 AI、是人話主輪或子輪（叫醒輪不給）、深度沒到上限、
    這一輪還沒派滿、這一步之後剩下的步數 ≥ 2（減掉這一步之後子輪至少有一步）。step＝這一輪已經走了幾步。"""
    if not enabled(loop) or ctx is None or ctx.kind not in (kernel.TURN_USER, kernel.TURN_SUB):
        return False
    agent = loop.agent
    if ctx.depth >= depth_limit(agent) or ctx.delegations >= per_turn(agent):
        return False
    limit = ctx.limits.steps
    return limit > 0 and limit - int(step) >= 2


# ── 工具 ─────────────────────────────────────────────────────────────

def carding(app, node) -> bool:
    """這個節點呼叫下去會出核准卡（DANGER、要 /sudo、有驗證碼欄位、pack 宣告要確認）：子輪拿不到。
    跟 loop.needs_card 同一套判斷（這裡不 import loop），再加 pack 的 confirm。"""
    try:
        danger = node.effect == DANGER or node.effect_of([]) == DANGER
    except Exception:
        danger = True
    return (danger or bool(node.policy.elevated) or any(f.fresh_code for f in node.fields)
            or bool(gate4.wants_confirm(app, node)))


def offerable(loop, tools: Sequence[ToolSpec]) -> List[str]:
    """派工工具說明裡的「可選的工具名」：清單裡的指令工具、扣掉會出卡的（子輪本來就拿不到）。只用來寫說明。"""
    out = []
    for t in tools or ():
        if t.name in (skills_mod.SKILL_READ, tools_mod.CANNOT_DO, DELEGATE):
            continue
        node = tools_mod.node_for(loop.app.registry, t.name)
        if node is not None and not carding(loop.app, node):
            out.append(t.name)
    return out


def narrow(loop, user, chat_id: int, parent_tools: Sequence[ToolSpec],
           wanted, worker=None) -> Tuple[List[ToolSpec], bool, List[str]]:
    """子輪的工具（ADR 0052 §3）：父輪這一輪拿得到的全部（pick_tools 之前那一份）∩ wanted（沒寫＝全部），
    再問一次 decision（縱深）、拿掉會出核准卡的；永遠補上 system__cannot_do。
    回 (工具, 要了派工工具或沒指定＝True, 因為會出卡而沒給的工具名)。要了父輪沒有的：直接丟掉（記一行 log，不報錯給 AI）。
    派工工具本身不在回傳的清單裡（子輪自己用 offer 決定）。沒給、但在父輪 ∩ wanted 裡的會出卡工具，子輪硬叫時
    回「需要使用者確認」（不是「沒有這個工具」），讓父輪知道要自己做；其他清單外的名字一律「沒有這個工具」。
    worker（docs/adr/0069，agent/workers.Worker）：**另一個獨立的收窄**——再 ∩ worker.tools（None＝沒寫、不另外限；
    空集合＝什麼都不給，只剩 system__cannot_do）、再減 worker.disallowed。不先跟 wanted 合併，空的交集不會變成「全部」。"""
    parent = {t.name: t for t in parent_tools or ()}
    if wanted:
        asked = list(dict.fromkeys(str(n) for n in wanted))
        names = {n for n in asked if n in parent}
        dropped = len(asked) - len(names)
        if dropped:
            logging.info("[AGENT] sub-agent: %d requested tool(s) are not available to this turn; left out", dropped)
    else:
        names = set(parent)
    if worker is not None:
        if worker.tools is not None:
            names &= set(worker.tools)
        names -= set(worker.disallowed)
    registry = loop.app.registry
    out: List[ToolSpec] = []
    held: List[str] = []
    allow_delegate = DELEGATE in names
    for t in parent_tools or ():
        name = t.name
        if name not in names or name in (DELEGATE, tools_mod.CANNOT_DO):
            continue
        if name == skills_mod.SKILL_READ:
            out.append(t)
            continue
        node = tools_mod.node_for(registry, name)
        if node is None:
            continue
        decision = loop.decision(user, node, chat_id)
        if decision is None or not getattr(decision, "allowed", False):
            continue
        if carding(loop.app, node):
            held.append(name)
            continue
        out.append(t)
    out.append(tools_mod.cannot_do_spec())
    return out, allow_delegate, held


# ── 參數 ─────────────────────────────────────────────────────────────

def check_args(args, workers: Sequence[str] = ()) -> Optional[str]:
    """task 必填、長度；tools 是字串清單；steps 是正整數；agent（只有 workers 不是空的才收）是其中一個名字。
    不合＝回一句給 AI（不執行）；合＝None。workers 是空的＝跟 ADR 0052 一字不差（agent 也算多出來的參數）。"""
    if not isinstance(args, dict):
        if workers:
            return f"{DELEGATE} 的參數要是物件：task（必填）、tools、steps、agent。"
        return f"{DELEGATE} 的參數要是物件：task（必填）、tools、steps。"
    keys = ARG_KEYS + ((AGENT_ARG,) if workers else ())
    unknown = [k for k in args if k not in keys]
    if unknown:
        return f"{DELEGATE} 只收 {'、'.join(keys)}（多了 {'、'.join(str(k)[:20] for k in unknown[:5])}）。"
    if workers and AGENT_ARG in args:
        agent = args.get(AGENT_ARG)
        if not isinstance(agent, str) or agent not in workers:
            listed = "、".join(list(workers)[:20])
            return f"{DELEGATE} 的 agent 要是這幾個工作者之一：{listed}（不指定就不要寫 agent）。"
    task = args.get("task")
    if not isinstance(task, str) or not task.strip():
        return f"{DELEGATE} 缺 task：寫清楚要小幫手做什麼、做到哪裡、回報什麼。"
    if len(task) > TASK_MAX:
        return f"{DELEGATE} 的 task 太長（最多 {TASK_MAX} 字）：只寫小幫手需要知道的。"
    wanted = args.get("tools")
    if wanted is not None and (not isinstance(wanted, list) or len(wanted) > WANTED_MAX
                               or not all(isinstance(n, str) and n.strip() for n in wanted)):
        return f"{DELEGATE} 的 tools 要是工具名的清單（最多 {WANTED_MAX} 個）。"
    steps = args.get("steps")
    if steps is not None and _steps_of(steps) is None:
        return f"{DELEGATE} 的 steps 要是 1 以上的整數。"
    return None


def _steps_of(value) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    if isinstance(value, str) and value.strip().isdigit() and int(value.strip()) >= 1:
        return int(value.strip())
    return None


def wanted_steps(args, agent) -> int:
    """steps 參數或 agent.subagent_steps（預設 4）。"""
    found = _steps_of((args or {}).get("steps")) if isinstance(args, dict) else None
    return found if found is not None else sub_steps(agent)


# ── 子輪的結果 ───────────────────────────────────────────────────────

@dataclass
class SubRun:
    """子輪跑的時候記的（放在子輪的 ctx.sub；loop 的各個出口在子輪改寫這裡、不送東西給人）。"""
    status: str = ""
    text: str = ""
    needs_confirm: List[str] = field(default_factory=list)
    last_said: str = ""               # 最後一次有字的回覆（步數或時間用完時交回）
    calls: int = 0                    # 子輪自己叫了幾次模型
    nested: int = 0                   # 它再派出去的子輪用掉的步數
    allowed: frozenset = frozenset()  # 子輪叫得到的名字（給它的工具＋因為會出卡沒給的）；其他＝「沒有這個工具」

    @property
    def used(self) -> int:
        return self.calls + self.nested


@dataclass
class SubOutcome:
    status: str                       # done｜cannot_do｜sub_limit｜cancelled｜failed｜budget
    text: str                         # 子輪最後的話（遮過密鑰；result_text 再限長）
    steps: int                        # 用掉的步數（含再往下派的），算回父輪
    ledger: list                      # 子輪的證據帳本（claims.Evidence）
    needs_confirm: List[str]
    turn_id: str
    touched_omit: bool = False        # 子輪碰過「內容不寫」的工具（追蹤：父輪那一行結果也不寫）
    known: frozenset = frozenset()    # 對得到節點或子輪叫得到的工具名：只有這些進「實際做了」（子輪編的名字不進）
    worker: str = ""                  # 有名字的工作者（docs/adr/0069）；匿名小幫手＝""


def result_text(o: SubOutcome) -> str:
    """交回父輪的工具結果（之後照常 delimit.wrap 父輪的 nonce）：第一段是 SYSTEM 寫的事實，第二段才是小幫手的話。"""
    entries = [e for e in o.ledger or () if e.tool != DELEGATE and not e.carded]
    real = [e for e in entries if e.tool in (o.known or ())]
    acts = [f"{str(e.tool)[:NAME_MAX]} {'✓' if e.ok else '✗'}" for e in real]
    did = "、".join(acts[:ACTS_MAX]) + (f"…等 {len(acts)} 個" if len(acts) > ACTS_MAX else "") if acts else "沒有做任何動作"
    if len(entries) > len(real):                   # 叫了不存在的名字：只寫次數，名字不照抄（可能是子輪編的）
        did += f"（另有 {len(entries) - len(real)} 次叫了不存在的工具）"
    lines = [f"〔小幫手回報〕狀態：{STATUS_TEXT.get(o.status, STATUS_TEXT[FAILED])}；用了 {int(o.steps)} 步。",
             f"實際做了：{did}"]
    if o.worker:                                   # SYSTEM 寫的事實（名字是 workers.NAME_RE 過的，不是 AI 編的）
        lines.insert(1, f"工作者：{o.worker}")
    held = list(dict.fromkeys(o.needs_confirm or ()))
    if held:
        lines.append("需要使用者確認（小幫手沒有做）：" + "、".join(held[:10]))
    text = (o.text or "").strip()
    if len(text) > SUB_RESULT_MAX:
        text = text[:SUB_RESULT_MAX] + "…（後面省略）"
    lines += ["小幫手說：", text or "（沒有說話）"]
    return "\n".join(lines)


def merge_evidence(ledger: list, o: SubOutcome) -> None:
    """子輪的證據每一筆複製一份、標 via（子輪的 id；更深一層的保留它自己的），接在父輪的帳本後面。
    排程回執照帶（子輪排了提醒、父輪說「會提醒你」能過承諾把關）。閘門不看 via。"""
    for e in o.ledger or ():
        ledger.append(dataclasses.replace(e, via=e.via or o.turn_id, args=dict(e.args or {}),
                                          receipts=list(e.receipts or [])))


# ── 子輪執行工具用的管子 ───────────────────────────────────────────────

# 子輪的管子放行到真的 channel 的名字（白名單；唯讀或執行工具一定要的）。其他名字：真的 channel 上是可呼叫的＝攔下記一行，
# 不是可呼叫的＝當作沒有（getattr 的預設值照常生效）。
PASS_THROUGH = frozenset({"typing", "download_file", "channel_name", "thread", "attachments", "reply_quote", "get",
                          "session"})


class SubCaptureApi(CaptureApi):
    """子輪執行工具時給的管子（CaptureApi 的子類別）：回給這個聊天的純文字照舊攔成結果；**帶按鈕的訊息、圖片、檔案、
    送給別的聊天的字、白名單（PASS_THROUGH）以外的任何呼叫也攔下來**（不送給人），結果裡寫「工具想直接給使用者看…，小幫手不轉送」。
    核准卡（approve.PREFIX 的按鈕）被攔下時 wanted_card＝True；工具在送卡之後叫 mark_carded 也一樣——loop 把這次呼叫
    改成「需要使用者確認」交回。waker 永遠是 None（沒有人會按這張卡、也不叫醒子輪）。"""

    def __init__(self, real, chat_id: int):
        super().__init__(real, chat_id, waker=None)
        self.wanted_card = False

    def _hold(self, line: str) -> dict:
        with self._lock:
            if self._open:
                self._lines.append(line)
        return {"ok": True, "result": {"message_id": 0}}

    def send_message(self, chat_id, text, reply_markup=None, quiet=False, **kw):
        if reply_markup is None and chat_id == self._chat:
            return super().send_message(chat_id, text, reply_markup=None, quiet=quiet, **kw)
        rows = (reply_markup or {}).get("inline_keyboard") or []
        from synox.agent.approve import PREFIX as CARD_PREFIX
        if any(str(b.get("callback_data", "")).startswith(CARD_PREFIX) for row in rows for b in row):
            self.wanted_card = True
            return {"ok": True, "result": {"message_id": 0}}
        if reply_markup is not None:
            return self._hold(f"（工具想直接給使用者看一則帶按鈕的訊息，小幫手不轉送）{plain(text or '')[:300]}")
        return self._hold(f"（工具想直接傳一則訊息給別的聊天，小幫手不轉送）{plain(text or '')[:300]}")

    def send_photo(self, chat_id, photo, caption=""):
        return self._hold(f"（工具想直接給使用者看一張圖片，小幫手不轉送）{str(caption or '')[:200]}")

    def send_image(self, chat_id, images, caption="", reply_markup=None, **kw):
        return self._hold(f"（工具想直接給使用者看 {len(list(images or []))} 張圖片，小幫手不轉送）"
                          f"{plain(caption or '')[:200]}")

    def send_document(self, chat_id, document, caption=""):
        return self._hold(f"（工具想直接給使用者一個檔案，小幫手不轉送）{str(caption or '')[:200]}")

    def send_media_group(self, chat_id, photo_paths, caption="", kind="photo"):
        return self._hold(f"（工具想直接給使用者 {len(photo_paths or [])} 個檔案，小幫手不轉送）{str(caption or '')[:200]}")

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name in PASS_THROUGH:
            return getattr(self._real, name)
        found = getattr(self._real, name)          # 真的 channel 沒有＝AttributeError（跟以前一樣）
        if not callable(found):
            raise AttributeError(name)

        def held(*_a, **_k):
            return self._hold(f"（工具想直接對聊天做一件事（{name[:40]}），小幫手不轉送）")
        return held


__all__ = ["AGENT_ARG", "CANNOT_NOW", "DELEGATE", "HELD", "SUB_HEAD", "SUB_RESULT_MAX", "SubCaptureApi", "SubOutcome", "SubRun",
           "check_args", "depth_limit", "enabled", "merge_evidence", "narrow", "offer", "offerable", "per_turn",
           "result_text", "sub_seconds", "sub_steps", "wanted_steps"]
