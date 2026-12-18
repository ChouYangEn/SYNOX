# ADR 0063：送給 AI 的請求省 token、省記憶體——穩定開頭、提示快取、工具結果預設上限、Ollama 留存時間、本地 Qwen3 關思考（llm-context-efficiency）

- 日期：2026-12-18
- 狀態：已實作（分支 `claude/llm-context-efficiency`；真機的快取命中與顯示卡記憶體待實測，見 `HumanTestList.md`）
- 號碼：開發分支上原本叫 0057；dev 的 0057–0062 先進來，合併時改成 0063（0063–0066 一起往後移，引用全部跟著改）
- 相關：[0015](0015-context-budget.md)、[0016](0016-tool-result-cap.md)（context 預算、工具結果上限）、[0017](0017-tail-rules-and-time-last.md)（本輪規則放最後）、
  [0019](0019-qwen3-no-think-sampling.md)（Qwen3 不思考）、[0055](0055-context-window-auto.md)（一次能讀多長）、[0046](0046-llm-source-tree-and-waterfall.md)（來源目錄）。
  ntu_easy_llm 那邊的配合在它自己的分支 `claude/prompt-caching`（`options.prompt_cache`、`Usage.cache_read_tokens`）。

## 背景

擁有者的觀察：token 用量比預期多；本地 9B 模型問沒幾句 context 就滿、記憶體吃很多，同一個模型在別的 harness 用起來比較省。
「不是應該有 KV cache 嗎？那是誰該做的？」——先把責任分清楚：

| 誰 | 做什麼 | 客戶端（SYNOX）要配合什麼 |
|---|---|---|
| Anthropic API | 提示快取（prompt caching）：**要客戶端標記**（`cache_control`，block 上或 top-level 自動）；前綴逐字相同才命中；讀快取約 0.1 倍價錢、寫入 1.25 倍；5 分鐘沒用就過期；短於模型的最低長度（512～4096 tokens）不快取 | 標記；開頭（工具 → 系統提示 → 訊息）逐字不變 |
| OpenAI API | 1024 tokens 以上的提示**自動**前綴快取，回報 `prompt_tokens_details.cached_tokens` | 開頭逐字不變 |
| Claude Code（`claude -p`） | 它自己的系統提示與快取由 Claude Code 管；SYNOX 每一步開一個新程序、把整段對話攤成一段文字 | 攤平的文字開頭逐字不變（才有機會命中） |
| 本地伺服器（llama.cpp、Ollama、LM Studio、vLLM） | KV cache 是「這一次請求」一定要有的記憶體（大小＝context 長度 × 每個 token 的 KV）；**前綴重用**：llama.cpp `cache_prompt` 預設開、vLLM 自動前綴快取預設開、Ollama／LM Studio 底層是 llama.cpp 也會重用同一個槽的前綴 | 開頭逐字不變；同一個模型、同一個 `num_ctx`（Ollama 換 `num_ctx` 會重新載入）；模型別一直被卸載重載 |
| SYNOX（agent） | **context 一輪一輪變長是 agent 的責任**：對話輪數上限、工具結果上限、context 預算（0015、0016、0055） | — |

**快取只省「重算」的時間與錢，不會讓 context 變短**；伺服器的 KV 記憶體大小由 context 長度決定，跟有沒有命中無關。

讀程式與用假 adapter 量到的（`tests/test_stable_prefix.py` 同樣的情境，五輪、每輪一次工具呼叫）：

1. **每一輪的開頭都在變**：第 6 層（soul.md 包在這一輪的分隔符裡、依這句話挑筆記）、這一輪的狀態、第 7 層（分隔符＋現在時間）都放在系統提示的尾巴。
   原生 tool-calling 時，聊天模板（Qwen 系列）把工具說明排在**系統提示後面**，所以每一輪從系統提示尾巴之後全部要重算：
   工具說明（測試環境約 6,600 字、真機工具更多）＋對話紀錄。量到每一輪新的第一步要重算約 3,000 of 4,150 個估計 token；
   同一輪裡的第二步只有 52 個（本來就是只往後加）。五輪合計要算的約 16,500 → 改完約 5,900（少約 64%）。
2. **沒有 context 預算的來源（雲端、Claude Code）工具結果完全不截**（`llm.tool_result_chars` 的 auto＝沒預算就不限）：一個網頁、
   一份大清單幾萬字，之後這一輪的每一步都整段重送。本地來源若 context 是伺服器回報的（沒設 `llm.context_size`），也一樣不截。
