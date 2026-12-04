# ADR 0050：一輪的送出——不響的狀態卡、送出順序「答案 → 面板 → 核准卡」

- 日期：2026-12-04
- 狀態：已實作（分支 `feat/turn-outbox`；待決題全照建議：預設關、只延後 cli／mcp 的面板、收卡刪掉；跟契約不一樣的地方見文末「實作備註」）。
  契約原本在分支 `docs/agent-kernel-adr`（只有文件）
- 基準：分支 `main`，commit `6bb79e3`（**已查證**，只讀：`src/synox/agent/loop.py`、`capture.py`、`approve.py`、`fallback_card.py`、
  `src/synox/web/channel.py`、`src/synox/web/chats.py`、`src/synox/discord/rest.py`、`vendor/isdtelekit/telegram/bot_api.py`、`vendor/isdtelekit/host/console.py`）。
- 來源：維護者的私有文件（前身專案 2026-12-01 的「一輪對話」規格：狀態卡、送出順序、出錯只響一則）；只取行為，不搬程式。
- 相關：[0048](0048-turn-kernel.md)（掛點、`TurnContext.outbox`、出口清單）、[0037](0037-approval-cards-upgrade.md)（核准卡升級）、
  [0038](0038-wake-ai-after-card.md)（叫醒）、[0040](0040-notify-lanes.md)（不響的送法）、[0046](0046-llm-source-tree-and-waterfall.md)（備援卡）、
  `docs/presentation.md`（呈現層）。

## 背景

現在 AI 跑一輪的時候，使用者那邊只有通道自己的「輸入中…」（Telegram 有、網頁沒有），一個要跑好幾步的問題可能十幾秒什麼都看不到，
不知道它在做事還是卡住了。另外送出的順序是「誰先產生誰先送」：

- 工具送出的帶按鈕訊息（面板）在工具執行的當下就送（`CaptureApi.send_message`），所以出現在 AI 的答案**上面**，答案反而在最後被擠下去；
- 來源提醒（`⚠️ AI 來源的提醒`）、context 預算的提醒各自一則，而且每一則都會響。

前身專案的規格（使用者很喜歡）：**一般情況聊天裡只多一則答案**；跑的時候最下面有一張**不響**的狀態卡，一行人話寫它在做什麼，
結束就收掉；送出順序「答案 → 面板 → 核准卡」；出錯時只響一則。

## 決定

| # | 題目 | 決定 |
|---|---|---|
| 1 | 開關 | `agent.status_card`（**預設 `false`**，真機驗過再改預設，見待決定）；`agent.status_card_end`：`delete`（預設，收掉）｜`line`（收成一行） |
| 2 | 哪些輪 | 開關開著、**而且這一輪的通道撐得住**（§3）、而且不是頻道 AI。其他情況：沒有卡、也沒有送出匣——**整輪跟現在一模一樣** |
| 3 | 狀態卡 | 一輪一張、不響；兩行：`🤖 <這件事>`＋`<人話的一步>`；只在那一步的字變了才改、兩次至少隔 5 秒；結束收掉（刪不掉就收成一行） |
| 4 | 卡上只有人話 | 「⏳ 準備中」「💭 想一下」「⏳ <功能名稱>…」「📖 看說明」。**不出現**：工具名、參數、第幾步、token、花費、turn id、閘門的判定、重試、試錯 |
| 5 | 送出順序 | 一輪產生的東西先放進送出匣，**輪結束時**照「答案 → 面板 → 核准卡 → 提醒 → 錯誤」送 |
| 6 | 響不響 | 答案響（呈現層照舊，分段時照呈現層）；面板與提醒不響；只有核准卡（沒有答案）時核准卡照舊響；錯誤響。**一輪正常只有一則響** |
| 7 | 出錯 | 狀態卡收掉、錯誤的字**一字不改**在最後送、響一次；送出匣裡已經有的（例如前一步的面板）照順序先送（不響） |
| 8 | 內容 | **每一則的字都跟現在一樣**（[0048](0048-turn-kernel.md) §5 的整張表）；記憶記什麼也一樣。變的只有：多一張會消失的卡、順序、響不響 |
| 9 | 面板延後的範圍 | 只延後 `kind=cli`／`kind=mcp` 工具送的帶按鈕訊息（它們的程序早就結束了，不會再拿 message id 改那一則——**已查證** `src/synox/packs/` 沒有讀回傳的 `message_id`）；SYNOX 自己的指令與 `kind=python` 的照現在當場送（它們可能記下 message id 之後改那一則）。見待決定 |
| 10 | 不做 | 🔍 細節鈕、儀表板、插話的 👀 與「收到 1 則」、⏹ 停止鍵、答案與問題合併、小字整理（之後的 ADR） |

