# ADR 0069：有名字的工作者——用 Markdown＋frontmatter 定義子 agent 的角色，只能收窄、解析不了就不載入、擁有者在電腦前核准指紋

- 日期：2026-12-29
- 狀態：**已採用（2026-12-29），0.3.0-alpha.8 起**（真的 AI 來源待實測）。
- 編號：0068 已保留給跨程序協定那條線；0070 之後保留給服務化。
- 基準：分支 `dev`，commit `e922ed1`。
- 修訂：[0052](0052-subagent-delegation.md)（子 agent 派工；本 ADR 只在它上面加「是誰」，0052 的保證一條都不改）。
- 相關：[0048](0048-turn-kernel.md)（子輪是 `ctx.child()`）、[0054](0054-agent-loop-a-pack.md)（偽造分隔符）、[0044](0044-data-versions-and-migrations.md)（`workers.lock` 的版本）、
  [0028](0028-pack-signatures-official-badge.md) §4 與 [0067](0067-local-service-bridge.md)（「沒核准的不載入、改過就要重新核准」同一個想法）。
- 程式：`src/synox/agent/workers.py`（格式、核准紀錄、載入）、`agent/workers_cli.py`（`python -m synox workers`）、`agent/delegate.py`（`narrow` 的 `worker`、`check_args` 的 `agent`）、
  `agent/tools.py`（`delegate_spec` 的 `agent` 參數）、`agent/prompt.py`（`role_layer`）、`agent/loop.py`（`_delegate`、`_sub_prepare`）、`doctor.py`、`packs/manifest.py`（保留名字）。
- 來源：維護者的私有研究檔（業界格式比較、現況盤點）與獨立的把關報告。
- 標籤：**已查證**／**推測**／**待實測**。

## 背景

ADR 0052 做好了子 agent 的安全骨架：子輪只能收窄工具、不發核准卡、預算從父輪切、結果當資料、深度與次數有程式上限。
但子 agent 沒有「身分」：只有一段固定的「你是小幫手」，主 AI 每次都要在任務說明裡自己寫「你要扮演誰、怎麼回報」。
想要「查資料的人」「檢查的人」「唱反調的人」分工，就沒有地方定義——這是之後多 agent 合作的底。

業界（**已查證**）：Claude Code（`.claude/agents/*.md`）、GitHub Copilot（`.github/agents/*.agent.md`）、OpenCode（`.opencode/agents/*.md`）
都用「Markdown＋YAML frontmatter、正文＝系統提示」，必填 `name`、`description`，選填 `tools`、`model`。
這幾家都**不保證**子代理權限比父層窄（例如 Claude Code 的子代理可以自己設 `permissionMode`）——收窄是 SYNOX 自己要保證的。

## 決定（第一步）

