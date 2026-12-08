# ADR 0048：一輪的核心（turn kernel）——TurnContext、進行中的輪的登記表、有掛點的步驟、追蹤檔

- 日期：2026-12-04
- 狀態：已實作（分支 `feat/turn-kernel`；跟契約不一樣的小地方見文末「實作備註」）。插話、中斷、子 agent 照 §8 只有位置
- 基準：分支 `main`，commit `6bb79e3`；下面的行號都是那個 commit 的 `src/synox/agent/loop.py`（**已查證**，只讀）。
- 來源：維護者的私有文件（前身專案 agent loop 的盤點與 2026-12-01 的一輪重整計畫）；前身專案的行為只當規格參考，程式不搬。
- 相關：[0008](0008-completion-guard.md)（證據帳本）、[0009](0009-leaked-tool-call-recovery.md)～[0012](0012-repeat-failure-and-step-limit-summary.md)（停止詞、做不到、連續失敗、步數用完）、
  [0015](0015-context-budget.md)（context 預算）、[0021](0021-vlm-vision.md)（看圖）、[0038](0038-wake-ai-after-card.md)（叫醒）、
  [0046](0046-llm-source-tree-and-waterfall.md)（備援卡）、[0049](0049-agent-memory-store.md)（記憶存檔）、[0050](0050-turn-delivery-status-card.md)（狀態卡與送出順序）。

## 背景

`AgentLoop._turn_body`（762–943 行）是一個 180 行的函式：組提示、叫模型、解析、完成宣稱閘門、執行工具、連續失敗、步數用完，
中間有十幾個提早 `return`，每個出口自己送訊息、自己寫記憶。現在它是對的（測試守著），但接下來要接的東西都需要在**同一批位置**插手：

- 追蹤（每一輪一個 turn id、每階段一行）：出事時回頭看 AI 每一步做了什麼——現在只有 `[AGENT]` log，沒有檔、沒有 turn id；
- 狀態卡與送出順序（[0050](0050-turn-delivery-status-card.md)）：要知道「現在在叫模型／在跑哪個工具／從哪個出口結束」；
- 之後的插話、中斷、子 agent：要有「這一段對話現在正在跑的那一輪」可以找、可以塞東西、可以叫它停。

把這些各自塞進 `_turn_body` 的十幾個出口，每加一個功能就要改十幾個地方，很容易漏掉一個出口。所以先把「一輪」本身變成一個有名字的東西
（`TurnContext`）、把步驟拆開、在固定的位置開掛點，**不改任何一個出口送什麼、記憶記什麼**。

## 決定

| # | 題目 | 決定 |
|---|---|---|
| 1 | 一輪是什麼 | `TurnContext`：turn id、對話鍵、父輪 id、深度、限制（步數／token／秒）、取消旗標、收件匣、追蹤、送出匣。一輪一個，輪結束就丟 |
| 2 | 誰開、誰收 | `run_turn`／`wake_turn` 拿到對話鎖**之後**開（`_open_turn`），`finally` 收（`_close_turn`）。所以一段對話同時最多一個 |
| 3 | 進行中的輪找得到 | app 層一份登記表 `ActiveTurns`：以對話鍵（`memory_key`）查目前那一輪、以 turn id 查任何一輪（含子輪） |
| 4 | 步驟與掛點 | `_turn_body` 拆成幾個方法；掛點 `on_turn_start`、`before_model`、`after_model`、`before_tool`、`after_tool`、`on_turn_end`。本 ADR 要求的是 `before_model`、`after_tool`、`on_turn_end`；另外三個是追蹤與狀態卡要用的（理由見契約 §4） |
| 5 | 出口 | 每個出口在原地照舊送、照舊寫記憶，然後 `ctx.finish(<出口代號>)`；`on_turn_end` 在 `_close_turn` 裡**一定**跑一次（含例外） |
| 6 | 追蹤檔 | `data/agent_trace/<YYYY-MM-DD>.jsonl`，每階段一行 JSON。**參數值永遠不落檔**（只記 `arg_shape`）；預設也不記任何自由文字（使用者的話、回覆、工具結果），`agent.trace_text` 開了才記，工具可宣告「內容不寫」 |
| 7 | 現有 log | `[AGENT]` 的每一行**一字不改**（有測試用 caplog 看）。turn id 只在追蹤檔裡 |
| 8 | 開關 | config 新的 `agent` 區塊：`agent.trace`（預設 `true`）、`agent.trace_text`（預設 `false`）、`agent.trace_days`（預設 30）。拆步驟本身沒有開關——它必須逐字不變，由特徵測試守 |
| 9 | 插話、中斷、子 agent | 這一份只放好位置與欄位（`ctx.inbox`、`ctx.cancel`、`ctx.child()`），**這一批不接任何檢查、不改行為**；細節是之後的 ADR |

## 為什麼不選別的

- **在每個出口各自加追蹤／狀態卡的呼叫**：十幾個出口、三四個功能＝四五十個呼叫點，漏一個就是「卡片一直轉」「追蹤少一行」。改成出口只設代號、收尾集中在一個地方。
- **把 `_turn_body` 改寫成狀態機或換成某個 agent 框架**：前身專案的教訓是好用的行為藏在細節裡（閘門重試不算步、救回的呼叫照常過每一關、做不到的出口……）。
  這次只**搬**程式碼到幾個方法裡，每一段的順序與條件照舊，由特徵測試逐出口比對。
