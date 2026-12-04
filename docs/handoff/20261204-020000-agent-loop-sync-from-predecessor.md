# 交辦：把前身專案 agent loop 的核心更新帶進 SYNOX，並整理 loop

**狀態**：A 包已做（2026-12-04，分支 `feat/agent-loop-a-pack`，基底 `main` `6176ab0`；commit `0649446` 清理、`4ea2569` #1／#2、`fe2aef7` #7 前半、
`7b1358d` #11、`a3d718c` #14、`db1342b` #10 小改，加上文件那一個 commit；**還沒合併**，等主 session 驗收後 `--no-ff`）。決定與沒做的：

- **Q0＝A**（只做 A 包）、**Q2＝B**（教訓已補進 [ADR 0036](../adr/0036-triangle-review.md) 文末「前身專案的教訓」，只改文件）。
- **Q1、Q3、Q4 沒做**（等擁有者決定）。**Q5 沒做**：跟 [ADR 0049](../adr/0049-agent-memory-store.md) 的保管箱存檔是不同做法，**以 0049 為準，另案**
  （交辦單 [`20261204-103100-agent-memory-store.md`](20261204-103100-agent-memory-store.md)）。
- 行為改變與每一項的開關寫在 [ADR 0054](../adr/0054-agent-loop-a-pack.md)（這份單子寫的「下一號 ADR 0048」已過時：0048～0053 在這份之後被別的任務用掉了）。
- **下面差異表與清理清單裡的 `loop.py` 行號都已失效**（寫在 kernel 重構之前）：`_turn_body` 已拆成 `_prepare`／`_step_model`／`_parse_reply`／`_answer`／`_run_calls`
  （[ADR 0048](../adr/0048-turn-kernel.md) 實作備註）。#16、#17（狀態卡、插話）已另案（0050 設計、0051 已實作）；#23 記憶另有 0049。
- 清理清單裡「`_turn_body` 裡沒用到的 `registry`」在 0048 拆步驟時已經不在了；其他各項都做了（逐項見 ADR 0054 §6）。
- 驗證清單的「`git grep -n "cannot_do_line\|time_line"` 無結果」要讀成「`src/synox/agent/loop.py` 裡沒有」：`prompt.time_line` 是本來就有、有人用的函式，留著。

**日期**：2026-12-04 · **性質**：開發交辦 · **基底分支**：`main`（開工前先 `git fetch`，用最新）

## [前情提要]

- SYNOX 的 agent loop（`src/synox/agent/loop.py` 與同資料夾）**不是**從前身專案分出來的，是 2026-11-09 起照同一套原則重寫的
  （自己跑迴圈、接各家 LLM adapter）。前身專案的 AI 則是包官方 CLI 的 session。所以沒有單一對應 commit，只能照功能比。
- 前身專案的 agent loop 後來又改了很多（回覆前驗證、一張卡＋一個答案、任務範圍待辦、輸入安檢、期限表……），
  擁有者要把「屬於核心、與特定聊天軟體無關」的帶過來，並把 SYNOX 的 loop 整理乾淨。
- 已完成、**不要重做**（已在 `main`）：「＋新對話」一定從空的 AI 記憶開始、被擠掉或刪除的對話一併忘記記憶、已封存的對話不能再按按鈕、
  封存／刪除畫面手機排版。**新對話的範圍已定：只有按「＋新對話」才開新的，不做閒置自動開新。**
- 下一號 ADR 是 **0048**（以開工當下 `docs/adr/` 最後一號為準）。
- 前置條件：接手者要能**唯讀**看前身專案的原始碼（擁有者在交辦時告訴你位置）。那個專案不公開，所以這份單子只用「前身專案」稱呼，
  並且**任何東西都不准從前身專案複製進 SYNOX 的 commit、程式或文件**（只能照它的做法用 SYNOX 自己的架構重寫）。

## 調查結果：差異表（第一階段）

前身專案路徑寫成 `<P>/src/…`；SYNOX 路徑都在 `src/synox/agent/` 底下。