## 為什麼不選別的

- **預設開**：這是使用者看得到的改變，而且依賴每個通道真的「改得動、刪得掉、不響」（Telegram 的 `disable_notification`、Discord 的 `SUPPRESS_NOTIFICATIONS`），
  這些只能在真機上驗（`HumanTestList.md`）。先預設關、真機驗過再改預設，改預設只是一行。
- **通道撐不住時只開送出順序、不開卡**：順序本身也是看得到的改變；「撐不住」多半是終端機、測試的假通道、頻道 AI——那些地方照舊最安全。
- **卡片定稿留著（前身專案早期的任務卡）**：一輪多一則留著的訊息，聊天越來越長；前身專案 2026-12-01 也改成收掉。要留的人設 `status_card_end: line`。
- **網頁用 `delete_message`**：網頁的刪除會留一則「（這則訊息已刪除）」（`chats.py` 的 `edit(deleted=True)`），每一輪多一則這個比沒有卡更糟。
  所以網頁要一個新的選填方法 `retract_message`（那一則從畫面上拿掉、不留痕跡）；沒有這個方法的網頁就不開卡。
- **終端機也開卡**：`ConsoleChannel.edit_message_text` 是**另印一行**（`✏️`），不是原地改（**已查證** `vendor/isdtelekit/host/console.py`），每一步多印一行反而吵。
- **所有面板都延後**：SYNOX 自己的指令與 python 工具送面板時可能記下回傳的 message id、之後原地改（例如換頁）；延後就只能回一個假的 id，之後改不動。
  前身專案用「白名單＋靜態掃描」處理這件事，那是「面板只給 AI 看」那一批（下一批）的一部分。這一批只延後確定安全的。
- **錯誤的字加上「❌」或改寫**：字要跟現在一樣（測試、使用者的習慣都靠它）；變的只有卡片收掉與順序。

## 契約

### 1. 送出匣 `src/synox/agent/turnout.py`

（`notify/outbox.py` 已經有一個 `FileOutbox`，是通知的佇列；這個是「一輪的送出匣」，名字刻意不同。）

```python
ANSWER, PANEL, APPROVAL, NOTE, ERROR = "answer", "panel", "approval", "note", "error"
ORDER = {ANSWER: 10, PANEL: 20, APPROVAL: 30, NOTE: 40, ERROR: 50}

class TurnOutbox:
    def __init__(self, turn_id: str): ...
    def add(self, kind: str, send: Callable[[], Any]) -> None
        """登記一個要在輪結束時送的動作（send 是一個沒有參數的函式，真的送出由它做）。
        已經 flush 過＝當場送（輪結束之後才來的，例如背景執行緒；不要掉）。"""
    def flush(self) -> List[str]
        """照 ORDER 送（同一種照登記順序）；一項丟例外＝記 log、不擋後面的；只做一次。回送了哪幾種（給追蹤的 ctx.sent）。"""
    def __len__(self) -> int
```

### 2. 開輪時決定這一輪有沒有卡

`_open_turn`（[0048](0048-turn-kernel.md) §2）：

```python
mode = statuscard.support(api) if self.agent.get("status_card") and not <self 是 RoomAgent> else None
if mode is not None:
    ctx.outbox = TurnOutbox(ctx.turn_id)
    ctx.card = StatusCard(ctx, mode, end=self.agent.get("status_card_end", "delete"), app=self.app)
ctx.title = <見 §4>
```

