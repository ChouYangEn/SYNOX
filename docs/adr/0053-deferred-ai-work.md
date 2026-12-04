# ADR 0053：AI 不可用時的延後工作——錯誤先分類、只在一層重試、排起來等 AI 恢復再重跑

- 日期：2026-12-04
- 狀態：已實作（分支 `feat/ai-deferred-retry`；待決題照建議；跟契約不一樣的地方見文末「實作備註」）。
  契約定稿時的分支：`docs/agent-new-capabilities-adr`（只有文件）
- 基準：分支 `main`，commit `eea4589`（**已查證**，只讀：`src/synox/llm/claude_code.py`、`base.py`、`kinds.py`、`router.py`、`easy_llm.py`（`error_from`）、
  `src/synox/agent/loop.py`（`_turn_body` 845–855 行、`offer_fallback`、`_describe`、`_out_of_steps`）、`fallback_card.py`、`src/synox/runtime/mother.py`（`chat`、`supervise`）、
  `src/synox/runtime/loop.py`（`register` 的 `next_hint`）、`src/synox/health/failure.py`（`CODES`）、`src/synox/datastore/`）。
- 來源：維護者的私有文件（業界做法調查與把關紀錄）；前身專案的行為只當規格參考。
- 相關：[0046](0046-llm-source-tree-and-waterfall.md)（錯誤種類、備援 waterfall 與「先問我」卡）、[0048](0048-turn-kernel.md)（`TurnContext`、出口清單）、
  [0049](0049-agent-memory-store.md)（保管箱存檔的做法）、[0044](0044-data-versions-and-migrations.md)（資料版本與遷移）、[0051](0051-steering-and-stop.md)（每段對話的佇列）、
  [0001](0001-runtime-loop-heartbeat-mother-session.md)（runtime 任務、常駐助理）。

## 背景

AI 叫不動時（訂閱的 5 小時額度用完、限流、服務過載、網路斷），現在的做法（`loop.py` 845–855 行）：

- 備援是「先問我」（`llm.waterfall.mode=ask`）＝出按鈕卡，第一步就失敗的那句可以「改用 X 重送」（E07）；
- 其他＝送一句「⚠️ AI 沒有回應：…」，**這一輪整個丟掉**（E08）。使用者要自己記得、等一陣子、再打一次。

另外兩個基礎問題（把關紀錄已查證）：

1. **`ClaudeCodeAdapter` 的錯誤沒有種類**：每一種失敗都是「Claude Code 回了錯誤：…是不是還沒登入？」，`LLMError` 沒帶 `kind`；逾時也只是一句話。額度用完、限流、真的沒登入分不出來。
2. **重試疊在好幾層**：`claude -p` 自己預設重試 10 次（`CLAUDE_CODE_MAX_RETRIES`），SYNOX 180 秒就逾時——限流在 SYNOX 這邊會變成「超過 180 秒沒回」，
   而不是「限流」。業界的規則是**只在一層重試**（五層各重試 3 次＝失敗時 243 倍的請求）。

還有一個分類的陷阱：**不能「400＝永久錯誤」**——Claude API 上使用者**自己設的**組織／workspace 花費上限回的是 400，不是 429；照「400＝請求寫錯」處理，「額度用完」會被說成「請求有誤」、也不會排隊。

## 決定

| # | 題目 | 決定 |
|---|---|---|
| 1 | 開關 | `agent.deferred`（**建議預設 `true`**，見待決定）。關＝每一句字、每一個出口跟現在一樣；Claude Code 的內建重試照它自己的預設 |
| 2 | 先分類 | `ClaudeCodeAdapter` 的 `LLMError` 帶 `kind` 與 `retry_after`；**逾時是一種錯誤（`timeout`）**；`LLMError` 多一個 `retry_after` 欄位；`easy_llm.error_from` 把 `retry_after` 帶上。**給人看的字不變** |
| 3 | 只在一層重試 | 「馬上再試」只在 adapter 裡面（Claude Code 的內建重試，開關開著時調成 **2 次**；HTTP 來源照它們現在的行為）；「晚點整輪重跑」只在 SYNOX 的延後佇列；loop 本身永遠不馬上重試（現在也不） |
| 4 | 哪些能排 | 只有**暫時性**的：限流、過載、逾時、伺服器出錯、連不上、額度用完（等重置）；`bad_request` 只有內文看得出是花費上限才算額度用完。金鑰錯、沒權限、對話太長、找不到模型、加密核對失敗、不認得的錯誤＝**不排**，照現在說 |
| 5 | 同一個入口 | 四個叫 AI 的地方（一輪裡的每一步與總結、看圖模型、常駐助理的聊天、常駐助理的巡邏）都經 `aicall.call()`：分類、記「AI 現在能不能用」。只有**一輪**會排進佇列 |
| 6 | 什麼樣的輪排什麼 | **還沒執行任何工具**的純文字輪＝`auto`（恢復後自動重跑一次）；做到一半的＝`ask`（恢復後送「要接著做嗎」卡）；帶圖／附件／引用的＝`notify`（恢復後通知重傳）。叫醒輪、子輪、頻道 AI 不排 |
| 7 | 存檔 | `data/agent_deferred/<人的 id>.json.enc`（保管箱、那個人自己的金鑰，跟 0049 同一種放法）＋一份不含任何字的索引；`schema_version`、讀時遷移、原子寫入、24 小時期限。沒有保管箱＝只在記憶體 |
| 8 | 恢復怎麼知道 | runtime 任務 `agent_deferred`：有 `retry_after` 就排在那個時間（加一點抖動）；沒有就退避（2、5、15、30、60 分鐘…）。到時先用 `adapter.probe()` 便宜地試一次，成功才放，**一次放一件**。**接得通但回空白＝恢復**（會先思考的模型；2026-12-04 起用 `health_probe()`）。**探測壞了也不清空**：要修的錯暫停、看不懂的先退避（見文末「探測不丟資料」） |
| 9 | 放出來 | `auto`：先送一則不響的「🔁 AI 恢復了，重跑你 HH:MM 那句」，再照常跑那一輪；`ask`：卡片；排太久（`deferred_ask_after_min`，預設 60 分鐘）的 `auto` 也改成先問；同一段對話之後有成功的新一輪＝舊的改成先問 |
| 10 | 只自動一次 | 自動重跑那一輪又失敗＝不再自動，改送「還是失敗，要再試嗎」卡 |
| 11 | 跟備援的先後 | Claude Code 內建重試 →（有設的話）備援 waterfall：`auto` 換得成就沒有錯誤、不排；`ask` 出原本的卡，**卡上多一顆「⏰ 恢復後自動重跑」** → 延後佇列 |
| 12 | 看得到、能取消 | 排進去的當下回一行說明；`/ai_retry_list` 列出這個人排著的、每件一顆〔取消〕＋〔全部取消〕 |
| 13 | 給工具（pack）的欄位 | 保留失敗類別碼 `ai_unavailable` 與 `AiHealth.snapshot()` 的格式，**這一批不實作** |

## 為什麼不選別的

