# ADR 0071：外部入口（hub）——命令列與其他 AI 用 SYNOX：交辦任務、直接執行工具、MCP stdio 伺服器

- 日期：2026-12-29
- 狀態：**提案**（第一版已照「較嚴的選項」實作，分支 `feat/cli-hub`；第 9 節的題目等維護者決定）
- 編號：0068–0070 已保留給並行中的工作（協定文件與收件夾、有名字的工作者、登入自動啟動），這份用 0071。
- 設計稿（細節、上限、檔案、信封、exit code）：[design/20261229-cli-hub.md](../design/20261229-cli-hub.md)
- 相關：[0025](0025-guard-core-and-stepup.md)（來源、驗證碼只收人）、[0048](0048-turn-kernel.md)（出口與掛點）、[0052](0052-subagent-delegation.md)、
  [0056](0056-skill-read-loads-tools.md)（私人工具 `agent.remote: false`）、[0064](0064-child-process-lifecycle.md)、
  [0067](0067-local-service-bridge.md)（提權時不載入、開關只在這台電腦）、[0044](0044-data-versions-and-migrations.md)
- 程式：`src/synox/hub/`（新）；掛接 `guard/origin.py`、`agent/validate.py`、`app.py`、`__main__.py`、`web/server.py`、`web/static/app.html`
- 測試：`tests/test_hub_*.py`（收發資料夾、權限、直接執行、任務、命令列、MCP、網頁、從外部 AI 角度的影片下載端到端）
- 標記：**已查證**／**推測**／**待實測**

## 背景

SYNOX 只能在對話框裡用。要讓人不開網頁、用一個指令把事情交給 SYNOX（A），直接叫 SYNOX 裝好的工具而不必管每個工具的執行環境（B），
以及讓 Claude Code、Codex、Grok CLI、Claude Desktop、OpenClaw 這些外部 AI 用同一套規則接 SYNOX（C）。這台電腦的規則是：
治安高於好用、本機不開任何對外的埠、權限只有一個判斷、危險的動作只能由擁有者在電腦前按、驗證碼永遠不經過 AI。

## 決定

| # | 題目 | 決定 |
|---|---|---|
| 1 | 指令 | 五個短動詞：`synox call [<工具> [<動作> key=value…]]`（B；沒給動作＝列清單）、`synox do "<要做的事>"`（A）、`synox task [<編號>] [--wait\|--cancel]`、`synox mcp`（C）、`synox hub [status\|off\|skill]`。每個都有 `--json`；同一個信封；固定的 exit code 表 |
| 2 | 怎麼連到正在跑的 SYNOX | **收發資料夾**：`<這個使用者的資料夾>/SYNOX/hub/<代號>/`（Windows `%LOCALAPPDATA%`），maildir 式先寫暫存再改名；SYNOX 的 runtime 任務 `system.hub` 每秒拿一次，先改名進自己的處理區再檢查（一般檔、不是連結、只有一個硬連結、≤ 64 KB）；120 秒沒被拿走的請求丟掉。**不開任何埠、不新增入站 API** |
| 3 | 誰在叫 | 分不出是本人還是外部 AI，所以不分：新的來源 **`hub`**（`guard.origin.KINDS` 多一種，不是人）；身分固定是擁有者；`--client`／MCP 的 clientInfo 只是自稱、進紀錄 |
| 4 | 權限 | B 的每一次呼叫＝`ai_decision`（`policy.decide(via=AI)`，來源 `ai`、`on_behalf=hub`）＋隔離清單＋第 4 關，跟 AI 的工具呼叫同一套；A 就是一般的 AI 一輪（來源 `hub`）。**不另寫權限判斷** |
| 5 | 核准 | DANGER／`elevated`／驗證碼欄位／`confirm`＝只出核准卡，送到擁有者這台電腦的網頁；外部入口**沒有任何方法按卡**。卡記得是哪件任務，按了之後結果記回任務（B 不叫醒 AI） |
| 6 | 寫入 | 來源鏈上有 `hub` 的 **WRITE** 一律出核准卡（`validate.wants_confirm` 的一條），除非擁有者在網頁打開「外部呼叫可以直接寫入」（預設關）。**外部交辦的那一段對話裡的每一輪**（外部入口發起的、核准後的叫醒輪、「先問我」卡的重送、擁有者自己在那一段打的字）寫入也一樣；那一段是不是外部交辦的，任務紀錄清掉了也記得（最多 500 段＋標題「📨」）。外部交辦的輪不進延後重跑、不給〔⏰ 恢復後自動重跑〕。所以繞不過去 |
| 7 | 驗證碼 | 外部入口不經 dispatcher：`intercept_code`、解鎖都碰不到外部送來的字；來源 `hub` 不是人（`stepup.verify` 回 `not_human`） |
| 8 | 私人工具 | `agent.remote: false` 的工具外部入口看不到、叫不到；**外部交辦的那一段對話裡也一樣**（就算 SYNOX 用的是本機模型：答案會回到外部的 AI） |
| 9 | 開關 | 預設關；**只有擁有者在這台電腦的網頁**（`guard.web_api.is_local`、要時先解鎖）能開，選有效天數（預設 30、最長 90、到了自動關）與寫入開關。設定存在**保管箱**（`data/hub/settings.json.enc`）：能改這台電腦上的檔的外部 AI 也不能寫一個 JSON 就打開；沒有保管箱＝打不開。終端機只能關（`synox hub off` 寫一個明文的「關掉」記號 `data/hub/off`，只能讓入口變關）；關掉＝刪 `state.json` 與還沒處理的請求、排隊中的任務取消 |
| 10 | 提權 | SYNOX 以系統管理員身分在跑＝外部入口整個不讀（同 0067 決定 5） |
| 11 | A 的任務 | 一件任務＝擁有者網頁的一段新對話；狀態用 MCP Tasks 的名字（`working`／`input_required`／`completed`／`failed`／`cancelled`），由 `TurnHook.on_turn_end` 看那一段每一輪的出口；同時跑 1 件、其他排隊；紀錄存保管箱 `data/hub/tasks.json.enc`（`HUB_TASKS` v1） |
| 12 | MCP | `synox mcp` 是 stdio 伺服器（客戶端開子程序）：新舊兩代都收（2026-07-28 的 `server/discover`＋每個請求 `_meta` 帶版本；舊版 `initialize`）；只露 5 個固定工具（`synox_tools`、`synox_call`、`synox_do`、`synox_task`、`synox_cancel`），結果的 `structuredContent` 跟命令列 `--json` 同一個信封；不依賴客戶端支援 Tasks 擴充 |
| 13 | 上限 | 每分鐘 120 個請求、同時 4 個直接呼叫、A 同時 1 件且每小時最多開 20 件、回覆文字 32 000 字；紀錄最近 50 件、14 天 |
| 14 | 紀錄 | 每個請求（含被擋的）寫 `data/security_audit.jsonl`（種類、工具名、結果代號、自稱；不寫參數值）；B 在網頁的「🔌 外部呼叫」那一段記一行小字 |