掛點：`AgentLoop.__init__` 只登記**一次** `StatusCardHook`（`TurnHook`，name `status`、order 20）；它每個方法開頭看 `ctx.card`，是 `None` 就什麼都不做。
**不要每一輪 `add_hook`**（`hooks` 是整個 loop 共用的，好幾段對話同時在跑）。

```python
# StatusCardHook.on_turn_start(ctx, info)  → ctx.card.open()（叫醒的一輪不開，見 §4）
# StatusCardHook.before_model / before_tool → ctx.card.step(...)
# StatusCardHook.on_turn_end(ctx)          → ctx.card.close(ctx.exit)
```

`TurnContext` 多兩個欄位：`card: Optional[StatusCard] = None`、`title: str = ""`（0048 的 dataclass 加，預設值不影響別的地方）。

### 3. 通道撐不撐得住（`src/synox/agent/statuscard.py`）

```python
CARD_CHANNELS = {"telegram": "delete", "discord": "delete", "web": "retract"}

def support(api) -> Optional[str]:
    """這個 api 能不能放狀態卡：回收卡的方式（"delete"｜"retract"），不能＝None。
    看 channel_name（同一個通道名字的語意已知），再用 getattr 確認方法在：edit_message_text，以及 delete_message 或 retract_message。"""
```

| 通道 | 開卡（不響） | 改卡 | 收卡 | 撐不住時 |
|---|---|---|---|---|
| Telegram（`telegram`，vendor `BotAPI`） | `api.post("sendMessage", {...,"disable_notification": "true"})`：vendor 的 `send_message` 沒有不響的參數（它的 `quiet` 是「失敗不記 ERROR」，**已查證**；ADR 0040 同一個做法）。`post` 沒有或回 `ok: false` ＝ 改用 `send_message`（會響一次，但卡還是有） | `edit_message_text`（改訊息本來就不響） | `delete_message`；回 `ok: false` 或丟例外＝改成一行（§5） | 開卡失敗（兩種都送不出去）＝這一輪沒有卡，**送出匣照開**（順序照新的） |
| Discord 私訊（`discord`，`DiscordChannel`） | `send_message(..., quiet=True)`：`rest.py` 把 `quiet` 對到 `SUPPRESS_NOTIFICATIONS`（**已查證**） | `edit_message_text` | `delete_message`；失敗＝改成一行 | 同上 |
| 網頁（`web`，`WebChannel`） | `send_message`（網頁本來不響） | `edit_message_text`（網頁每 2 秒問一次新的 rev，看得到） | **新的** `retract_message(chat_id, message_id)`：`ChatStore.edit(..., hidden=True)`，那一則帶 `hidden`、rev +1；網頁收到就把那個泡泡拿掉、列表與預覽都跳過；不留「已刪除」 | **沒有 `retract_message`＝不開卡、不開送出匣**（現行）。所以網頁那一半可以晚一點交，不會壞 |
| 終端機（`console`） | — | — | — | 不開卡、不開送出匣（現行） |
| 頻道 AI、`multi`、`log`、測試的假通道（`fake`）、其他 | — | — | — | 不開卡、不開送出匣（現行） |

不響的送法收在一個函式：`statuscard.quiet_send(api, chat_id, text, reply_markup=None) -> Optional[int]`（回 message id；送不出去回 None）。
Telegram 那條要照 vendor `send_message` 一樣處理：`Html` 帶 `parse_mode`、`reply_markup` 轉 JSON；`post` 回 `ok: false` 就退回一般的 `send_message`（訊息送到比不響重要）。
面板與提醒（§6）也用它。之後 ADR 0040 做出通知那邊的同一個函式時，兩邊合成一個。

### 4. 狀態卡（`StatusCard`，一個 `TurnHook`，order 20）

**內容**（純文字，不用 HTML；兩行）：

```
🤖 <ctx.title>
<一步>
```

- `ctx.title`：一般的一輪＝這一輪記進記憶那一句（`text`）的第一個非空行，最多 24 字（多的加「…」）；看圖只有圖＝`vision.placeholder` 的字；
  叫醒的一輪＝「接著做剛才確認的事」（不放卡上的指令與參數）。