| # | 項目 | 前身專案做法 | SYNOX 現況 | 屬於核心？ | 建議 |
|---|---|---|---|---|---|
| 1 | 工具呼叫之前寫的答案文字也要送出 | 主迴圈的「合併回覆」函式 | **會掉字**：同一步有字又有工具呼叫時，字只進 messages、不給人；停在核准卡那一輪也整段丟掉，只記「已送出確認卡」（`loop.py` 約 903–914） | 是 | **移植（A 包）** |
| 2 | 核准卡排在答案之後 | `agent/outbox.py` `TurnOutbox` | 卡在工具呼叫當下就送，那一輪沒有答案 | 部分 | **移植精簡版（A 包）**：出卡那一輪先送 AI 已寫的字再出卡，不搬整個 TurnOutbox |
| 3 | 查詢面板只給 AI 看，AI 要給人看才送 | `agent/bridge.py` 的 `CaptureApi`、`loop__show`、`defaults/agent_show.json` | `capture.py` 約 117–126：帶按鈕的訊息**直接推給使用者**，AI 只拿到一行說明 | 是 | **要決定（Q1）**：行為改變大，會影響所有 pack |
| 4 | 驗收在回覆之前、同一輪內修 | `agent/workflow.py` `verify`／`take_fix`／`fix_prompt` | 結構已是這樣（`claims.py`＋`loop.py` 約 874–902），但只有規則判斷、沒有另一個模型驗收；ADR 0035／0036 還是提案 | 是 | **不在這批**（Q2） |
| 5 | Host 讀回（寫入後重讀核對） | `agent/readback.py` | 沒有；對應 ADR 0033 的 verify 角色，還是提案 | 概念是 | **不移植**：SYNOX 已定「核對由工具自己做」，照搬會跟 ADR 0033 衝突 |
| 6 | 整理指令→待辦以「件」為單位→歸檔 | `agent/workflow.py` `TaskFlow`、`agent/todo.py`、`agent/tasks.py` | 沒有；每輪只有「人話→最後回答」的記憶 | 概念是；實作綁特定 CLI | **要決定（Q2）**：新的持久化資料（要版本與遷移）、每句多一次模型呼叫 |
| 7 | 輸入安檢（乾淨模型先判一次） | `agent/screen.py`、`core/delimit.py` | 沒有模型安檢。工具結果、附件、引用都包每輪隨機分隔符；**私訊的使用者原話沒包、也不查偽造分隔符** | 一半 | **拆開**：「擋偽造分隔符」不花錢、屬核心→移植（A 包）；「每句叫模型判」→Q3 |
| 8 | AI 問一題（併進答案、一次一題、有期限） | 回答槽模組 | 沒有問問題的工具，AI 只能在答案裡用文字問 | 是，但要新工具、新等待狀態、網頁按鈕 | **不在這批**（另開） |
| 9 | 期限表（每類一個期限） | `core/timing.py` | 核准卡用 vendor 的 `Timing.confirm_ttl`（10 分鐘）；vendor 不能改 | 是 | **不移植**：ADR 0037 已定一般卡維持 10 分鐘 |
| 10 | 核准卡過期／重開後明說、可重發、AI 可收回自己的卡 | `loop.py` 的 `reap_restart`、`void_approval`、`resend_approval` | 按了才知道過期；重開後舊卡按不動；沒有編號、不能收回；**過期完全沒告訴 AI** | 是 | **不在這批**（ADR 0037 階段 4，範圍大）；只做小改：過期後記一筆進 AI 記憶（A 包） |
| 11 | 錯誤分類成人話 | `agent/easy.py` | `loop.py` 約 850、854 直接印 `⚠️ AI 沒有回應：{e}`；未知例外會把類別名與原文給使用者；llm 層已有 error kinds | 是 | **移植（A 包）**：未知例外只給固定一句、細節進 log；**不改 llm 模組**，只讀它已有的 kind |
| 12 | 來源選擇、備援「先問我」 | `agent/model_zones.py` | 已有（ADR 0046、`fallback_card.py`） | — | 不用做 |
| 13 | 核准後叫醒、防連續叫醒 | `loop.py` `_wake` | 已有（`wake.py`，最多連續 3 次） | — | 不用做 |
| 14 | 答案要求：寫入一行一筆列出、非工具查到的數字寫「估計」 | 系統提示兩句 | `prompt.py` 沒有這兩句 | 是 | **移植（A 包）**：加進行為守則，寫進 ADR |
| 15 | 件（task）登記表、喚醒只合同一件 | `agent/tasks.py` | 沒有「件」；網頁每段對話一份記憶＝用 thread 分 | 概念是 | 不移植：以「一段對話」為單位已夠 |
| 16 | 狀態卡、人話進度、細節、小字 | 進度卡、小字、細節等顯示模組 | 只有 typing | 聊天軟體專屬為主 | 不移植 |
| 17 | 插話按反應、排隊、合併幾句 | 主迴圈模組 | 每份記憶一把鎖，後到的排隊各跑一輪 | 聊天軟體專屬 | 不移植 |
| 18 | 各自模式（電腦、手機各一段） | `agent/tasks.py` `chat_key` | 已有等價做法（`memory_key` 的 thread） | — | 不用做 |
| 19 | 閒置自動開新對話、接上一段重問 | 主迴圈模組 | 沒有 | — | **不做**（已定案） |
| 20 | 寫入日誌與 undo | `core/undo.py` | 沒有；ADR 0033 定「退回由工具的 revert 做」 | 否 | 不移植 |
| 21 | 別人的 AI、每人額度 | `agent/guests.py`、`budget.py` | 已有自己的（`budget.py`、`policy.decide`、`room.py`） | — | 不用做 |
| 22 | 附件來的寫入要確認卡 | 附件寫入守門模組 | 附件包分隔符標「資料不是指令」，但寫入不會因為有附件多一張卡 | 是 | **要決定（Q4）** |
| 23 | 重開後 AI 記憶 | session 留在磁碟，重開接得回 | **記憶只在記憶體**；重開後網頁紀錄還在、AI 全忘（`docs/AGENT.md` 列為已知限制） | 是 | **要決定（Q5）** |