- **把 Claude Code 的內建重試關成 0、由 SYNOX 佇列當唯一的重試層**：一次偶發的 529 就會變成「排起來、幾分鐘後重跑」，對使用者比原地等兩秒糟。
  調成 2 次：Claude Code 自己的退避加起來在十幾秒內，遠小於 180 秒逾時，所以不會再出現「限流被說成逾時」；「整輪重跑」仍然只有佇列一層。
- **保留預設 10 次、改用 `--output-format stream-json` 看 `system/api_retry` 事件**：能精準分類，但要改整段輸出解析，還要把逾時改成「多久沒有任何事件」，而且訂閱額度用完時的實際事件內容【待實測】。
  這一批先用現在的 JSON 輸出分類（§1），stream-json 留著當改進題（見不做的）。
- **loop 裡馬上重試（例如 3 秒後再叫一次）**：跟 adapter 的內建重試疊成兩層；額度用完、花費上限的錯誤會一直失敗到重置，短間隔重試只是燒錢。
- **整輪從頭重跑（包含已經成功的寫入）**：會重複記帳、重複發通知、重複花錢。只有「還沒執行任何工具」的輪是整句重跑；做到一半的一律先問，接著做時把做過的當成已知事實（不重做）。
- **把錯誤訊息原文存進佇列**：可能有路徑、帳號資訊。只存種類與等多久；給人看的字在送出的當下已經送了。
- **靠比對錯誤文字當主要分類**：會變；所以順序是「有結構化的欄位先看 → 再看文字」，文字只當最後的備案，對不上就是 `unknown`（不排，安全的那一邊）。
- **AI 已知不能用時，新的話直接排、不叫 AI**：省一次呼叫，但萬一額度提早恢復就白等。新的話照常叫（失敗很便宜），失敗才排。
- **常駐助理的聊天也排**：網頁上那是即時的一問一答，排到幾小時後回答沒有意義；照現在把錯誤丟回網頁。巡邏本來就有 runtime 的退避，AI 已知不能用時跳過那次巡邏、不算失敗。
- **佇列存明文（沒有保管箱時）**：佇列裡是使用者的原話；跟 0049 一樣，沒有保管箱就只放記憶體（重開就沒了＝今天的行為），不寫明文。

## 契約

### 1. 分類（LLM 層，invariant 2：不認識 agent）

```python
# src/synox/llm/base.py
class LLMError(Exception):
    kind: str = ""
    retry_after: Optional[float] = None        # 新：伺服器或訊息說「多久之後再試」（秒）；不知道＝None

    def __init__(self, *args, kind: str = "", retry_after: Optional[float] = None): ...
```

```python
# src/synox/llm/claude_code.py
def classify(returncode: int, data: dict, stderr: str) -> Tuple[str, Optional[float]]:
    """claude -p 的失敗 → (kind, retry_after)。照順序，第一個對上的算：
    1. data 裡結構化的狀態碼（例如 api_error_status 之類的欄位【待實測：訂閱額度用完、限流、過載、沒登入四種的實際 JSON】）→ kinds.http_kind(status, result)
    2. 文字（data["result"]、stderr 的最後 400 字，小寫比對）：
       - 沒登入／金鑰（"/login"、"not logged in"、"invalid api key"、"authentication"）→ auth_invalid
       - 額度（"usage limit"、"limit reached"、"session limit"、"weekly limit"、"credit balance"、"billing"）→ quota_exhausted；
         有「resets <時間>」就算到那個時間還有幾秒（本機時區；明天的時間就加一天；解析不了＝None）【待實測字樣】
       - 限流（"rate limit"、"429"）→ rate_limited；過載（"overloaded"、"529"）→ overloaded
       - 伺服器（"internal server error"、"api error: 5"）→ server_error
    3. 其他 → unknown"""
```

- `chat()` 的三個 `raise` 改成帶種類，**字一個都不改**：
  - 逾時：`LLMError(f"Claude Code 超過 {int(self.timeout)} 秒沒回。", kind="timeout")`
  - `OSError`：`LLMError(f"叫不起 claude：{e}", kind="unknown")`；找不到 claude（`NOT_FOUND`）：`kind="unknown"`
  - 回了錯誤：`kind, wait = classify(...)`；`LLMError(<原本那句>, kind=kind, retry_after=wait)`
- 內建重試（§3）：`ClaudeCodeAdapter.internal_retries: Optional[int] = None`。`None`＝不傳 `env`（**跟現在一模一樣**）；有值＝`env=dict(os.environ, CLAUDE_CODE_MAX_RETRIES=str(n))`。
  `agent.set_adapter` 在 `agent.deferred` 開時設成 `agent.deferred_claude_retries`（預設 2）；`RouterAdapter` 的成員一起設（`members[*].inner` 是 `ClaudeCodeAdapter` 的）。
- `easy_llm.error_from`：建 `LLMError` 時多帶 `retry_after=wait`；沒有 `kind` 但有狀態碼時 `kind=kinds.http_kind(status, body)`（字照舊用 `http_error`）。
- `kinds.py`：`_QUOTA` 多收花費上限的字樣（`"spend limit"`、`"spending limit"`、`"usage limit"`、`"budget"`）【待實測：各 API 的實際內文】——`http_kind` 本來就是「4xx＋額度字樣＝`quota_exhausted`」，
  所以 400＋花費上限會分到額度用完。新增常數 `RETRYABLE`、`NEVER`（§4）。
- `RouterAdapter` 的 `WaterfallExhausted`：`retry_after` 取每個成員錯誤裡最小的那個（都沒有＝None）。

### 2. 同一個入口 `src/synox/agent/aicall.py`

```python
STEP, SUMMARY, VISION, MOTHER_CHAT, PATROL, PROBE = "step", "summary", "vision", "mother_chat", "patrol", "probe"

class AiHealth:
    """這個 app 的主要 AI 來源現在能不能用（app.extras["synox_ai_health"]，懶建）。只在記憶體。執行緒安全。"""
    def ok(self, purpose: str) -> None                       # 成功：state=ok、清掉 down
    def failed(self, error: Exception, purpose: str) -> None # 可排的種類才把 state 設成 down、記 kind 與 until（now＋retry_after，沒有＝None）
    def is_down(self) -> bool
    def until(self) -> Optional[float]
    def snapshot(self) -> dict                               # {"v": 1, "state": "ok"|"down"|"unknown", "kind": str, "until": float|None, "since": float|None}（保留給之後的 runtime API）
    def reset(self) -> None                                  # 換了 AI 來源（set_adapter）

def call(app, purpose: str, fn: Callable[[], T]) -> T:
    """叫 AI 的唯一入口：fn() 成功＝health.ok；丟 LLMError＝normalize 之後 health.failed、原樣往外丟（訊息、種類都不改）。
    其他例外照樣往外丟、不記。VISION 的成敗不動 health（看圖模型是另一個來源）。agent.deferred 關＝只呼叫 fn()，什麼都不記。"""

def retryable(error: Exception) -> Tuple[bool, Optional[float]]:
    """(能不能排, 等幾秒)。§4 的表。"""
```

四個呼叫點（每一個都只是把原本的 `adapter.chat(...)` 包進 `aicall.call(app, <purpose>, lambda: …)`，其他不動）：

