# SYNOX 文件索引

> **新來的開發者、雲端 agent：先讀這 3 份**
> 1. [HANDOFF.md](HANDOFF.md)：SYNOX 是什麼、架構大圖、目錄地圖、重要 ADR、在雲端 session 工作的注意事項；
> 2. [development.md](development.md)：從零開始（建環境、跑測試、不用金鑰的開發設定、交 PR）、開發 pack、改核心的規則；
> 3. [AGENT.md](AGENT.md)：程式地圖與不能破壞的規則（invariants）。
>
> 前兩份與 `../AGENTS.md`、`../CLAUDE.md`只在 git clone／GitHub 上有：發佈 ZIP 與安裝程式不帶（`scripts/make_zip.py` 的 `INTERNAL`）。
>
> 只是想裝來用：看 [../README.md](../README.md)。想寫工具：先看 [sdk-quickstart.md](sdk-quickstart.md)（十分鐘上手），再到 [tools.md](tools.md)。

標示：**使用者**＝裝 SYNOX 來用的人（含架伺服器版的營運者）；**作者**＝寫工具（pack）接進 SYNOX 的人；**維護者**＝改 SYNOX 本身的人。

| 文件 | 給誰 | 一行說明 |
|---|---|---|
| [../README.md](../README.md) | 使用者 | 怎麼裝、每天怎麼用、個人版與伺服器版的差別、常見問題 |
| [HANDOFF.md](HANDOFF.md) | 維護者、作者（含雲端 agent） | **交接入口**：SYNOX 是什麼、架構大圖（模式、Node、守門、pack、soul、帳本、網頁、通道）、目錄地圖、每份重要 ADR 一行、雲端 session 注意事項；只在 git clone／GitHub 上有 |
| [development.md](development.md) | 維護者、作者 | **開發指南**：Linux／Windows 從 clone 到跑測試（哪些會略過、為什麼）、不用金鑰的開發設定（假 AI、假時鐘）、開分支交 PR、開發 pack 的完整流程（SDK、`packs.dirs`、`packs lock --approve`、簽章與交件）、改核心的規則、交件前檢查表；只在 git clone／GitHub 上有 |
| [../AGENTS.md](../AGENTS.md)、[../CLAUDE.md](../CLAUDE.md) | AI 程式助理 | 每次載入的短版規則，指到上面兩份；只在 git clone／GitHub 上有 |
| [landing/index.html](landing/index.html) | 使用者 | 介紹頁（雙擊就能看；線上版 <https://claude.ai/artifact/SNsSkbcVQm7BU22BBZN3gW#synox>）：標語與支援平台、能做什麼、網頁版畫面（可切換、可放大）、放心用、三步裝好、給開發者、alpha 現況。原稿是 `landing/page.html`，`scripts/make_landing.py` 組成 index.html |
| [tutorials/](tutorials/README.md) | 使用者 | 第一次裝、接 Telegram／Discord 的圖文教學；Discord 的名詞在 [discord-concepts.md](discord-concepts.md) |
| [commands.md](commands.md) | 使用者 | `/help` 怎麼看、「💡 範例」、把指令換成自己順手的打法（符號與名字，例如 `@記帳`）、不用符號的風險與反斜線、各平台的限制 |
| [install-packs.md](install-packs.md) | 使用者 | 怎麼裝一個 `.synoxpack`：點兩下、拖到 Install-Pack.bat、拖進網頁、`synox install`；圖示空白／點兩下沒反應怎麼辦 |
| [install-third-party-tools.md](install-third-party-tools.md) | 使用者 | 找到別人做的工具、MCP 伺服器或 Claude 技能，怎麼安全地放進 SYNOX：先判斷是哪一種、安裝報告怎麼看、接官方遠端 MCP 的例子、本機 MCP 的風險、Claude 技能現在為什麼不能直接用、危險信號、一定會被拒的 |
| [ecosystem.md](ecosystem.md) | 使用者、作者、維護者 | 工具生態：找、裝、更新、移除工具；做一個工具給人裝；之後的路（哪些是提案）；每次發版要更新哪些文件 |
| [versioning.md](versioning.md) | 使用者、作者、維護者 | 版本號怎麼看（正式版／beta／alpha）、我是不是最新版、**我要怎麼更新**（ZIP、git、安裝程式、工具、SDK）；維護者：升號規則、分支、tag、每版要有什麼、`scripts/release.py`；自己更新（檢查更新、`Update.bat`、退回、簽章）在 [adr/0023](adr/0023-updates-and-hotfixes.md)（已採用）；網頁一鍵更新與啟動時補齊套件在 [adr/0047](adr/0047-web-update-and-deps-sync.md) |
| [release-playbook.md](release-playbook.md) | 維護者（人或 Claude session） | **發版就照這一頁**：先測更新（`make_update_testkit.py`、`Update.bat -FromZip`、`SYNOX_UPDATE_API`）、SYNOX 發 pre-release → 標 Latest（`gh` 指令）、SYNOX_Libs 摘要、下載連結怎麼保持最新（`LINK_MODE`、`OFFICIAL_INDEX_URL`）、每道關卡擋什麼、出事怎麼退、給新 session 的檢查表 |
| [sandbox-roadmap.md](sandbox-roadmap.md) | 使用者、作者、維護者、想參與的人 | 沙盒路線圖（徵求協助）：現在哪裡有隔離、哪裡沒有（Windows 還沒有）；Windows 的候選路線與取捨；志願者怎麼跑探測腳本；help wanted 任務與驗收條件 |
| [security.md](security.md) | 使用者、作者 | 資料存在哪、誰看得到、裝別人的 pack 時的五關、信任層級、沙盒、沒有做的保護 |
| [selfcheck.md](selfcheck.md) | 使用者、維護者 | 程式檔自檢：每次開機對發佈時簽好的檔案清單、紅燈怎麼修、不靠 SYNOX 的外部對帳（PowerShell）、擋不住什麼（[adr/0080](adr/0080-startup-selfcheck.md)） |
| [signing.md](signing.md) | 維護者、作者 | 簽章照做清單：在家產生工具／發佈鑰匙（現用＋備用）、公鑰貼進 SYNOX、每次發官方工具與 SYNOX 本體怎麼簽、作者簽自己的工具、鑰匙丟了／外流怎麼換 |
| [security/web-threats.md](security/web-threats.md) | 維護者 | 網頁最常被打的地方，SYNOX 各自怎麼擋（會一直更新的清單，每一列點名測試；接手安全的人先讀） |
| [workers.md](workers.md) | 使用者 | 有名字的工作者（子 AI 的角色）：`data/agents/<名字>.md` 的格式、在這台電腦核准（`python -m synox workers approve`）、哪些情況不載入（[adr/0069](adr/0069-named-workers.md)） |
| [discord.md](discord.md) | 使用者 | Discord 通道的現況與設定（含多個 bot） |
| [docker.md](docker.md) | 使用者、維護者 | 用 Docker 跑 SYNOX（compose、資料 volume、網頁只發佈到 127.0.0.1）與開發容器；已知限制、驗證清單、檢查表（**還沒實際建置過**） |
| [advanced-install.md](advanced-install.md) | 使用者（工程師） | 進階安裝：從原始碼裝（venv）、Docker 指令速查、沒有螢幕的伺服器、背景服務（Windows 自動啟動、systemd 範例）、測試與打包；標出哪些沒驗證過 |
| [guide/index.html](guide/index.html) | 使用者 | 安裝教學（一步一步，雙擊就能看；線上版 <https://claude.ai/artifact/96iWvykYyUfAC5pkYUrC6F>）。`scripts/build_guide.py` 放進教學步驟與這一版的下載連結；每次發版重組、重新發佈（[release-playbook.md](release-playbook.md) 第 7 節） |
| [handoff/](handoff/README.md) | 使用者、維護者 | 到另一台電腦用真的帳號測 connector 與 Discord：教學、Discord 交接、煙霧測試 `scripts/smoke_real.py`；空白 Windows 的安裝實測、容器與 Linux 沙盒的真機驗證；2026-11-14 那一輪的工作交接（歷史紀錄，現況看 [HANDOFF.md](HANDOFF.md)；只在 git clone／GitHub 上有） |
| [testing/pack-warnings-checklist.md](testing/pack-warnings-checklist.md) | 維護者、測試的人 | pack 標記警告（ADR 0041）的驗收清單：自動測試涵蓋什麼、必須在真機人工驗證的項目（每項步驟、預期、結果欄）；**全部勾完才算過關** |
| [tools.md](tools.md) | 作者 | **從這裡開始**：三條接入路怎麼選、權限欄位、secret、確認來回、測試、安全自檢表 |
| [sdk-quickstart.md](sdk-quickstart.md) | 作者 | **第一次用 SDK 從這裡開始**：十分鐘走完寫函式 → 試跑 → 檢查 → 打包 → 安裝；文末有「SDK 的文件在哪」地圖（SYNOX 與 SYNOX_Libs 各放什麼） |
| [sdk.md](sdk.md) | 作者 | Python 工具 SDK（`@tool`、`serve()`、`secret()`、`context()`、`synox-sdk` 指令） |
| [tool-protocol.md](tool-protocol.md) | 作者（任何語言） | 工具協定的一條規則與 L0–L3：結果信封、進度事件行、取消檔、收件夾的紙條；`synox-sdk check --exec` 看做到哪一級（[adr/0068](adr/0068-tool-protocol-and-inbox.md)、[schema](schema/tool-protocol-v1.json)） |
| [cli-and-other-ais.md](cli-and-other-ais.md) | 使用者、其他 AI | 從命令列與其他 AI 用 SYNOX（[ADR 0071](adr/0071-cli-hub-external-callers.md)）：`synox call`（直接執行工具）、`synox do`／`synox task`（交辦給 SYNOX 的 AI）、`synox mcp`（給 Claude Code、Codex 等的 MCP）、`--json` 與 exit code、怎麼打開外部入口、安全規則 |
| [tool-apps.md](tool-apps.md) | 作者 | 給工具附一個完整的網頁畫面（工具服務，`web.app`）：怎麼宣告、只有這台電腦打得開、登入與閒置由 SYNOX 管 |
| [apps-api.md](apps-api.md) | 維護者 | 工具服務的介面合約（伺服器那一側現在實際的樣子；要改先改這份） |
| [pack-format.md](pack-format.md) | 作者、維護者 | pack.json 每個欄位的完整規則、kind=cli／mcp／python 的細節、升級與環境建置 |
| [themes.md](themes.md) | 外觀包作者、維護者 | 外觀（換裝）：顏色 token、可以換的位置（slot）、kind=theme 的格式、消毒規則、怎麼從品牌頁做一個外觀包 |
| [data-migrations.md](data-migrations.md) | 作者、維護者 | 資料版本與自動升級：每份資料的版本號、逐版遷移步驟、工具的 `data_schema`（python `migrations.py`、cli `migrate` 子命令）、盤點表（ADR 0044） |
| [tool-health.md](tool-health.md) | 作者、維護者 | 工具健康：失敗信封 v1、類別碼、隔離清單（同一根因連續失敗就暫停給 AI 用）；作者那側是 SDK 的 `fail()` |
| [autostart.md](autostart.md) | 使用者 | 登入 Windows 時自動開 SYNOX、當掉自己重開、系統匣小圖示（選裝）：怎麼開、被拒絕時怎麼辦、怎麼關（[adr/0070](adr/0070-autostart-supervisor-tray.md)） |
| [waiting.md](waiting.md) | 使用者、維護者 | 「在等你的」總表（`/pending`、網頁一張卡，只看不做事）與 SYNOX 開的外部程式清單（停只在這台電腦、要確認）（[adr/0075](adr/0075-waiting-board-and-process-list.md)） |
| [schedule.md](schedule.md) | 使用者、維護者 | 排程指令 `/schedule_*`：限定星期（`days=`）、連續失敗自動暫停與恢復、資料格式（[adr/0076](adr/0076-schedule-days-and-auto-pause.md)） |
| [service.md](service.md) | 使用者 | 開機服務（NSSM）：開機就跑、不用登入，用 Windows 自己管的低權限專用帳號；怎麼準備 NSSM、怎麼裝、限制、怎麼移除（[adr/0073](adr/0073-boot-service-low-privilege.md)） |
| [privacy-mode.md](privacy-mode.md) | 使用者、工具作者 | 隱私瀏覽模式（`/private on`）：這一段對話只放在記憶體、結束就清掉；哪些不存、哪些還會留、AI 仍然看得到你打的字；工具的「私人輸出」指令（`commands[].private`）（[adr/0078](adr/0078-private-browsing-mode.md)） |
| [notifications.md](notifications.md) | 使用者、維護者 | 通知中心與提醒：通知送到哪些地方、鬧鐘、送達確認與重試、電腦提醒視窗與提醒哨兵、每一類通知的開關（[adr/0029](adr/0029-reminder-delivery-on-notify-hub.md)） |
| [../packs/README.md](../packs/README.md) | 使用者 | SYNOX 出廠不帶工具：工具在 SYNOX 工具庫（SYNOX_Libs，另一個 repo），怎麼裝 |
| [legacy/builtin-packs.md](legacy/builtin-packs.md) | 使用者、維護者 | 下架的內建工具（記帳、隨手記、提醒）：為什麼、舊資料怎麼接回、怎麼救回 |
| [legacy/connectors.md](legacy/connectors.md) | 使用者、維護者 | 搬到工具庫的 4 個 connector（Notion、Todoist、Google 日曆、Apple 提醒事項）：為什麼、token／帳號怎麼接回、怎麼救回 |
| [../examples/](../examples/) | 作者 | 可以照抄的範例：`hello`（SDK）、`any-language-cli`（不用 SDK）、`node-mcp-tool`（MCP stdio）、`mcp-remote-*`（遠端 MCP） |
| [AGENT.md](AGENT.md) | 維護者 | 程式地圖、不能破壞的規則（invariants）、已知限制 |
| [adr/](adr/README.md) | 維護者 | 架構決定（一件一檔）。**[adr/README.md](adr/README.md) 是索引**：全部 ADR 的標題與狀態（已採用／提案）、什麼時候要寫 ADR、編號規則（下一號 0055；0032 是空號）。最常碰到的：0001 runtime loop 與常駐助理、0003 發佈與乾淨安裝、0022／0028 生態、沙盒、簽章、0024–0026 工具服務、門禁、手機入口、0029 提醒必達、0030 工具登記；0033–0040 是「一次改好幾筆」、核准卡升級、通知分流的提案（還沒有程式；0038 第一段已做）；0041 pack.json 的標記警告（`warnings`）；0042 外觀的顏色只宣告一次與向前相容；0043 版本號的排序、升級矩陣與錯版補救；0044 資料版本與遷移；0046 AI 來源分步選擇與備援；0048–0050 是 AI 一輪的核心（turn id、掛點、出口清單、追蹤檔）、對話記憶存檔、狀態卡與送出順序的提案（還沒有程式）；0051–0053 是輪中插話與中斷、子 agent 派工、AI 不可用時的延後工作的提案（還沒有程式）；0054 一輪的幾個小改（先說話再出卡、擋偽造分隔符、未知例外只給一句、卡過期記進記憶）與 loop 清理 |
| [keep-awake-troubleshooting.md](keep-awake-troubleshooting.md) | 使用者 | 保持清醒開著、Google Drive 還是斷線：現代待命機型的排查步驟（只看、不改設定） |
| [presentation.md](presentation.md) | 維護者 | 呈現層（預設關）：AI 回覆的 Markdown → Telegram HTML／Discord／網頁區塊、各通道的降級規則、黃金檔案怎麼重產 |
| [runtime-api.md](runtime-api.md) | 維護者（前端） | 主控面板用的 `/api/runtime/...` 合約（狀態、心跳設定、soul.md、任務日誌、連動規則） |
| [../CHANGELOG.md](../CHANGELOG.md) | 維護者 | 每個版本改了什麼 |
| [ui/redesign-notes.md](ui/redesign-notes.md) | 維護者 | 網頁介面的設計 token、版面、參考對象；`ui/preview.html` 雙擊看假資料預覽（`scripts/make_ui_preview.py` 產生） |
| [debug-notes.md](debug-notes.md) | 維護者 | 安裝流程真機除錯：修好的（Fixed）與還開著、等擁有者決定的（Open） |
| [claude-code-cli.md](claude-code-cli.md) | 維護者 | 預設 AI 來源要的是 `claude` 命令列版：怎麼找、為什麼 Claude Desktop／VS Code 擴充功能不算、設定頁的安裝指令 |
| [tutorials-engine.md](tutorials-engine.md) | 維護者 | 新手教學引擎（`/tutorial`）：怎麼寫一份教學、畫面上可以圈的位置清單 |
| [release-build.md](release-build.md) | 維護者 | GitHub Actions 自動建置 Windows 安裝程式：怎麼開始、第一次跑要看什麼 |
| [installer/spec.html](installer/spec.html) | 維護者 | 安裝程式規格（已發佈的頁面，擁有者指定永久保留；線上版 <https://claude.ai/artifact/3oCmmu4Epmqf2raNAaoavB>） |
| [artifacts.json](artifacts.json)、[artifacts/](artifacts/README.md) | 維護者 | 已發佈的 claude.ai 頁面登記表（線上網址↔本機副本）；`artifacts/` 只剩說明（較早的規劃與調查頁面是維護者的私有文件，已移出公開 repo） |
| [lab/](lab/README.md) | 維護者 | 實驗紀錄、研究、設計提案；`lab/discussions/` 沙盒／容器討論紀錄 |
| [QuestionToUser.md](QuestionToUser.md) | 維護者 | 待決定事項的清單是維護者的私有文件；這裡只留說明，其他文件裡的題號指向那份清單 |
| [../LICENSING.md](../LICENSING.md) | 全部 | 授權：核心 AGPL-3.0-or-later，工具 SDK 與範例 Apache-2.0 |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) | 維護者 | 怎麼貢獻、貢獻者同意書、GitHub Discussions |
| [community/](community/discussion-ecosystem-and-sandbox.md) | 維護者 | 要貼到 GitHub Discussions 的貼文草稿（生態相容與沙盒，中英雙語）；只在 git clone／GitHub 上有 |

## 待做（擁有者說 MVP 完成之後才做）

- **agent 讀取 context 的說明**（2026-11-12，擁有者決定 Q7 時提的）：核心的幾個 agent（對話助理、常駐助理、頻道 AI）各自讀哪些 context
  （系統提示、soul.md、對話記憶、工具結果、心跳快照）、怎麼區隔資料與指令，做成**簡單的 HTML artifact、存一份本地 HTML**，給之後的工程人員追蹤。
  現在的依據：[adr/0001](adr/0001-runtime-loop-heartbeat-mother-session.md) §4、[adr/0002](adr/0002-soul-md-in-chat-assistant-prompt.md)。