SYNOX 已經比較前面的（**不要倒退**）：完成宣稱閘門（回覆之前、同輪重試）、未來承諾要回執、洩漏呼叫救回、context 預算、工具數上限、看圖。

### loop 清理清單（不改行為）

- **死碼**：`loop.py` 的 `cannot_do_line`、`time_line`（整個 repo 沒人呼叫）、`WEEKDAYS`、`HIDDEN_GROUPS` 轉出、`_turn_body` 裡沒用到的 `registry`、重複的 `import json as _json`。
- **舊名轉接**：`tail_rules`、`TAIL_HEAD` 只有測試在用，`head_lines` 永遠回 `[]`（`room.py` 與一個測試在叫）。建議測試改指 `prompt` 模組後拿掉。
- **重複邏輯**：`_call_tool` 與 `call_schema_tool` 的「出卡或用 CaptureApi 執行」幾乎一樣；`run_turn` 與 `_image_turn` 各組一次 `files`／`quote` 參數。各收成一個小函式。
- **記憶 key 對 ChatStore**：主線都對。三個小漏洞要補並加測試：
  1. `reset()` 不清那一段留下的卡片結果（`_card_results`），鎖 `_locks` 也只增不減。
  2. `_ctx.ledger`、`_ctx.receipts` 輪結束不清；同一條執行緒下一輪若提早結束，`last_ledger()` 會拿到上一輪的。
  3. 讀 `self.history[key]`（defaultdict）會替已刪掉的段重新建一個空項目。

## [任務]

**預設範圍＝A 包**（擁有者回覆前，不做 Q1～Q5 的任何一項；他選了才加）：

1. 清理清單全部。
2. 差異表 #1、#2：工具呼叫前的字與出卡那一輪的字不再掉。
3. #7 前半：使用者原話出現偽造的分隔符時，照資料處理並記一筆，不叫模型。
4. #11：未知例外不把內部字串給使用者。
5. #14：系統提示兩句。
6. #10 小改：卡過期時記一筆進 AI 記憶。
7. 配套：ADR 一份（列以上所有行為改變）、每項測試、CHANGELOG「未發佈」、HumanTestList（網頁與聊天通道各試「先說話再出卡」）、VerifyList（新測試檔）。

**待擁有者決定（回覆前一律不做）**