- 一步：開卡時「⏳ 準備中」；第一次 `before_model`（還沒叫過工具）「💭 想一下」；`before_tool`：
  - `skill_read`＝「📖 看說明」；`system__cannot_do`＝不換（它會直接結束）；
  - 其他＝「⏳ <功能名稱>…」：工具所屬群組（pack 的群組）的 `title` 去掉開頭的 emoji、最多 16 字；查不到＝「⏳ 處理中」。
  - 同一個工具連著叫（一次記三筆、缺欄位重叫）＝同一步，不改。
  - 叫過工具之後再叫模型：不換回「想一下」（不然一直閃）。
- 閘門重試、第 4 關拒絕、失敗重叫、context 截斷：卡上**都不顯示**。

**開卡時機**：一般的一輪在 `on_turn_start` 開；**叫醒的一輪等到第一個 `before_tool` 才開**（叫醒常常只回 `〔沒事〕`，開了又刪會閃一下）。
E01、E04（[0048](0048-turn-kernel.md) §5）在 `on_turn_start` 之前就結束＝沒有卡。

**改卡**：hook 只改內容、叫醒卡自己的小執行緒（`app.tasks.run(…, name="agent-status-card")`，卡收掉就結束）；
那個執行緒在「字變了」而且「離上次改至少 `MIN_EDIT_GAP = 5.0` 秒」時才改，字跟畫面上一樣就不改；回應帶 `retry_after`（在頂層或 `parameters` 裡）＝那麼久之內不改，之後補改一次。
**改卡永遠不擋這一輪**（網路慢、失敗都只影響卡）。卡上沒有秒數（秒數一跳就要改一次，會吃掉同一個聊天的送訊額度）。

**收卡**（`on_turn_end`，在送出匣 flush **之前**）：

| `status_card_end` | 做法 |
|---|---|
| `delete`（預設） | Telegram／Discord：`delete_message`；網頁：`retract_message`。失敗＝照 `line` 改成一行；改也失敗＝放著（記 log） |
| `line` | 原地改成一行：答到了（E03、E11～E14、E17）「✅ 完成 · 12 秒」；出卡（E15）「⏸ 等你按確認卡」；出錯（E05～E09、E16、E18）「⚠️ 沒做完 · 12 秒」 |

收卡前先等路上那一次改卡回來（同一把鎖），免得刪掉之後又被改回來。

### 5. 哪些送出走送出匣（只在這一輪有 `ctx.outbox` 時；沒有＝全部照現在當場送）

| 原本的送出 | 走哪一種 | 響 | 怎麼接 |
|---|---|---|---|
| `self.say(...)`（E03、E11～E14、E17 的 `summary`／`blocked`） | ANSWER | 響（照呈現層） | `say` 改成：有 outbox＝先算好要送的字（`RoomAgent` 的遮罩照舊在這裡做）、`outbox.add(ANSWER, lambda: present.deliver(...))`、回那個字（記憶照舊記它） |
| E17 `fallback`（`（做了 N 步還沒做完…）`，raw） | ANSWER | 響 | 新的小函式 `self._emit(api, chat_id, kind, text)`：有 outbox＝登記、沒有＝`api.send_message` |
| E01、E06 額度用完；E08、E09；E16 `REPEAT_STOP`；E05 `⚠️ 看圖模型沒有回應` | ERROR | 響 | `_emit(..., ERROR, 原本的字)` |
| E07 備援 | ERROR | 響 | `offer_fallback` 整段（含按鈕卡）包成一個 `outbox.add(ERROR, …)`；按鈕卡的 token 期限從**送出時**才開始算（`FallbackDesk.offer` 在 flush 時才被叫） |
| 核准卡（loop 自己的 `desk.request`；工具執行中 `needs_confirm` 經 `CaptureApi` 叫的 `desk.request`） | APPROVAL | 照舊（響） | `ApprovalDesk.request(..., outbox=None)` 多一個選填參數；`outbox` 沒給而 `api` 是帶 outbox 的 `CaptureApi` 就用它的。卡的資料（`Pending.put`、token、期限）**當場**建好，只有 `send_message`（與群組的 `IN_DM`／`DM_FIRST`）延後；給 AI 的那一行「〔已直接傳給使用者一則帶按鈕的訊息〕…」照舊當場記進結果 |
| `kind=cli`／`mcp` 工具送的帶按鈕訊息（經 `CaptureApi`） | PANEL | 不響 | `CaptureApi(api, chat_id, waker=self, outbox=…)`：loop 在 `_call_tool`／`call_schema_tool` 看 `self._pack(node).manifest.kind` 決定給不給；給了的話帶按鈕的訊息登記成 PANEL（`quiet_send`），回 `{"ok": True, "result": {"message_id": 0}}`（跟攔下來的純文字一樣），給 AI 的那一行照舊 |
| 其他工具（SYNOX 自己的、`kind=python`）送的帶按鈕訊息、圖片、檔案 | 照現在當場送 | 照現在 | — |
| `⚠️ AI 來源的提醒：…`（E11～E13 後面那一則） | NOTE | 不響 | `_emit(..., NOTE, 原本的字)` → flush 時 `quiet_send` |
| context 預算的提醒（`_budget_note`，`_turn` 的 `finally`） | NOTE | 不響 | 同上 |
| 開輪前的 `🖼️ …`（看不到圖但有附件、圖沒收到） | 照現在當場送 | 照現在 | 它們本來就在一切之前，不用排 |
| `CardRunApi`（按 ✅ 之後執行的輸出）、`after_card`、`FallbackDesk.on_button` | 不在一輪裡，照現在 | 照現在 | — |