| 呼叫點 | purpose | 失敗之後 |
|---|---|---|
| `AgentLoop._send`（每一步、自動接續、步數用完的總結） | `step`／`summary` | 一輪：§5 決定排不排 |
| `AgentLoop._describe` → `vision.describe` | `vision` | 照現在 E05（不排；不動 health） |
| `MotherSession.chat`（網頁「常駐助理」） | `mother_chat` | 照現在把錯誤丟回網頁（不排） |
| `MotherSession.supervise`（巡邏） | `patrol` | 照現在丟給 runtime（退避）。**開關開時**：`health.is_down()` 而且 `until` 還沒到＝這次巡邏直接跳過（回空的 `Verdict()`、不叫 AI、不算失敗） |

`adapter.probe()`（§6 的探測）也經 `call(app, PROBE, …)`。

### 3. 重試只在一層（整理）

| 層 | 誰 | 做什麼 | 開關開時 |
|---|---|---|---|
| adapter 內 | Claude Code 的內建重試 | 幾秒內的偶發錯誤原地再試 | `CLAUDE_CODE_MAX_RETRIES=2`（現在預設 10） |
| adapter 內 | HTTP 來源（`easy_llm`、`local`） | 照它們現在的行為 | 不變 |
| 換來源 | 備援 waterfall（使用者自己設的） | `auto` 立刻換下一個；`ask` 出卡 | 不變；`ask` 卡多一顆鍵（§8） |
| loop | — | **不重試**（現在也不） | 不變 |
| 整輪 | 延後佇列（本 ADR） | 等恢復、整句重跑一次或問要不要接著做 | 唯一會「晚點再跑」的一層 |

### 4. 能不能排（`aicall.retryable`）

| 種類 | 能不能排 | 等多久 |
|---|---|---|
| `rate_limited`、`overloaded`、`server_error`、`connection`、`timeout` | 能 | `retry_after`；沒有＝退避 |
| `quota_exhausted` | 能 | `retry_after`（訂閱的「resets …」、API 的重置時間）；沒有＝退避（不短間隔打） |
| `bad_request` | 只有訊息裡有 `_QUOTA` 字樣（花費上限）才能，當 `quota_exhausted` | 同上 |
| `auth_invalid`、`permission`、`trust`、`link_changed`、`context_too_long`、`model_not_found`、`tools_unsupported`、`bad_response`、`unknown`、`aborted`（0051） | **不能** | — |

金鑰被停用（`kinds.KEY_DISABLED`）不管種類寫什麼都不能排。

### 5. 一輪失敗時（`_step_model` 的 `except LLMError`，接在 0048 拆出來的位置）

```python
except LLMError as e:
    if getattr(e, "choices", None) is not None:                 # E07 備援卡：照舊（開關開時卡上多一顆鍵，§8）
        ...
    job = deferred.consider(self, ctx, st, e) if self.agent.get("deferred") else None
    if job is None:
        self._emit(api, chat_id, ERROR, f"⚠️ AI 沒有回應：{e}")   # E08 照舊
        ctx.finish(EXIT_LLM_ERROR)
    else:
        self._emit(api, chat_id, ERROR, f"⚠️ AI 沒有回應：{e}" + deferred.notice(job))   # 原本那句＋一行說明
        ctx.finish(EXIT_LLM_ERROR, "deferred")
    return _STOP
```

`deferred.consider(loop, ctx, st, error) -> Optional[Job]`：

- 不排（回 `None`）：`retryable` 說不能；`ctx.kind != TURN_USER`（叫醒輪、子輪、頻道輪）；`RoomAgent`；`loop.memory_key` 是頻道（負號）；這一輪本身就是佇列放出來的重跑（`self._ctx.rerun` 有值——改走 §7 的「還是失敗」）；這個人排著的已經 `deferred_max_jobs` 件。
- `mode`：
  - `auto`：`ctx.tool_calls == 0`（這一輪還沒執行任何工具，含唯讀的）而且沒有圖、附件、引用；
  - `ask`：執行過工具（不管成功失敗）——存下成功的那幾筆證據（工具名、effect、結果前 200 字；**不存參數**）；
  - `notify`：有圖、附件或引用（圖與附件的內容只在記憶體，存不了）。
- `notice(job)`：
  - `auto`：「\n⏰ 這句先排著，AI 恢復後自動重跑一次（{等多久}；/ai_retry_list 可以看或取消）。」
  - `ask`：「\n⏰ 這句做到一半，AI 恢復後會問你要不要接著做（/ai_retry_list 可以看或取消）。」
  - `notify`：「\n⏰ 這句有附件，沒辦法自動重跑；AI 恢復後會通知你重傳。」
  - `{等多久}`：`kinds.wait_text(retry_after)` 有值＝「約 N 分鐘後」；沒有＝「等它恢復」。
- 記憶照 E08 不寫（跟現在一樣）。

### 6. 存檔 `src/synox/agent/deferred.py`

```python
FOLDER = "agent_deferred"
DEFERRED = Chain("agent_deferred", current=1, title="AI 延後工作 agent_deferred")

@dataclass
class Job:
    id: str                 # "d" + secrets.token_hex(4)
    person: int
    key: str                # 0049 的 key_name（dm｜thread:<段>｜chat:<id>）
    chat_id: int
    channel: str            # telegram｜discord｜web｜console
    bot: str                # 收訊的 bot 名字（policy.current_bot() 的 name；放出來時用同一個 bot 的範圍）
    text: str               # 記進記憶的那句（0048 的 text）；notify 是替身字（不含附件內容）
    mode: str               # auto｜ask｜notify
    kind: str               # 失敗的種類
    created: float          # 使用者說那句的時間（給「你 HH:MM 那句」）
    due: float              # 下一次探測的時間
    tries: int = 0          # 探測失敗幾次（退避用）
    state: str = "waiting"  # waiting｜asked｜running
    done: List[dict] = field(default_factory=list)   # ask：[{"tool", "effect", "result"}]（result ≤ 200 字）
    expires: float = 0.0    # created + deferred_hours

class DeferredStore:
    def __init__(self, data_dir: str, vault, *, clock=time.time): ...
    @property
    def enabled(self) -> bool                       # 有保管箱＝存檔；沒有＝只在記憶體（重開就沒了）
    def add(self, job: Job) -> None
    def jobs(self, person: Optional[int] = None) -> List[Job]
    def update(self, job: Job) -> None
    def remove(self, job_id: str) -> Optional[Job]
    def next_due(self) -> Optional[float]           # 給 runtime 的 next_hint；只讀索引
```

檔案（保管箱解開之後；v1）：

```json
{"schema_version": 1, "person": 42,
 "jobs": [{"id": "d3fa9c1d0", "key": "dm", "chat_id": 42, "channel": "telegram", "bot": "default",
           "text": "……", "mode": "auto", "kind": "quota_exhausted", "created": 1764838502.1, "due": 1764849302.1,
           "tries": 0, "state": "waiting", "done": [], "expires": 1764924902.1}]}
```

索引 `data/agent_deferred/index.json`（**明文、沒有任何字**，`jsonstore` 原子寫入）：`{"schema_version": 1, "people": {"42": {"due": 1764849302.1, "count": 1}}}`。