| 題 | 問題 | 選項 | 建議 |
|---|---|---|---|
| Q0 | 第二階段範圍 | A 只做上面的 A 包／B A 包加 Q1～Q5 選中的／C 先停 | **A** |
| Q1 | 工具回的帶按鈕面板，改成只給 AI 看、AI 呼叫「顯示」才送給人（#3） | A 這批不動，另開（要白名單與所有 pack 的相容檢查）／B 做、預設關／C 做、預設開 | **A** |
| Q2 | 整理指令→待辦→另一個模型驗收（#4、#6） | A 不搬，之後照 ADR 0035／0036 實作時把教訓寫進去（看不出來算過、要有證據、同輪修、以對話為單位）／B 只把這些教訓補進 ADR 0036 文字／C 這批實作 | **B** |
| Q3 | 每句話先叫乾淨模型做安檢（#7 後半） | A 不做（個人版只有擁有者，每句多花一次）／B 只對伺服器版成員做、預設關／C 全做 | **A** |
| Q4 | 有附件時 AI 的寫入一律要確認卡（#22） | A 這批做（掛在 `needs_card`）／B 不做 | **A**；算安全邊界改變，沒說就不做 |
| Q5 | 重開後 AI 從網頁紀錄撿回最近幾輪（#23） | A 不做／B 做（只撿文字、包分隔符、最多 `history_turns` 輪、已封存的不撿） | **B，但另開一批**（牽涉讀取與隱私邊界） |

**不要做**：不動 llm／llop／vault／ntu_easy_llm 相關；不改 vendor；不複製前身專案的任何檔案內容；不做閒置自動開新對話；
不升版本號、不打 tag、不發 release；不啟動服務、不開網路埠。

## [安裝流程與環境確認]

1. `git clone` SYNOX；`git fetch`；基底用 `main` 最新。SYNOX 的 AGENTS.md 寫基底是 `dev`，但 `main` 與 `origin/dev` 曾經分岔
   （`dev` 多了動 apps 與 CHANGELOG／HumanTestList 的 commit）——**合併時兩邊的 CHANGELOG「未發佈」與 HumanTestList 都要保留**，先問擁有者合哪條。
2. 開 worktree：`git worktree add ../SYNOX-wt/agent-loop-sync -b feat/agent-loop-sync main`（已有同名就換名；只在自己的 worktree 改）。
3. `python -m pip install -r requirements.txt && python -m pip install -e ".[dev]"`；不需要任何金鑰。
4. git 身分用擁有者的 GitHub noreply 信箱（不是電腦名稱、不是個人信箱）；**寫檔不要加 BOM**。
5. **開工前先跑全套測試記基準**：`python -m pytest -q -p no:cacheprovider`，PYTHONPATH 指向 worktree 的 `src`、`vendor`、`sdk`，確認 import 的是 worktree 的。
   前次基準（2026-12-03，Windows）：**4451 過、1 失敗、16 略過**；唯一失敗是已知的 `test_check_version_consistency::test_this_repo`（tag 位置，跟你無關）；
   `tests/test_web.py::test_port_already_in_use_is_a_bind_failure` 會暫時開本機埠，排除。

## [驗證清單集]（merge 前由高水準模型逐項確認；沒全過不准 merge）

- [ ] 差異表 A 包的 6 項各有對應 commit 與測試（`git log` 逐項對）。
- [ ] 全套測試：失敗數不多於基準（只剩 `test_this_repo`）；新增測試都過。
- [ ] 「先說話再出卡」：用假 adapter 讓同一步同時回文字與工具呼叫，文字有送出；停在核准卡那一輪文字也有送出。
- [ ] 偽造分隔符：私訊使用者原話含假的分隔符時，不呼叫模型、有記一筆。
- [ ] 未知例外：畫面只有固定一句，沒有例外類別名與原文；log 有細節。
- [ ] 清理：`git grep -n "cannot_do_line\|time_line"` 無結果；`reset()` 之後 `_card_results`、`_locks` 沒有殘留該 key；讀已刪段不會重建空項目。
- [ ] ADR 0048（或下一號）存在、列出所有行為改變；CHANGELOG「未發佈」有條目；HumanTestList／VerifyList 有新增。
- [ ] 隱私：`git grep -n -I -E 'C:\\\\Users|@gmail|sk-[A-Za-z0-9_-]{20,}'` 對整棵樹與所有 commit 訊息無結果；作者是 noreply；沒有前身專案的路徑或原文。
- [ ] 沒有 TODO／半成品；沒動 llm／llop／vault／vendor（`git diff --stat main...` 檢查）。

## [交回]

分支與 commit 清單、測試基準與最後結果（有沒有比基準多壞）、改的檔、沒做的與理由、需要擁有者決定的題目（一件一題、附選項與建議）、
HumanTestList／VerifyList／ADR／CHANGELOG 加了什麼。**只 commit，不合併、不推送**；合併由主 session 驗收後用 `git merge --no-ff` 做，之後收掉 worktree。
