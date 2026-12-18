# ADR 0064：子程序與記憶體的一生（誰開、誰收、什麼時候收）

- 日期：2026-12-18
- 狀態：已實作第一批（分支 `claude/process-lifecycle`；Windows 真機待驗，見文末）
- 號碼：開發分支上原本叫 0058；dev 的 0057–0062 先進來，合併時改成 0064（0063–0066 一起往後移，引用全部跟著改）
- 修訂：[0051](0051-steering-and-stop.md) §8（「ABORT 沒設＝原本的 `subprocess.run` 一字不改」改成正式執行一律 Popen＋整棵樹收）
- 程式：`src/synox/procs.py`（新）、`src/synox/llm/claude_code.py`、`src/synox/packs/mcp.py`（登記帳本）、`src/synox/web/remote/tunnel.py`（登記帳本）、
  `src/synox/agent/__init__.py`（`app.on_stop` 收全部）、`src/synox/packs/admin.py`（`reload` 記下卸不掉的 Python 工具）、`src/synox/web/restart.py`（原因、`children`）
- 測試：`tests/test_process_lifecycle.py`（新）、`tests/test_web_restart.py`（多一條）、`tests/conftest.py`（每個測試清帳本）
- 文件：[AGENT.md](../AGENT.md) invariant 36、Map、「跟 SDK 的差異」

## 背景

SYNOX 之後主要是一個長時間開在電腦上的背景服務。擁有者觀察到「開新對話後，子程序沒有放掉、記憶體一直累積」。Claude Code 自己的
session 活著時不放記憶體是合理的（那是它的設計）；但 SYNOX 是呼叫端，**每一個子程序誰開、誰收、什麼時候收，要由 SYNOX 自己負責**，
收不掉的要照實告訴使用者（例如要重開）。

### 盤點（這份 ADR 寫的時候的程式）

| # | 東西 | 在哪開 | 活多久 | 誰收 | 對話結束 | 閒置 | 關 SYNOX | SYNOX 當掉（Windows） |
|---|---|---|---|---|---|---|---|---|
| 1 | `claude -p`（Claude Code 來源） | `llm/claude_code.py` | 一步一個，回完就結束（逾時 180 秒） | 自己結束；逾時、強制停時 SYNOX 殺 | 不留（不續用 session、沒有 `--resume`、沒有常駐） | — | **以前：沒收**（正在跑的那個留著） | **以前：留下 `node`** |
| 2 | MCP 伺服器（stdio） | `packs/mcp.py` `spawn` | 每個（工具, 使用者）一個，長駐 | `McpPool.reap` | 不收（跟對話無關） | 10 分鐘收 | `app.on_stop` → `close_all` | Job Object：跟著結束 |
| 3 | `kind=cli` 工具、建環境（pip／npm） | vendor `JobRunner` | 一次一個呼叫，有逾時 | JobRunner | — | — | JobRunner | Job Object：跟著結束 |
| 4 | cloudflared（手機入口） | `web/remote/tunnel.py` | 手機入口開著的時候 | 入口管理員（時間到、閒置、通道斷） | — | 會收 | `app.on_stop`＋atexit | **留下**（沒有 Job；之後再做） |
| 5 | 工具的完整畫面 | `web/apps/manager.py` | 開著的時候 | 照每個工具的閒置設定 | — | 會收（最多同時幾個有上限） | `app.on_stop` | 不是子程序（同一個程序裡的埠），一起結束 |
| 6 | 提醒視窗、哨兵、重開小幫手、Update.bat | `remindwin/launcher.py`、`web/restart.py`、`update/web_api.py` | **刻意脫離**：SYNOX 關了也要在 | 各自（popup.lock、host.lock 保證只有一個） | — | — | 不收（設計如此） | 不收（設計如此） |
| 7 | 資料升級時叫 cli 工具的 `migrate` | `datastore/packdata.py` `cli_runner` | 升級時一次 | `subprocess.run` 的逾時 | — | — | — | 逾時只殺直接的子程序（少見；之後再做） |
| 8 | 本地模型（LM Studio、Ollama、LLOP…） | **不是 SYNOX 開的** | 那個程式自己管 | 那個程式 | — | — | — | — |
| 9 | 子 agent（0052） | 同一個 `AgentLoop`、同一條執行緒 | 一輪 | — | 沒有另外的程序（每一步照樣一個 `claude -p`） | — | — | — |
| 10 | 每段對話在記憶體裡的東西（`AgentLoop.history`、鎖、`_toolsets`…） | `agent/loop.py` | 到 `/ai_reset`、對話被擠掉、刪掉 | `reset` | 網頁一人最多 30 段（`MAX_CHATS`），被擠掉的一起忘 | 不收 | 程序結束 | 程序結束 |
| 11 | 移除／升級過的 Python 工具 | `packs/admin.reload`、`pkgload.forget` | 到重開 | 只拿掉 `sys.modules` 的那幾個名字 | — | — | 程序結束 | 程序結束 |
| 12 | `~/.claude/projects/<工作資料夾>/*.jsonl` | `claude -p` 自己寫 | **永遠**（每一步一份對話紀錄） | 沒有人 | — | — | — | —（是硬碟，不是記憶體） |