- 寫：每次改動當場寫那個人的檔＋索引（原子寫入；保管箱每次存檔要跑 scrypt——佇列很少變動，而且都在背景執行緒）。
- 讀：啟動時只讀索引；放出來時才解那個人的檔。`person` 跟檔名對不上、解不開、形狀不對＝改名 `.corrupt-<時間>`、從空的開始、WARNING 一行（0049 同一套）。
- 版本：讀的時候 `upgrade_file(path, DEFERRED, VaultCodec(那個人的保管箱))`（有備份、有鎖、太新＝不讀不寫）；索引用 `upgrade_file(index, DEFERRED_INDEX, JsonCodec)`。
  `docs/data-migrations.md` 盤點表實作時加兩行（檔與索引）。不進 `DATA_FILES`（同 0049：每個人的金鑰）。
- 期限：`expires` 到了（預設 24 小時）＝拿掉，並送一則不響的「⌛ 你 HH:MM 那句排了 N 小時還沒等到 AI 恢復，先收掉了（要做請再說一次）。」
- 沒有保管箱：`DeferredStore` 只放記憶體，doctor 一行「AI 延後工作不會存檔（保管箱打不開），重開會忘」。

### 7. 恢復與放出來（runtime 任務）

```python
# install 時（agent.deferred 開、runtime 有裝）
runtime.of(app).loop.register("agent_deferred", "AI 恢復後重跑", fn=releaser.tick, interval=300, timeout=120,
                              next_hint=lambda now: store.next_due())
```

`Releaser.tick()`（很快就回；真的跑一輪丟到 `app.tasks`）：

1. 拿掉過期的（§6）。
2. 有一件正在放（`self.inflight`，超過 45 分鐘當作卡住、清掉）＝這次什麼都不做。
3. 挑全部人裡 `due` 最早、已經到時間的那一件；沒有＝回。
4. `health.is_down()` 而且 `until` 還沒到＝把那件的 `due` 改成 `until`＋抖動，回。
5. 探測：`aicall.call(app, PROBE, loop.adapter.probe)`（`probe()` 回字串＝失敗）。2026-12-04 起改用 `adapter.health_probe()`（沒有就 `probe()`）：
   接得通但回空白算成功（見文末「2026-12-04：接得通但回空白＝恢復」）。
   - 失敗而且可排＝`tries += 1`、`due = now + backoff(tries)`（2、5、15、30、60、60…分鐘，±20% 抖動；有 `retry_after` 用它），回；
   - ~~失敗而且**不可排**（例如金鑰壞了）＝這個來源的全部排著的改成 `notify`、送「⚠️ AI 來源出錯了…修好之後請再說一次。」、清掉，回。~~
     **2026-12 改掉**：不可排＝分成「要修」（暫停、全部留著、每人通知一次、每小時再探）與「看不懂」（先退避，連續 3 次才暫停），**絕不清空**。見文末「探測不丟資料」。
6. 成功＝放這一件（`inflight = job.id`、`state = "running"`）：

| mode／情況 | 做什麼 |
|---|---|
| `auto`，排了不到 `deferred_ask_after_min` 分鐘，同一段對話之後沒有成功的新一輪 | 不響地送「🔁 AI 恢復了，重跑你 HH:MM 那句：「<前 24 字>」」，然後 `app.tasks.run(policy.run_as(bot, loop.run_turn, api, chat_id, user, job.text, lane=LANE_RERUN))`，`self._ctx.rerun = job.id` |
| `auto` 但排太久，或之後已經有成功的新一輪 | 改送 `ask` 卡（字是「排了 N 小時」或「之後你又說了別的」） |
| `ask` | 卡：「🔁 AI 恢復了。你 HH:MM 說的「<前 24 字>」做到一半（已經做了：<功能名稱> ✓…），要接著做嗎？\n（{分鐘} 分鐘內有效）」〔▶ 接著做〕〔❌ 不用了〕 |
| `notify` | 不響地送「🔁 AI 恢復了。你 HH:MM 傳的「<前 24 字>」有附件，請再傳一次。」，拿掉 |

- 放一件之後把那件拿掉（`auto` 在那一輪結束時、卡在送出時）；下一次 tick 才放下一件——**一次放一件**；成功後 `next_hint` 回 `now`，所以排很多件時是一件接一件、每件之間有一次探測的間隔。
- 卡（`ask`、「還是失敗」）跟核准卡同一套：按鈕綁在 `agent.ai_retry_list`、`Cards`（`approve.Cards`）存 payload、有主人、有期限（`timing.confirm_ttl`）、別人按＝`NOT_YOURS`、過期＝`EXPIRED`。
  〔▶ 接著做〕＝`run_turn(api, chat_id, user, job.text, lane=LANE_RERUN, resume=Resume(shown=CONTINUE.format(...), seed=<job.done 轉回 Evidence>))`：
  - `CONTINUE`：「（接著做剛才因為 AI 不能用而中斷的事。原本的要求：「{text}」。已經做過、**不要重做**的：{每一筆 工具名＋結果前 200 字，包在這一輪的分隔符裡}。）」
  - `_turn_body` 的 `shown`、`seed` 本來就有（看圖與叫醒在用）；`run_turn` 多一個只限關鍵字的 `resume=None`，傳進去就是這兩個值。記憶照常記 `job.text` → 答案。
- **自動重跑又失敗**（`self._ctx.rerun` 有值的那一輪進了 §5）：不再排、不送 E08 那一句，改送卡「⚠️ 重跑你 HH:MM 那句還是失敗了：{e}\n要再試一次嗎？」〔🔁 再試〕〔❌ 不用了〕；〔🔁 再試〕＝照常跑一輪（不經佇列）。
- **送到哪裡**（`deferred.reply_api(app, job)`）：`telegram`＝`app.home`；`discord`＝`app.extras["discord_entries"][job.bot].channel`；`web`＝`WebChannel(<ChatStore>, person, thread, home=app.home)`
  【實作時查證：網頁的 `ChatStore` 怎麼從 app 拿到；沒有就由 `web/server.py` 登記到 `app.extras`】；`console`＝不排（終端機沒有之後再送的地方，`consider` 直接回 `None`）。
  找不到（bot 被拿掉了）＝拿掉那件、記 log。
- **同一段對話之後有成功的一輪**：一輪走到 E11～E15、E17（有回答或出卡）時，`deferred.touch(person, key)` 把那段對話排著的 `auto` 改成 `ask`（舊的情境可能不對了）。

### 8. 跟備援（0046）的關係

- `waterfall.mode=auto`：router 換得成就沒有錯誤到 SYNOX，不會排；全部來源都失敗（`WaterfallExhausted`）＝照 §5（種類用 router 給的）。
- `waterfall.mode=ask`：照舊出卡（E07）。**開關開、而且這一輪可以整句重送**（`offer_fallback` 的 `fresh` 條件）時，卡上在「改用 X 重送」下面多一顆〔⏰ 恢復後自動重跑〕
  （`agent_fb:later:<token>`）：按了＝建一件 `auto`、回「⏰ 好，AI 恢復後自動重跑這句（/ai_retry_list 可以取消）。」。不按、卡過期＝什麼都不排（照舊）。
  關著時卡一字不變。