- **turn id 也印進 `[AGENT]` log**：好查，但改了 log 的字（`test_agent_claim_gate.py` 等用 caplog 看）。追蹤檔有 turn id，log 照舊；之後真的需要再單獨提。
- **追蹤檔預設記全文（前身專案的做法）**：前身專案只在一台私人電腦上跑；SYNOX 是給別人裝的發行版，伺服器版還有別人的對話。預設只記結構（哪一步、哪個工具、成功失敗、幾毫秒、多長），
  全文要使用者自己打開 `agent.trace_text`，而且工具可以宣告不寫。參數值不管開不開都不寫（跟現在的 log 規則一樣，`arg_shape`）。
- **登記表放在 `AgentLoop` 上**：頻道 AI（`RoomAgent`）是另一個 `AgentLoop` 物件，之後的「停」要不管哪一個 loop 都找得到，所以放 app 層（`app.extras`），鍵是對話鍵（私訊是正數、頻道是負數，不會撞）。

## 契約

### 1. 新模組 `src/synox/agent/kernel.py`

```python
TURN_USER, TURN_WAKE, TURN_ROOM, TURN_SUB = "user", "wake", "room", "sub"

@dataclass
class TurnLimits:
    steps: int                      # 這一輪最多幾步（＝AgentLoop.max_steps；子輪從父輪切）
    tokens: int = 0                 # 0＝不限（這一批不強制）
    seconds: float = 0.0            # 0＝不限（這一批不強制）

    def slice(self, *, steps: int, tokens: int = 0, seconds: float = 0.0,
              used_steps: int = 0, used_tokens: int = 0, elapsed: float = 0.0) -> "TurnLimits":
        """子輪的限制：每一項取 min(要的, 父輪剩的)；父輪不限的那一項＝要的。剩 0 的那一項＝0（子輪一開始就到上限）。"""

class CancelFlag:
    """之後的中斷用（這一批沒有人呼叫 request）。執行緒安全。"""
    def request(self, reason: str = "", *, force: bool = False) -> None
    @property
    def requested(self) -> bool
    @property
    def forced(self) -> bool
    @property
    def reason(self) -> str
    def link(self, parent: "CancelFlag") -> None      # 子輪：父輪被要求停，子輪也算被要求停

class TurnInbox:
    """之後的插話用（這一批沒有人呼叫 put）。執行緒安全的先進先出。"""
    def put(self, item) -> None
    def take_all(self) -> list
    def __len__(self) -> int

@dataclass
class TurnContext:
    turn_id: str                    # secrets.token_hex(4)：8 個十六進位字
    key: object                     # 對話鍵＝AgentLoop.memory_key(chat_id, user, thread)
    chat_id: int
    user_id: int                    # 這一輪是誰的（user.tg_id；沒有＝0）
    kind: str                       # TURN_USER｜TURN_WAKE｜TURN_ROOM｜TURN_SUB
    limits: TurnLimits
    api: object                     # 這一輪回覆用的 channel（run_turn 收到的 api；狀態卡要用）
    trace: "TurnTrace"              # 關掉＝NullTrace（什麼都不寫）
    outbox: Optional["TurnOutbox"] = None    # ADR 0050；agent.status_card 關＝None
    parent: Optional[str] = None    # 父輪的 turn id
    depth: int = 0                  # 子輪的深度（主輪 0）
    cancel: CancelFlag = field(default_factory=CancelFlag)
    inbox: TurnInbox = field(default_factory=TurnInbox)
    started: float = field(default_factory=time.monotonic)
    exit: str = ""                  # 出口代號（§5）；_close_turn 時還是 "" ＝ EXIT_CRASH
    exit_detail: str = ""           # 出口的細分（例如步數用完是 summary｜fallback｜blocked）
    sent: List[str] = field(default_factory=list)   # 這一輪送出了哪幾種東西（answer／error／note／card…，給追蹤）
    steps_used: int = 0
    retries: int = 0
    tool_calls: int = 0
    usage: dict = field(default_factory=dict)        # 這一輪 adapter 回的 usage 加總

    def finish(self, code: str, detail: str = "") -> None:
        """出口在原地送完、寫完記憶之後呼叫。只記第一次（同一輪呼叫兩次＝程式寫錯，記一行 log、保留第一個）。"""
    def child(self, *, limits: TurnLimits, kind: str = TURN_SUB) -> "TurnContext":
        """子輪（之後的子 agent 用）：新的 turn_id、parent＝self.turn_id、depth＋1、key 跟父輪一樣、
        cancel 連到父輪、同一個 trace 檔（記錄帶 parent）、outbox＝None（子輪不能自己送東西給人）。"""
    @property
    def elapsed(self) -> float

class ActiveTurns:
    """app 層的登記表：app.extras["synox_active_turns"]（turns_of(app) 懶建）。執行緒安全。"""
    def begin(self, ctx: TurnContext) -> None       # 同一個 key 已經有一輪（不該發生：同一把鎖）＝記 WARNING、新的蓋過去
    def end(self, ctx: TurnContext) -> None         # 只拿掉「這一個」（key 現在登記的不是它就不動）
    def get(self, key) -> Optional[TurnContext]     # 這段對話現在正在跑的主輪
    def by_id(self, turn_id: str) -> Optional[TurnContext]   # 主輪或子輪
    def for_chat(self, chat_id: int) -> List[TurnContext]    # chat_id 相同的主輪（網頁的每一段、私訊）
    def snapshot(self) -> List[TurnContext]

def turns_of(app) -> ActiveTurns
```