**漏掉的地方與原因**

- **#1 沒有強制停的那條路**（插話關著＝預設、測試、精靈的「測一下」）用 `subprocess.run(timeout=180)`：逾時只殺直接的子程序。
  npm 裝的 Claude Code 是 `claude.cmd`（cmd.exe）→ `node.exe`，殺掉 cmd.exe 之後 **node 留下來**繼續跑、佔著幾百 MB；
  而且 Windows 上 `subprocess.run` 逾時之後還會 `communicate()` 等管線關，node 拿著管線＝**那一輪的執行緒一起卡住**，直到 node 自己結束。
- **#1 SYNOX 關掉或當掉時**，正在跑的 `claude -p` 沒有人收（MCP 有 Job Object，claude 沒有）。重開、更新、Stop.bat 的 `taskkill /T`
  以外的結束方式（例如當掉、被工作管理員結束 python.exe）都會留下 claude／node。
- **#12** 每一步都是一個新的 `claude -p` session，Claude Code 預設把它存成一個對話紀錄檔；SYNOX 從不續用它，只是一直累積在使用者的 `~/.claude`。
- **#11** Python 沒辦法安全地卸載模組：工具 import 的第三方套件、它開的執行緒，在重開之前都還在。以前沒有人告訴使用者。
- **#10** 沒有真的漏：每段對話最多 `2 × history_turns` 則；段數在網頁受 `MAX_CHATS` 限制。封存的段與 Telegram／Discord 私訊的記憶會留到重開，量很小（見「不做」）。

## 決定

1. **一本帳**（`synox/procs.py`）：SYNOX 開的每一個長時間或會開孫程序的子程序都登記（`track`／`untrack`，`tracked` 是 context manager）：
   種類、給人看的名字（不放參數、不放金鑰）、pid、開了多久。`snapshot()`／`counts()` 給狀態看；`kill_all(reason)` 全部收掉，
   **`app.on_stop`（`agent.install` 掛）與 atexit 各叫一次**；一個收不掉不影響其他的。第一批登記：`claude -p`、MCP stdio、cloudflared。
   刻意脫離的（#6）不登記。
2. **整棵樹開、整棵樹收**：`procs.spawn_tree(argv, popen=None, **kw)`。
   - Windows：照 vendor `isdtelekit.jobs.runner`（只讀、不改）與 `packs/mcp.spawn` 的做法——先 suspended 開 → 放進
     **KILL_ON_JOB_CLOSE 的 Job Object** → 放行。之後 SYNOX 不管怎麼結束（正常、當掉、被結束工作），Job 的 handle 一關，整棵樹跟著結束。
     Job 建不起來（很舊的 Windows、SYNOX 自己在不准巢狀的 Job 裡）＝記一次 log，這次執行都退回「新的程序群組＋`taskkill /T /F`」。
   - POSIX：新的 session，收的時候 `killpg(SIGKILL)`。
   - `procs.kill_tree(proc)`：有 Job＝`TerminateJobObject`（連已經跟父程序斷了關係的孫程序也收）；沒有 Job＝`taskkill /T /F`／`killpg`；已結束＝只放掉 Job。
     `procs.release(proc)`：程序結束後關 Job 的 handle（Job 裡如果還有孫程序，一起結束）。
3. **`claude -p` 正式執行一律走 Popen＋整棵樹收**（修訂 0051 §8）：不管 `ABORT` 有沒有設，逾時都殺整棵樹，不再只殺 `claude.cmd`；
   `ABORT` 有設時照舊登記「強制停＝殺整棵樹」。只有測試注入 `runner` 時才走 `subprocess.run` 形狀的舊呼叫（0051 的測試不改斷言）。
   **同時最多 `MAX_PARALLEL`＝4 個 `claude -p`**（整個 SYNOX 共用；一般使用一次只有一兩個，常駐助理、排程、子 agent、幾段對話同時跑時才會碰到）：
   滿了就等，最多等 `timeout` 秒（等不到＝「同時在跑的 Claude Code 已經有 4 個…」的逾時錯誤，照 0053 的分類是 `timeout`），等的時候可以被強制停。