### 9. 看得到、能取消：`/ai_retry_list`

```python
g.leaf("ai_retry_list", cmd_retry_list, "排著等 AI 恢復的事（可以取消）", effect=WRITE, ai=False)   # agent.deferred 開才登記
registry.bind_callback("agent_rt:", "agent.ai_retry_list", on_retry_button)
```

- 列出**這個人**排著的（全部對話）：`#1 10:02「幫我把這週的…」 等 AI 恢復（約 40 分鐘後再看一次）`；`ask` 的寫「等你決定」。沒有＝「現在沒有排著的。」
- 每件一顆〔❌ 取消 #1〕，最後一顆〔全部取消〕；callback `agent_rt:no:<job id>`、`agent_rt:all`。只有主人按得動（`NOT_YOURS`）；已經放出去或過期的＝「這件已經不在了。」
- `ai=False`：AI 不能看也不能取消自己的佇列。
- 卡上的鍵（`ask` 卡、「還是失敗」卡）也綁在這個節點（`agent_rt:go:<token>`、`agent_rt:skip:<token>`、`agent_rt:again:<token>`）。

### 10. 保留給工具（pack）的欄位（不實作）

- 失敗類別碼 `ai_unavailable`（`health/failure.py` 的 `CODES` **之後**加：scope `environment`、可重試、不算門檻）：工具自己叫 AI 失敗時回報用，讓 SYNOX 之後可以把那個工具呼叫也排進延後佇列。
  這一批不加進 `CODES`（加了就是對外合約），只在這裡保留名字。
- `AiHealth.snapshot()` 的格式（§2）保留給之後的 runtime API（例如 `GET /api/ai/state`）與工具的環境變數；這一批只在記憶體、沒有任何對外的出口。

### 11. config

`agent` 區塊多五個鍵（只加不改，`schema_version` 不升）：

```json
"agent": {
  "deferred": true,                 // 本 ADR（建議值；見待決定）
  "deferred_hours": 24,             // 排多久還沒放出來就收掉（1..168）
  "deferred_ask_after_min": 60,     // auto 排超過這麼久，放出來時改成先問（0＝永遠先問）
  "deferred_max_jobs": 20,          // 一個人最多排幾件（1..100）
  "deferred_claude_retries": 2      // 開關開時給 claude -p 的 CLAUDE_CODE_MAX_RETRIES（0..10）
}
```

## 不做的

- 不改 `claude -p` 的輸出格式（stream-json 與 `system/api_retry` 事件之後另議；要先實測訂閱額度用完時的事件）。
- 不做寫入型工具的 idempotency key（「做到一半」一律先問、接著做時把做過的放進 context，靠的是不重做，而不是工具端去重）。
- 不排叫醒輪、子輪、頻道 AI、常駐助理的聊天；不排帶圖或附件的內容（只通知重傳）。
- 不在 AI 已知不能用時攔下新的話（照常叫，失敗才排）。
- 不實作工具的 `ai_unavailable` 回報；不做網頁上的佇列畫面（`/ai_retry_list` 在網頁也能打）。

## 測試怎麼寫

`tests/test_ai_deferred.py`（新；`no_sockets`、`FakeAdapter` 劇本、假時鐘、`tmp_path`、真的 `Vault`（測試金鑰）、假通道、`runtime` 用假的 loop 直接呼叫 `tick()`）：

1. **關著逐字照舊**：`agent.deferred: false`，0048 `test_turn_exits.py` 的 E07、E08 送出一字不差；`ClaudeCodeAdapter` 的 `runner` 收到的參數裡**沒有** `env`；沒有 `/ai_retry_list`；`data/agent_deferred/` 不存在；備援卡的按鈕一樣。
2. **分類**（`tests/test_claude_code_classify.py`，純函式）：每一種文字樣本（假的，照文件與第三方描述寫【待實測後換成實際輸出】）對到對的種類；「resets 3:45pm」算出到那個時間的秒數（假時鐘，跨午夜加一天）；
   對不上＝`unknown`；逾時＝`timeout`；**給人看的字跟現在一字不差**（既有 `tests/test_claude_code*.py` 不改斷言）。
3. **400 不一律永久**：`kinds.http_kind(400, "…spend limit…")`＝`quota_exhausted`、`retryable` 為真；`http_kind(400, "invalid model")`＝`bad_request`、不能排。
4. **內建重試只在開關開時**：開＝`env["CLAUDE_CODE_MAX_RETRIES"] == "2"`；`RouterAdapter` 的 Claude Code 成員也是。
5. **auto**：第一步就 `rate_limited` → 送「⚠️ AI 沒有回應：…＋⏰ 這句先排著…」、檔裡有一件 `auto`（解開檢查：有原句、**沒有**錯誤原文以外的東西、沒有參數）；
   假時鐘到 `due` → `probe` 成功 → 送「🔁 AI 恢復了，重跑你 HH:MM 那句…」（不響）→ 那一輪照常回答、記憶寫原句 → 檔裡那件不見了。
6. **只自動一次**：重跑那一輪又失敗 → 沒有新的排隊、送「還是失敗了，要再試一次嗎」卡；按〔🔁 再試〕照常跑一輪。
7. **ask**：執行過一個成功工具後失敗 → 排 `ask`、存了那筆證據（工具名、effect、結果前 200 字，沒有參數）；恢復 → 卡；按〔▶ 接著做〕→ 那一輪的 user 訊息是 `CONTINUE`（做過的包在分隔符裡）、
   證據帳本一開始就有那一筆（AI 說「記好了」不會被閘門擋）、**那個工具沒有再被叫一次**（假 AI 照著不重做的劇本）。
8. **notify**：網頁附件那一輪失敗 → 排 `notify`、檔裡沒有附件內容；恢復 → 「請再傳一次」。
9. **不排的**：`auth_invalid`、`context_too_long`、`unknown`、`aborted`、金鑰被停用 → 照 E08 原樣、沒有排；叫醒輪、子輪、頻道 AI 失敗 → 沒有排；終端機 → 沒有排。
10. **一次放一件、探測便宜**：三個人各排一件 → 每次 tick 最多一次 `probe`、最多放一件；`probe` 失敗 → 照退避排下一次、全部都沒放；有 `retry_after` → 第一次探測在那個時間之後。
11. **探測遇到不可排的錯**（2026-12 改斷言，見文末「探測不丟資料」）：`probe` 回金鑰錯、模型找不到 → **暫停、全部留著**、每人通知一次、一小時後才再探、換來源立刻探；格式真的看不懂／沒有種類／探測出例外 → 先退避、連續 3 次才暫停；任何情況 `_tick` 都不呼叫 `store.clear()`。**接得通但回空白**（`bad_response`＋`probe_empty`，會先思考的模型）
    → 算恢復、照常放，不清、不通知（`tests/test_ai_deferred.py`、`tests/test_llm_sources.py` 的 health_probe 測試）。
