# ADR 0059：AI 問使用者時，選項畫成按鈕，最後一定有〔我自己輸入〕

- 日期：2026-12-08
- 狀態：已實作（分支 `claude/exciting-hawking-d1ik9u`；沒在真的 Telegram／Discord 上按過，見「真機待測」）
- 被修訂：[0079](0079-ask-rules-and-trigger-conflicts.md)（按鈕帶編號、可以標建議、只打號碼或選項原字＝按那一顆、新題明說取代舊題）
- 修訂：[0011](0011-cannot-do-exit.md)（多一個同類的內部工具）、[0048](0048-turn-kernel.md) §5（多一個出口 `asked`）、
  [0054](0054-agent-loop-a-pack.md)（`agent` 區塊多一個開關）
- 程式：`src/synox/agent/ask.py`（新）、`src/synox/agent/loop.py`（`_ask_user`）、`src/synox/agent/tools.py`（`ASK_USER`／`ask_spec`）、
  `src/synox/agent/__init__.py`（綁按鈕、`AgentFallback.handle` 認回覆）、`src/synox/agent/prompt.py`、`src/synox/agent/kernel.py`、
  `src/synox/agent/toolpick.py`、`src/synox/agent/delegate.py`、`src/synox/agent/quote.py`、`src/synox/app.py`、
  `src/synox/discord/__init__.py`、`src/synox/web/server.py`、`src/synox/web/static/app.html`、`src/synox/config.py`
- 測試：`tests/test_ask_buttons.py`、`tests/test_turn_exits.py`（E22）

## 背景

真實的對話：AI 記錯了帳，接著回了一大段——

> 方案一（推薦）：先刪錯再重記……
> 方案二：直接修正（會多一筆）……
> 你希望我用哪種方式處理？或者你可以直接告訴我……

使用者得自己打「方案一」。擁有者要的是：問題一句、選項畫成按鈕、按了就等於他回答了；選項以外的答案有一顆〔我自己輸入〕。

找過現有的機制（**已查證**，這一版的 `src/synox/agent/`）：

- **沒有**「AI 問使用者」的工具。系統提示第 2 層甚至寫著「有幾種做法時簡短列出讓使用者選」——那一大段就是照這一條寫的。
- 核准卡（`approve.py`）、備援「先問我」卡（`fallback_card.py`）、狀態卡〔⏹ 停〕（`stop.py`）都是「按鈕綁一個節點、Pending 有主人有期限」的同一種做法；
  核准卡按了之後叫醒 AI（`wake.py`，ADR 0038）。
- 內部工具的出口：`system__cannot_do`（ADR 0011）——不是節點、不經 `ai_decision`、呼叫它＝這一輪結束。
- 「回覆某一則」（`quote.py`）：網頁有；引用的原文包在這一輪的分隔符裡（資料，不是指令）。Telegram／Discord 的回覆目前不帶給 AI
  （vendor 的 `parse_update` 不讀 `reply_to_message`；ADR 0051 的 `steer.with_message_id` 已經示範過在最外層包 `dispatch` 拿 update 裡的欄位）。

所以這一版**不另做一套**：問題＝跟 `system__cannot_do` 同類的內部工具與出口；按鈕＝跟核准卡同一種 Pending（有主人、有期限、用一次）；
答案＝**人話的一輪**（跟打字同一條路：`reserve` → `start_turn` → `run_turn`），問題原文用「回覆某一則」的引用帶給 AI。

## 決定

### 1. 內部工具 `system__ask_user`

| 項目 | 決定 |
|---|---|
| 參數 | `question`（字串，必填，最多 300 字）、`options`（字串清單，最多 5 個，每個最多 40 字） |
| 給不給 | `agent.ask_buttons`（`AGENT_LOOP_DEFAULTS`，有 `agent` 區塊而沒寫＝開；`AgentLoop(agent=None)`＝關＝工具清單、提示一字不變）**而且**這一輪有指令工具、是私訊（`chat_id` 就是這個人）、不是頻道 AI、不是子輪 |
| 權限 | 不是節點、不經 `ai_decision`（跟 `system__cannot_do` 一樣什麼都不能做）。挑工具（ADR 0014）永遠保留它；子輪拿不到也叫不到 |
| 呼叫之後 | 送一則「問題＋按鈕」，記進對話記憶（問題＋選項的字），**這一輪結束**（出口 `asked`，E22）。同一步後面的呼叫不執行 |
| 參數不對 | 不出口：一句話交回 AI（跟第 4 關一樣），這一輪照常 |