子輪在 `begin` 時只登記到 `by_id`（不佔 key；key 是父輪的）。

### 2. `AgentLoop` 的改動（全部在 `src/synox/agent/loop.py`）

```python
class AgentLoop:
    def __init__(self, app, adapter, *, max_steps=6, history_turns=6, desk=None, budget=None,
                 llm: Optional[dict] = None, agent: Optional[dict] = None):
        ...
        self.agent: dict = dict(agent or {})     # config 的 agent 區塊；None／{}＝新功能全關（追蹤不寫、記憶不存、沒有狀態卡）
        self.hooks: List[TurnHook] = []           # 依 order 排（§4）

    def add_hook(self, hook: "TurnHook") -> None  # 插入後照 hook.order 排；同名的換掉
```

- `hooks` 是整個 loop 共用的（好幾段對話可能同時各跑一輪），**只在 `__init__` 登記、不要每一輪加**：`TraceHook`（order 10，寫 `ctx.trace`）、
  `StatusCardHook`（order 20，[0050](0050-turn-delivery-status-card.md)）。每個 hook 的狀態一律放在 `ctx` 上（`ctx.trace`、`ctx.card`），hook 物件本身不存某一輪的東西。

- `agent=None` 的預設是**全關**：測試、評測（`evals/replay.py`）、`prompt_chars` 臨時建的 loop 都不會開始寫檔。
  只有 `agent.install`／`set_adapter` 把 `config.agent`（有預設值，見 §7）傳進來。`set_adapter` 換來源時順手更新 `loop.agent`。
- `RoomAgent.__init__` 傳 `agent=base.agent`，但它的狀態卡永遠關（公開頻道）、記憶永遠不存檔（[0049](0049-agent-memory-store.md)）；追蹤照開（kind＝`room`）。

**開與收：**

```python
def run_turn(self, api, chat_id, user, text, images=None, files=None, quote=None) -> None:
    self._ctx.thread = getattr(api, "thread", None)
    try:
        self._wakes.pop(self.memory_key(chat_id, user), None)
        with self._locks[self.memory_key(chat_id, user)]:
            ctx = self._open_turn(api, chat_id, user, TURN_ROOM if <self 是 RoomAgent> else TURN_USER)
            try:
                ...（原本鎖裡面的每一行，照舊；額度用完那一段多一行 ctx.finish(EXIT_BUDGET_BEFORE)）
            finally:
                self._close_turn(ctx)
    finally:
        self._ctx.thread = None
```

`wake_turn` 一樣（kind＝`wake`）。`_open_turn` 把 ctx 放進 `self._ctx.turn`（跟現有的 `self._ctx.thread`、`budget`、`ledger` 同一個 thread-local），
所以 `_turn`、`_image_turn`、`_turn_body`、`_out_of_steps`、`cannot_do` 的**簽名都不用改**，要用的時候 `self._ctx.turn`。

```python
def _open_turn(self, api, chat_id, user, kind) -> TurnContext:
    """建 ctx（turn_id、key、limits=TurnLimits(self.max_steps)、trace、outbox〔ADR 0050〕）、ActiveTurns.begin、放進 self._ctx.turn。
    不送任何訊息、不叫 AI。這裡出錯（例如追蹤資料夾不能寫）＝記 log，換成 NullTrace，照常開輪。"""

def _close_turn(self, ctx) -> None:
    """一定跑（finally）。順序固定：
    1. ctx.exit 還是 ""（例外跳出來）＝ ctx.finish(EXIT_CRASH)；
    2. 每個 hook 的 on_turn_end(ctx)（照 order；各自 try/except，出錯記 log、不影響下一個）；
    3. ctx.outbox 不是 None ＝ flush（ADR 0050 的順序）；
    4. trace 寫 turn.end；
    5. ActiveTurns.end(ctx)；self._ctx.turn = None。
    這裡不吞例外：body 丟出來的例外照舊往外丟（app.tasks 記 log，跟現在一樣）。"""
```

`_turn` 的 `finally: self._budget_note(api, chat_id)` 留在原地（context 預算的提醒照舊在 `_turn` 結束時送；`_close_turn` 在它之後）。

### 3. `_turn_body` 拆成哪幾步（搬程式碼，不改邏輯）

拆完 `_turn_body` 只剩骨架；每一步是一個方法，原本的區域變數收進一個 `TurnState`（dataclass，只在這一輪裡活）：