12. **排太久、有新一輪**：排了 2 小時的 `auto` → 放出來是卡不是自動跑；排了之後同一段對話有一輪成功 → 那件改成 `ask`。
13. **期限**：假時鐘過 24 小時 → 拿掉、送「⌛ …先收掉了」（不響）。
14. **取消**：`/ai_retry_list` 列出自己的、看不到別人的；〔取消 #1〕之後檔裡沒有；別人按＝`NOT_YOURS`；放出去之後按＝「這件已經不在了」；AI 的工具清單沒有它。
15. **備援卡多一顆鍵**：`waterfall.mode=ask`、開關開、可以整句重送 → 卡上有〔⏰ 恢復後自動重跑〕，按了排一件 `auto`；不能重送（做到一半）→ 沒有這顆。
16. **存檔**：重開（新的 `DeferredStore`、同一個資料夾與保管箱）→ 還在、照樣會放；沒有保管箱 → 不建資料夾、只在記憶體；壞檔 → 改名、照樣起得來；舊格式（沒有 `schema_version`）→ 升到 1、有備份；
    `schema_version: 99` → 不讀不寫、位元組不變；`DEFERRED.gaps() == []`；索引檔裡**找不到任何使用者的字**。
17. **四個入口**：`_send`、`_describe`、`mother.chat`、`mother.supervise` 都經 `aicall.call`（假的 `call` 記下 purpose）；`AiHealth` 在看圖失敗時不變；AI 已知不能用時巡邏被跳過、不算失敗。
18. 既有的 `tests/test_agent*.py`、`test_ai_wake.py`、`test_claims*.py`、`test_llm_router.py`、`test_evals*.py` 不改斷言照樣過；`scripts/eval_assistant.py --split all` 分數不退。

## 關掉時的行為

`agent.deferred: false`：`aicall.call` 只是直接呼叫 `fn()`；`consider` 不會被叫；E07、E08 的字、備援卡的按鈕與現在一字不差；沒有 `/ai_retry_list`、沒有 runtime 任務、不建 `data/agent_deferred/`；
`ClaudeCodeAdapter` 不傳 `env`（Claude Code 照它自己的預設重試 10 次）。唯一在關著時也會有的改變是 `LLMError` 多了 `kind`／`retry_after` 這兩個**欄位**（給人看的字不變），見待決定第三題。

## HumanTestList 要加的真機項目（實作時加進 `HumanTestList.md`）

- Claude Code 訂閱額度用完時（或在設定裡故意把模型名稱改錯對照）：Telegram 問一句 → 收到「⚠️ AI 沒有回應：…＋⏰ 這句先排著…」；額度恢復後收到「🔁 AI 恢復了，重跑你 HH:MM 那句」與答案。順便把那時 `claude -p` 的實際輸出記下來（給 §1 的分類換成真的字樣）。
- 同上，做到一半的事（第一步成功、第二步額度用完）：恢復後收到「要接著做嗎」卡，按〔▶ 接著做〕沒有重複寫入。
- `/ai_retry_list` 在 Telegram 與網頁都列得出來、取消得掉。
- 網路拔掉問一句、插回去：幾分鐘內自動重跑。

## 待決定（給擁有者；不答就照建議）

| 題目 | 選項 | 建議 |
|---|---|---|
| `agent.deferred` 的預設 | **A** 預設開。**B** 先預設關，真機驗過（上面前兩條）再改成開 | **A**。現在的行為是「整句丟掉、要自己記得再打」；開了之後零工具的才自動、做到一半的一律先問、24 小時收掉，不會在背後做出使用者沒預期的寫入。B 的代價是額度用完那天才發現沒開 |
| Claude Code 的內建重試 | **A** 開關開時調成 2 次（佇列當「晚點整輪重跑」的唯一一層）。**B** 調成 0（佇列是唯一的重試層）。**C** 不動（預設 10） | **A**。B 會把每一次偶發的過載都變成「排起來」；C 會讓限流在 180 秒時被說成逾時，佇列分不出來 |
| 錯誤種類在開關關著時也帶 | **A** 一律帶（`kind`、`retry_after` 只是欄位，字不變）。**B** 只有開關開時才帶 | **A**。種類是修正（0046 本來就要求錯誤照種類判斷）；唯一看得到的影響：有人把備援的 `triggers` 設成含 `unknown` 時，Claude Code 的逾時會從 `unknown` 變成 `timeout`（要寫進 CHANGELOG） |
| 「只執行過唯讀工具」的輪要不要也自動重跑 | **A** 照擁有者定的：只有完全沒執行工具的才自動。**B** 只執行過唯讀工具（effect=read 而且都成功）的也算自動 | **A**。B 比較方便（唯讀重做沒有副作用），但跟已經定的規則不同；真機用一陣子覺得太常被問再改 |

## 實作備註（2026-12-04，跟上面的契約不一樣的地方）

- **待決題**：`agent.deferred` 預設開（A）、Claude Code 內建重試 2 次（A）、只有完全沒執行工具的才自動（A）。
  **錯誤種類改成 B（只有開關開時才帶）**：獨立審核發現「一律帶」會在開關關著時改變備援的行為（以前 Claude Code 的錯誤一律 `unknown`，
  帶了種類之後預設 `triggers` 會因額度、限流、沒登入而換來源或出卡），違反「關掉＝逐字照舊」。所以 `ClaudeCodeAdapter.classify_errors`
  預設 False，`agent.set_adapter` 在開關開時跟內建重試一起打開。**開著時，Claude Code 在備援鏈裡會因額度、限流、沒登入而換來源或出卡**
  （CHANGELOG 有寫）。`LLMError.retry_after` 欄位、`easy_llm` 與 router 帶 `retry_after` 不受開關影響（字不變、那些來源本來就有種類）。
- **config**：五個鍵照插話（0051）的做法，只在 `config.json` 有寫時才放進 `config.agent`（`DEFAULT_AGENT` 不變）；沒寫＝`config.AGENT_DEFERRED_DEFAULTS`
  （`deferred.enabled()`：有 `agent` 區塊而沒寫＝開；`AgentLoop(agent=None)`、評測、臨時建的 loop＝關）。`deferred_ask_after_min` 的上限寫 10080（一週）。
  `AgentLoop.deferred` 跟 `steering` 一樣只在 `__init__` 讀一次。
- **runtime 任務的名字是 `system.agent_deferred`**（照其他系統任務加 `system.` 前綴；契約寫 `agent_deferred`）；逾時 240 秒（契約 120：探測是一次真的 AI 呼叫，Claude Code 最多 180 秒）。
  加了新的一件會 `poke` 這個任務，讓 `next_hint` 馬上看到新的時間。探測成功之後 `hurry`：排著的一件接一件放（不等各自的時間），探測失敗就恢復照時間。
- **`_QUOTA` 沒有收單獨的 `"budget"`**：Anthropic 的「`max_tokens` 要大於 `thinking.budget_tokens`」也是 400，收了會把寫錯的請求當成額度用完。
  改收 `"budget limit"`、`"budget exceeded"`、`"exceeded your budget"`、`"budget_exceeded"`（加上契約的 `"spend limit"`、`"spending limit"`、`"usage limit"`）【待實測】。