送出匣在 `_close_turn` 裡 flush（[0048](0048-turn-kernel.md) §2 第 3 步），`ctx.sent` 記下送了哪幾種給追蹤。
**例外跳出來的那一輪（E18）也 flush**：已經登記的核准卡、面板照樣送（跟現在「當場已經送了」的結果一樣），然後例外照舊往外丟。

一輪結束後才來的送出（工具丟到背景執行緒、`CaptureApi` 已經 `close()`）：`TurnOutbox.add` 在 flush 之後＝當場送，不會掉。

### 6. 前後對照（開關開、Telegram）

| 情況 | 現在 | 開了之後 |
|---|---|---|
| 一般問答 | 答案（響） | 卡（不響）→ 卡收掉 → 答案（響） |
| 叫了一個 cli 工具、它送了面板，再回答 | 面板（響）→ 答案（響） | 卡 → 卡收掉 → 答案（響）→ 面板（不響） |
| 出核准卡 | 核准卡（響） | 卡 → 卡收掉 → 核准卡（響） |
| AI 來源有提醒 | 答案（響）→ 提醒（響） | 卡 → 卡收掉 → 答案（響）→ 提醒（不響） |
| 輪中額度用完 | 額度的字（響） | 卡 → 卡收掉 → 額度的字（響） |
| 叫醒、回〔沒事〕 | 什麼都沒有 | 什麼都沒有（沒開卡） |

每一格的**字**左右兩邊一樣；記憶兩邊一樣。

### 7. 跟其他 ADR 的關係

- **[0037](0037-approval-cards-upgrade.md) 核准卡升級**：這一份不改卡的內容、按鈕、期限、編號。0037 第 4 節「同一輪兩個危險動作只有一張卡」要在送出前合併——
  送出匣的 APPROVAL 就是合併的地方（卡在輪結束才送）。現在 SYNOX 一出卡這一輪就結束（E15），所以這一批 APPROVAL 最多一張。
  0037 第 6 節的「過期改寫成 ⌛」發生在輪結束之後，不經送出匣。
- **[0038](0038-wake-ai-after-card.md) 叫醒**：叫醒的一輪是一般的一輪，照本 ADR（卡等到第一個工具才開、`〔沒事〕` 不開卡）；`after_card` 寫記憶、
  `CardRunApi` 送執行結果都不在一輪裡，照舊。
- **[0040](0040-notify-lanes.md) 通知分流**：狀態卡不是通知（不經通知中心、不進 🔔），但「不響」用的是 0040 第 124、125 行查證過的同一套送法。
- **[0046](0046-llm-source-tree-and-waterfall.md) 備援卡**：內容、按鈕、能不能重送的判斷都不變，只是排在送出匣的 ERROR、在卡收掉之後送。
- **呈現層**（`docs/presentation.md`）：答案照舊經 `present.deliver`（開著才畫成 Telegram HTML／Discord／網頁區塊）；狀態卡是純文字，不經呈現層。

