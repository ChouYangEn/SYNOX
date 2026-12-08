# ADR 0015：Context 預算：估算與 Qwen-Agent 式分級截斷

- 日期：2026-11-13
- 狀態：已採用（分支 `feat/small_model_harness`）
- 依據：研究交接書前 8 項的第 6 項（卡片 E1、E2、E5）
- 程式：`src/synox/agent/context.py`（`estimate`、`fit`、`note_text`、`context_limit`）、`src/synox/agent/loop.py`（`_fit`、`_budget_note`）

## 決定

1. 預算上限＝`llm.context_size`（ADR 0007 的同一個鍵；kind=local 以外的來源也收）。**沒設＝不裁**，跟以前一樣。
   預算＝context_size − 回覆上限（`llm.max_tokens`）− 工具規格的估算。
2. `estimate`：CJK 字 1、其他每 4 字 1、×1.15（留 15%）；每則訊息另加 4。只是粗估，偏保守。
3. `fit` 的順序（Qwen-Agent `_truncate_input_messages_roughly`）：丟最舊的歷史（使用者／AI 成對）→ 這一輪除最後一則以外的工具結果
   換成「（省略）」→ 截最後一則工具結果（保頭 2/3、尾 1/3）→ 拿掉系統提示裡的 soul.md 區塊。系統提示其他部分與這一輪使用者說的話不裁；
   都做完還超過＝`over`，照送並告訴使用者。
4. 每次 `adapter.chat` 前對**副本**套用（對話紀錄 append-only，E5）；步數總結那次也套用。
5. **不靜默**：每次有裁就 `logging.warning("[AGENT] context budget: …")`；這一輪結束時另送一則「⚠️ 對話超過 context 預算…省略了：…」
   （不進對話記憶）。ADR 0007 的伺服器端截斷提醒照舊。

## 跟規格不同

- 規格的 limit 寫 `llm.num_ctx`／`llm.context_tokens`；SYNOX 已有 `llm.context_size`（ADR 0007），沿用它，不另開鍵。
- 第 (4) 步規格寫「裁 soul block」；soul 包在分隔符裡，從中間裁會弄壞結尾的分隔符，所以整段拿掉換成一行說明。
- 沒做 Qwen-Agent「system 佔滿預算直接拒」：照送並告訴使用者（拒絕＝整輪沒回應，對個人助理更糟）。

### 2026-12-04：預算可以來自猜值或學到的值（[ADR 0055](0055-context-window-auto.md)）

`llm.context_size` 沒寫時，預算照舊先問 `adapter.loaded_context()` 再問 `adapter.server_context()`，但現在 LLOP 與 `local/*` 來源、
`kind=local` 的所有伺服器都會回數字：`loaded_context()` 只回確切值（伺服器回報、錯誤解析出的數字），`server_context()` 回保守的
猜值或從錯誤／成功學到的上下限（例如 LLOP 讀不到時 8192）。所以「沒設 `context_size`＝不裁」對這些來源不再成立；雲端與 Claude Code
照舊回 None、不裁。loop 本身沒改。

### 2026-12-08：這一輪的工具結果有保底（[ADR 0058](0058-turn-results-room-and-repeat-calls.md)）

`fit` 多一個參數 `turn_room`：第 3 點裡「省略這一輪較早的工具結果」「截最後一則」的目標從「預算」改成
`max(預算, 這一輪砍不掉的部分 + turn_room)`；`loop._fit` 給 `min(context ÷ 8, 回覆上限 ÷ 2)`。預算比「砍不掉的部分＋保底」寬時一個字都不變；
不夠時（小 context 的本地模型：回覆上限 4096＋工具規格就吃掉大半個 8192）不再把這一輪剛查到的結果全部換成省略。
丟舊對話、拿掉 soul、`over` 的判斷與給使用者的提醒不變。「（省略）」那一行改成「（較早的工具結果，為了省空間省略了；這個呼叫已經執行過）」。
每一次的數字寫進追蹤檔的 `context.fit`。

### 2026-12-08：同樣的提醒 12 小時內只送一次

擁有者回饋：8192 的分享模型每一輪都跳「⚠️ 對話超過 context 預算」，但處理上幾乎沒有出問題；而且分享的伺服器 SYNOX 改不了它的 context。
所以「截斷不靜默」改成：同一個聊天、同樣的狀況（上限、來源、是不是還超過）`loop.NOTE_EVERY_S`（12 小時）內只送一次，
提醒尾巴多一句「SYNOX 照常運作；同樣的提醒 12 小時內不會再跳」。狀況一變（換模型、context 變大）馬上再送；重開 SYNOX 也會再送一次
（只記在記憶體，不寫檔）。log 與追蹤檔的 `context.fit` 每一步照記，預算的算法不變。