系統提示：有給這個工具時，第 2 層那一條換成「有幾種做法時不要替他決定：呼叫 `system__ask_user`，問題寫一句、每個做法寫成一個短選項（系統畫成按鈕）；
不要在回覆裡寫成一大段再問他要哪一種」。沒給＝原文一字不變。

### 2. 選項是 AI 寫的字：當資料處理

`ask.clean()`，在送出之前：

- 每個選項壓成一行（控制字元、換行換成空白）、去頭尾空白、超過 40 字截斷加「…」；空的、跟〔我自己輸入〕同字的、重複的（不分大小寫）拿掉；最多留 5 個。
- **像驗證碼的拿掉**：拿掉空白之後有連續 6 位以上數字的選項整個不放（「123456」「123 456」；驗證碼永遠不經 AI，ADR 0025；
  按鈕的答案不經 `intercept_code`，所以在這裡擋）。日期「2026-12-08」、「1,000,000 元」不算。代價：「1000000 元」這種選項不會出現。
- 有偽造分隔符（`⟦`、`⟧`）的拿掉；遮掉已存的 secret 與 token 樣式（`loop._masked`），**被遮過的選項整個拿掉**（不把半個密鑰畫成按鈕）。
- 問題本身：同樣遮 secret、最多 300 字；完成宣稱檢查照樣跑（「已經刪好了，還要…？」這一句沒有證據＝不送，一句話交回 AI）。
- 畫按鈕的字一律純文字：Telegram 不帶 `parse_mode`、Discord `allowed_mentions` 不解析、網頁 `textContent`（各通道原本就這樣）。
- 按鈕的 `callback_data` 只帶隨機 token 與序號（`agent_ask:p:<token>:<i>`、`agent_ask:t:<token>`），**選項的字不進 callback_data**，
  按下去時從伺服器記的那一份拿。
- log 只寫個數與長度，不寫字。

### 3. 按鈕

- 一個選項一列；最後一列是〔✏️ 我自己輸入〕。超過 Discord 的 5 列時，〔我自己輸入〕併進最後一列（永遠在）。
- 按鈕綁在 **`agent.ai`**（跟私訊打字給 AI 同一個節點；不是 `agent.ai_approve`）：dispatcher 先以按的人身分 `authorize`，過了才到這裡。
- 問題記在 `AskDesk`（`app.extras["synox_ask_desk"]`）：隨機 token、主人（問的那個人）、哪個聊天、哪個通道（`channel_name`＋網頁的那一段對話）、
  期限 `ASK_TTL`＝30 分鐘。**只在記憶體**：重開之後舊按鈕一律「過期」。所以**沒有新的資料檔、不用版本號**（ADR 0044 不適用）。
- 同一段對話又問了新的問題：舊的那一題（與它的〔我自己輸入〕）作廢。
- **別人按**：只回「這不是你的按鈕。」、不拿掉按鈕、不作廢問題（跟核准卡一樣）。聊天或對話段對不上也一樣不收。
- **過期、作廢、已經回答過**：回一句「⌛ 這個問題已經過期了（或回答過了）。要繼續的話直接跟我說。」、拿掉按鈕，**不叫 AI**。

按了選項：

1. 問題拿走（用一次就沒了）；那則訊息改成原文＋「👉 你選了：<選項>」、按鈕拿掉（網頁本來就會記「你按了「…」」，只拿掉按鈕）。
2. 開**人話的一輪**：說的話＝選項的字，引用＝問題原文（`Quote("ask", 問題)`，包進這一輪的分隔符）。走的路跟打字一樣
   （`loop.reserve` → `start_turn` → `policy.run_as(bot, loop.run_turn, …)`）：額度、插話佇列、`ai_decision`、第 4 關、核准卡、完成宣稱檢查全部照舊；
   叫醒次數歸零（這就是人說了一句話）。

按了〔我自己輸入〕：

1. 問題拿走、按鈕拿掉；送一則「我正在聽」：

   > ✏️ 我正在聽：請「回覆」這一則訊息，打你的答案。
   > 沒有回覆這一則、直接打字的話，我會當成新的話，不會接上剛才的問題。
   > （每個通道多一行怎麼回覆）