| # | 題目 | 決定 |
|---|---|---|
| 1 | 格式 | 一個工作者＝一個 `*.md`：frontmatter（一行一個 `key: value`）＋正文。欄位名照 Claude Code；SYNOX 自己的欄位用 `synox-` 開頭。**可攜的只有格式和正文**：工具名是 SYNOX 的（`note__list`），Claude Code 的 `Read`／`Bash` 在這裡對不到工具 |
| 2 | 必填 | `name`（小寫英數字與單個 `-`、1～64 字、**跟檔名一樣**）、`description`（一行、≤ 200 字）、正文（≤ 4,000 字，**提案值**） |
| 3 | 認得的選填 | `tools`（一行逗號分隔；`none`＝沒有工具）、`disallowedTools`、`model`（第一步**只認 `inherit`**）、`maxTurns`、`synox-seconds` |
| 4 | **解析不了＝整份不載入**（fail-closed） | 沒有 frontmatter、沒有收尾的 `---`、多行值或 YAML 清單（縮排續行、`- 項目`、`[ ]`、`|`、`>`）、值是空的、重複的鍵、不認得的 `synox-` 欄位、會放寬權限或 SYNOX 刻意不做的欄位（`permissionMode`、`hooks`、`mcpServers`、`skills`、`memory`、`isolation`、`background`、`initialPrompt`、`omitClaudeMd`）、`model` 不是 inherit、名字跟檔名不同、超過長度、不是 UTF-8。**不會**有「`tools` 讀成空的＝沒寫＝全部工具」這條路。其他不認得的欄位（`color`、`effort`…）不影響權限：忽略，doctor 一行提醒 |
| 5 | 權限 | 子輪工具＝父輪這一輪可用的 ∩ 派工時的 `tools` ∩ 工作者的 `tools`（**獨立的參數**：`None`＝沒寫、不另限；**空集合＝只剩 `system__cannot_do`**）− `disallowedTools` − 會出核准卡的。**每次呼叫照樣 `ai_decision`**。工作者檔永遠不能加工具、不能開核准卡、不能拿驗證碼 |
| 6 | 位置 | **固定** `<data_dir>/agents/`（沒有設定可以改；不進 git）。只讀這一層的 `*.md`，不跟連結的檔；`agents/` 本身是 symlink／junction 指到別處＝一個都不載入 |
| 7 | 核准 | **新檔、改過的檔都要擁有者在電腦前核准一次才載入**：`python -m synox workers approve <name>` 只在互動的終端機、印出全部內容、要親手打一次名字（沒有 `--yes`）；把檔案 sha256 記進 `<data_dir>/workers.lock`。之後檔案被改過（任何人、任何工具）＝指紋對不上＝不載入，要再核准。核准時讀到的跟給人看的不一樣＝不記。不做網頁的核准頁（第一步只有終端機） |
| 8 | 注入面 | `name`、`description` 會進父輪的派工工具規格；`name`／`description`／`tools`／正文都擋偽造的 SYNOX 分隔符（`delimit.looks_forged`、`forged_input`），`name`／`description` 也擋控制字元與看不見的方向字元；命中＝整份不載入 |
| 9 | 系統提示 | 子輪＝`system_prompt`（第 1～5 層）＋`sub_rules`＋**角色層**＋第 7 層。角色層優先序最低：標題「這個工作者的角色（使用者設定；上面的規則優先）」，**正文不包分隔符**（分隔符代表「資料不是指令」；角色是擁有者核准過的指令，跟頻道 AI 的 persona 同一個做法）；第 7 層（分隔符那一行、時間）仍在最後 |
| 10 | 派工工具 | `system__delegate` 多一個選填參數 `agent`（`enum`＝目前載入的名字，說明列「名字：描述」，最多 20 個）；沒填＝匿名小幫手。**沒有任何載入成功的工作者＝規格、參數檢查、提示跟 0052 一字不差**（測試鎖住）。執行時再讀一次：當下沒載入的名字＝一句工具錯誤，不開子輪、不算一次派工 |
| 11 | 步數、秒數 | `maxTurns`／`synox-seconds` 只能更小：`min(派工時的 steps 或 subagent_steps, maxTurns, 父輪剩下的 − 1)`；秒數 `min(subagent_seconds, synox-seconds)`（`subagent_seconds` 0＝不限時用工作者的） |
| 12 | 結果 | 照 0052 §10；SYSTEM 寫的事實在第一行之後多一行「工作者：<name>」 |
| 13 | 開關 | 跟著 `agent.subagents`（預設關）。關＝不讀任何工作者檔，一切跟現在一樣 |
| 14 | 模型 | 第一步跟主 AI 同一個（只認 `model: inherit`）；~~循序、一次一個~~ **同時跑幾個看設定，預設不限**（2026-12-29 擁有者在看板決定，見文末「修訂」）；不改主對話身分；不做「同題多角度比對」（照舊：只有擁有者明說才用） |
| 15 | 內建範例 | **第一步不放**（`src/synox/agents/` 不存在）：範例寫在 [workers.md](../workers.md) |
| 16 | 保留名字 | 個人版 `data=user` 的工具可寫 `<data_dir>/<工具名>/`：新裝的工具不准叫 `agents`（`packs/manifest.RESERVED_NAMES`，嚴格檢查才擋）。真正守住的是第 7 點的指紋：個人版的沙盒（`none`）不是隔離，工具寫得進去也不會生效 |

## 資料

- `<data_dir>/agents/*.md`：使用者寫的，SYNOX 只讀、不寫，**不需要版本**（不認的欄位照第 4 點處理）。
- `<data_dir>/workers.lock`：JSON，`schema_version: 1`（`agent/workers.LOCK`，0→1 補上 `workers` 物件）、`{"workers": {"<name>": {"sha256", "approved_at", "via"}}}`。
  比較新的 SYNOX 寫的、讀不懂＝**一個都不算核准**（不載入），也不准用舊格式蓋過去。沒有對話內容、沒有私人資料。
- 設定沒有新鍵（工作者跟著 `agent.subagents`），不升 `config.json` 的版本。

## 為什麼不選別的

- **沿用 `skills.parse`（單行 key: value、看不懂的行略過）**：照抄 Claude Code 的檔（`tools` 寫成 YAML 清單）會讀成「沒寫」，等於拿到全部工具。工作者要嚴格版、看不懂就拒。
- **先把工作者的 `tools` 跟派工時的 `tools` 交集好再傳給 `narrow`**：`narrow` 用 `if wanted:` 判斷，空的交集會走「沒指定＝全部」。工作者另外一個參數。
- **`agent.workers_dir` 設定**：可以指到工具寫得到的資料夾，就成了後門；固定位置少一個設定也少一個後門。
- **不核准、放進資料夾就生效**：AI 用寫檔類工具寫一個工作者，就等於自己改子輪的指令。
- **正文包進分隔符**：SYNOX 的分隔符代表「裡面是資料、不是指令」，模型可能就不照角色做。
- **把 `permissionMode`、`hooks` 忽略就好**：使用者會以為它有作用；拒載＋說明比較誠實，也比較嚴。
- **CrewAI 的 YAML（role／goal／backstory）、A2A Agent Card**：前者框架專用；後者是對外的能力名片，不是系統提示，SYNOX 也不開對外埠。

## 不做的（之後各自一小步、各自先寫 ADR 或修訂本 ADR）