## 不做的

- 🔍 細節鈕（每一步的工具、毫秒、花費）、釘選的儀表板、計量。
- 插話的 👀 反應與卡上的「📥 收到 1 則」、⏹ 停止鍵、「中斷中再按一次＝強制」（之後的插話／中斷 ADR 再加到這張卡上）。
- 「只有短等待句時不送答案、只送核准卡」、答案與 AI 的問題合併、小字 0～1 行、`reply_to` 指回那一題（前身專案有，之後另議）。
- 把 SYNOX 自己的指令與 python 工具的面板也延後、或捕捉成只給 AI 看（下一批「面板不推給使用者」）。
- 核准卡出卡那一輪 AI 在同一個回覆裡說的話（`said`）照舊不送（前身專案會先送答案再送卡；改這個會動到記憶的語意，另議）。
  **2026-12-04 [0054](0054-agent-loop-a-pack.md) 已決定**：送，排在卡前面（`agent.keep_text`）；記憶記「說的話＋`carded_note`」。實作送出匣時，那一則就是送出匣裡的「答案」。
- 不改 vendor：Telegram 不響走 `post`，不加參數到 vendor 的 `send_message`。

## 測試怎麼寫

`tests/test_status_card.py`（新；`no_sockets`、`FakeAdapter`、假時鐘、假通道記下每一個呼叫：`send_message`／`post`／`edit_message_text`／`delete_message`／`retract_message`、
有沒有不響、有沒有按鈕）：

1. **關著逐字照舊**：`agent.status_card: false` 時，[0048](0048-turn-kernel.md) 的 `test_turn_exits.py` 每一題在 `channel_name="telegram"` 的假通道上跑，送出完全一樣。
2. **開著但通道撐不住也照舊**：`console`、`fake`、沒有 `retract_message` 的網頁、頻道 AI——跟關著一樣（沒有卡、順序照舊）。
3. 一般問答（Telegram 假通道）：呼叫順序＝`post(sendMessage, disable_notification)` → `delete_message` → 答案的 `send_message`；**響的只有一則**；記憶跟關著時一樣。
4. 兩個工具的一輪：卡只在步驟字變了才改；假時鐘 2 秒內換兩次步驟＝只改一次、5 秒後補上最後那一步；**卡上任何一版的字都找不到工具名、參數值、turn id、「第 N 步」、token**（掃每一次 send／edit 的字）。
5. 出卡（E15）：卡收掉 → 核准卡一則（響）；核准卡的 token 在出卡當下就有效；記憶是 `carded_note`。
6. 出錯（E06、E08、E09、E16）：卡收掉；錯誤的字跟關著時一字不差、最後送、響；同一輪先前 cli 工具的面板排在它前面、不響。
7. 面板：cli 工具的面板在答案**之後**、不響、AI 拿到的結果字跟關著時一樣；python 工具的面板照舊當場送（在答案之前）。
8. 來源提醒、context 預算提醒：在答案（或核准卡）之後、不響、字一樣。
9. 叫醒：回 `〔沒事〕`＝完全沒有卡；有叫工具＝卡在第一個工具才出現，標題是「接著做剛才確認的事」。
10. 收卡：`delete_message` 回 `ok: false` → 卡被改成一行；`status_card_end: line` → 一行的字照 §4 的表。
11. body 丟例外：卡收掉、已登記的核准卡照樣送出、例外照樣丟出來。
12. Discord 假通道：開卡用 `send_message(quiet=True)`；網頁假通道（有 `retract_message`）：收卡是 `retract`，`ChatStore` 那一則 `hidden`、列表不出現。
13. Telegram 的 `post` 回 `ok: false`：退回一般的 `send_message`（卡照樣有）。
14. 既有的 `tests/test_agent*.py`、`test_ai_wake.py`、`test_claims*.py`、`test_llm_router.py`、`test_present_wiring.py` 不改斷言照樣過。

`HumanTestList.md`（實作時加）：Telegram 真機——卡出現時手機不響、答案響一次、卡在答案前消失；Discord 私訊同樣三點；網頁——卡會出現、消失後不留「已刪除」。

