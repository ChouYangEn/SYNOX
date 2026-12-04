# ADR 0055：本地與分享來源一次能讀多長——自動判斷、從錯誤學、縮小再送、講人話（context-window-auto）

- 日期：2026-12-04
- 狀態：已實作（分支 `feat/context-window`；各家伺服器的真實錯誤字樣與 llama.cpp `/props` 待實測，見 `HumanTestList.md`）
- 相關：[0007](0007-local-llm-platform.md)（本地模型）、[0014](0014-per-turn-tool-cap.md)（每輪工具數）、[0015](0015-context-budget.md)（context 預算）、
  [0046](0046-llm-source-tree-and-waterfall.md)（來源目錄、`SourceAdapter`、備援）。

## 背景

本地模型最常見、體感最差的問題是「一次能讀的長度（context window）不夠」：讀稍微長一點的內容，模型就像卡住或壞掉。
SYNOX 的使用者不是工程師，不該被要求去調這個參數。研究時讀程式確認的現況：

- LLOP（`remote/api_key/llop`）與 `local/*` 來源包在 `SourceAdapter` 裡，**沒有** `loaded_context()`／`server_context()`；agent loop
  算預算的順序是 `adapter.loaded_context()` → `llm.context_size` → `adapter.server_context()`，三個都拿不到＝預算 0＝完全不裁。
- LLOP 不算弱來源，`toolpick.limit_for` 回 0：所有工具說明都送出去，4096 的伺服器第一句就可能超過；錯誤歸成 `context_too_long`，
  畫面叫人 `/ai_reset`——但太長的是工具說明，清對話救不了。
- `kind=local` 的 Ollama：`context_size=0` 時不送 `num_ctx`（Ollama 預設多半 4096），問 `/api/ps` 只問一次（agent 在送第一句之前就問，
  模型還沒載入＝永遠 None）；Ollama 超過 `num_ctx` 時**默默從最前面截掉**（系統提示加工具說明）。
- llama.cpp 沒讀 `/props`；`RouterAdapter` 不轉這兩個方法；LM Studio／llama.cpp 的溢位字樣被歸成 `bad_request`。

## 決定

**原則**：使用者看不到任何「context」參數；能問伺服器就問，問不到用保守的猜值；從錯誤學到正確上限，自動縮小再送一次；
縮完還不行才講一句人話。這一層全部在 llm 層（`synox/llm/context_window.py`），不 import agent（invariant 2）。

### 偵測順序（唯讀、不載入模型、本機逾時 ≤ 3 秒、拿不到往下一層、絕不丟例外）

1. 錯誤內文解析出的確切數字：vLLM `maximum context length is N`；LM Studio `context length of only N`【推測】；llama.cpp JSON `"n_ctx": N`【推測】。
2. LM Studio：`GET /api/v1/models` 的 `loaded_instances[].config.context_length`，退回 `GET /api/v0/models` 的 `loaded_context_length`
   （`state == loaded`）；**不用** `max_context_length`（那是模型最多多長，不是載入的長度）。
3. vLLM：`GET /v1/models` 的 `max_model_len`。
4. Ollama：SYNOX 自己送 `num_ctx` 時就是那個值；否則 `GET /api/ps` 的 `context_length`（執行中）。
5. llama.cpp：`GET /props` 的 `default_generation_settings.n_ctx`（新版也可能在最上層）【推測；`--parallel N` 時可能是每個槽位，待實測】。
6. LLOP：ntu_easy_llm `list_models()` 的 `ModelInfo.context`（ntu_easy_llm 的 LLOP adapter 已把閘道 `/v1/models` 的
   `data[].context_length` 對到這一欄；model 是 `any`／有多筆時取有回報的最小值；10 分鐘快取）。加密路線目前沒有這一欄＝猜。
7. 成功那次的 `usage.input + usage.output`：上限至少這麼大（學到的下限）。
8. 保守猜值：LM Studio 模型沒載入＝4096（載入後 30 秒內讀到真的值）；LLOP、`local/openai_compatible`、llama.cpp 讀不到＝**8192**
   （4096 加 4096 的回覆 agent 跑不動；猜錯會收到明確的錯誤、自動學到）；Ollama 讀不到＝它的預設 4096；猜的值不超過 32768。
   雲端與訂閱來源＝None，loop 行為不變。

**有效上限**：有確切值用確切值（伺服器真的回過「太長」而學到更小的值時取小的），否則 `clamp(猜值, 學到的下限, 學到的上限)`。
錯誤沒有數字時的學到的上限＝把這次的提示估計往下取到檔位（2048、4096、8192…；已經不比現在小就再降一檔；送的本來就比認定的
上限長＝縮到上限就好）。

**交給 loop 的方式（loop 不用改）**：確切值從 `loaded_context()` 回；猜的值與沒有數字的學習結果從 `server_context()` 回。
所以順序是「確切值 > 擁有者在 config 寫的 > 猜的值」，也不會蓋過擁有者的明寫值或讓 loop 每輪寫「設定跟實際不一樣」。
`RouterAdapter`：有回報的成員裡取最小的（都是確切值才從 `loaded_context()` 回；有猜的就交給 `server_context()`）。

### 降級

1. 先砍舊對話、縮工具結果：loop 原本的 `_fit`（adapter 開始回報上限，loop 就會裁）。
2. 再縮工具清單：`toolpick.limit_for` 在 auto 時，弱來源**或** adapter 回報的上限 ≤ 16384 就最多 12 個工具。
3. 伺服器真的回「太長」：`SourceAdapter` 從內文解析數字或降一檔、更新學到的上限，**自己縮一次再送一次（只一次）**，
   對使用者透明（`context_window.shrink`：保留系統提示與這一輪之後的全部，從最舊的對話開始丟、丟掉開頭落單的工具結果，
   再把最長的工具結果截成頭 2/3、尾 1/3）。縮完估計沒變小又沒夾到回覆上限時，用 3/4 的上限再縮一次（估算不準時不白送）。
