# 架構決定（ADR）索引

一件決定一個檔。每份開頭有「日期」「狀態」；**兩邊對不上時以程式為準**，並順手把 ADR 的狀態改對。

## 什麼時候要寫 ADR

改到下面任何一項，先寫（或改）一份 ADR，再寫程式：

- **安全邊界**：權限的交會點（`policy.decide`／`ai_decision`）、核准卡、驗證碼、五關、信任層級、沙盒、簽章、網頁綁定與登入。
- **對外的合約**：`pack.json` 欄位、SDK 介面（`SDK_VERSION`）、子程序的環境變數與 JSON 信封、網頁 API 的合約文件（`runtime-api.md`、`apps-api.md`）。
- **資料格式**：`config.json`、`data/` 底下的檔案格式、要轉換舊資料的改動。
- **AI 的行為規則**：提示的分層、完成宣稱檢查、工具挑選、context 預算這類「harness」的規則。
- 會讓使用者多做事、或改變「什麼會離開這台電腦」的改動。

只是修錯、重構、加測試、改文件：不用寫 ADR，CHANGELOG 寫一行就好。

## 編號與格式

- 檔名 `NNNN-<英文短名>.md`，四位數、**接著目前最大的號碼往下編**（現在最大是 0080，下一份是 **0081**）。
  號碼不重用、不改號；撞號時晚進來的那一份改號，並在兩份與本索引註明（例：0024 原本叫 0023）。
- **0032 是空號**：當初留給「給 AI 的結構化結果與核准後叫醒」的實作分支，那個分支沒有另寫 ADR，介面記在 [0038](0038-wake-ai-after-card.md)。不要拿 0032 給新的決定。
- 開頭固定幾行：`# ADR NNNN：<標題>`、`- 日期：YYYY-MM-DD`、`- 狀態：提案｜已採用｜已取代（被 NNNN）｜作廢`，有實作分支就寫分支名。
  內文建議：背景 → 決定 → 為什麼不選別的 → 已知代價與不做 → 測試怎麼守。
- 狀態變了（提案 → 已採用、有了程式）就改那一行，並在本索引同步。
- 公開 repo：ADR 裡不放擁有者的原話、私人專案名或本機路徑；「來源是維護者的私有文件」這種說法可以。

## 全部 ADR

狀態欄：**已採用**＝有程式、照它做；**提案**＝契約定稿或還在討論、還沒有程式（或只有一部分）。