4. **`--no-session-persistence`**：`claude -p` 加這個旗標（Claude Code 的 `--help` 有：「Don't save sessions to disk; they can't be resumed (only works with --print)」），
   不再一步留一份對話紀錄。SYNOX 從不續用 session，所以沒有功能損失。舊版 Claude Code 不認得（「unknown option」）＝這次執行關掉、
   馬上不帶它重送一次，log 建議更新。已經累積在 `~/.claude/projects/` 的舊檔 SYNOX 不動（那是使用者的資料夾），寫在交件說明裡給擁有者自己決定。
5. **MCP、cloudflared** 原本的生命週期不變（閒置回收、`on_stop`、atexit），只是登記到帳本，狀態看得到、`kill_all` 也收得到。
6. **只有重開才放得掉的，照實說**：`procs.note_restart(key, text)`／`restart_reasons()`。第一個用的是 `packs/admin.reload`：之前載入過、
   重新載入後不見了或換了版本的 Python 工具＝記一句「移除或更新過的工具（名字）舊版的程式還留在記憶體裡，重新啟動才會放掉」。
   `web/restart.reasons_of` 把它接在聊天通道的原因後面，所以網頁使用者選單的「🔄 重新啟動」會亮小點、對話框列出原因、按了就重開（不用新的畫面）。
   `GET /api/settings/restart` 多一個 `children`（每一種子程序現在幾個），給之後的狀態頁用。
7. **每段對話的記憶體**：這一批不改（理由見背景 #10）。之後如果要做，規則是：只在記憶存檔開著、那個人的記憶已經寫進檔（不 dirty）、
   沒有一輪在跑時，才把閒置的段從記憶體拿掉，並把那個人從 `_loaded` 拿掉讓下次重讀；`_tomb`（忘掉還沒刪掉的段）照舊優先。存檔關著時不收（收了＝忘掉）。

## 不做（這一批）

- cloudflared 放進 Job Object（現在 SYNOX 當掉時會留下它）；資料升級的 `cli_runner` 逾時殺整棵樹：都少見，之後用同一個 `spawn_tree` 換。
- 定期掃「上一次 SYNOX 留下的孤兒 claude／node」：要看別的程序的命令列，Windows 上沒有 psutil 很難做得穩；有了 Job Object 之後新的不會再產生。
- `doctor` 看帳本：doctor 是另一個程序，看不到正在跑的 SYNOX 的帳本；狀態從網頁的 `GET /api/settings/restart` 看。
- 用 Agent SDK 或 stream-json 的常駐 claude：0051 已經決定維持「每步一次 `claude -p`」。
- 每段對話的 LRU（見決定 7）。

## 測試（全部用假的 Popen／killer／Job，不開任何真的程序）

`tests/test_process_lifecycle.py`：沒有 ABORT 也走 Popen、跑的時候在帳本上、跑完拿掉；逾時（沒有 ABORT）殺整棵樹；送 `--no-session-persistence`、
`--model` 仍在最後；舊版不認得＝拿掉重送一次、別的錯誤不重送；runner 那條也一樣；同時上限滿了＝逾時、等的時候被強制停＝ABORTED、每次都把位子還回去；
`spawn_tree` 拒絕字串、注入的 popen 拿到 `tree_flags`；`kill_tree` 有 Job 用 Job、已結束只放 Job；`kill_all` 收活的、跳過結束的、一個失敗不影響別的；
`agent.install` 掛的 `on_stop` 收帳本；重新載入記下卸不掉的 Python 工具（同版不算）；網頁的原因與 `children`。

## 擁有者在 Windows 真機要驗的

1. 用 npm 裝的 Claude Code（`claude.cmd`）當 AI 來源，連開幾段新對話、各問一兩句：工作管理員「詳細資料」裡 `claude.exe`／`node.exe`
   只在 AI 回話的那幾秒出現，回完就消失，不會隨對話數累積。
2. （有機會再驗）一步超過 180 秒逾時的時候（例如網路很慢）：逾時之後沒有留下 `node.exe`，那一輪有回逾時的錯誤（不會一直卡住）。
3. AI 正在回話時，用工作管理員直接結束 SYNOX 的 `python.exe`：對應的 `node.exe`／`claude.exe` 跟著消失（Job Object）。
4. 跑一陣子之後，`%USERPROFILE%\.claude\projects\` 底下 SYNOX 工作資料夾那一個資料夾不再長新的 `.jsonl`（之前留下的可以自己刪）。
5. 移除或更新一個 Python 工具之後，網頁左下角使用者選單的「重新啟動」亮小點，對話框列出那句原因。