- **分類的細節**：`"limit reached"`（額度）排在限流後面看——「Rate limit reached」是限流；「usage limit reached|<epoch>」（舊版訂閱的格式）算到那個時間。
  `easy_llm.error_from` 沒有種類但有狀態碼時補 `kind=http_kind(...)`（字照舊）。`ChatAdapter.probe` 多記 `probe_retry_after`（探測失敗時照它排下一次）。
- **出口**：排起來＝`EXIT_LLM_ERROR` detail `deferred`；重跑又失敗＝`EXIT_LLM_ERROR` detail `rerun_failed`（送的是卡，`ctx.sent` 記 `card`）。
  `TurnContext` 多 `rerun`（那一件的 id）；`run_turn` 多只限關鍵字的 `rerun=`、`resume=`（`deferred.Resume`）。
- **〔▶ 接著做〕的字**：分隔符的 nonce 要到 `_prepare` 才有，所以 `Resume.shown` 是 `shown(nonce) -> str`，`_prepare` 拿到 nonce 之後才組（做過的每一筆包在這一輪的 `⟦SYNOX-TOOL-…⟧` 裡）。
- **「之後你又說了別的」**：`DeferredHook`（order 50，`on_turn_end`）在人話主輪走到 E11～E15、E17 時把同一段對話排著、還在等的 auto 改成 ask，
  `Job` 多一個 `why`（`newer`｜`stale`）決定卡上的字。〔▶ 重跑〕／〔▶ 接著做〕：沒有做過的事＝整句重跑、有＝接著做。
- **ask 卡、還是失敗卡**放在 `Releaser.cards`（`approve.Cards`，主人、`timing.confirm_ttl`），卡送出時那件就從佇列拿掉（契約）；卡過期＝那件就沒了。
  別人按＝`NOT_YOURS`；過期＝`EXPIRED`。`/ai_retry_list` 的取消鍵帶 job id，`on_button` 再比對主人。
- **放出來那一輪的來源**是 runtime 任務的 `system`（`guard.origin`）：工具照「不是人」收緊（例如 `callers: human` 的不能用）。按卡（〔▶ 接著做〕〔🔁 再試〕）跑的是人的來源。
- **送到哪裡**：Telegram＝`telegram_api(app.home)`（沒有就 `app.home`），不響的那幾則用 `steer.quiet_send`、配對過的擁有者換成 `telegram_link.real()`；
  Discord＝`discord_entries[bot].channel`，bot 的範圍用 `discord_specs[bot]`；網頁＝`app.extras["synox_web"].chats` 建那一段的 `WebChannel`（已有，不用另外登記）。
- **常駐助理的巡邏**：開關開、`AiHealth` 是 down 而且 `until` 還沒到＝回空的 `Verdict()`（`called=False`）、不叫 AI。
- **doctor**：開關開、`.synox.key` 在、保管箱卻打不開時印一行「AI 延後工作不會存檔」。
- **重開之前放到一半的**（`state=running`）讀回來改成先問（見下面 M1）。
- **還沒做／沒驗到**：真的 `claude -p` 在額度用完、限流、過載、沒登入時的輸出（分類用的是假樣本，`tests/test_claude_code_classify.py`）；
  Discord 的放出來只有單元路徑；備援 `RouterAdapter` 的探測只測主要來源（`probe()` 本來就這樣），備援還能用時佇列會等主要來源恢復。
- **既有測試**：`tests/test_turn_kernel.py`（hook 清單多 `deferred`）、`tests/test_runtime.py`（任務清單多 `system.agent_deferred`）兩個斷言跟著新的預設改；
  其他 `test_agent*`、`test_ai_wake`、`test_claims*`、`test_llm_router`、`test_evals*` 沒有改。

### 獨立審核之後的修正（2026-12-04）

原則：**任何路徑都不能自動重放已做過的寫入；使用者取消了就絕不能再跑。**

- **M1 放到一半的不自動再跑**：重開 Host 時讀回 `state=running` 的那件、或放出去超過 45 分鐘沒收尾（當作卡住）的那件，一律改成
  `mode=ask`、`why=interrupted`，卡上寫「上次重跑到一半被中斷了（可能已經做了一部分）」、按鈕〔▶ 再跑一次〕由人決定。
  `expired()` 只保留還在 `active` 的 id，所以卡住改過的那件照樣會過期收掉。
- **M2 接著做那一輪又失敗**：帶 seed（〔▶ 接著做〕）或跑過任何工具的輪，`consider` 一律判 `ask`，`done`＝帳本裡成功的（含 seed）。
- **M3 重跑那一輪跑了工具才失敗**：`still_failed` 拿這一輪的狀態，`done` 換成這一輪成功的部分、字是「做到一半又失敗了（已經做了：…）」、
  按鈕〔▶ 接著做〕帶 resume。帶 seed 的輪 `fresh=False`：備援卡不出「改用 X 重送」、也不出〔⏰ 恢復後自動重跑〕。
- **M4 探測期間取消**：探測之後在佇列的鎖裡 `claim(job_id)`：還在、還在等才放（auto 同一把鎖裡標 `running`，其他的拿掉）；
  取消（`cancel`）也在同一把鎖、只拿得掉還在等的。`Releaser.tick` 同時只有一個（`_ticking`），runtime 逾時之後的下一次 tick 不會跟還沒回來的那次一起放。
- **M5 全體共用的探測退避**：`next_probe_at`／`probe_failures` 在 `Releaser` 上；探測失敗之後到時間之前 tick 一律回 `backoff`、不探測（不管幾件到期）；
  `next_hint` 回 `max(最早的 due, next_probe_at)`；探測成功歸零。
- **M6**：見上面「待決題」（錯誤種類只有開關開時才帶）。
- **來源**：佇列自己放的那一輪明確用 `Origin("system")`；按卡跑的用按的那一刻的來源（人）。
- **放出去之前再問一次權限**：`registry.authorize(user, agent.ai, TYPED, chat_id)`（照那個 bot 的範圍），不過＝送一則「沒有重跑：你現在不能用 AI 助理」、拿掉。
- **`DeferredHook` 跳過重跑的輪**：佇列放出來的那一輪成功，不把同一段其他排著的改成先問。
- 狀態碼的字樣要有邊界（`429`、`529`、`api error: 5xx`），「14290」這類 id 不會被當成限流。
- 原本的 commit 太大，審核修正照兩組分開：M6＋狀態碼邊界一個 commit、M1～M5＋來源＋權限＋hook 一個 commit（同一個檔案裡互相牽動，拆不開成每項一個）。

### 2026-12-04：接得通但回空白＝恢復（會先思考的模型）

會先思考的模型（LLOP 分享的多半是）在探測的小額度下必定回空白，ntu_easy_llm 給 `bad_response`；原本的探測把它當持續壞掉，
**清掉所有人排著的句子**並通知「AI 來源出錯了（回的格式看不懂）」——來源其實是好的，訊息也誤導。改成：

- `ChatAdapter` 多 `probe_empty`（上一次 `probe()` 是「接得通，但回了空白」）與 `health_probe()`：`probe()` 回字串而且 `probe_empty` ＝回 `None`（恢復）。
  `SourceAdapter.probe` 命中「empty reply／every token thinking」那條時設 `probe_empty`；基底的「接通了，但 AI 回了空白」也設（涵蓋舊的四種走舊路）。