4. 縮了還不行、或固定提示（系統提示＋工具說明＋這一輪的話）本身就放不下：丟 `LLMError(kind="context_too_long")`，人話：
   - 使用者自己的伺服器：「這個模型一次能讀的長度太小（約 N），SYNOX 的助理至少需要約 M。請把伺服器上這個模型的長度設定調到至少 M
     （LM Studio：載入模型時的 Context Length），再試一次。」
   - LLOP：「…請跟提供這個 AI 的人說，請他把模型的長度設定調到至少 M。」
   - M＝固定提示估計＋1536（`local_advice.HISTORY_RESERVE`）＋回覆上限，往上取到 `local_advice.OPTIONS` 的檔位，最少 16384。
   - 固定提示放得下、是這段對話太長：保留「新開一段對話（/ai_reset）」的建議。
   知道確切上限（或伺服器回過太長）而固定提示放不下時，**事先擋、不送**。

**回覆上限也要夾住**（adapter 層）：`max_tokens = min(要求的值, 上限 − 估計的提示 − 256)`，最少 512——只在上限是確切值或
伺服器回過「太長」時夾；只有猜的值不夾（見下）。夾過後回覆變成「還在思考就用完」的空白，提醒字改成「這個模型一次能讀的長度太小，
思考的空間不夠…」（給一般使用者看，不出現參數名）。

**錯誤辨識**：`kinds._CONTEXT` 補 ntu_easy_llm `_LOCAL_CONTEXT` 那幾個字樣（"exceeds the available context size"、
"exceed_context_size_error"、"greater than the context length"、"context length of only"），而且要同時有 exceed／greater than／
maximum／only 其中之一；原本三個字樣與 413 照舊。

**快取與重測**：偵測結果在 adapter 實例的記憶體、用鎖保護、**不落地**（換設定會建新 adapter，自然清空）；本機伺服器 30 秒 TTL、
LLOP 模型清單 10 分鐘；學到的上下限 1 小時失效（伺服器調大之後不用重開）；偵測到的確切值變了，學到的立刻清掉。
偵測在另一條執行緒跑、最多等 3 秒，晚到的結果下一輪用（loop 每輪都會問，不能卡住）。

### Ollama 沒填 context：SYNOX 自己選（修訂 0007）

`kind=local`＋Ollama＋`context_size=0`：唯讀 `inspect()`（`/api/tags`、`/api/show`）＋這台的可用記憶體 →
`local_advice.auto_ollama_ctx`：推薦值夾在 8192～16384（與模型本身的上限）之間，**只選「建議」等級**（估計 ≤ 可用記憶體的 60%）；
量不到記憶體＝8192；連 8192 都吃不消＝不送（照 Ollama 的預設）；inspect 失敗＝這次不送、30 秒後再試。選定後每次都送、預算也用同一個值。
**代價**：Ollama 會用新的長度重新載入模型、吃更多記憶體——擁有者已同意，記憶體估算擋著。

## 為什麼不選別的

- **讓使用者填長度**：使用者不是工程師；而且 LLOP 的使用者根本碰不到伺服器。
- **只靠錯誤學、不偵測**：Ollama 超過不報錯、靜默截掉系統提示；一定要事先知道上限。
- **用 `max_context_length`／`/api/show` 的 context_length 當預算**：那是「模型最多多長」，不是載入的長度，會算太大。
- **猜的值也夾回覆上限**：估算偏保守（字元 ÷ 2.5，英文會高估），用猜的 8192 夾會把真的 32768 的伺服器的回覆上限白白砍小、
  會先思考的模型就回空白；猜錯時伺服器會回明確的錯誤，學到之後才夾。這一點跟原始設計稿不同，刻意的。

## 已知代價與不做

- 估 token 用字元 ÷ 2.5：中文偏保守、英文會高估；伺服器回的真實數字（成功、錯誤）會修正。
- LLOP 閘道若後端是 Ollama，回報的可能是模型最多多長而不是 `num_ctx`：照錯誤學到的較小值蓋過（「確切值」被真的溢位否定時取小的）。
- 舊的 `kind=openai_compat` 指到本機、`local/ollama` 來源（ntu_easy_llm）沒填長度時，SYNOX 不替它選 `num_ctx`（只偵測與猜 4096）。
- 不改 agent loop（另一位負責）：loop 那邊的配合（工具結果上限、提醒文字不露參數名、`context_too_long` 時用新學到的上限重新 `_fit`、
  回覆預留用 adapter 的 `max_tokens`）另開工單。
- `kind=local` 的 `LocalAdapter` 自己遇到溢位錯誤不重送（它的 LM Studio／vLLM 有確切值，loop 會照預算裁）。

## 測試怎麼守

`tests/test_context_window.py`（解析數字、檔位、猜值、LM Studio v1→v0 且不用最大值、vLLM、llama.cpp、Ollama、LLOP 取最小與 10 分鐘快取、
偵測失敗不丟例外、慢的偵測不卡住、溢位學習並只重送一次且第二次比較短、第二次溢位的人話有建議大小且沒有參數名、
固定提示放不下時不白送、學到的上限一小時失效、成功抬高下限、回覆上限只在知道上限時夾、雲端來源回 None）；
`tests/test_local_llm.py`（Ollama 載入後重問、自動 `num_ctx`、llama.cpp `/props`、讀不到用猜值）；`tests/test_llm_router.py`（取最小）；
`tests/test_toolpick.py`（窗口小時即使不是弱來源也限 12）。