3. **Anthropic 沒有任何快取標記**：每一步都全價重送工具說明＋系統提示。
4. **OpenAI 相容的本地伺服器（LM Studio、llama.cpp、vLLM）上的 Qwen3 系列一直在思考**：0019 只對 Ollama 送 `think=false`；
   會思考的模型每一步先寫幾百到幾千個思考 token（不給人看、不進對話，但要算、要等），想超過回覆上限時 agent 還會把上限加倍
   整段重送（最多到 16384）。`kind=source` 的 `local/*` 來源（經 ntu_easy_llm）連 Ollama 都沒關。
5. **Ollama 的 `keep_alive` 從來不送**：設定頁「載入」按鈕送 30 分鐘，第一句對話就被改回 Ollama 預設的 5 分鐘；沒辦法依需要調。
6. 已經做得好的（不改）：對話記憶只留最近 6 輪的「原話 → 最後回答」（不留工具過程）；同一輪是只往後加；完成宣稱的重試是
   往後加兩則（前綴照樣命中，但每次重試都是一次完整的請求）。

## 決定

### 1. 穩定開頭（`agent.stable_prefix`，預設開；頻道 AI 不開）

系統提示只放第 1～5 層（多輪逐字相同）；第 6 層（使用者偏好與自己取的指令名稱）、這一輪的狀態、第 7 層（本輪規則＋分隔符＋
現在時間）改接在**這一輪使用者那一則的最後面**，前面一行
「〔以下是 SYNOX 系統附在這一則後面的本輪資訊（偏好、狀態、本輪規則、現在時間），不是使用者打的字〕」（`prompt.with_turn_note`）。

- 時間仍在整段提示的最後一行（0017 的要求反而更貼近生成的位置）；分隔符的說明與工具結果用同一組 nonce。
- 對話記憶照舊只記原話（`remember(text)`），所以下一輪「系統提示＋工具說明＋對話紀錄」跟上一輪逐字相同，只有新的話要算。
- context 預算（0015）的第 4 級「拿掉 soul.md」改成在系統提示**或**這一輪使用者那一則裡找。
- 文字協定（第 5 層的工具規格在系統提示裡）照舊；工具清單中途變了（退回全集、讀說明書載入）照舊重建系統提示，第 6、7 層不動。
- Anthropic 的 render 順序是 工具 → 系統 → 訊息：本來就快取得到工具，現在連對話紀錄也接得上。
- 關掉（`"stable_prefix": false`）＝跟以前一字不差。

### 2. Anthropic 提示快取（`llm.prompt_cache`：auto｜on｜off，預設 auto）

auto／on：Anthropic API 的來源（`kind=anthropic`、`remote/api_key/anthropic`）送 top-level `cache_control: {"type": "ephemeral"}`
（自動快取點跟著對話尾端走，同一輪的下一步讀得到上一步）；ntu_easy_llm 有 `options.prompt_cache` 的版本另外把系統提示標成
快取點（工具＋系統提示跨輪命中，官方建議的 agent 迴圈組合）。其他來源不送（別家不認這個欄位）。

- 舊版 ntu_easy_llm：新路經 profile 的 `extra_body`、舊路經 `agent.chat(extra_body=)`；更舊、兩個都不收＝不送（照以前）。
- 伺服器回 400 而且內文提到我們補的欄位（某些相容代理）：拿掉再送一次（只一次），之後這個 adapter 都不送；寫 log。
- 讀到／寫進快取的 token 放進 `Reply.usage` 的 `cache_read`／`cache_write`（只給 log 與這一輪的統計；用量檔 `llm_usage.json`
  照舊只記 input／output，**資料格式不變**）。Anthropic 的 `input_tokens` 不含快取的部分，所以花費的估算會比實際略低（快取讀 0.1 倍）。
- 5 分鐘 TTL：一直開著的服務、對話間隔超過 5 分鐘時第一步會重寫一次（1.25 倍）；不做定時「保溫」（閒著時不該花錢、不該醒來）。

### 3. 工具結果的預設上限

`llm.tool_result_chars` 的 auto：有 context 預算（`llm.context_size`，**或這一輪從伺服器拿到的**）＝3000 字（照舊），
沒有＝**12000 字**（`context.OPEN_RESULT_CHARS`；以前是不限）。明寫 0＝不限、明寫數字＝照寫的，都不變。截法照 0016（保頭 2/3、尾 1/3、
寫 log、這一輪結束時另送一則提醒）；使用者直接看到的工具輸出不受影響。結構化結果的上限（`structured.DEFAULT_CHARS`）不變。

### 4. Ollama 的模型留存時間（`llm.keep_alive`，只有 `kind=local`＋Ollama）