- 每個工作者換模型（`llm.profiles` 具名來源）。前提：(a) 只能選擁有者設定好的具名來源；(b) **資料等級不能外流**——父輪用本機模型、子輪換成雲端時，
  任務說明與工具結果會送到雲端，至少要擁有者在設定裡明確同意；(c) 額度照 0066／0046 算到父輪。
- 並行子輪；「同題多角度比對」（也要受 `subagents_per_turn` 約束，不另開額度）。
- 主對話的身分（persona）：主對話不走 `narrow`，**唯讀身分要另寫一個主對話的收窄點**，不能只靠提示。
- 工具附帶的工作者（pack 的 `agents/`，照工具的簽章與核准走；同名不能蓋過使用者的）；網頁上的工作者編輯與核准頁（要照這台電腦的核准規則、CSRF／Origin）。
- 常駐助理（`runtime/mother.py`）不套工作者檔：它的 ROLE 規定了輸出格式與 soul 的寫入，是安全相關的合約。
- 結果裡寫完整的呼叫鏈（例如 `researcher>checker`）。

## 已知代價

- Claude Code 的檔要改寫才用得上：工具名不同、多行清單要改成一行、`permissionMode` 等要拿掉。doctor 與 `workers` 指令會說哪一行不行。
- 每次改工作者檔都要回到電腦前核准一次。治安優先，接受。

## 修訂（2026-12-29，擁有者在看板決定；0.3.0-alpha.9）：小幫手同時跑幾個

擁有者：本地聊天要開幾個就開幾個，每一段對話能開的小幫手也一樣，不用替使用者設限；但設定裡要有開關，讓跑不動的電腦可以排隊。

| # | 決定 |
|---|---|
| W1 | 設定 `agent.subagent_parallel`：**0＝不限（預設）**、1＝一次一個（低效能電腦）、2–5＝上限。網頁「設定 → 電腦 → 🧑‍🤝‍🧑 小幫手同時跑幾個」（只有擁有者）或 config.json；下一次派工起生效 |
| W2 | 不是 1：AI 同一步連著叫的幾個 `system__delegate` **同時跑**（各一條執行緒），最多「設定的上限」個，多的照舊一個一個來 |
| W3 | 是 1 或有上限：整個 SYNOX 根輪派出去的小幫手經一個 `delegate.Gate` 排隊（跨對話也算）；小幫手再派的孫輪用父輪的位子（不會自己卡住自己）；父輪被叫停時不再等位子 |
| W4 | **治安不變**：準備（`offer`、`check_args`、收窄、預算）一律在父輪的執行緒上依序做；在別的執行緒跑的子輪帶著父輪的執行緒狀態（`delegate.carry_thread_state`：來源、角色、外部交辦、runtime 起因、router 指定），所以權限判斷、外部交辦要出卡、私人工具不給，都跟循序時一樣。子輪照舊不出卡、不送東西給人、每次呼叫照樣 `ai_decision` |
| W5 | 預算：同一步平行的幾個**平分**父輪剩下的步數（父輪自己留一步）與 token 上限（有設的話）；整棵樹一個上限照舊。結果照 AI 叫的順序併回 |

**代價**：平行時「強制停」看到的父輪狀態（正在等模型還是在跑工具）是幾個小幫手裡最後更新的那個；取消照舊沿 `cancel.link` 一路傳下去。
Claude Code 來源會同時開好幾個 `claude` 程序（0052 待實測那條「同一時間只有一個」不再成立；要一個就設成 1）。

## 測試怎麼守（`tests/test_workers.py`，全部假的：不連網、不叫真的 AI）

1. 沒有工作者檔、只有沒核准的、只有格式不對的：派工工具規格、工具清單、系統提示跟 0052 一字不差；`check_args` 的訊息不變。
2. 多行 YAML 的 `tools`／`disallowedTools`、flow 寫法、空值、重複鍵、`permissionMode`、`hooks`、`model: sonnet`、不認得的 `synox-` 欄位 → 整份不載入；就算有人把指紋寫進核准紀錄也一樣。
3. `tools: none` → 子輪只剩 `system__cannot_do`；派工的 `tools` 跟工作者的 `tools` 交集是空的 → 一樣只剩 `system__cannot_do`；`disallowedTools` 減得掉。
4. 沒核准不載入、核准後改過不載入、拿掉核准不載入；`agents/` 指到別處不載入也不准核准；`workers.lock` 太新或壞掉＝一個都不算核准；非互動的終端機不能核准、要打名字、看的時候被改＝不記；沒有 `--yes`；新裝的工具不准叫 `agents`。
5. 描述與正文的偽造分隔符、看不見的字元 → 不載入；規格的 `agent` 列「名字：描述」。
6. 角色層在 `sub_rules` 之後、第 7 層之前、沒有包分隔符；父輪提示沒有角色正文；結果有「工作者：<name>」；`maxTurns` 砍步數、`synox-seconds` 不能放寬；不存在的名字一句錯誤、不開子輪。
7. `agent.subagents` 關：一個工作者檔都不讀。
