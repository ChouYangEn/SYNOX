# ADR 0075：「在等你的」總表（`/pending`、網頁一張卡）與 SYNOX 開的外部程式清單

- 日期：2026-12-29
- 狀態：**已採用（2026-12-30），0.3.0-alpha.9 起**；真機行為待實測，見「待實測」。
- 相關：[0061](0061-agenda-and-pack-automation.md)（排程與自動化的總表：這份讀它裡面「在等人」的那幾種）、[0059](0059-ask-user-buttons.md)（AI 的提問）、
  [0053](0053-deferred-ai-work.md)／[0065](0065-deferred-recovery-and-catch-up.md)（AI 重跑）、[0064](0064-child-process-lifecycle.md)（子程序帳本）、
  [0067](0067-local-service-bridge.md)（長工作）、[0068](0068-tool-protocol-and-inbox.md)（收件夾）、[0076](0076-schedule-days-and-auto-pause.md)（自動暫停的排程）、
  [0025](0025-guard-core-and-stepup.md)（解鎖與來源）
- 程式：`src/synox/runtime/waiting.py`（總表、`/pending`）、`src/synox/agent/approve.py`／`ask.py`（`waiting()`、`recall()`）、
  `src/synox/procs.py`（`listing()`、`stop()`）、`src/synox/web/procs_api.py`、`src/synox/web/server.py`（`/api/waiting`、`/api/settings/procs`）、
  `src/synox/web/static/waiting.js`、`control.js`、`app.html`
- 測試：`tests/test_waiting_procs.py`、`tests/js/test_waiting.js`
- 標籤：**已查證**／**推測**／**待實測**。

## 背景

要讓舊的 Telegram bot 的「在等你的」（`/pending`）與「這台電腦 → 外部程式」可以退役，SYNOX 少兩件事（**已查證**：兩邊的程式）：

| 缺的 | 現在 |
|---|---|
| 一個地方看「所有在等我的事」 | 散在五處：核准卡在對話裡、AI 的提問在對話裡（只在記憶體）、排程總表只列一部分、AI 重跑在 `/ai_retry_list`、長工作在各服務的 `_jobs` |
| 看 SYNOX 開了哪些外部程式、停掉一個 | 子程序帳本（ADR 0064）只在「重新啟動」對話框顯示每種幾個；沒有清單、不能單獨停 |

## 決定

### A. 「在等你的」總表

| # | 題目 | 決定 |
|---|---|---|
| 1 | 收哪些 | 核准卡（本人的）、AI 的提問（本人的）、排程裡在等的（響了等你按的提醒、自動暫停的排程指令＝本人的；連動留給心跳的、工具排程要你確認的＝只有擁有者）、AI 重跑（本人的）、在跑的長工作（只有擁有者）、收件夾沒讀的紙條（只有擁有者；**只給張數與自稱的名字**） |
| 2 | 這張表能做什麼 | **只顯示**。網頁沒有任何按鈕、`/api/waiting` 只有 GET；不新增任何核准、執行、刪除、恢復的路 |
| 3 | 「叫回」 | `/pending <編號>`：核准卡＝把**同一張卡**（同一段字、同一個 token 的 ✅／❌）再送一次到主人的私訊——按了走的是原本的 `ApprovalDesk.on_button`（take、BUTTON authorize、解鎖、驗證碼都照舊；按過一張另一張就失效）；AI 的提問＝只在**同一個聊天、同一個通道**再送同一題同一組按鈕（ADR 0059 的「誰能答」不變），別的地方只說去哪裡回答；其他種類＝說去哪裡處理（例如 `/schedule_resume 2`、`/ai_retry_list`） |
| 4 | 代號 | 卡與提問的代號是 token 的 SHA-256 前 10 碼；表上**不給 token、不給參數、不給提問的選項** |
| 5 | 聊天指令 | `/pending`：成員以上（個人版只有擁有者）、只在私訊、AI 不能叫（`ai=False`）、只收人打的（`scope.restrict(callers=human)`，跟 `/web` 一樣） |
| 6 | 手機經中繼 | 不是這台電腦的請求（`guard.web_api.is_local` 為假：中繼、對外網址、代理）：每一項只給 `id`、`kind`、`title`、`state`（名字與狀態），跟 0067 的連接服務清單同一條規則 |
| 7 | 收件夾 | 紙條本來就不轉手機、不給 AI（0068）：這裡與聊天只說「N 張沒讀（來源未驗證）」＋自稱的名字（只在這台電腦的網頁），內文只在網頁 🔔 |

### B. 外部程式清單（G7）

| # | 題目 | 決定 |
|---|---|---|
| 8 | 列什麼 | **只有子程序帳本上的**（`procs.listing()`：SYNOX 自己 `track()` 的 AI 來源 claude、MCP 工具伺服器、長工作、手機通道）。不讀系統的程序清單 |
| 9 | 誰看得到 | 只有擁有者（`GET /api/settings/procs`）；不是這台電腦的請求只給名字與狀態（沒有 pid、號碼、時間） |
| 10 | 停 | `POST /api/settings/procs/<號碼>/stop`：擁有者＋**這台電腦的請求**＋body 一定要 `{"confirm": true}`（網頁先跳確認框）＋CSRF／Origin＋（開了開關時）解鎖（路徑在 `/api/settings/` 底下，stepup 預設就擋）。對象只能是帳本號碼（不收 pid、不收名字）；叫登記時給的 kill（整棵樹） |
| 11 | 紀錄 | 每一次（含被拒的）寫安全紀錄 `proc_stop`：號碼、種類、結果代碼；不寫標籤、路徑 |
| 12 | 聊天 | 沒有聊天指令（只在網頁、只在電腦前） |

## 為什麼這樣

- **表上沒有動作**：任何「從清單直接核准」都會變成第二條核准的路，要重新證明它跟卡一樣嚴；叫回同一張卡就不用（治安優先）。
- **只列帳本**：列系統程序會碰到擁有者自己的程式；能停的只有 SYNOX 自己開、自己登記過的，誤停的範圍最小。
- **停只在電腦前**：停掉外部程式會中斷正在做的事（AI 那一輪、長工作），跟「停止常駐的 SYNOX」（0070）同一級：手機只能看。

## 不做的

- 舊 bot 的 `/pending_panel`（常駐摘要卡）、🔗 深連結（`/start <token>`）：之後跟摘要卡一起想。
- 用網頁停掉帳本以外的程式、從聊天停。
- kind=cli 工具的一次性子程序（`subprocess.run`，有逾時）不在帳本，所以不在清單；它們本來就會在逾時內結束（**推測**：要列進來得先讓它們登記到帳本）。

## 真機待測

- 真的 Telegram：AI 出一張確認卡 → `/pending` → `/pending 1` 叫回 → 按叫回的那張 ✅，原本那張變過期。
- 網頁「主控」：兩張卡的樣子（淺色、深色、手機寬度）；手機經中繼只有名字與狀態、沒有「停掉」。
- 開著一個 MCP 工具伺服器時，在這台電腦的網頁按「停掉」→ 確認 → 工作管理員裡那個程式（與它的子程序）消失。