```python
@dataclass
class TurnState:
    text: str; asked: str; shown: Optional[str]
    skills: list; tools: list; full_tools: list; commands: list
    native: bool; nonce: str; tail: bool; had_images: bool
    wake: bool; files: list; quote: object
    messages: List[Message]; build_prompt: Callable
    guard: bool; promise: bool; max_retries: int; stop_words: tuple
    ledger: list; warned: list
    step: int = 0; retries: int = 0
    last_fail: object = None; fail_count: int = 0

_STOP = object()     # 「這一輪結束了」（出口已經送完、寫完、finish 過）
_RETRY = object()    # 閘門要重試（不算步）

def _turn_body(self, api, chat_id, user, text, **kw) -> None:
    st = self._prepare(api, chat_id, user, text, **kw)          # 771–834 行：組工具、附件、引用、挑工具、soul、看圖描述、messages
    if st is _STOP:                                              #   （看圖模型失敗＝出口 E05）
        return
    self._hooks("on_turn_start", ctx, st)
    while st.step < ctx.limits.steps:                            # ctx.limits.steps == self.max_steps（主輪）
        reply = self._step_model(api, chat_id, user, st)         # 836–859 行：輪中額度、before_model、typing、_chat、錯誤三種、_record、after_model
        if reply is _STOP:
            return
        calls, said, raw = self._parse_reply(st, reply)          # 860–870 行：剝思考段、文字協定、救回洩漏的呼叫
        if not calls:
            out = self._answer(api, chat_id, user, st, said, raw)  # 871–902 行：叫醒沒事、閘門重試／擋下／提醒／放行、來源提醒
            if out is _RETRY:
                continue                                         # 重試不算 max_steps 的步（照舊）
            return
        if self._run_calls(api, chat_id, user, st, calls, said, raw) is _STOP:   # 903–941 行
            return
        st.step += 1
    self._out_of_steps(api, chat_id, user, st.text, st.messages, st.stop_words, st.ledger, st.guard, st.promise)
```

規則（實作者照做）：

1. **每一段的順序、條件、字句、`say` 與 `api.send_message` 的選擇照抄**。原本用 `self.say(...)` 的地方還是 `say`（經呈現層），原本直接 `api.send_message` 的還是直接送。
2. 原本是區域變數的，換成 `st.<名字>`；原本讀 `self.max_steps` 當迴圈上限的，換成 `ctx.limits.steps`（主輪兩者相等）。
   `_out_of_steps` 的字「做了 {self.max_steps} 步」不改。
3. `_ctx.ledger`、`_ctx.receipts`、`_ctx.budget` 照舊（`last_ledger()`、評測、context 預算都靠它們）。
4. 可覆寫的點（`decision`、`say`、`carded_note`、`goal_of`、`soul_block`、`alias_block`、`alias_keep`、`call_tool`、`system_prompt`、
   `out_of_budget`、`_record`、`memory_key`）**名稱與簽名都不改**——`RoomAgent` 靠它們。

### 4. 掛點

```python
class TurnHook:
    """全部方法選填；沒寫的就不叫。hook 只能觀察、或經 ctx 的方法動手（例如之後插話的 hook 往 messages 加一則），
    不能改出口、不能送訊息給人以外的東西（狀態卡例外：它自己管那一則）。任何一個方法丟例外＝記一行 log、這一輪照常。"""
    name: str = ""
    order: int = 100                # 小的先跑：追蹤 10、狀態卡 20、之後的插話 30、中斷 40

    def on_turn_start(self, ctx, info: "StartInfo") -> None: ...
    def before_model(self, ctx, messages: List[Message], purpose: str) -> None: ...   # purpose：step｜summary
    def after_model(self, ctx, info: "ModelInfo") -> None: ...
    def before_tool(self, ctx, call: ToolCall, step: int) -> None: ...
    def after_tool(self, ctx, info: "ToolInfo") -> None: ...
    def on_turn_end(self, ctx) -> None: ...

@dataclass
class StartInfo:  tools: int; tools_all: int; history: int; images: int; files: int; quote: bool; native: bool; chars: int
@dataclass
class ModelInfo:  step: int; retry: int; ms: int; calls: int; chars: int; finish: str; usage: dict; warnings: int
@dataclass
class ToolInfo:   step: int; tool: str; shape: str; outcome: str; ok: bool; carded: bool; ms: int; chars: int;
                  receipts: int; capped: bool; recovered: bool; text: str     # text：給 AI 的結果（只給 hook，追蹤要不要寫看 §6）
```

| 掛點 | 在哪裡叫（原本的行號） | 為什麼要 |
|---|---|---|
| `on_turn_start` | `messages` 組好之後、迴圈之前（823 行之後） | 追蹤的 `turn.start`（工具數、歷史幾則）；狀態卡開卡 |
| `before_model` | 迴圈每一圈：輪中額度檢查（836–840）之後、`typing`（841）之前；`_out_of_steps` 叫總結之前（1000 行，purpose＝summary）。閘門重試回到迴圈頂端也會再叫一次 | **本 ADR 要求**。之後的插話從 `ctx.inbox` 取出、中斷檢查 `ctx.cancel` 都在這裡；追蹤 `model.call`；狀態卡第一次顯示「想一下」 |
| `after_model` | `self._record(user, reply.usage)`（856）之後 | 追蹤 `model.reply`（毫秒、幾個呼叫、usage） |
| `before_tool` | 每個呼叫：`logging.info("… step %d → %s")`（905）之後、`cannot_do` 判斷（906）之前 | 狀態卡要在工具**開始跑之前**換步驟；追蹤 `tool.call` |
| `after_tool` | 每個呼叫：`ledger.append(...)`（911）之後、`if carded`（912）之前 | **本 ADR 要求**。之後的插話／中斷在這裡也檢查一次（同一個回覆裡有好幾個呼叫時）；追蹤 `tool.result` |
| `on_turn_end` | `_close_turn`（每個出口、含例外） | **本 ADR 要求**。追蹤 `turn.end`；狀態卡收卡 |