| # | 標題 | 狀態 |
|---|---|---|
| [0001](0001-runtime-loop-heartbeat-mother-session.md) | Runtime loop、心跳、常駐助理（母 session）與 soul.md | 已採用 |
| [0002](0002-soul-md-in-chat-assistant-prompt.md) | soul.md 放進對話助理的系統提示（唯讀、包在分隔符裡） | 已採用 |
| [0003](0003-distribution-git-clone-and-installer.md) | 發佈方式（git clone＋安裝程式）、工具庫放哪裡、乾淨安裝（沒有 hidden dependency） | 已採用（安裝程式還沒在空白電腦上實測） |
| [0004](0004-activator-event-driven-rules.md) | 連動（activator）：任務做完就觸發下一件，防無限連動 | 已採用 |
| [0005](0005-soul-ledger-memory-provenance-review.md) | soul 帳本：助理筆記的來歷、有疑慮先問、取代不刪除、整理與遺忘 | 已採用 |
| [0006](0006-keep-awake-screen-may-sleep.md) | 保持清醒：電腦不睡、螢幕可以熄 | 已採用 |
| [0007](0007-local-llm-platform.md) | 本地模型是內建能力（`llm.kind = "local"`） | 已採用 |
| [0008](0008-completion-guard.md) | 虛假完成檢測：說做好了卻沒有成功的工具呼叫＝不放行 | 已採用 |
| [0009](0009-leaked-tool-call-recovery.md) | 救回文字裡洩漏的工具呼叫、剝除思考段 | 已採用 |
| [0010](0010-stop-words.md) | 停止詞 | 已採用 |
| [0011](0011-cannot-do-exit.md) | 「做不到」的出口 `system__cannot_do` | 已採用 |
| [0012](0012-repeat-failure-and-step-limit-summary.md) | 同一個呼叫連續失敗就停、步數用完請 AI 總結 | 已採用 |
| [0013](0013-tool-scenario-descriptions.md) | 工具說明精簡化：`commands[].ai.scenario` | 已採用 |
| [0014](0014-per-turn-tool-cap.md) | 每輪工具數上限與「auto」的共用判斷 | 已採用 |
| [0015](0015-context-budget.md) | Context 預算：估算與分級截斷 | 已採用 |
| [0016](0016-tool-result-cap.md) | 工具結果上限 | 已採用 |
| [0017](0017-tail-rules-and-time-last.md) | 系統提示尾端重注入本輪規則、時間放最後一行 | 已採用 |
| [0018](0018-goal-recitation.md) | 多步時覆誦目標 | 已採用 |
| [0019](0019-qwen3-no-think-sampling.md) | Qwen3 不思考模式的取樣參數（只有 Ollama） | 已採用 |
| [0020](0020-eval-missing-tool-param-and-metrics.md) | 評測擴充：missing_tool／missing_param 與指標 | 已採用 |
| [0021](0021-vlm-vision.md) | 看圖（VLM）：只加 provider 能力，harness 不分叉 | 已採用（沒在真的 VLM 上跑過） |
| [0022](0022-ecosystem-bridge-and-sandbox.md) | 接上其他生態、npm 工具、技能市集、隔離與預覽 | 已採用（附修正 O1；目錄簽章還沒做） |
| [0023](0023-updates-and-hotfixes.md) | SYNOX 自己更新：檢查更新、`synox update`、hotfix、退回 | 已採用 |
| [0024](0024-tool-apps-services.md) | 工具服務：每個工具自己的完整網頁，要用才開 | 已採用（真機關卡 G1 待測） |
| [0025](0025-guard-core-and-stepup.md) | 門禁核心（來源、輸入、稽核）與手機驗證器 | 已採用 |
| [0026](0026-remote-tool-apps.md) | 在手機上打開工具的畫面（臨時通道） | 已採用（真的通道與手機實測待做） |
| [0027](0027-multi-file-python-packs.md) | kind=python 的工具可以是多個檔（`python.package`） | 已採用 |
| [0028](0028-pack-signatures-official-badge.md) | 工具的簽章與「官方」標章、沒經過安裝頁不載入、面板隔開 | 已採用（官方公鑰還沒貼進程式） |
| [0029](0029-reminder-delivery-on-notify-hub.md) | 提醒必達：資料格式、排程回執、送達與重試、提醒視窗與哨兵 | 已採用（W1、W2 隨 0.2.1-alpha.1 發佈） |
| [0030](0030-tool-registration-index.md) | 工具登記與索引（`agent` 區塊、`requires.packs`／`requires.system`） | 已採用 |
| [0031](0031-soul-habits-and-prefs.md) | 習慣與規則寫在 soul.md；工具照宣告拿值；AI 只能提議 | 已採用 |
| 0032 | （空號，見上面「編號與格式」） | — |
| [0033](0033-work-protocol-work1.md) | 工作協定 `work/1`：工具的七個動作 | 提案（還沒有程式） |
| [0034](0034-pack-agent-work.md) | pack.json 的 `agent.work` | 提案（還沒有程式） |
| [0035](0035-workmode-core.md) | 工作模式的核心（`workmode.py`）與在 SYNOX 的掛點 | 提案（還沒有程式） |
| [0036](0036-triangle-review.md) | 三角審查：執行者、挑錯者、驗證者 | 提案（還沒有程式） |
| [0037](0037-approval-cards-upgrade.md) | 核准卡升級：檢查、之前→之後、多動作、編號、收回、過期 | 提案（還沒有程式） |
| [0038](0038-wake-ai-after-card.md) | 核准卡執行完叫醒 AI | 第一段已採用（`agent/wake.py`）；後兩段提案 |
| [0039](0039-local-project-link.md) | 本機專案直接接（`link`、synox-agent 結構） | 提案（還沒有程式） |
| [0040](0040-notify-lanes.md) | 通知分流：主線與安靜線、太久沒處理才升級 | 提案（還沒有程式） |
| [0041](0041-pack-warnings.md) | pack.json 的標記警告（`warnings`）：每個看得到工具的地方都顯示、第一次啟用要確認 | 已採用 |
| [0042](0042-theme-tokens-single-source-and-forward-compat.md) | 外觀的顏色只宣告一次（contract）、舊外觀包遇到新 token 不會壞、套用時列逐項檢查 | 已採用 |
| [0043](0043-version-order-and-upgrade-matrix.md) | 版本號的排序（SemVer）、升級矩陣、錯版只能往前補、不相容的工具新版不算「有新版」 | 已採用（預覽版的通道 2026-11-19 決定，見 0045） |
| [0044](0044-data-versions-and-migrations.md) | 每份持久化資料都有版本號、逐版連續遷移；工具的 `data_schema` 與 data-adapter 契約；不服務降級 | 提案（有程式；待擁有者確認備份份數、cli 契約細節） |
| [0045](0045-update-channels.md) | 更新檢查同時顯示正式版與測試版（SemVer 排序）、更新通道 `updates.channel`（預設只提醒正式版）；修訂 0023 U3 | 已採用 |
| [0046](0046-llm-source-tree-and-waterfall.md) | AI 來源改成分步選擇（ntu_easy_llm 0.6 的來源目錄、`kind: "source"`）、錯誤照種類說人話、可選的備援 `llm.waterfall`（ask＝按鈕卡） | 已採用（router 與新 adapter 合併後待實測） |
| [0047](0047-web-update-and-deps-sync.md) | 網頁一鍵更新（只收有簽章的；背景 prepare＋`Update.bat -Apply`）、網頁「回到上一版」、啟動時把 `.venv` 的套件補到這版要的（選裝組記在 `data/deps.json`）；修訂 0023 | 提案（已照建議實作；W1～W4 待擁有者決定） |
| [0048](0048-turn-kernel.md) | 一輪的核心：`TurnContext`（turn id、對話鍵、父輪、深度、限制、取消旗標、收件匣、追蹤、送出匣）、進行中的輪的登記表、`_turn_body` 拆成有掛點的步驟（`before_model`／`after_tool`／`on_turn_end`…）、現有出口清單（特徵測試的依據）、追蹤檔 `data/agent_trace/`（參數值不落檔）；之後的插話、中斷、子 agent 掛在哪 | 已實作（分支 `feat/turn-kernel`；插話、中斷、子 agent 只有位置） |
| [0049](0049-agent-memory-store.md) | AI 對話記憶存檔：`data/agent_memory/<id>.json.enc`（保管箱、每人自己的金鑰；沒有保管箱就不存）、版本與讀時遷移、輪數與天數上限、`/ai_reset`／＋新對話／被擠掉／徹底刪除的語意不變、壞檔不擋啟動 | 已實作（2026-12-04，gent/memory_store.py） |
| [0050](0050-turn-delivery-status-card.md) | 一輪的送出：不響的狀態卡（人話步驟、結束收掉）、送出順序「答案 → 面板 → 核准卡」、出錯只響一則；`agent.status_card`（預設關），通道撐不住就照現行；跟 0037／0038 的關係 | 提案（還沒有程式） |
| [0051](0051-steering-and-stop.md) | 輪中插話與中斷：每段對話一條先進先出的佇列（叫醒輪也排進去、插話只收人話）、AI 在跑時的新話接進正在跑的那一輪（👀、`before_model` 接、同一步還沒開始的呼叫跳過）、`/ai_stop`／狀態卡〔⏹ 停〕／整句「停」＝中斷、再按一次＝強制停（殺 `claude -p` 整棵程序樹）；`agent.steering` | 已實作（狀態卡上的〔⏹ 停〕等 0050） |
| [0052](0052-subagent-delegation.md) | 子 agent 派工：內部工具 `system__delegate`、子輪全新 context、工具只能收窄（每次仍過 `ai_decision`）、不發核准卡、深度預設 2 上限 3、每輪最多 3 次、循序、預算從父輪切、結果包分隔符、證據併回父輪帳本；`agent.subagents`（預設關） | 已實作（分支 `feat/sub-agents`） |
| [0053](0053-deferred-ai-work.md) | AI 不可用時的延後工作：`ClaudeCodeAdapter` 帶錯誤種類與 `retry_after`（逾時也是一種）、只在一層重試、可排的才排、四個叫 AI 的地方同一個入口、佇列存保管箱、恢復後零工具的輪自動重跑一次／做到一半的先問、`/ai_retry_list`；`agent.deferred` | 已實作 |
| [0054](0054-agent-loop-a-pack.md) | 一輪的幾個小改（前身專案 agent loop 的 A 包）：工具呼叫前寫的字不掉、停在核准卡那一輪先說話再出卡、使用者原話裡偽造的分隔符不交給 AI（E21）、未知例外只給固定一句、系統提示多答案的兩條要求、AI 發的卡過期記進 AI 記憶；loop 清理；`agent.keep_text`／`forged_marks`／`plain_errors`／`answer_rules`／`note_expired` | 已實作（分支 `feat/agent-loop-a-pack`） |
| [0055](0055-context-window-auto.md) | 本地與分享來源一次能讀多長：唯讀偵測（LM Studio 載入的長度、vLLM、llama.cpp、Ollama、LLOP 模型清單）、保守猜值、從錯誤學到上限並縮小再送一次、還不行才講人話（不露參數名）、長度小時工具限 12、Ollama 沒填時 SYNOX 依記憶體選 `num_ctx`；修訂 0007、0015、0046 | 已實作（分支 `feat/context-window`；真機錯誤字樣待實測） |
| [0056](0056-skill-read-loads-tools.md) | 讀說明書就載入它宣告的工具：`agent.skill_load`（auto＝有每輪工具上限的來源）、pack.json `agent` 的 `tools`／`also`／`not`／`confusable`／`remote` 與主題的 `tools`、清單只加不換（輪界才收）、沒載入的不執行、每次／每輪／整段對話的上限、載入範圍只看宣告；私人工具（`remote: false`）不給遠端來源，`agent.remote_skills` 明列才給；修訂 0014 決定 4 | 已實作（分支 `feat/skill-load-tools`；真模型待實測） |
| [0057](0057-official-pack-trust-is-core.md) | 官方簽章驗過的工具信任直接用 core：安裝報告不給選（`trust_fixed`），沒明確選就裝成 core；不是官方的照舊預設 third-party | 已實作（分支 `claude/exciting-hawking-d1ik9u`） |
| [0058](0058-turn-results-room-and-repeat-calls.md) | 這一輪的工具結果有保底的空間（context 預算到不了時不再把剛查到的結果全部省略）、同一個唯讀呼叫這一輪成功過就不再執行也不再送卡（本地來源連續兩步都重複＝下一步不給工具）、追蹤檔多 `context.fit` 一行與 `outcome: repeat`；修訂 0012、0015、0048 | 提案（有程式；本地模型的真機行為待實測） |
| [0059](0059-ask-user-buttons.md) | AI 問使用者時選項畫成按鈕、最後一定有〔我自己輸入〕（內部工具 `system__ask_user`、出口 `asked`）；按鈕的答案是一則人話（同一條路、同一個人、跟著問題過期、不能核准任何東西）；〔我自己輸入〕送「我正在聽」，只有回覆那一則才接上問題（Telegram force reply、Discord 回覆、網頁接好回覆）；`agent.ask_buttons` | 已實作（真機待測） |
| [0060](0060-pack-glance-cards.md) | 工具摘要卡（`web.glance`）：釘上去的工具在 🔔 面板「通知」「鬧鐘」後面各一個分頁（最多 4 個，其他與釘選在「⋯」），樣子跟鬧鐘分頁一樣；工具只給資料（`glance: 1`，SYNOX 截斷、textContent）；按鈕＝pack.json 白名單裡的自己的指令，可帶輸入格（text／number／choice／date／time），伺服器用代號找回、重驗（policy.decide、第 4 關、每分鐘上限），DANGER 先確認；釘選每人一份、有版本 | 已實作（真機待測） |
| [0061](0061-agenda-and-pack-automation.md) | 排程與自動化的總表：`GET /api/agenda`（`{"agenda": 1, "items"}`，提醒、排程指令、AI 重跑、心跳、背景任務、連動、工具的排程，每人只看到自己的、runtime 的只有擁有者）、`POST /api/agenda/<id>/<action>` 轉交本來的 API（同一套權限與解鎖）；pack.json 的 `schedule`（loop 的任務）與 `on`（連動規則），到點以擁有者經 `policy.decide`＋第 4 關、要確認卡的變成「等你處理」；`data/runtime/automation.json`；SDK 0.2.6；修訂 0001、0004 | 已實作（分支 `claude/exciting-hawking-d1ik9u`；畫面暫時的、真機待測） |
| [0062](0062-one-synox-per-computer.md) | 一台電腦一份 SYNOX：Setup.bat 找到別的資料夾裝好的 SYNOX 就交棒（`update.ps1 -Into`，同一條換檔）、`web-login`／精靈只把登入連結送給這個資料夾的 SYNOX（`/alive` 對 `data/web_alive.json`；埠上是別人就問要不要關掉）、`synox install-here` 清掉舊版留下的檔（`setup/files.txt`）並把捷徑指回這一份 | 已實作（分支 `claude/exciting-hawking-d1ik9u`；沒在真的 Windows 上跑過） |
| [0063](0063-llm-context-efficiency.md) | （原本叫 0057，與 dev 撞號改號）送給 AI 的請求省 token、省記憶體：穩定開頭（`agent.stable_prefix`：第 6、7 層與這一輪的狀態接在這一輪使用者那一則後面，系統提示＋工具說明＋對話紀錄多輪逐字相同）、Anthropic 提示快取（`llm.prompt_cache`）、沒有預算時工具結果也有 12000 字上限、Ollama 留存時間（`llm.keep_alive`）、本地 Qwen3 系列在 OpenAI 相容伺服器與 `kind=source` 也關思考；誰負責什麼（快取不會讓 context 變短） | 已實作（分支 `claude/llm-context-efficiency`；真機待實測） |
| [0064](0064-child-process-lifecycle.md) | （原本叫 0058，與 dev 撞號改號）子程序與記憶體的一生：一本帳（`synox/procs.py`，`app.on_stop`＋atexit 全收）、會開孫程序的一律整棵樹開與收（Windows KILL_ON_JOB_CLOSE 的 Job Object，SYNOX 當掉也收）、`claude -p` 逾時也殺整棵樹、同時最多 4 個、`--no-session-persistence`；只有重開才放得掉的（移除／升級過的 Python 工具）列進「🔄 重新啟動」的原因；修訂 0051 §8 | 已實作第一批（分支 `claude/process-lifecycle`；Windows 真機待驗） |
| [0065](0065-deferred-recovery-and-catch-up.md) | （原本叫 0059，與 dev 撞號改號）AI 恢復的時間點與看得到的狀態（0053 的補強）：週額度與時區的重置時間、`anthropic-ratelimit-*-reset`、抖動上限 2 分鐘、知道要等很久就延長期限；免費的用量查詢（§2 已被 0066 取代）；排程的 `/ai` 走 `multi` 也排；錯過太久的 `/schedule_*` 明說不無聲跳過；AI 叫不動時跳過的心跳恢復後補看；主控頁「AI 狀態與排著的事」；逾時的背景任務不疊執行緒 | 已實作（分支 `claude/deferred-recovery`；P1～P6 是提案） |
| [0066](0066-quota-oracle-hook.md) | （原本叫 0060，與 dev 撞號改號）工具提供的額度查詢（quota oracle）接點：pack.json `quota.sources`＋`pack.quota_oracle(fn)`（SDK 0.2.7、只收 kind=python）、只問載入成功且有鎖的工具、系統來源＋45 秒逾時、不疊執行緒、回的只當資料；說用完了＝晚點再試，說還有＝仍要真的探測，最多 6 小時一定真的探測；取代 0065 §2 | 已實作（分支 `claude/quota-oracle-hook`；真機待驗） |
| [0067](0067-local-service-bridge.md) | （原本叫 0063，與 dev 撞號改號）本機服務接頭（0039 的增補）：連接的服務預設唯讀（每個服務一個寫入開關，預設關）、核准蓋到綁定（解析後的直譯器與程式路徑進指紋）、SYNOX 提權時不載入、本機 HTTP 的 `kind: "http"`（固定 loopback、端點白名單、一定要權杖）；設計稿 [design/20261218-local-service-bridge.md](../design/20261218-local-service-bridge.md) | 已採用（2026-12-29），0.3.0-alpha.8 起 |
| [0068](0068-tool-protocol-and-inbox.md) | 工具協定（一條規則、L0–L3）、輕量 SDK 與收件夾：最後一個不是事件的 JSON 行是結果、進度事件行（MCP 欄位名、每行 flush）、取消檔 `SYNOX_CANCEL_FILE`（不用 stdin）、L3 只給已經在跑的服務；收件夾（maildir 式、只收擁有者開的名字、先搬再檢查、提權不讀、純文字通知不給 AI 不帶按鈕不轉手機、頻率上限）；SDK 0.2.8 的 `progress`／`heartbeat`／`result`／`notify`、`synox-sdk check --output／--exec`；修訂 0067 第 9 條 | 已採用（2026-12-29），0.3.0-alpha.8 起 |
| [0069](0069-named-workers.md) | 有名字的工作者（0052 的增補）：`<data_dir>/agents/<name>.md`（Markdown＋frontmatter，欄位照 Claude Code）、解析不了就整份不載入（多行 YAML、放寬權限的欄位、偽造分隔符）、工作者的 `tools` 是獨立的收窄（空集合＝只剩 `system__cannot_do`）、位置固定、擁有者在電腦前核准指紋（`workers.lock`，改過就不載入）、角色層不包分隔符且優先序最低、`system__delegate` 的 `agent` 參數（沒有工作者＝跟 0052 一字不差）；第一步不換模型、不並行、不放內建範例 | 已採用（2026-12-29），0.3.0-alpha.8 起（真的 AI 來源待實測） |
| [0070](0070-autostart-supervisor-tray.md) | 登入時常駐：工作排程器「登入時、一般權限」＋監工（當掉退避重開）＋選裝托盤；只能本人在電腦前開，SYNOX 資料夾別人寫得進去就拒絕；程序間只用 `data/` 的記號檔（停止、重開、更新中），不開埠；托盤的登入連結 120 秒；不用 NSSM、不做服務；修訂 0067 決定 5、invariant 5 | 已採用（2026-12-29），0.3.0-alpha.8 起（真機待實測） |
| [0071](0071-cli-hub-external-callers.md) | 外部入口（hub）：命令列與其他 AI 用 SYNOX——`synox call`（直接執行工具，不經 AI）、`synox do`／`synox task`（交辦給 SYNOX 的 AI、背景做、網頁有專屬的任務對話）、`synox mcp`（MCP stdio 伺服器，新舊兩代都收）；連到正在跑的 SYNOX 走使用者資料夾裡的收發資料夾（不開埠）、新的來源 `hub`（不是人，權限＝`ai_decision`）、危險與寫入出核准卡到這台電腦的網頁、私人工具不給、預設關且只在這台電腦的網頁開、30 天到期、提權不讀；設計稿 [design/20261229-cli-hub.md](../design/20261229-cli-hub.md) | 已採用（2026-12-29），0.3.0-alpha.8 起（照較嚴的選項實作） |
| [0072](0072-mcp-client-dual-era.md) | MCP 用戶端新舊兩代都能連：先 `server/discover` 探 2026-07-28，認得的新版錯誤照它列的版本挑、其他錯誤或不回＝退回 `initialize`（2025-11-25 以前）；新版每個請求 `_meta` 帶版本、`clientCapabilities` 空的、HTTP 鏡射標頭（`x-mcp-header`）、`input_required` 不支援；判定只記在記憶體；權限與核准不變（0068–0071 由其他分支保留） | 已採用（2026-12-29），0.3.0-alpha.8 起（真的新版伺服器待實測） |
| [0073](0073-boot-service-low-privilege.md) | 開機服務（NSSM）：只用虛擬帳號 `NT SERVICE\SYNOX-<雜湊>`（不准 LocalSystem、本人帳號、Administrators 成員、存密碼）；session 0 只放行「從這個資料夾算出來的服務 SID＋不在 Administrators＋沒提權」；NSSM 不自動下載、釘 SHA-256、複製到 Program Files 之後再驗才執行；保管箱金鑰交棒給服務自己的 DPAPI；`synox run` 不讓兩個帳號同時跑；跟登入時常駐二選一；修訂 0070、0067 決定 5 | 已採用（2026-12-30），0.3.0-alpha.9 起（真機待實測） |
| [0074](0074-tool-return-files.md) | 命令列工具把檔案與圖片回傳到對話：宣告 `commands[].files: true` 才給每次專用的輸出資料夾 `SYNOX_OUT_DIR`；結果的 `files` 只能是那個資料夾正下方的名字；先把資料夾改名再檢查（不是連結、不是硬連結、打開後同一個檔）、白名單類型且內容對得上、個數與大小上限；只送給叫的人、只在私訊、不給 AI、log 不記檔名、用完就刪；網頁下載一律當附件；SDK 0.2.9 `out_file()`；`/web` 登入連結縮成 10 分鐘 | 已採用（2026-12-30），0.3.0-alpha.9 起 |
| [0075](0075-waiting-board-and-process-list.md) | 「在等你的」總表：核准卡、AI 的提問、排程裡在等的、AI 重跑、長工作、收件夾（只給張數）收成 `/pending` 與網頁一張卡（`GET /api/waiting`），**只顯示**；`/pending <n>` 叫回＝同一張卡／同一題再送一次（走原本的流程）；不是這台電腦只給名字與狀態。SYNOX 開的外部程式清單（只列子程序帳本）、停只在這台電腦＋`{"confirm": true}`＋解鎖、記安全紀錄 | 已採用（2026-12-30），0.3.0-alpha.9 起（真機待實測） |
| [0076](0076-schedule-days-and-auto-pause.md) | 排程指令限定星期（`days=平日｜週末｜mon,wed,fri`）、連續 3 次跑不成自動暫停（通知附〔▶ 恢復〕，綁 `schedule.resume`；`/schedule_resume`、總表 `resume`）；`schedule.json(.enc)` 接上 ADR 0044（0 版清單 → 1 版 `{schema_version, items}`，新欄位選填、第一次讀時 `upgrade_file`）；工具宣告的排程不變 | 已採用（2026-12-30），0.3.0-alpha.9 起（真機待實測） |
| [0077](0077-summary-cards.md) | 聊天裡的摘要卡：命令列工具（`commands[].card: true`）在結果信封最上層回 `card: 1`（key、標題、≤ 6 行、≤ 4 顆按鈕、done）；同一個人＋工具＋key＝一張卡，之後原地改（網頁、Telegram、Discord），改不動＝新的一張＋舊的拿掉按鈕；只在私訊；按鈕只能是 pack.json `cards.actions` 的自己的指令，通道上只有代號，按下去用現在的宣告重驗（跟 0060 共用 `packs/actions.py`）＋第 4 關，再當成人打的那一行送進 dispatcher（同一個 authorize、寫入權、解鎖），DANGER／要確認的先出 SYNOX 的確認；內容不給 AI、不存、不寫 log；`data/cards.json` 只記放在哪一則；SDK 0.2.10 | 已採用（2026-12-30），0.3.0-alpha.9 起（真機待實測） |
| [0078](0078-private-browsing-mode.md) | 隱私瀏覽模式：擁有者在這台電腦的網頁或終端機（`Origin.local`）的私訊打 `/private on`（網頁 🕶），這一段只放在記憶體——不寫網頁對話紀錄、AI 記憶（鍵 `(chat, "private:<亂數>")`）、追蹤、工作紀錄（整段都走 `"log": false` 的做法）、延後重跑、常駐助理、`[ROUTE]`／`[JOBS] started` 的字；網頁綁開它的那個登入；`/private off`、閒置 30 分、4 小時、關網頁 2 分、登出、停就清掉。Telegram、Discord、手機入口、AI、排程不能開。誠實寫「AI 仍然看得到你打的字」。命令列指令 `"private": true`（只 READ、不跟 confirm／background／長工作／card／files、不被面板／卡／排程／health 指到）只在隱私段裡跑，輸出直接給本人、AI 只拿一行；SDK 0.2.11 `@tool(private=True)`、`caller().private` | 已採用（2026-12-30），0.3.0-alpha.9 起（真機待實測） |
| [0079](0079-ask-rules-and-trigger-conflicts.md) | 問使用者的規則（從舊的 Telegram bot 的經驗整理）：按鈕帶編號、可以標建議（不會自己套用）、題目開著時只打號碼或選項原字＝按那一顆、新題取代舊題要明說、提示多一組問法守則；觸發詞撞到時讓使用者選：兩個以上看得到的工具的觸發字在同一句話裡重疊＝這句先收著、跳出選擇（每個工具一顆、📌 記住、讓 AI 判斷、不用了），按了＝同一句話開一輪人話（選的工具一定在、其他不加分、狀態一行）；記住的選擇每人一份（`user_prefs` 的 `trigger_picks`，有版本）、網頁「我的指令」改；安裝與連接報告提醒撞到的觸發字與說明書名字；`agent.trigger_pick`；選擇不是權限 | 已採用（2026-12-30），0.3.0-alpha.9 起（真機待實測） |
| [0080](0080-startup-selfcheck.md) | 啟動時自檢：發版時用發佈鑰匙多簽一份 `setup/signed-files.json`（`files.txt` 每個檔的 sha256），放進 ZIP；`synox run` 在載入任何工具之前對一次，改過／少了／`src`、`vendor` 多出程式檔／unchecked .pyc／清單被動過＝不開、監工不重開、常駐與服務不准開；沒有清單＝黃燈照常開；沒有略過的開關；外部對帳（PowerShell＋發佈頁的 `signed_files.sha256`）是「自檢被換掉」時唯一還算數的驗法；同帳號改得了自檢、`.venv`、回滾都寫明擋不住；`data/selfcheck.json` 有版本 | 已採用（2026-12-30），0.3.0-alpha.9 起（真機待實測） |

工具庫（SYNOX_Libs）自己的決定（工具庫與 SDK 相依）在那個 repo 的 `docs/adr/`，編號另計。