- `RouterAdapter.health_probe` 轉給主要來源（主要來源沒有就退回 `probe()`）。
- `Releaser._probe` 用 `health_probe`（沒有就 `probe()`）；靠「空白算恢復」成功時記一行 info log（不寫內容）。
- **不變的**：設定頁「測一下」照舊用 `probe()`（回 `PROBE_EMPTY` 那段說明、`probe_kind` 仍是 `bad_response`）；`kinds.RETRYABLE`／`NEVER` 不改；
  格式真的看不懂、金鑰錯照舊清空並每人通知一則（**後來改掉了**：不再清空，見下一節「探測不丟資料」）；探測時不放大 `max_tokens`。
- 放出來的那一輪如果還是空白，照 loop 原本的自動放大重試處理；LLOP 與 local/* 沒填上限時已經用 4096（[ADR 0046](0046-llm-source-tree-and-waterfall.md) 的 2026-12-04 段）。

### 2026-12-04：探測不丟資料

原則：**佇列是正本，卡片只是畫面。** 只有四種情況會從佇列拿掉一件：使用者自己決定（〔❌ 不用了〕、取消）；那一輪真的跑完了；
期限到了（**原句全文附回**，超過 1500 字截斷加「…」）；權限被收回（也附原句）。以前探測遇到不可排的錯會 `store.clear()` 清掉所有人排著的句子，
最常見的觸發是 `kind=local` 的伺服器沒開：`LocalAdapter.probe()` 在 `inspect()` 裡把 `kind=connection` 吃成一行字，探測就當成 `unknown`、清空。

**`Releaser._tick` 的固定檢查順序**：

1. 收過期的：送一則不響的通知，附原句全文，然後刪除。
2. 有一件正在放（`RUNNING`）且未超過 45 分鐘：什麼都不做；超過照 M1 改成先問。
3. 來源有沒有換過：指紋＝`(kind, source, model, base_url, id(loop.adapter))`；不同＝退避、看不懂次數、暫停歸零，立刻探測（`hurry`）。
   `agent.set_adapter()` 存完設定後呼叫 `deferred.of(app).source_changed()` 再 `poke()`。
4. 退避或暫停中：還沒到 `next_probe_at` 就回 `backoff`／`paused`。
5. 只挑 `WAITING`（`ASKED`、`RUNNING` 不挑）。
6. `AiHealth` 是 down 且 `until` 未到：等（照舊）。
7. loop 或 adapter 不在：照退避（照舊）。
8. 探測（`health_probe`，沒有就 `probe`）分四類：**健康**（None 或接得通但回空白）；**暫時性**（`aicall.retryable`）全體共用退避 2、5、15、30、60 分鐘 ±20%；
   **看不懂**（`unknown`、沒有種類、非空白的 `bad_response`、探測自己出例外）先當暫時性退避，**連續 3 次**才升級成要修；
   **要修**（`auth_invalid`、`permission`、`model_not_found`、`link_changed`、`trust`、`tools_unsupported`、`bad_request`、`context_too_long`、金鑰被停用）：
   **暫停**（`paused={kind, since, notified}`），每 60 分鐘 ±20% 才再探測，**每個人每次暫停只通知一次**（送不到的下次再試），句子全部留著。
   換了來源還是壞的＝新的一次暫停（會再通知一次）。
9. 健康：失敗次數、看不懂次數、暫停歸零；`claim` 一件放出去，一次只放一件（照舊 `hurry`／`inflight`）。
10. 熔斷：放出去那一輪又碰到可排的錯（`still_failed`）＝算一次探測失敗（`probe_failures += 1`、設 `next_probe_at`、`hurry=False`），剩下的不灌進壞掉的來源。

**行為改變清單**：

| 情況 | 以前 | 現在 |
|---|---|---|
| 探測遇到要修的錯 | 清空、每人「修好之後請再說一次」 | 暫停、全部留著、每人每次暫停通知一次「⚠️ AI 來源現在有問題（…）：你排著的 N 句先幫你留著（HH:MM 前有效）…」 |
| 探測看不懂（unknown 等） | 清空 | 先退避，連續 3 次才暫停 |
| 本地伺服器沒開 | `unknown` → 清空 | `LocalAdapter.probe` 保留 `probe_kind=connection`（`inspect()` 多 `problem_kinds`，跟 `problems` 一一對應；模型不在＝`model_not_found`）→ 退避 |
| ask／排太久／中斷 送卡 | 卡送出時就從佇列拿掉，卡過期＝那件沒了 | 不刪，改 `state=ASKED`；卡過期後那件仍在 `/ai_retry_list`（「等你決定」＋〔▶ #i 現在做〕），直到使用者決定或期限 |
| 按〔▶ 接著做〕〔▶ 重跑〕〔🔁 再試〕〔▶ 現在做〕 | 直接跑 | 先 `store.take()`（不在了＝「這件已經不在了」），跑完才刪 |
| 按〔❌ 不用了〕 | 只回一句 | 從佇列刪除 |
| notify | 送了就算 | **先送、送到才刪**（`quiet_send` 回值不是 None 也不是 `{"ok": false}`）；送不到留著、照那件自己的退避再送 |
| 找不到送去哪裡（沒有 reply api） | 刪掉、記 log | 留著、記 log、照那件自己的退避；到期限才刪 |
| 自動重跑又失敗 | 送「還是失敗」卡、那件刪掉 | 照舊送卡；那件改 `mode=ask`、`state=ASKED`、`done`＝這一輪做成功的、`why=failed`（沒做到東西時卡上寫「上次自動重跑又失敗了」）；`Job.keep` 只在記憶體、不存檔，`_finished` 看到就改狀態不刪。改 ask 後不會再自動跑，仍是「只自動一次」 |
| Host 重開 | `RUNNING`→中斷先問（M1） | 照舊；**`ASKED` 改回 `WAITING`＋ask**（卡只在記憶體），下次健康時再問 |
| 期限到 | 「先收掉了（要做請再說一次）」 | 附原句全文 |
| 權限被收回 | 「沒有重跑」 | 照舊不跑，通知附原句全文 |

- 索引的 `due`：只看在等的；全部在問／在跑時用最早的期限（不然 `next_hint` 會一直回「現在」）。
- `DeferredStore.clear()` 留給測試與維護；`Releaser` 不呼叫（`test_store_clear_never_called_by_tick`）。
- 新按鈕〔▶ #i 現在做〕：`agent_rt:now:<token>`，token 在 `Releaser.cards`（主人、`timing.confirm_ttl` 期限、用一次），綁在 `agent.ai_retry_list`（同一個 authorize；ADR 0037 的卡片規則）。
- `kinds.RETRYABLE`／`NEVER`、探測的 `max_tokens`、`SourceAdapter.probe`（種類不明時 `probe_kind` 本來就是空字串）都沒改。
- 測試：`tests/test_ai_deferred.py` 的「2026-12：探測不丟資料」一節與改過斷言的第 11 條、`tests/test_local_llm.py::test_probe_keeps_connection_kind`。