`ToolInfo.outcome` 由 `_call_tool` 的回傳與 `CaptureApi` 推出來（不改 `call_tool` 的三值回傳，invariant 19）：
`ok`（執行成功）｜`carded`（出了核准卡）｜`fail`（失敗信封或例外）｜`gate4`（第 4 關拒絕）｜`denied`（沒有這個工具或不能用）｜`unlock`（要先解鎖）｜`skill`（skill_read）。
實作：`_call_tool` 在 `self._ctx.outcome` 留下一個字（跟 `_ctx.receipts` 同一種做法），`_run_calls` 讀它；`RoomAgent.call_tool` 的 DM_ONLY 路徑＝`carded`。

**hook 的錯不會讓一輪壞掉**：`self._hooks(name, *args)` 對每個 hook 包 try/except，出錯 `logging.exception("[AGENT] hook %s.%s failed (ignored)")`。

### 5. 現有出口清單（特徵測試的依據）

「通路」：`say`＝`self.say()`（經 `present.deliver`，`RoomAgent` 會先遮密鑰）；`raw`＝直接 `api.send_message`。
「記憶」：`remember(text, X)` 的 X；「—」＝不寫。`text` 是這一輪記進記憶的使用者那一句（有附件、引用、圖時是替身）。
E05～E18 結束時，`_turn` 的 `finally` 另外會送 context 預算的提醒（`_budget_note`，raw，**不進記憶**，只有那一輪真的截過才送）。

| # | 出口代號 | 在哪裡（行號） | 送什麼（照順序） | 記憶 |
|---|---|---|---|---|
| E01 | `budget_before` | `run_turn` 455–458：開輪前額度用完 | raw：`out_of_budget()` 的字（成員＝`budget.EXHAUSTED`；頻道 AI＝`POOL_EXHAUSTED`） | — |
| E02 | `budget_before` | `wake_turn` 498–499：叫醒時額度用完 | 什麼都不送 | —（卡片結果在 `after_card` 已經記了） |
| E03 | `vision_none` | `_image_turn` 534–537：看不到圖、沒有其他附件 | say：`vision.no_vision_text(adapter)` | `remember(vision.placeholder(text, n), 送出的字)` |
| —   | （不是出口） | `_image_turn` 530–533：看不到圖但有附件 | raw：`"🖼️ " + no_vision_text`，然後照常 `_turn` | 照之後的出口 |
| E04 | `vision_no_parts` | `_image_turn` 546–552：圖都沒收到、也沒打字 | raw：`"🖼️ " + 問題`（有問題才送） | — |
| —   | （不是出口） | 546–551：圖沒收到但有打字 | raw：`"🖼️ " + 問題`（有才送），然後照文字 `_turn`（多一句「你看不到圖」） | 照之後的出口 |
| E05 | `vision_failed` | `_turn_body` 803–807：兩段式的看圖模型叫不動 | raw：`"⚠️ 看圖模型沒有回應：…"`（在 `_describe` 裡送） | `remember(text, "（看圖模型沒有回應，這張圖沒有看）")` |
| E06 | `budget_mid` | 836–840：第二步以後（或重試時）額度用完 | raw：`out_of_budget()` 的字 | `remember(text, "（額度用完，沒做完）")` |
| E07 | `fallback_ask` | 846–849：`LLMError` 帶 `choices`（備援 ask） | `offer_fallback`：沒有卡桌或 chat_id < 0 ＝ raw `"⚠️ AI 沒有回應：{e}"`；不能重送（不是第一步、叫醒、附件、引用、圖）＝ raw `"⚠️ AI 沒有回應：{e}\n" + HALFWAY`；可以重送＝按鈕卡（群組另加一句 `IN_DM`） | — |
| E08 | `llm_error` | 850–851：其他 `LLMError` | raw：`"⚠️ AI 沒有回應：{e}"` | — |
| E09 | `adapter_crash` | 852–855：adapter 丟其他例外 | raw：`"⚠️ AI 出錯了：{型別}: {e}"`（另 `logging.exception`） | — |
| E10 | `wake_quiet` | 871–873：叫醒那一輪 AI 回 `〔沒事〕` | 什麼都不送 | — |
| —   | （不是出口） | 876–883：閘門要重試 | 不送；`messages` 加 AI 那句＋修正字句，`retries+1`，不算步 | — |
| E11 | `claim_blocked` | 884–891：重試用完、擋下（REJECT） | say：`claims.blocked_message(reason, said, receipts)`；有來源提醒再 raw `"⚠️ AI 來源的提醒：" + warned[0]` | 時間／管道對不上＝`blocked_message(reason, "", receipts)`；其他＝`claims.memory_note(reason)` |
| E12 | `claim_nudged` | 892–896：重試用完、提醒（NUDGE） | say：`claims.nudged_message(said)`；來源提醒同上 | 送出的字 |
| E13 | `answered` | 897–899：放行 | say：`said.strip() or "（AI 沒有說話）"`；來源提醒同上 | 送出的字 |
| E14 | `cannot_do` | 906–908：AI 呼叫 `system__cannot_do` | say：`"做不到：{遮過的原因 or '（AI 沒有說原因）'}"`（同一個回覆裡排在它後面的呼叫不執行；排在前面的已經執行了） | 送出的字 |
| E15 | `carded` | 912–914：這個呼叫出了核准卡（loop 自己的 `desk.request`，或工具執行中 `needs_confirm`）；頻道 AI 是「要到私訊做」 | 卡已經在 `call_tool` 裡送了（群組另一句 `IN_DM`／`DM_FIRST`；頻道 AI 是 raw `DM_ONLY`）；**AI 在同一個回覆裡說的話（`said`）不送**；排在後面的呼叫不執行 | `remember(text, carded_note(工具名))`（頻道 AI 換成它自己的句子） |
| E16 | `repeat_fail` | 921–925：同一個呼叫連續失敗 3 次 | raw：`REPEAT_STOP` | `remember(text, REPEAT_MEMORY)` |
| E17 | `out_of_steps` | 943 → `_out_of_steps`（991–1020） | 細分 `fallback`（總結關著／叫不動／空白／額度用完）：raw `"（做了 N 步還沒做完，先停在這裡。可以換個說法再試。）"`；`blocked`（總結說做完了但沒證據）：say `head + "）\n" + blocked_message(...)`；`summary`：say `head + "）" + 總結` | `fallback`／`blocked`＝`"（步數用完，沒做完）"`；`summary`＝`"（步數用完，沒做完）" + 總結` |
| E18 | `crash` | 任何沒接住的例外（例如 `call_tool` 裡非工具本身的錯） | 已經送出的不收回；不另外送 | —；例外照舊往外丟（`app.tasks` 記 log） |