## 關掉時的行為

`agent.status_card: false`（預設）、通道撐不住、或頻道 AI：`ctx.card` 與 `ctx.outbox` 都是 `None`，`say`／`_emit`／`desk.request`／`CaptureApi` 全部照現在**當場**送，
送出的字、順序、響不響、記憶都跟現在一模一樣。開了之後也只有本 ADR §6 那幾格的順序與響不響不同，字不變。

## 待決定（給擁有者；不答就照建議）

| 題目 | 選項 | 建議 |
|---|---|---|
| `agent.status_card` 的預設 | **A** 先預設關，Telegram／Discord 真機驗過（HumanTestList 三點）再改成開。**B** 一開始就預設開 | **A**。不響、刪得掉這兩件只能在真機確定；改預設只是一行 |
| 面板延後的範圍 | **A** 只延後 cli／mcp 工具的面板（確定不會再改那一則）。**B** 這一批完全不延後面板（只有答案、核准卡、提醒照新順序）。**C** 全部延後、回假 id（SYNOX 自己的與 python 工具之後改不動自己的訊息） | **A**。C 會弄壞會換頁的卡；B 少了使用者最常看到的那一種順序問題 |
| 收卡的預設 | **A** 刪掉。**B** 收成一行 | **A**（前身專案 2026-12-01 的決定；要留紀錄的人改設定） |

## 實作備註（2026-12-04，跟上面的契約不一樣的地方）

- **待決題全照建議**：預設關（A）、只延後 cli／mcp 工具的面板（A）、收卡刪掉（A）。
- **檔名照本 ADR**（交辦單寫的是另一組名字）：送出匣在 `agent/turnout.py`（跟 `notify/outbox.py` 的通知佇列分得開）、
  狀態卡與 `support()`、`StatusCardHook` 在 `agent/statuscard.py`。交辦單那組名字跟前身專案的檔案路徑一樣，公開前檢查會擋，所以用 ADR 的名字。
- **`TurnOutbox.add(kind, send)` 的 `send` 收一個參數 `quiet`**（契約寫沒有參數）：核准卡要不要響要到 flush 時才知道（前面有沒有答案），
  所以由送出匣決定 `quiet` 交給它。答案經呈現層送，`quiet` 不理（答案永遠排第一，本來就是那一則響的）。`turnout.sender(...)` 是現成的
  `send(quiet)`（quiet＝`quiet_send`，否則跟原本一樣的 `api.send_message`）。
- **只在私訊開卡**：多一個條件「`chat_id` 就是這個人」（Telegram 群組、Discord 頻道不開）。群組裡核准卡改送私訊、群組留一句 `IN_DM`／`DM_FIRST`，
  而那一句經 `CaptureApi` 時本來就被攔成工具結果；延後之後要重現這些細節風險大、好處小，所以群組照舊（沒有卡、沒有送出匣）。
- **改卡的執行緒不經 `app.tasks`**：用一條 daemon 執行緒，收卡時 join（最多 5 秒）。`app.tasks` 是「做完了沒」的工作（終端機每打一句會等它），
  卡的執行緒要活到這一輪收尾，掛在那裡會讓等它的人多等。卡本身在這一輪的執行緒上開（一次網路呼叫，跟 `typing` 一樣），之後的改卡全在卡的執行緒。
- **開卡時的字是當下最新的**：on_turn_start 開卡（通常是「⏳ 準備中」）；離開卡不到 5 秒的變化（例如馬上就「💭 想一下」）等 5 秒才補上，避免同一個聊天一秒送好幾次。
- **宣告過的卡（`announce_card` 之後的那一則）延後成「核准卡」**：契約只寫 `ApprovalDesk.request` 的卡；ADR 0054 讓提議習慣的卡（SYNOX 自己的指令）也先說話再出卡，
  如果它照「SYNOX 自己的指令當場送」，就會跑到 AI 的話前面。所以 `CaptureApi` 在 `announce_card` 之後的下一則帶按鈕訊息一律延後成 APPROVAL（回假的 message id 0；
  那兩種卡都不讀回傳的 id，**已查證**）。經 `CaptureApi` 出的 `desk.request` 卡走這一條；loop 自己出的卡走 `desk.request(outbox=…)`。