2. 這一則的 message id 記成「在等回覆」（同一個主人、聊天、通道，期限 30 分鐘）。
3. 各通道的「幫他按好回覆」：
   - **Telegram**：`reply_markup={"force_reply": true, "input_field_placeholder": "回覆這一則：打你的答案"}`（客戶端自動進入回覆這一則）。
   - **Discord**：沒有 bot 能用的 force reply；只有字（「滑鼠移到這則按『回覆』，手機長按選『回覆』」）。
   - **網頁**：按鈕的回應多帶 `listen: {id, text}`，畫面把輸入框接成「回覆這一則」並 focus（`startReply`，原本的回覆功能）。

### 4. 回覆接上問題

`AgentFallback.handle`（私訊打字給 AI 的唯一入口）的順序：

1. `intercept_code`（6 位數＝驗證碼，**永遠第一**，不變）；
2. **新**：這則訊息是在回覆哪一則（Telegram：`message.reply_to_message.message_id`；Discord：`message_reference.message_id`；網頁：`reply_to`）
   → 對得上「在等回覆」的那一則（同一個人、同一個聊天、同一個通道、沒過期）＝拿走，這一輪帶 `quote=Quote("ask", 問題)`；
3. 插話（ADR 0051）：接上問題的這一句**不插進正在跑的那一輪**，排進佇列（跟帶引用的訊息一樣）；
4. 照舊開一輪。

沒有回覆那一則（一般的訊息）＝**不是答案**：照一般的新訊息處理，「在等回覆」留著直到過期。回覆的是指令（`/…`）一樣不算（dispatcher 先接走）。

Telegram 與 Discord 的「回覆哪一則」只放在一個 contextvar（`ask.set_reply_to`），收訊那一刻設、dispatch 完清：
Telegram 在 `app.build` 包最外層的 `dispatch`（`ask.install_entry`，跟 `steer.install_entry` 同一個做法，vendor 不改）；Discord 在 `on_dispatch`。
這個值只拿來比對「在等回覆」的 id，**不給 AI、不改其他任何回覆的行為**。

### 5. 給 AI 的樣子

`quote.WHO` 多一種 `ask`：「你（SYNOX）剛才問使用者的問題；這則訊息就是他的回答（按了選項或自己打的）」。原文（問題）照「回覆某一則」包進這一輪的分隔符；
使用者的答案是他自己說的話（不包）。記憶裡留一行記號（`memory_line`），跟引用一樣。網頁的對話紀錄裡 `from` 只有 bot／me／note，
所以 `ask` 只有 SYNOX 自己能放，不能從網頁偽造。

### 6. 不變的事

- **答案永遠是一則人話**：不執行任何動作、不按任何卡。危險的動作照舊 `ai_decision`＋核准卡（核准卡、按鈕、`agent_ok:` 前綴一字不改）。
  就算選項寫的是「確定刪除全部」，按下去也只是使用者說了這句話，AI 要刪照樣出核准卡。
- 選項的字不會被當成指令：答案直接進 `run_turn`，不經 dispatcher（「/note_clear」這種選項只是一句話）。
- 關掉（`agent.ask_buttons: false`、`AgentLoop(agent=None)`、頻道 AI、子輪）：工具清單、系統提示、出口一字不變。
- ADR 0058 的重複呼叫防護、0054 的「先說話再出卡」不動；問題之前 AI 寫的字照 0054 收著，過閘門後放在問題前面。

## 出口

| 代號 | 什麼時候 | 送什麼 | 記憶 |
|---|---|---|---|
| E22 `asked` | AI 呼叫 `system__ask_user` 而且參數過關 | 一則：（收著的字＋）問題，帶按鈕 | 使用者原話 → 問題＋「（選項：A／B；也可以自己輸入。等使用者回答）」 |

延後工作（ADR 0053）的 `DeferredHook.SUCCESS` 算它（這一輪有回應了）。

## 已知代價與不做

- 重開 SYNOX 之後，還沒回答的問題全部過期（跟核准卡一樣只在記憶體）。
- 回覆「問題那一則」本身不算（只有「我正在聽」那一則算）：規則只有一條，字上寫清楚。
- Telegram／Discord 一般的「回覆某一則」仍然不帶給 AI（這一版只認「我正在聽」）。
- 像驗證碼的數字選項會被拿掉（見 §2）。
- 問題沒有被回答時不提醒、不叫醒 AI（過期就是按不動）。

## 真機待測

- Telegram：force reply 有沒有自動進入回覆、placeholder 有沒有出現；按選項之後原訊息改字＋按鈕消失；手機與桌面版。
- Discord：5 個選項＋〔我自己輸入〕的排法；回覆「我正在聽」那一則時 `message_reference` 有帶到。
- 網頁：按〔我自己輸入〕之後輸入框接成回覆並 focus。
