# 從命令列與其他 AI 使用 SYNOX

不開網頁也能用 SYNOX：在終端機打一個短指令，或讓 Claude Code、Codex 這類 AI 工具接上 SYNOX。決定與理由在
[ADR 0071](adr/0071-cli-hub-external-callers.md)，細節在[設計稿](design/20261229-cli-hub.md)。

| 想做的事 | 指令 |
|---|---|
| 直接執行 SYNOX 裝好的工具（不經 SYNOX 的 AI） | `synox call <工具> <動作> 欄位=值` |
| 把一件事交給 SYNOX 的 AI，在背景做 | `synox do "要做的事"` → 拿到任務編號 |
| 看交辦的事做完沒、拿答案 | `synox task <編號> --wait` |
| 給 Claude Code、Codex 等用（MCP） | 設定檔裡的指令寫 `synox mcp` |

下面的 `synox` 指的是 SYNOX 資料夾裡的 Python：Windows 是 `<SYNOX>\.venv\Scripts\python.exe -m synox`
（或 `<SYNOX>\.venv\Scripts\synox.exe`），其他系統是 `<SYNOX>/.venv/bin/python -m synox`。`<SYNOX>` 換成你的 SYNOX 資料夾。

## 1. 先打開「外部入口」（只要一次，預設是關的）

1. 在跑 SYNOX 的**這台電腦**上打開 SYNOX 網頁（桌面的 SYNOX 捷徑，或 `synox open`）。
2. 「⚙ 設定」→「🔐 安全」→「📨 命令列與外部 AI」。
3. 選有效幾天（1／7／30／90，預設 30；到了自動關），按「打開」。
   「外部呼叫可以直接寫入」先**不要勾**：不勾的話，外部要寫入（記一筆、下載…）時會出一張核准卡給你按。

- 打開只能在這台電腦上做（手機、別台電腦打開的網頁只能關掉）。開了「危險的動作要先解鎖」的話，會先要你解鎖。
- 要關：同一張卡按「關掉」，或在終端機打 `synox hub off`。終端機**不能**打開（不然在終端機裡的 AI 也能自己打開）。
- 看狀態：`synox hub`。

## 2. 直接執行工具（不經 AI）

```text
synox call                         # 外部可以用的工具
synox call video                   # video 這個工具有哪些動作、要什麼參數
synox call video list              # 執行（讀：馬上做）
synox call video download urls="https://example.com/a https://example.com/b"
                                   # 寫入：出核准卡 → 回「等你按卡」＋任務編號
synox task t-1a2b3c4d --wait       # 按了之後拿結果
```

- 工具在它自己的環境裡跑（它自己的 `.venv`、沙盒、存好的帳密），你不用管。
- 參數寫 `欄位=值`；沒寫欄位名的值照順序填。也可以把工具與動作寫成一個字：`synox call video__list`。
- 寫入與危險的動作會出核准卡，卡在網頁的「🔌 外部呼叫」那一段對話裡；按 ✅ 才做。

## 3. 把事情交給 SYNOX 的 AI

```text
synox do "把這兩支影片下載下來：https://example.com/a https://example.com/b"
  📨 交給 SYNOX 了：t-1a2b3c4d（網頁上有一段「把這兩支影片下載下來…」的對話）
synox task t-1a2b3c4d --wait       # 等它做完（或等你按卡）再回來
synox task                         # 最近的任務
synox task t-1a2b3c4d --cancel     # 取消
```

- 每一件會在你的 SYNOX 網頁多一段對話（標題「📨 …」），第一行寫著這是從命令列交辦的、誰（自稱）交辦的。
  AI 的回答、核准卡都在那一段；你也可以接著在那裡跟它講話（那一段對話裡的寫入一樣要按卡、私人工具一樣不給——答案可能會回到外部的 AI）。
- AI 要寫入或做危險的事，一樣出核准卡給你按（除非你打開了「直接寫入」；危險的永遠要按）。
- 同時只做一件，其他排隊；一小時最多交辦 20 件。

## 4. 給程式與其他 AI 讀：`--json` 與 exit code

每個指令加 `--json` 都回同一個形狀：

```json
{"synox_hub": 1, "ok": true, "status": "completed", "tool": "video__list",
 "text": "給人看的那幾行", "data": {"files": ["…"]}, "task": null, "error": null}
```

| 欄位 | 意思 |
|---|---|
| `ok` | 這個請求有沒有被處理（`false` 時看 `error.code`） |
| `status` | `working`（在做）／`input_required`（等你按卡或回答）／`completed`／`failed`／`cancelled` |
| `text`、`data` | 工具的結果：給人看的字、工具回的結構化資料 |
| `task`、`answer`、`tools` | 任務編號；交辦的事 AI 的回答；用過哪些工具（只有名字，不含參數） |
| `error.code` | `not_running`、`hub_off`、`elevated`、`busy`、`rate_limited`、`no_response`、`unknown_tool`、`denied`、`private_tool`、`gate4`、`needs_web`、`no_ai`、`not_found`、`tool_failed`、`timeout`… |

| exit code | 意思 |
|---|---|
| 0 | 做完了（或 `synox do` 收下了） |
| 1 | 工具或任務失敗 |
| 2 | 指令打錯 |
| 3 | SYNOX 不能用（沒在跑、外部入口沒開、以系統管理員身分在跑、太忙） |
| 4 | 不准、沒有這個工具、參數不對 |
| 5 | 等你（核准卡、AI 在問問題） |
| 6 | 還在跑（`--wait` 等到時間了） |
| 7 | 取消了 |