## 為什麼

- **收發資料夾而不是 127.0.0.1 的 HTTP**：不多一個入站面；瀏覽器的網頁打得到 127.0.0.1（CSRF、DNS rebinding）卻打不到使用者資料夾；
  經中繼進來的請求來源也是 127.0.0.1，「本機來的就信」本來就不能用，HTTP 還要另外發、存、換權杖。代價是 0～1 秒的延遲。
- **放在使用者自己的資料夾、不放 `data/`**：SYNOX 資料夾可能在 `C:\` 底下，預設權限讓別的帳號也能改；`%LOCALAPPDATA%` 預設只有這個帳號、
  低完整性程序也寫不進去（**已查證**：Windows 強制完整性控制）。
- **一律當 AI 發起**：同一個帳號的程序分不出是人還是 AI；把它當成人會讓外部 AI 拿到「人才有的」（驗證碼、解鎖、`callers: human`）。
  擁有者自己在終端機打的指令因此也要按卡——跟 AI 一樣，這是故意的。
- **寫入也要卡（可以打開）**：外部 AI 會被它讀到的網頁、檔案注入指令；先只能讀、要寫的時候擁有者看一眼，是最便宜的預設。規則放在
  `wants_confirm`（AI 一輪與直接執行共用的那一個），A 與 B 一致。
- **開關只在網頁開、終端機只能關**：外部 AI 也打得出終端機指令；「開」要擁有者本人在這台電腦上按。
- **MCP 只露 5 個固定工具**：清單穩定、不撐大客戶端的 context；SYNOX 的工具清單會隨安裝變；權限仍在 SYNOX 這端每次判。
- **不用現成的 MCP 閘道**：mcp-proxy、supergateway 開 HTTP 埠，toolhive 要容器，docker 的 gateway 沒有互動核准（**已查證**）。

## 為什麼不選別的

| 方案 | 不選的原因 |
|---|---|
| 命令列自己在程序裡建一份 SYNOX 來跑工具（不經正在跑的那份） | 兩支程序同時寫同一份資料（保管箱、鎖、隔離清單）；核准卡沒有地方按 |
| 127.0.0.1 HTTP／WebSocket＋權杖 | 見「為什麼」；之後要即時雙向時再寫 ADR（只綁 127.0.0.1、權杖一次性有到期、Host 一字不差、不收網頁的 Origin） |
| 具名管道 | Windows 專用、SYNOX 沒開就收不到、要自己設 ACL；同帳號的程式一樣能冒充 |
| 走 dispatcher（當成在網頁打字） | 來源會變成「人」：驗證碼攔截、解鎖、`callers: human` 都會放行外部送來的字 |
| 外部入口的寫入一律不准 | 「叫 SYNOX 的 AI 寫」與「核准之後寫」都是正當用法；出卡就擋得住注入 |
| 每個 SYNOX 工具一個 MCP 工具 | 工具多時撐大客戶端的 context、清單常變；先用固定 5 個，之後可以加 `--expose tools` |
| 跟收件夾共用資料夾（ADR 0068） | 收件夾是「未驗證、不進 AI、只顯示」的通知；這裡是「交辦給 AI、會執行工具」，信任等級不同，不能混 |

## 已知代價與不做

- 同一個帳號下的惡意程式本來就能做 SYNOX 做得到的事（讀保管箱的金鑰、改設定）；外部入口防的是**別的帳號、網路、瀏覽器、提權、
  以及被注入的外部 AI**（靠核准卡），不是同帳號的惡意程式（**推測**：Windows 沒有更細的界線可用）。
- 擁有者自己在終端機打的寫入也要按卡（開了「直接寫入」才不用）。
- 外部 AI 看到的是 SYNOX 的工具結果：私人工具擋掉了，其他工具的資料會進那個外部 AI（多半是雲端）。開入口的那一頁照實寫。
- SYNOX 沒在跑時寫的請求 120 秒後丟掉；命令列先看 `state.json` 說清楚。
- 外部交辦的那一輪照擁有者的私訊組提示：soul.md（擁有者的偏好）在系統提示裡，AI 的回答可能帶到一點，回答會交給外部的 AI（**推測**：影響小；要完全不帶得改提示的分層，另議）。
- 不做：WebSocket／HTTP、MCP Tasks 擴充、進度串流、外部 AI 按卡、遠端（手機）開關入口、伺服器版成員用外部入口。

## 資料格式（[0044](0044-data-versions-and-migrations.md)）

新檔，沒有舊格式：`data/hub/settings.json.enc`（保管箱；`HUB_SETTINGS` v1：`enabled`、`write`、`expires_at`、`changed_at`、`changed_by`、`via`）、
`data/hub/tasks.json.enc`（`HUB_TASKS` v1：`tasks`＝最近的任務、`chats`＝外部交辦過的對話代號）、`data/hub/off`（明文記號，沒有內容格式）。兩條鏈都有 0→1 的步驟（沒有版本號的檔照 v1 整理），寫檔一律目前的版本。
收發資料夾裡的請求與回覆是**線上格式**（`synox_hub: 1`），不是持久化資料：版本不對的請求回 `bad_request`，不遷移。

## 沒有驗證的事

- `%LOCALAPPDATA%` 在擁有者的電腦上實際的 ACL；Claude Code／Codex／Claude Desktop 在 Windows 上開 `python.exe -m synox mcp` 的實際行為（**待實測**）。
- 各家客戶端實際送的 MCP 版本（2026-07-28 或舊版）（**待實測**；兩代都收）。
- 每秒一次的 runtime 任務在長時間開著時的 CPU 與硬碟用量（**推測**：只 `scandir` 一個空資料夾）。

## 測試怎麼守

- 收發資料夾：連結／硬連結／太大／壞 JSON／過期請求被丟、處理順序（先改名再檢查）、`state.json`、清理。
- 權限：跟 `ai_decision` 擋的一樣（`ai=False`、`interactive`、隱藏群組、私人工具、隔離清單、第 4 關）；DANGER 與 WRITE 出卡、按 ✅ 之後任務 `completed`；
  「直接寫入」打開才直接寫；驗證碼欄位的工具只出卡；來源是 `hub` 不是人。
- 開關：預設關不讀、只收這台電腦的網頁、到期自動關、終端機只能關、提權不讀。
- 任務：出口對狀態、核准後變完成、取消、排隊、紀錄有版本（假的舊檔）。
- 命令列與 MCP：exit code、`--json` 信封、新舊兩代的握手、不認得的版本 `-32022`。
- 端到端：從外部 AI 的角度交辦「下載影片」（假工具、假 AI、不連網）→ 等完成 → 直接叫清單驗收 → 檔案在。