**2026-12-04 [0054](0054-agent-loop-a-pack.md)**：E09、E13、E14、E15（與 E05 的非 LLMError）在對應的開關開著時有刻意的改變，另外多一個出口
E21 `forged_input`（使用者原話裡有偽造的分隔符、不叫模型）；開關關掉時上表一字不差。改了什麼見 0054 的對照表。

另外兩條**不在 `_turn` 裡、不是一輪**，本 ADR 不動：`after_card`（只寫記憶、開叫醒輪）、`FallbackDesk.on_button`（重送＝重新 `run_turn`，是新的一輪）。

保留給之後的出口代號（這一批不會出現）：`cancelled`（中斷）、`forced`（強制中斷）、`sub_limit`（子輪用完限制）。

### 6. 追蹤檔

- 位置：`<data>/agent_trace/<YYYY-MM-DD>.jsonl`（`app.config.path("agent_trace")`）；一行一個 JSON 物件、UTF-8、`ensure_ascii=False`、附加寫入。
  模組 `src/synox/agent/trace.py`：`Tracer`（一個 app 一個，`app.extras["synox_tracer"]`，一把鎖）、`TurnTrace`（綁一輪）、`NullTrace`。
- 每一行：`{"v": 1, "ts": "2026-12-04T09:15:02.123", "turn": "3fa9c1d0", "stage": "<階段>", ...欄位}`。`v` 是這種紀錄的格式版本（日誌不在 ADR 0044 的遷移範圍，但留版本讓讀的程式分得出來）。
  子輪的每一行多一個 `"parent": "<父輪 turn id>"`。
- 階段與**一定有**的欄位（`trace.STAGE_FIELDS`，測試照它檢查每一行）：

| stage | 欄位 |
|---|---|
| `turn.start` | `chat`（chat_id）、`key`（`dm`｜`thread`｜`group`｜`room`，不寫段的 id）、`kind`、`depth`、`model`（`adapter.name`）、`native`、`tools`、`tools_all`、`history`（記憶幾則）、`images`、`files`、`quote`、`chars`（這一輪 user 訊息的長度）、`limits`（`{"steps", "tokens", "seconds"}`） |
| `model.call` | `step`、`retry`、`purpose`（`step`｜`summary`）、`messages`（則數） |
| `context.fit` | （[ADR 0058](0058-turn-results-room-and-repeat-calls.md)；context 預算開著才有，排在 `model.call` 後面）`step`、`purpose`、`limit`、`source`（`config`｜`server`）、`reply`、`tools`、`budget`、`fixed`、`room`、`before`、`after`、`dropped_turns`、`omitted_results`、`cut_chars`、`soul_dropped`、`over`——只有數字與代號 |
| `model.reply` | `step`、`ms`、`calls`、`chars`、`finish`、`usage`（`{"input", "output"}`）、`warnings`（則數） |
| `tool.call` | `step`、`tool`、`args`（`arg_shape(call.args)`，例如 `"amount(2), memo(12)"`）、`recovered`（從文字救回來的） |
| `tool.result` | `step`、`tool`、`outcome`（§4；ADR 0058 多 `repeat`＝這一輪成功過的同一個唯讀呼叫，沒有再執行）、`ok`、`carded`、`ms`、`chars`、`receipts`、`capped` |
| `gate.claim` | `step`、`reason`（`claims` 的 reason 代號）、`action`（`retry`｜`block`｜`nudge`）、`retries` |
| `turn.end` | `exit`、`detail`、`ms`、`steps`、`retries`、`tool_calls`、`usage`、`sent`（種類清單） |
| `turn.error` | `where`（`body`｜`hook:<名字>`）、`type`（例外的類別名，**不寫例外的訊息**） |

