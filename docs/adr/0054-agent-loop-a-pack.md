# ADR 0054：一輪的幾個小改——工具呼叫前的字不掉、先說話再出卡、擋偽造分隔符、未知例外只給一句、答案兩條要求、卡過期記進記憶；loop 清理

- 日期：2026-12-04
- 狀態：已實作（分支 `feat/agent-loop-a-pack`）
- 基準：分支 `main`，開工時 commit `1a5913a`、交件前 rebase 到 `6176ab0`（已含 [0048](0048-turn-kernel.md) 拆步驟、[0051](0051-steering-and-stop.md) 插話與中斷、[0053](0053-deferred-ai-work.md) 延後工作）。
- 來源：交辦單 [`docs/handoff/20261204-020000-agent-loop-sync-from-predecessor.md`](../handoff/20261204-020000-agent-loop-sync-from-predecessor.md) 的「A 包」
  （差異表 #1、#2、#7 前半、#10 小改、#11、#14＋loop 清理清單；Q0＝A、Q2＝B）。前身專案的行為只當規格參考，程式與原文不搬。
- 相關：[0008](0008-completion-guard.md)（完成宣稱閘門）、[0011](0011-cannot-do-exit.md)、[0017](0017-tail-rules-and-time-last.md)、
  [0036](0036-triangle-review.md)（這次補了教訓一節）、[0037](0037-approval-cards-upgrade.md)、[0046](0046-llm-source-tree-and-waterfall.md)、
  [0050](0050-turn-delivery-status-card.md)（送出順序）。

## 背景

前身專案的 agent loop 後來改了很多；交辦單把差異逐項比過，這一批先做「屬於核心、跟特定聊天軟體無關、不花錢、範圍小」的幾項（A 包），
其他（面板只給 AI 看、另一個模型驗收、每句安檢、附件寫入一律出卡、重開後撿回記憶）等擁有者決定，見交辦單 Q1～Q5。

## 決定

每一項都有自己的開關，放在 config 的 `agent` 區塊（**只有寫了才放進來**，跟 0051、0053 一樣；`config.AGENT_LOOP_DEFAULTS`）：

| 鍵 | 預設 | 做什麼 | 頻道 AI |
|---|---|---|---|
| `keep_text` | `true` | 同一步有字又有工具呼叫時字不掉；停在核准卡那一輪先說話再出卡（§1） | 關 |
| `forged_marks` | `true` | 使用者原話裡有偽造的 SYNOX 分隔符＝不交給 AI（§2） | 關 |
| `plain_errors` | `true` | 未知例外只給固定一句、細節進 log（§3） | 開 |
| `answer_rules` | `true` | 系統提示多答案的兩條要求（§4） | 不適用（頻道 AI 用自己的提示） |
| `note_expired` | `true` | AI 發的核准卡過期沒人按＝記一筆進 AI 記憶（§5） | 不適用（頻道 AI 不發卡） |

`AgentLoop.opt(key)`：loop 沒有 `agent` 區塊（`None`／`{}`：測試、評測裡沒給、臨時建的 loop）＝關；有區塊而沒寫＝預設（開）。
**每一個關掉都跟以前一字不差**（送的字、順序、記憶、系統提示）。`config.json` 的 `schema_version` 不升（只加不改的選填鍵，同 0048 §7）。

### 1. 工具呼叫之前寫的字（`keep_text`，`agent/said.py`）

模型常常先寫一段答案再呼叫工具，最後只回一句「記好了」。以前那段字只進這一輪的 messages、不給人看（AI 卻以為人看過了）；
停在核准卡那一輪 AI 說的話也整段丟掉。

- 有工具呼叫的那一步寫的字先收著（`TurnState.earlier`／`current`）。
- **E13 回答**：收著的字放在最後回答前面一起送（同一則、經 `say`、空行隔開），記憶記送出的整則。
- **E14 做不到**：同上，放在「做不到：…」前面。
- **E15 出卡**：**卡送出之前**先送一則（經 `say`），記憶記「說的話＋換行＋`carded_note`」。順序跟 [0050](0050-turn-delivery-status-card.md) 的
  「答案 → 面板 → 核准卡」同一個方向（0050 還沒實作；之後它的送出匣接手時，這一則就是送出匣裡的「答案」）。
  - loop 自己出的卡（`_card_or_run`）：叫 `desk.request` 之前先說；
  - 工具執行中要確認（needs_confirm，經 `ApprovalDesk.request(CaptureApi)`）與提議習慣的卡：送卡之前叫 `capture.announce_card(api)`；
  - 沒叫 `announce_card` 的工具自己畫的卡：字補在卡**後面**（不丟）。
- 前幾步太短的字（`said.MIN_EARLIER`＝60 字以下，例如「我查一下。」）是過場、不放；出卡／做不到那一步自己的字不管長短都算。已經包含在最後那則裡的不重複。
- **每一段都過同一套閘門**（`claim_verdict`：完成宣稱＋未來承諾，證據帳本用當下的；出卡那一刻多算這一張卡＝走到確認卡算 ok，跟出卡後的帳本一樣）。
  被擋（REJECT）的那一段不送——跟以前一樣不給人看，不會因為「是之前寫的」繞過閘門。