`--client <名字>` 可以說自己是誰（例如 `--client my-script`），只進紀錄，不影響權限。

## 5. 接到其他 AI（MCP，只走 stdio，不開任何埠）

SYNOX 是一個 MCP 伺服器：AI 工具自己開 `synox mcp` 這個子程序、用 stdin／stdout 講話。新版（2026-07-28）與舊版的 MCP 客戶端都可以。
工具有 5 個：`synox_tools`（有哪些）、`synox_call`（直接執行）、`synox_do`（交辦）、`synox_task`（看任務）、`synox_cancel`（取消）。

**指令一律寫 Python 的完整路徑**（不要用 `.bat`／`.cmd`，Windows 上有些客戶端包 `cmd /c` 會出錯）。下面的 `<PY>` 換成
`<SYNOX>\.venv\Scripts\python.exe`（Windows）或 `<SYNOX>/.venv/bin/python`。

| AI 工具 | 怎麼加 |
|---|---|
| Claude Code | `claude mcp add --transport stdio --scope user synox -- <PY> -m synox mcp` |
| Codex CLI | `codex mcp add synox -- <PY> -m synox mcp`（或 `~/.codex/config.toml` 的 `[mcp_servers.synox]`：`command = "<PY>"`、`args = ["-m", "synox", "mcp"]`；交辦的事要等比較久時把 `tool_timeout_sec` 調大） |
| Claude Desktop | `claude_desktop_config.json` 的 `"mcpServers": {"synox": {"command": "<PY>", "args": ["-m", "synox", "mcp"]}}` |
| Grok CLI | `grok mcp add synox -- <PY> -m synox mcp`（它也讀 Claude Code 的設定） |
| OpenClaw | `openclaw mcp add synox --command <PY> --arg -m --arg synox --arg mcp` |
| ChatGPT（一般版）、xAI API | 只收「網路上的」MCP（遠端 connector）。SYNOX 不對外開埠，所以這版接不了 |

**說明書（Agent Skills）**：`synox hub skill` 印出一份 `SKILL.md`（教 AI 怎麼用上面的指令、碰到核准卡要怎麼做），存到你那個 AI 的 skills 資料夾：
Claude Code `~/.claude/skills/synox/SKILL.md`；Codex、OpenClaw `~/.agents/skills/synox/SKILL.md`。

## 6. 安全：SYNOX 這邊強制的規則

| 規則 | 為什麼 |
|---|---|
| 外部送來的每個請求都當成「AI 發起」，不是你本人 | 同一個帳號的程式分不出是你在打字還是 AI 在打字；當成本人會讓外部 AI 拿到只有你才有的（驗證碼、解鎖） |
| 權限跟 SYNOX 自己的 AI 呼叫工具是同一個判斷 | 不另開後門；`ai: false` 的指令、要你自己打的指令外部一樣叫不到 |
| 寫入出核准卡（可以打開直接寫入）、危險的一定出卡，卡只能在這台電腦的網頁上按 | 外部 AI 會被它讀到的網頁、檔案騙；寫入前你看一眼 |
| 驗證碼、密碼永遠不經過它們 | 外部入口不走聊天的那條路，送來的字不會被當成驗證碼 |
| 私人工具（工具宣告「資料不給遠端 AI」）看不到 | 外部的 AI 多半在雲端 |
| 不開任何網路埠；請求走你自己使用者資料夾裡的收發資料夾 | 別的帳號、網路、瀏覽器裡的網頁都送不進來；SYNOX 關著時寫的請求 2 分鐘後就作廢 |
| SYNOX 以系統管理員身分在跑時，外部入口不收 | 一般權限的程式不能借 SYNOX 提權 |
| 預設關、到期自動關（最長 90 天）、終端機只能關；開關存在保管箱 | 打開要你本人在這台電腦上按；會改檔的外部 AI 寫一個設定檔也打不開 |
| 每個請求（含被擋的）記進 `data/security_audit.jsonl` | 只記誰（自稱）、哪個工具、結果，不記參數 |

要知道的代價：工具回的結果會交給叫它的那個程式——如果是雲端的 AI，那些資料就送到那家公司了。同一個帳號下的惡意程式本來就能做 SYNOX 做得到的事，
外部入口防的是別的帳號、網路、瀏覽器、提權，以及被騙的外部 AI（靠核准卡）。

## 7. 遇到問題

| 看到 | 怎麼辦 |
|---|---|
| `not_running`（exit 3） | SYNOX 沒在跑：`synox open`，或指令加 `--start` |
| `hub_off`（exit 3） | 外部入口沒開或到期了：照第 1 節打開 |
| `elevated`（exit 3） | SYNOX 用系統管理員身分開的：關掉，用一般方式重開 |
| `no_response`（exit 3） | SYNOX 沒有在 8 秒內拿走請求：看 SYNOX 視窗，或重開 SYNOX |
| `input_required`（exit 5） | 到網頁按核准卡（「🔌 外部呼叫」或「📨 …」那一段），再 `synox task <編號> --wait` |
| `private_tool`、`denied`（exit 4） | 這個工具外部不能用；要用就在 SYNOX 的對話框裡自己跟它講 |
| `needs_web`（exit 4） | 交辦與核准卡都要網頁介面：`config.json` 的 `web.enabled` 要是 `true` |