- **永遠不寫**：工具參數的值、例外訊息、系統提示、soul.md、圖、附件內容、分隔符的 nonce、卡片結果、任何金鑰。
- `agent.trace_text: true` 才多寫三個欄位：`turn.start.prompt`（`text`，即記憶裡那一句，最多 2000 字）、`tool.result.text`（給 AI 的結果，最多 2000 字）、
  `turn.end.reply`（記進記憶的回答，最多 2000 字）。下面兩種**照樣不寫**，換成 `"〔不寫：<N> 字〕"`：
  1. 工具宣告了「內容不寫」：`pack.json` 的 `agent.trace: "omit"`（`agent` 區塊多收這個鍵，`AGENT_KEYS` 加 `trace`，值只收 `"omit"`；
     舊版 SYNOX 裝這種工具會拒——工具要用 `requires.synox` 擋）；SYNOX 自己的節點看 `trace.OMIT_GROUPS`（`unlock`）與有 `fresh_code` 欄位的節點。
  2. 這一輪碰過上面那種工具：那一輪的 `turn.end.reply` 也不寫（AI 可能照抄結果）。
- 保留：每天第一次寫的時候刪掉早於 `agent.trace_days` 天的檔（0＝不刪）。
- 寫不進去（`OSError`）：當天第一次記一行 WARNING，之後安靜；**絕不讓一輪壞掉**。資料夾在 `.gitignore` 的 `data/` 底下（已經是）。
- 讀的工具（這一批只要一個函式，之後的 `/ai_trace` 之類再說）：`trace.turn_events(turn_id, days=2) -> List[dict]`、`trace.day_totals(day) -> dict`（幾輪、幾次工具、幾輪出錯）。讀壞掉的行跳過。

### 7. config

`config.json` 多一個頂層 `agent` 區塊（`SynoxConfig.agent: dict`，`parse_agent()` 驗型別；壞的值＝預設＋doctor 一行警告）：

```json
"agent": {
  "trace": true,             // 本 ADR
  "trace_text": false,       // 本 ADR
  "trace_days": 30,          // 本 ADR
  "persist_memory": true,    // ADR 0049
  "memory_days": 30,         // ADR 0049
  "status_card": false,      // ADR 0050
  "status_card_end": "delete"// ADR 0050
}
```

這是**只加不改**的選填區塊：沒寫＝預設，舊版 SYNOX 讀到不認得的頂層鍵本來就忽略，所以 `config.json` 的 `schema_version` **不升**（ADR 0044 的遷移是為了「舊資料讀錯」，這裡沒有舊資料會讀錯）。
`docs/data-migrations.md` 的盤點表在實作時補一行說明。

### 8. 之後的插話、中斷、子 agent 怎麼掛上來（只定位置，不定細節）

| 功能 | 掛在哪 | 這一批放了什麼 | 細節留給 |
|---|---|---|---|
| 輪中插話 | 收訊端看 `turns_of(app).get(key)`：有一輪在跑 → `ctx.inbox.put(...)`，不開新輪；`before_model`／`after_tool` 的插話 hook 從 `inbox.take_all()` 取出、包進這一輪的分隔符、加進 `messages` | `TurnInbox`、兩個掛點、登記表 | 之後的 ADR（插話的字怎麼包、記憶怎麼記、跟「人話與叫醒不混輪」的關係） |
| 中斷／強制中斷 | `/ai_stop`、狀態卡的停止鍵 → `ctx.cancel.request(...)`；kernel 在 `before_model`、`after_tool` 檢查，到了就走出口 `cancelled`；再按一次＝`force`（不等目前的工具） | `CancelFlag`、出口代號保留 | 之後的 ADR（停在一半的工具、記憶寫什麼、強制中斷怎麼收執行緒） |
| 子 agent | 父輪的某個工具 → `ctx.child(limits=ctx.limits.slice(...))` → 跑一個沒有 outbox 的子輪 → 結果當**資料**（包分隔符）交回父輪 | `child()`、`TurnLimits.slice`、`parent`／`depth`、追蹤帶 `parent` | 之後的 ADR（深度預設 2 上限 3、循序、子輪不能發核准卡、權限只能收窄、預設關） |

## 不做的

- 不改任何出口的字、順序、記憶（§5 整張表）；不改 `call_tool` 的三值回傳；不改 `[AGENT]` log。
- 不做插話、中斷、子 agent 本身；不強制 token／秒數的限制（欄位在、值是 0）。
- 追蹤檔不加密、不給網頁看、不做 `/ai_trace` 指令；不記工具參數的值（開了 `trace_text` 也不記）。
- 不動 `vendor/isdtelekit/`。不碰路由的 `[ROUTE]` log（它印指令全文；「工具內容不進紀錄」對路由 log 的部分另議）。

## 測試怎麼寫

**順序很重要：先寫特徵測試、在還沒重構的 `main` 上跑綠、單獨 commit，再重構。**