- 其他出口（E06 額度、E07～E09 叫不動、E10 叫醒沒事、E11／E12 閘門、E16 連續失敗、E17 步數用完、E19／E20 叫停）照舊不送收著的字。

### 2. 偽造的分隔符（`forged_marks`，`delimit.forged_input`）

- 判斷：「⟦」後面接 SYNOX 的任何標記（`⟦SYNOX-TOOL-…⟧`、`⟦/SYNOX-USER-…⟧`、頻道的 `⟦SYNOX-MSG-…⟧`），或沒有括號但帶一段像 nonce 的字
  （`SYNOX-TOOL-k3f9a0qz`）。平常會打的「SYNOX tool」「synox-tools」「[SYNOX]」不算。只是字串比對，**不叫任何模型**（每句叫模型安檢是 Q3，沒做）。
- 私訊／網頁的一輪開頭（`_run_turn_inner`，在額度檢查之前）命中＝**照資料處理**：不叫模型、不寫 AI 記憶、記一行 WARNING（只記長度）、
  回一句固定的話 `loop.FORGED_INPUT`，新出口 **E21 `forged_input`**。
- 輪中插話（[0051](0051-steering-and-stop.md)）用同一個判斷：命中的那句不包進 `⟦SYNOX-USER-<nonce>⟧`、不接進正在跑的那一輪，照常排成下一輪
  （`steer.offer` 回 `QUEUED`），下一輪開頭一樣擋下。這樣「接進這一輪」與「開新的一輪」只有一個判斷、一種回應。

### 3. 未知例外（`plain_errors`）

- adapter 丟了**不是** `LLMError` 的例外（E09）：畫面只有固定一句 `loop.CRASH_TEXT`；例外帶著 llm 層的錯誤種類（`.kind`）就照種類說人話
  （`synox.llm.kinds.message_for`，**只讀**，不改 llm 模組）。類別名與原文照舊進 `logging.exception`；追蹤的 `exit_detail` 照舊是類別名（追蹤不寫訊息，0048 §6）。
- 兩段式看圖模型丟了不是 `LLMError` 的例外：`loop.VISION_CRASH`，細節進 log。
- **`LLMError` 不經這裡**（E07、E08、0053 接在後面的「⏰ 這句先排著…」）：那些字本來就是 llm 層寫好的人話，延後工作那一行照舊出現。

### 4. 答案的兩條要求（`answer_rules`，`prompt.CONDUCT_ANSWER`）

第 2 層承諾規則後面多兩條（7、8）：這一輪有寫入時回答裡一行一筆列出改了哪幾筆；不是工具查到的數字要標「估計」。
放在第 2 層，多輪之間仍逐字相同（prefix cache 不受影響），長度仍在 `CONDUCT_MAX` 內。`prompt.conduct`／`head` 的新參數預設 `False`。

### 5. 卡過期記進 AI 記憶（`note_expired`）

以前 AI 發的卡過期了完全沒告訴 AI（按了才知道過期；AI 下一輪以為還在等）。現在記一筆「確認卡的結果」
（`loop.EXPIRED_NOTE`：「確認卡過期了，沒有執行：<指令>…」）進那張卡的那段對話（網頁記進那一段；卡的 payload 多記 `thread`）：

- 本人按到過期的 AI 卡：給人看的字照舊（`approve.EXPIRED`），同時馬上記；別人按的不記。
- 開輪（`run_turn`／`wake_turn`）時：這個 AI 發給這個人、過期沒人按的卡，一張記一筆，只記一次（`ApprovalDesk.take_expired`）。
- SDK 的 `Pending.put` 會默默清掉過期的卡：SYNOX 的 `Cards` 在清之前把 AI 發的收起來（只在記憶體，最多 `KEEP_EXPIRED`＝50 張）。不改 vendor。
- 不做：主動在過期那一刻通知人、重發、收回、編號（[0037](0037-approval-cards-upgrade.md) 第 4 階段）。

### 6. loop 清理（不改行為，沒有開關）

| 交辦單的項目 | 在 `main`（`1a5913a`）還成立嗎 | 做了什麼 |
|---|---|---|
| 死碼 `cannot_do_line`、`time_line`、`WEEKDAYS`、`HIDDEN_GROUPS` 轉出、重複的 `import json as _json` | 成立 | 拿掉（`prompt.time_line` 本身照舊在、有人用） |
| `_turn_body` 裡沒用到的 `registry` | **不成立**：0048 拆步驟時已經沒了 | — |
| 舊名轉接 `tail_rules`、`TAIL_HEAD`、`head_lines` | 成立 | 拿掉；測試改指 `prompt.TAIL_HEAD`／`prompt.turn_rules`，頻道 AI 的提示不再叫 `head_lines`（它本來就回 `[]`） |
| `_call_tool` 與 `call_schema_tool` 的「出卡或用 CaptureApi 執行」 | 成立 | 收成 `_card_or_run` |
| `run_turn` 與 `_image_turn` 各組一次 `files`／`quote` | 成立（`run_turn` 那一份在 0051 搬到 `_run_turn_inner`） | 收成 `_extra_kw` |
| `reset()` 不清 `_card_results`、`_locks` 只增不減 | 成立 | 拿掉那份記憶裡的卡片結果；鎖沒人拿著才拿掉（有一輪正拿著就留著） |
| `_ctx.ledger`、`_ctx.receipts` 輪結束不清 | 成立 | 改在開輪時清（主輪才清；收尾不清，評測的 `last_ledger()` 要讀剛跑完的那一輪） |
| 讀 `self.history[key]` 替已刪的段重建空項目 | 成立（`_prepare`） | 改成 `.get(key, [])`；`remember` 照舊會建（真的要寫） |