- **0051 的〔⏹ 停〕與「📥 收到 N 則補充」接上了**（0050「不做的」原本列了這兩項，0051 定了細節）：卡在 `agent.steering` 開著時帶〔⏹ 停〕
  （`agent_stop:<turn_id>`，一顆一排），按了走 0051 的 `stop.request`（別人按＝「這不是你的按鈕」、輪結束後按＝「⌛ 這一輪已經結束了」）；
  卡在聊天裡時，第一次叫停**不另送**「⏹ 收到」那一則，改成卡上那一步換成「⏹ 收到，做完正在跑的這一步就停」、按鈕換成〔⏹ 強制停〕（不等 5 秒）；
  強制停的說明也寫在卡上、拿掉按鈕；E19／E20 的「⏹ 停了（…）」經送出匣當「答案」送（響一次）。卡還沒出現（叫醒輪還沒叫工具、開卡失敗）＝照 0051 原本的做法。
  插話的收到表示：卡在時卡上多一行（接進去就拿掉），不送短回覆；👀 反應照按。
- **0052 的「🧩 交給小幫手…」接上了**：`system__delegate` 那一步卡上寫這一句；子輪沒有卡、沒有送出匣。
- **0053 的延後工作那一行、「還是失敗」卡**：一樣經送出匣當「錯誤」（`deferred._emit` 用 `loop._emit`）。
- **收成一行的字**多兩種：叫停（E19／E20）「⏹ 停了 · N 秒」；叫醒輪回〔沒事〕（叫過工具才會有卡）算「✅ 完成」。
- **網頁 `retract_message`**：`ChatStore.edit(hidden=True)` 直接把那一則從紀錄刪掉（卡顯示期間它是一則真的訊息、佔 KEEP 50 則的一格——剛好滿 50 則時會擠掉最舊的一則；收掉之後就不佔，不會像留著一則隱藏訊息那樣每一輪多佔一格、把前文擠掉），
  另外在記憶體記一筆 tombstone，`events(since>0)` 回 `{"id", "rev", "hidden": true}` 給開著的網頁拿掉泡泡；**檔案格式不變**（沒有新的鍵）。
  `since=0`（第一次載入）不回 tombstone。前端 `app.html` 的輪詢與 `tools.js` 跳過 hidden。
- 沒做：不改 vendor；終端機、群組、頻道 AI 不開卡；🔍 細節鈕、儀表板、小字、跨輪問題那一格（交辦單的「不要做」）。
- **不響的送法失敗時**（2026-12-04 審核後修）：Telegram 只有**明確被拒**（HTTP 4xx，或回應的 `error_code` 是 4xx，例如 HTML 寫錯）才退回一般的
  `send_message`；網路錯誤、逾時、看不懂的回應＝記 log、**不重送**（Telegram 可能其實已經收下，重送會多一則）。`link_preview=False` 與 `reply_to`
  在不響那條路也帶著（Telegram 的 `link_preview_options`／`reply_parameters`；Discord 照傳），一次性連結不會因為改走不響的路被預覽用掉。
- **叫停太晚**（最後一個檢查點之後才叫停、這一輪照常答完）：卡上顯示過「⏹ 收到」時，補一則**不響**的「⏹ 這一輪剛好已經做完（…）」排在答案後面
  （0051 沒有卡時是把「⏹ 收到」那一則改成這句，也不多響）。

## 已知限制

- **SYNOX 在一輪中間被關掉（重開、當掉、關機）**：卡不會被收，會留在聊天裡（停在最後那一步的字、按鈕按了回「⌛ 這一輪已經結束了」）。
  重開之後不會回頭去刪（不記卡的 message id 到磁碟）。
- **cli／mcp 工具送「帶圖的面板」**：圖（`send_image`／`send_photo`）照舊當場送，只有帶按鈕的字延到輪尾，所以同一個面板的圖與字＋按鈕會分開、中間隔著答案。
  要一起延後得連圖也排進送出匣（之後「面板只給 AI 看」那一批再一起處理）。