1. `tests/test_turn_exits.py`（新）：E01～E18 每個出口一題（E17 三種細分各一題），用 `FakeAdapter` 劇本＋假通道，斷言
   **送出的每一則（chat_id、字、有沒有按鈕、經 `say` 還是 raw）照順序**、以及 `loop.history[key]` 的內容。
   現在沒有直接測到的幾條一定要補：E09（`AI 出錯了`）、E15 的記憶（`carded_note`）、E16 的記憶（`REPEAT_MEMORY`）、E13 空回覆（`（AI 沒有說話）`）、
   E03（`no_vision_text`）、E07 三種分支。`presentation.enabled` 開與關各跑一次（`say` 與 raw 分得出來）。頻道 AI 跑 E01、E15。
2. 既有的 `tests/test_agent*.py`、`test_ai_wake.py`、`test_claims*.py`、`test_llm_router.py`、`test_evals*.py`、`test_vision.py`、`test_context.py`、
   `test_thread_memory.py`、`test_web_new_chat_memory.py` **一個斷言都不改**照樣過；`scripts/eval_assistant.py --split all` 分數不退。
3. `tests/test_turn_kernel.py`（新）：
   - 每一輪 `on_turn_start` 一次、`on_turn_end` 一次（含 E18：body 丟例外時 `on_turn_end` 有跑、`ctx.exit == "crash"`、例外照樣丟出來）；
   - 掛點的次數與順序：兩個工具的一輪＝`before_model ×3`（兩步＋最後回答）、`before_tool`／`after_tool` 各 2；閘門重試多一次 `before_model`；
   - hook 丟例外：這一輪送的字與記憶跟沒有 hook 時一字不差；
   - `ActiveTurns`：輪中 `get(key)` 拿得到、結束後拿不到；兩段網頁對話（不同 thread）同時跑各自一個；
   - `TurnLimits.slice` 的 min 規則；`ctx.child()` 的 parent／depth／cancel 連動（只測物件，不跑子輪）；
   - `agent=None` 的 loop 不建 `agent_trace` 資料夾。
4. `tests/test_agent_trace.py`（新）：每一行都有 `STAGE_FIELDS` 的欄位；**任何一行都找不到工具參數的值**（參數用一個明顯的假值，掃整個檔）；
   預設沒有 `prompt`／`text`／`reply`；`trace_text` 開了有；`agent.trace: "omit"` 的工具開了 `trace_text` 也只寫 `〔不寫：N 字〕`、那一輪的 reply 也不寫；
   寫不進去（資料夾是一個檔）不影響這一輪；`trace_days` 刪舊檔；`turn_events` 找得回一輪。
5. 測試一律 `no_sockets`、不叫真的 AI；追蹤檔寫在 `tmp_path`。

## 關掉時的行為

- **拆步驟沒有開關**：它本身就要逐字不變，由第 1、2 項測試守。
- `agent.trace: false`（或 loop 沒有拿到 `agent` 設定）：`NullTrace`，不建資料夾、不寫任何檔；其他一切照舊。
- `agent.trace_text: false`（預設）：追蹤只有結構與長度。
- 掛點沒有 hook 時就是空迴圈；`ActiveTurns` 永遠在（只在記憶體，不影響輸出）。

## 實作備註（2026-12-04，跟上面的契約不一樣的地方）

- `TurnHook`、`StartInfo`／`ModelInfo`／`ToolInfo` 跟 `TurnContext` 放在同一個 `kernel.py`；`TraceHook` 在 `trace.py`（它要 loop 的 app 判斷「內容不寫」）。
- `StartInfo` 多 `model`（`adapter.name`）、`prompt`（記憶裡那一句，只給 hook；追蹤照 `trace_text` 決定寫不寫）；`ModelInfo` 多 `purpose`（`step`｜`summary`）；
  步數用完的總結那一次也叫 `after_model`。`TurnContext` 多 `recovered`（這一步的呼叫是從文字救回來的，給 `before_tool` 看）。
- `step` 欄位從 1 數（跟 `[AGENT] chat … step N` 的 log 一樣）；`turn.end.steps`＝開始了幾步（不含閘門重試）。`ctx.sent` 的種類：`answer`｜`error`｜`note`｜`card`。
- 例外的出口：`run_turn`／`wake_turn` 在 `finally` 之前多一個 `except BaseException`（寫 `turn.error` where＝`body`，**照樣往外丟**）。
- 讀的函式要知道資料夾：`turn_events(app 或資料夾, turn_id, days=2)`、`day_totals(app 或資料夾, day)`；`day_totals` 的「出錯」＝出口是
  `crash`／`adapter_crash`／`llm_error`／`fallback_ask`／`vision_failed`，或有 `turn.error` 那一行。
- pack.json 的 `agent.trace` 只在有寫的時候才出現在整理過的 `agent` 裡（沒寫的工具，`manifest.agent` 跟以前一模一樣）。
- config 的 `agent` 區塊這一批只收本 ADR 的三個鍵（0049、0050 的鍵由那兩個任務加）；不認得的鍵忽略、不警告。
- 評測（`evals/replay.py`）經 `app.build`→`agent.install` 建 loop，所以它的設定明寫 `"agent": {"trace": false}`（評測不寫檔）。
- **待決**：`TurnLimits.slice` 照 §1 寫「剩 0 的那一項＝0」，但 `tokens`／`seconds` 的 0 也是「不限」——父輪的 token／秒數用完時，子輪會變成不限。這一批不強制這兩項所以沒有影響；接子 agent（之後的 ADR）時要改成別的表示法（例如 -1＝已用完，或用完就把 steps 也設 0）。