## 跟 [0048](0048-turn-kernel.md) §5 出口清單不一樣的地方（刻意的行為改變；開關都開著時）

| 出口 | 以前 | 現在 | 開關 |
|---|---|---|---|
| E13 `answered` | say：`said.strip() or "（AI 沒有說話）"` | say：前幾步收著的字（夠長、過閘門）＋空行＋同上；沒有收著的字＝一字不差 | `keep_text` |
| E14 `cannot_do` | say：`做不到：…` | say：收著的字（含這一步的）＋空行＋`做不到：…`；記憶記整則 | `keep_text` |
| E15 `carded` | 卡在 `call_tool` 裡送；AI 同一個回覆裡說的話不送；記憶 `carded_note` | **先** say AI 已寫的字（含前幾步收著的），**再**出卡；記憶「說的字＋換行＋`carded_note`」；沒有字＝一字不差 | `keep_text` |
| E09 `adapter_crash` | raw：`⚠️ AI 出錯了：{型別}: {e}` | raw：`CRASH_TEXT`（有 `.kind`＝`⚠️ AI 沒有回應：`＋種類的人話）；log 照舊 | `plain_errors` |
| E05 `vision_failed`（非 LLMError） | raw：`⚠️ 看圖模型沒有回應：{型別}` | raw：`VISION_CRASH` | `plain_errors` |
| 新 **E21** `forged_input` | （沒有這個出口，照常叫 AI） | raw：`FORGED_INPUT`；不叫模型；記憶不寫 | `forged_marks` |
| 開輪前 | — | AI 發的過期卡各記一筆「確認卡的結果」（不送任何訊息） | `note_expired` |

`tests/test_turn_exits.py`：E09、E15 的斷言改成新的樣子，並各加一題「開關關掉＝跟 0048 §5 一字不差」。凍結名單裡的測試一個斷言都沒改。
[0050](0050-turn-delivery-status-card.md)「不做的」裡「核准卡出卡那一輪 AI 說的話照舊不送（另議）」由這一份決定：送，排在卡前面。

## 為什麼不選別的

- **搬整個送出匣（前身專案的做法）**：那是 0050 的範圍（狀態卡、響不響、面板延後）。這裡只要「字不掉、字在卡前面」，在出卡的那一刻先送就做得到，
  之後 0050 實作時把這一則交給送出匣排就好，順序一致。
- **每一步的字當場送（像串流旁白）**：前身專案試過，中間過程太亂；所以只在這一輪結束（或出卡）時合成一則，太短的過場不放。
- **收著的字不過閘門**：會變成繞過完成宣稱閘門的後門（AI 在工具呼叫那一步先說「已經記下了」）。所以每段都照最後回答的規則過一次，被擋就不送。
- **偽造分隔符時改成包起來照常叫 AI**：SYNOX 的私訊原話本來沒有包，包起來等於改提示結構（影響評測與 prefix cache）；擋下＋一句話最簡單、不花錢，
  一般人也不會打出「⟦SYNOX-」。要包原話、或每句叫模型安檢，留給 Q3。
- **把所有 LLMError 也換成固定一句**：那些字是 llm 層照錯誤種類寫好的人話（0046），也是 0053 延後工作那一行的前一半；換掉反而少了「下一步怎麼做」。
- **卡過期時用計時器主動通知**：要多一條背景工作、而且人不一定想被叫；AI 需要知道的時間點是「下一輪開始前」，在開輪時補記就夠了。

## 不做的（交辦單的待決題，擁有者沒選）

- Q1 面板只給 AI 看、Q3 每句叫模型安檢、Q4 附件來的寫入一律出卡、Q5 重開後撿回最近幾輪（跟 [0049](0049-agent-memory-store.md) 的保管箱存檔是不同做法，以 0049 為準，另案）。
- 不動 llm／llop／vault／ntu_easy_llm、不改 `vendor/isdtelekit/`、不升版號。

## 測試

`tests/test_loop_cleanup.py`（清理與記憶鍵）、`tests/test_loop_opts.py`（開關的解析與 `opt`）、`tests/test_keep_text.py`、`tests/test_forged_input.py`、
`tests/test_plain_errors.py`、`tests/test_answer_rules.py`、`tests/test_card_expired_note.py`；`tests/test_turn_exits.py` 的 E09、E15 見上。
全部假資料、FakeAdapter、`no_sockets`，不叫真的 AI。真機要試的（網頁與聊天通道「先說話再出卡」）寫在 `HumanTestList.md`。