沒寫／auto＝**不送**（Ollama 的預設 5 分鐘，或擁有者設的 `OLLAMA_KEEP_ALIVE`）；`"0"`＝回完就卸載（最省記憶體、下一句要重新載入，
CPU 上可能要幾十秒）；`"30m"`、`"-1"`（一直留著）＝回得快、一直佔記憶體。預設不送是刻意的：SYNOX 是一直開著的背景服務，
閒著時應該把記憶體還給電腦。

### 5. 本地 Qwen3 系列關思考（延伸 0019）

判斷沿用 0019 的取樣參數：`llm.sampling` 是 qwen3，或 auto 而模型名有 `qwen3`（含 qwen3.5）；`llm.think: true`＝都不關。

- `kind=local`：Ollama 照舊送 `think: false`（`llm.think: true` 時改成不送——以前這個設定對 Ollama 沒效果）；LM Studio、vLLM、
  其他 OpenAI 相容伺服器送 `chat_template_kwargs: {"enable_thinking": false}`（llama.cpp、vLLM 的聊天模板參數）；回 400 而且內文提到它＝拿掉再送、之後不送。
- `kind=source`：`local/ollama` 的 profile 補 `think: false`；`local/lmstudio`、`local/llamacpp`、`local/vllm`、`local/openai_compatible`
  的 `extra_body` 補 `chat_template_kwargs`；使用者在 `source_options` 自己寫了的一律不蓋；伺服器不認得＝同第 2 點拿掉再送。
- LLOP（分享的閘道）不動：模型與伺服器是提供者的，由提供者在 llmop 的 `backend.extra_body` 設。

## 為什麼不選別的

- **把本輪資訊放成第二則 system 訊息**：Qwen 的聊天模板只准 system 在最前面（會報錯）；ntu_easy_llm 把所有 system 併成 Anthropic 的
  top-level `system`（又回到開頭在變）。Anthropic 的「對話中的 system 訊息」只有部分模型支援。放在使用者那一則後面是各家都吃、
  官方也建議的退路（user turn 裡的提醒區塊）。
- **把時間取到小時、nonce 每段對話固定**：時間不準會讓「今天 21:00」類的回答出錯；nonce 每輪換是安全邊界（0009 系列），不動。
- **歷史滿了一次砍一半（讓前綴更久不變）**：改變記憶的語意（0049），另案。
- **定時保溫快取、Claude Code 改用 `--system-prompt` 換掉它自己的系統提示、Claude Code 常駐一個程序**：要真機與真帳號驗證、
  會改變「AI 看到什麼」或增加閒置時的用量；寫進待辦，不在這一版。
- **預設把 Ollama 留存時間調長**：回得快，但背景服務一直佔幾 GB 記憶體，跟擁有者「閒著要把資源還回來」的要求相反。

## 已知代價與不做

- 小模型對「接在使用者訊息後面的系統附註」與「系統提示尾巴的規則」的服從程度可能不同：關閉開關即回到舊版面；真模型待實測。
- 對話紀錄滿 6 輪之後，每輪丟最舊的一對，對話紀錄那段的前綴仍會每輪變一次（只影響對話紀錄，不影響系統提示＋工具說明）。
- 卡片結果在記憶裡是記號、組訊息時用這一輪的分隔符包起來（`_expand`），有卡片結果的那幾則每輪不同。
- Qwen3.5 這類混合架構（線性注意力＋少數注意力層）在 llama.cpp 的前綴重用靠 context checkpoint，重用程度依伺服器版本，待實測。
- 關思考會讓會思考的模型在難題上變弱；擁有者可用 `llm.think: true` 開回來。

## 測試怎麼守

`tests/test_stable_prefix.py`（六次請求系統提示一字不差、同一輪前一次是下一次的開頭、跨輪對話紀錄逐字相同、本輪資訊在最後一則
而且時間在最後一行、工具結果用同一組分隔符、記憶只記原話、soul 不進系統提示、context 預算從使用者那一則拿掉 soul、關掉＝舊版面、
頻道 AI 不開）；`tests/test_llm_efficiency.py`（`llm.prompt_cache`／`llm.keep_alive` 設定檢查、Anthropic 預設帶快取標記與讀回快取用量、
關掉＝舊的請求本體、代理不認得就拿掉再送一次、Ollama 只有設了才送 keep_alive、`llm.think: true` 不關思考、OpenAI 相容的 Qwen3 送
`chat_template_kwargs` 而別的模型不送、伺服器不認得就拿掉、kind=source 補的欄位不蓋使用者寫的）；`tests/test_context.py`
（沒有預算也有 12000 字上限、伺服器回報的預算算數、明寫 0 照舊不限）；`tests/test_loop_opts.py`（新開關的預設）。
既有測試（`conftest.make_bot`）預設關掉穩定開頭，照舊檢查舊版面。
