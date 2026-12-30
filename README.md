# SYNOX：住在你自己電腦裡的 AI 助理

*The AI assistant that lives on your own computer.*

<sub>SYNOX 的標語只有一句、寫在 `src/synox/brand.py` 的 `SLOGAN`（介紹頁、終端機歡迎畫面都從那裡拿）；之後主題（theme）可以帶自己的「心情語」，但不會換掉這句標語。</sub>

**👉 [先看介紹頁：SYNOX 長什麼樣、能做什麼、怎麼裝](https://claude.ai/artifact/SNsSkbcVQm7BU22BBZN3gW#synox)**
（網頁版的真實畫面、支援哪些平台、哪些還沒做完都在上面；同一份也在 repo 裡：[docs/landing/index.html](docs/landing/index.html)，下載後雙擊就能開）
**🧰 [工具庫說明頁：有哪些工具、每個做什麼、怎麼裝](https://claude.ai/artifact/M8zGBGy9kRtGTjNS24wBVL)**（工具在另一個專案 [SYNOX_Libs](https://github.com/ChouYangEn/SYNOX_Libs)）

> ⚠️ **目前是 alpha，請先別拿來放重要資料。**
> - 工具庫的工具目前**全部標成 🧪 alpha**（早期版）；接外面服務的（Notion、Todoist、Google 日曆、Apple 提醒事項）與 Discord 通道都**只用假傳輸測過**，還沒對真實服務驗證。
> - 沙盒後端**還沒在 Linux 實機上驗證**。
> - **伺服器版的營運者（架的人）看得到使用者的資料**。
> - 第三方 pack 的安全邊界：見 [docs/security.md](docs/security.md)「這套系統現在能保證什麼、不能保證什麼」。
> - 授權：見 [LICENSING.md](LICENSING.md)。發現安全問題：見 [SECURITY.md](SECURITY.md)（請不要開公開 issue）。

在手機的 Telegram（或 Discord 私訊、這台電腦的網頁）跟它講話：記帳、隨手記、提醒；接了 AI 之後，直接說人話它就會替你按指令
（刪東西這類危險的事，會先送一張確認卡給你按）。設定、金鑰和工具資料都存在**你自己的電腦**上，筆記和記帳是加密存的。
但不是什麼都不出門：接了雲端 AI 時，你說的話和附件、最近幾輪對話、AI 叫工具拿到的結果，會送到你選的那家 AI；
走 Telegram／Discord 的訊息會經過那些平台；連外面服務的工具會把那件事要用的資料送給那個服務。不接 AI 或用本機模型，就不會送給外面的 AI
（細節見 [docs/security.md](docs/security.md)「會離開這台電腦的」）。

想先看看長什麼樣：**介紹頁** [docs/landing/index.html](docs/landing/index.html)（雙擊就能開；線上版 <https://claude.ai/artifact/SNsSkbcVQm7BU22BBZN3gW#synox>）。
圖文教學：[Telegram](docs/tutorials/telegram/)、[Discord](docs/tutorials/discord/)（Discord 的名詞：[docs/discord-concepts.md](docs/discord-concepts.md)）。

> **SYNOX 出廠不帶任何工具**（2026-11-12 起）：記帳、隨手記、行事曆、待辦，以及接 Notion、Todoist、Google 日曆、
> Apple 提醒事項的工具，都在另一個專案 **SYNOX 工具庫（SYNOX_Libs）**——所有工具在那裡統一管理，
> 一個工具一個 `.synoxpack` 檔，要什麼自己裝（見下面「裝工具」）。從舊版更新上來的人：資料（含存好的 token、帳號）還在，裝回同名工具就接著用
> （[docs/legacy/builtin-packs.md](docs/legacy/builtin-packs.md)、[docs/legacy/connectors.md](docs/legacy/connectors.md)）。

## 快速開始：三步裝好（Windows 10／11）

幾種拿法，裝完是同一個東西（設計：[docs/adr/0003](docs/adr/0003-distribution-git-clone-and-installer.md)）。
**一般使用者：用安裝程式或發佈 ZIP**——只帶執行、更新 SYNOX 要用的檔案。**要改程式、跑測試的工程師：git clone**——什麼都有（測試、實驗紀錄、CI）。

- **安裝程式** `SYNOX-Setup-<版本>.exe`：雙擊、照畫面按（不要系統管理員，裝在 `%LOCALAPPDATA%\Programs\SYNOX`）。
  Python、套件、工具庫都附在裡面，**不用上網**；最後一步自動跑下面的第 1 步。
- **發佈 ZIP** `SYNOX-<版本>.zip`（[發佈頁](https://github.com/ChouYangEn/SYNOX/releases)；工具庫 `tools\` 已附在裡面）：解開到任何資料夾，然後照下面做。
  安裝程式和 ZIP 都在同一個發佈頁，每一版各一份；現在都是預覽版（alpha），下載最新的那一版。
- **git clone** 到任何資料夾，然後照下面做（工具庫不在 repo 裡：到 [工具庫的發佈頁](https://github.com/ChouYangEn/SYNOX_Libs/releases) 下載 `tools-<版本>.zip`，
  解開成 SYNOX 資料夾裡的 `tools\`（`SYNOX\tools\index.json`），或之後在網頁「設定 → 🧩 功能與安裝 → 工具庫」直接下載）。

1. **雙擊 `Setup.bat`**。第一次會花幾分鐘準備 Python 和套件（會出現一個顯示進度的視窗，不用打任何字；
   電腦沒有 Python 的話，它會自己裝；附了 `wheelhouse\` 的發佈版完全離線）。
   開不了視窗的電腦（例如可攜版 Python 沒有 tkinter）會在同一個視窗改用文字版的 `synox init`，問的是同一組問題。
2. **照安裝視窗點四頁**：
   - **這台給誰用？**「只有我（個人版）」或「一群人（伺服器版）」（差在哪見下面）。
   - **Telegram bot 的 token**：照畫面上的三步跟 @BotFather 拿一個，貼上，按「檢查 token」（圖文：[docs/tutorials/telegram/](docs/tutorials/telegram/)）。
     沒有 Telegram 也可以先跳過，只用網頁；Discord 可以之後在網頁「設定 → 聊天通道」接上（[docs/tutorials/discord/](docs/tutorials/discord/)）。
   - **你是誰**：畫面會給你六個數字，按按鈕打開你的 bot，把數字傳給它，畫面就認得你了
     （之後也能在網頁「設定 → 聊天通道」配對 Telegram 或 Discord 帳號：網頁給六位數字、私訊 bot 傳它，或直接貼你的帳號編號）。
   - **AI 從哪裡來**：最上面是預設的 **Claude（這台電腦登入的 Claude Code）**，畫面會說找不找得到；
     下面「其他金鑰來源」可以選 OpenAI、Anthropic API、Gemini，或「相容端點」（公司給的網址、自己電腦上的 Ollama），填金鑰和模型；
     也可以「先不用 AI」。按「測一下」確認接得通。
3. **按「完成並開始」**。手機會收到「👋 我在了，按 /help 看我會什麼」。
4. **裝工具**：剛裝好的 SYNOX 是空的（`/help` 會提醒你）。發佈版旁邊的 `tools\` 就是工具庫，自己挑：
   `.venv\Scripts\python.exe -m synox tools list` 看有哪些、`… -m synox tools install notes money` 裝（看完報告才裝，不會自動全裝）；
   或點兩下 `.synoxpack`、拖到 `Install-Pack.bat` 上、拖進 SYNOX 網頁（四種方法：[docs/install-packs.md](docs/install-packs.md)）。

之後要開 bot：雙擊桌面的「SYNOX」捷徑（或 `Start.bat`）。會有一個縮小的視窗，那就是 bot；關掉它（或雙擊 `Stop.bat`）bot 就停了。

在命令列也可以：在 SYNOX 資料夾開命令列，下面的 `synox` 打成 `.venv\Scripts\synox`（或 `.venv\Scripts\python.exe -m synox`；
啟用了 `.venv` 就直接打 `synox`）：

```
synox open      在這台電腦上打開網頁介面（沒在跑會先幫你開；跟雙擊 Open-SYNOX.bat 一樣）
synox doctor    健康檢查
synox about     版本、授權、裝在哪裡
synox tips      隨機一則使用小提示
```

在終端機打這些指令（或只打 `synox`）會先看到 SYNOX 的歡迎畫面；不想看到就加 `--quiet`，或設環境變數 `SYNOX_NO_BANNER=1`
（長相：[docs/ui/cli-welcome.txt](docs/ui/cli-welcome.txt)）。

## 在電腦上用網頁（Web UI）

在**跑 SYNOX 的那台電腦**上，雙擊桌面的「SYNOX」捷徑（或 `Open-SYNOX.bat`、`synox open`）就會打開並登入（安裝精靈按「完成並開始」之後也會自己打開一次）。
不在那台電腦前：在 Telegram 打 `/web`，bot 會給你一個登入連結（只能用一次、10 分鐘內有效）。四頁：

- **對話**：跟 Telegram 一樣的訊息流，左邊是對話清單（新對話／接著上一段）；打字給 AI、打 `/指令`，確認卡的 ✅／❌ 直接按。
  每段網頁對話各自一份 AI 記憶；用完的可以**封存**（不會被自動清掉），到「已封存的對話」還原或徹底刪除（要按兩次）。
  側欄固定有「🫀 常駐助理」：直接跟背景那個沒有工具的助理聊（只給擁有者）。
- **工具**：你裝的每個工具一個分頁、照群組分；每個指令一張卡，照宣告產生參數表單、先顯示「會送出：…」再執行；工具自己可以帶小面板（例如記帳的「這個月花多少、預算剩多少」）。
- **工具的完整畫面**（工具服務）：工具可以附自己的網頁畫面（例如記帳本）。擁有者按「開啟」才開、不用就關，只有這台電腦打得開；多久沒用就關由你一個工具一個工具選（[docs/tool-apps.md](docs/tool-apps.md)）。
- **📱 手機入口**（ADR 0026）：在手機上用某個工具的畫面。Telegram 私訊 `/app_remote money` → 打一組手機驗證器的數字 → 收到一個只能用一次的連結，手機打開再打一組數字就進得去；30 分鐘、10 分鐘沒用、`/app_close` 都會關。要先設定手機驗證器、在設定 → 🔐 安全 打開總開關並核准你自己裝的 `cloudflared`。危險的動作與匯出在手機上不能做（[docs/security.md](docs/security.md)「手機入口」）。
- **🔐 安全**：手機驗證器（兩步驗證）。設定好之後，危險的動作要先打手機上的 6 位數解鎖（[docs/security.md](docs/security.md)「手機驗證器」）。
- **主控**（擁有者）：常駐助理的狀態、heartbeat 開關與間隔（預設 45 分鐘）、排定任務與日誌、你的偏好 soul.md、助理記下來的事（每一條的來歷、等你確認的、收起、忘掉、匯出）、清空記憶。
- **設定**（擁有者）：換 AI 來源（存起來立刻生效）、聊天通道（Telegram／Discord 的 token、配對你的帳號）、裝／移除功能（`.synoxpack`）、
  AI 用量與花費、下載加密備份；伺服器版還有帳號表（改角色、看用量）。

網頁只聽這台電腦（127.0.0.1:8830，`config.json` 的 `web.port` 可以改）。不想要：`/web_off`（到重開前關掉），或 `"web": {"enabled": false}`。

## 每天怎麼用

第一次用？打 `/tutorial`（或「開始教學」），SYNOX 會一步一步帶你認識每個地方，最後你可以自己挑想要的工具。

⌨️ 打 `/help` 看你有哪些工具；想換成順手的打法（例如 `@記帳`）到「設定 → ⌨️ 我的指令」（[docs/commands.md](docs/commands.md)）。

⏰ 提醒會送到網頁、Telegram、Discord，Windows 上還會在右下角跳出提醒視窗（SYNOX 沒開時由登入時啟動的「提醒哨兵」代勞）；
晚了也會補響、送不到會重試，AI 說「會提醒你」之前一定要真的排好（🧪 alpha，還沒在實機完整驗證；[docs/notifications.md](docs/notifications.md)）。

🎨 換外觀：到「SYNOX 衣櫃」挑一套 `.synoxpack` 裝起來，整個網頁跟著換色、換吉祥物；不喜歡隨時換回原本的 SYNOX。自己會畫 SVG 的話也可以直接貼上去。

| 在 Telegram 打 | 做什麼 |
|---|---|
| `/help` | 看全部指令（還沒裝工具時會告訴你去哪裡裝） |
| `/note 買牛奶`、`/note_list`、`/note_rm 1` | 隨手記（要先裝工具庫的 `notes`） |
| `/money 120 午餐`、`/money_month`、`/money_budget 20000` | 記帳、看這個月、設預算（要先裝 `money`） |
| `/remind_add 08:00 吃藥`、`/remind_list` | ⏰ 提醒（系統）：每天提醒；加 `date=2026-11-20` 只提醒那一天，也可以寫「半小時後」「明天 9 點」（SYNOX 本體就有，不用裝；跟 Apple 提醒事項無關） |
| `/remind_todo 繳電話費`、`/remind_test` | 記一件沒有時間的待辦（`/remind_done 1` 做完）；一分鐘後試響一次，看每個地方有沒有收到 |
| `/schedule_add 21:00 /money_month` | 每天幾點自動替你跑一個指令（SYNOX 本體就有） |
| 直接打字，例如「幫我記一筆 80 元咖啡」 | 交給 AI（有設定 AI 時） |
| `/ai_usage` | AI 用了多少 |
| `/web` | 拿網頁介面的登入連結 |

個人版：只有你（安裝時配對的那個 Telegram 帳號）用得到這些指令；別人傳訊息給你的 bot，看不到也用不了。

**工程師**：要自己從原始碼裝、用 Docker、放伺服器或當背景服務跑，看 [docs/advanced-install.md](docs/advanced-install.md)。

**更新**：網頁「設定 → 💻 電腦與備份 → 檢查更新」（或 `synox update --check`）看有沒有新版；ZIP 裝的（Windows）直接在同一張卡片按「更新到 X」（有簽章的版本；SYNOX 自己下載、核對、換好、開回來，出事按「回到上一版」），或點兩下 `Update.bat`（設定與資料不動、出事 `Update.bat -Rollback`）；git 裝的 `git pull`。換了版本之後啟動時會自動補齊套件（含你裝過的 `llm`、`llop`）。細節（ZIP、git、工具、SDK）見 [docs/versioning.md](docs/versioning.md)。

## 個人版和伺服器版

| | 只有我（個人版） | 一群人（伺服器版） |
|---|---|---|
| 給誰 | 你一個人 | 家人、同事、社團 |
| 別人傳訊息 | 當作沒這個指令 | 自動變成「訪客」，只看得到開放給所有人的功能 |
| 讓別人用 | — | 你打 `/user_list` 看誰來過、`/user_role <id> member` 讓他用筆記、記帳、提醒、排程和 AI（或在網頁設定頁的帳號表改）；他也可以 `/me_upgrade` 申請 |
| AI | 你 | 成員以上，每人每月有額度（`ai_member_monthly_usd`，預設 US$2；`/ai_budget <id> <美元>` 調） |
| 資料 | 一份，加密存在這台電腦 | **每個人一份**，各自加密；使用者之間互相看不到 |
| 誰看得到資料 | 只有這台電腦、這個 Windows 帳號 | **架這台的人（你）技術上看得到所有人的資料**（見 [docs/security.md](docs/security.md)），給別人用前要講清楚 |

伺服器版每個人的提醒、排程也各自一份，提醒只送給建立的那個人。之後要換：改 `config.json` 的 `"mode"`（或重跑 `Setup.bat`），重開 bot；
個人版的舊資料不會自動搬到伺服器版（留著不動，改回個人版又會用它們）。

## 工程師模式：不用精靈

文字版引導（終端機一問一答，或全部用參數）：

```
.venv\Scripts\python.exe -m synox init                                  一問一答
.venv\Scripts\python.exe -m synox init --non-interactive --llm none --tools notes     不問，用參數（--dry-run 只印不寫）
```

或直接照 `config.example.json` 寫一份 `config.json`（`mode`、`bot_token`、`owner_id`、`llm`…），然後：

```
.venv\Scripts\python.exe -m synox doctor --offline     先檢查
.venv\Scripts\python.exe -m synox run                  開 bot（跟 Start.bat 一樣）
```

自己建環境：`py -3.12 -m venv .venv` → `.venv\Scripts\python.exe -m pip install -r requirements.lock`（有這個檔的話）→
`… -m pip install --no-deps -e .`（沒有鎖就 `pip install -e .`）。

`llm.kind` 可以是 `claude_code`、`local`（本地模型：Ollama、vLLM、LM Studio）、`openai`、`anthropic`、`gemini`、
`openai_compat`（要 `base_url`）、`fake`、`none`；
`api_key` 可以直接寫、寫 `env:環境變數名`，或 `vault:llm_api_key`（精靈存進保管箱的）。
`bot_token`（Telegram）也一樣：精靈、`init`、網頁設定頁都存進保管箱、寫 `vault:telegram_bot_token`；手寫明文也可以，啟動時會自動搬進保管箱。
用金鑰的四種要先裝 ntu_easy_llm（`.venv\Scripts\python.exe -m pip install -e .[llm]`，見 [docs/AGENT.md](docs/AGENT.md) 的「ntu_easy_llm」）；
沒裝時 `doctor` 和「測一下」會說怎麼裝。

**本地模型**（[docs/adr/0007](docs/adr/0007-local-llm-platform.md)）不需要金鑰也不需要 ntu_easy_llm：

```json
"llm": {"kind": "local", "server": "ollama", "base_url": "http://127.0.0.1:11434", "model": "qwen3.5:9b",
        "context_size": 8192, "timeout": 450, "max_total_timeout": 1800, "tools": true}
```

- `context_size` 越大越吃記憶體；不確定就看建議（`synox init`、精靈或網頁設定頁的「看建議」——只讀模型資料，不會載入模型，數字是估算）。
  太小（Ollama 預設 4096）時 SYNOX 的提示會被截斷，SYNOX 會提醒你。
- `timeout` 是「多久完全沒有進展」：模型只要還在回就不會被中止；`max_total_timeout` 是總上限。

## 用 Docker（Linux／NAS 長時間跑、或開發用）

- **跑 SYNOX**：`docker compose build` → `docker compose run --rm synox init` → `docker compose up -d`。資料在具名 volume，
  網頁只發佈到這台電腦的 `127.0.0.1:8830`，Telegram／Discord 只需要往外連。
- **開發**：VS Code 的 Dev Containers 打開 git clone 的資料夾（`.devcontainer/`，Python 3.11，`python -m pytest -q`）。
- 怎麼做、限制（容器裡的工具只能用 host 模式、AI 來源、Windows／macOS 的注意事項）與驗證清單：[docs/docker.md](docs/docker.md)。
  ⚠️ 映像檔還**沒有在任何一台機器上實際建置、跑過**。

## 常見問題

- **手機沒收到「我在了」？** 看 `Start.bat` 開的那個小視窗有沒有紅字；雙擊 `Console.bat` 可以不連 Telegram 直接在電腦上試指令。
  也可以在 SYNOX 資料夾開命令列跑 `.venv\Scripts\python.exe -m synox doctor`，它會檢查設定、AI、資料。
- **提醒沒有響？** 提醒要 SYNOX 開著、或 Windows 上的提醒哨兵在跑（登入時自動啟動）才會送；電腦關機或睡著時誰都叫不了，醒來 60 分鐘內會補響。
  可以在安裝精靈勾「開機自動啟動」，網頁 🔔 →「鬧鐘」分頁會說可能漏掉的原因；`/remind_test` 試響一次。
- **電腦自己睡著？** 網頁設定頁的「保持清醒」（預設關）：像一個穩定的 heartbeat，維持系統運轉、螢幕可以暗。開啟後會覆蓋 Windows
  電源選項裡的「睡眠」設定；闔上筆電蓋、手動睡眠、低電量、Windows Update 重開機擋不住。現代待命機型（Google Drive 還是斷線）
  見 [docs/keep-awake-troubleshooting.md](docs/keep-awake-troubleshooting.md)。
- **換 AI？** 再雙擊一次 `Setup.bat`，AI 那一頁選別的。或直接改 `config.json` 的 `llm`。
- **「還沒安裝 ntu_easy_llm」？** 用 API 金鑰的 AI（OpenAI、Anthropic、Gemini、相容端點）要多裝這個套件；Claude Code 不用。
  裝法見 [docs/AGENT.md](docs/AGENT.md) 的「ntu_easy_llm」。
- **換電腦？** 加密的資料只有**這台電腦、這個 Windows 帳號**解得開（見 [docs/security.md](docs/security.md)）。
  網頁設定頁的「下載備份」也只能在同一台電腦、同一個帳號還原；換電腦前先別刪舊的。
- **`data` 資料夾可以刪嗎？** 不要。裡面是你的筆記、記帳和**解密用的金鑰（`.synox.key`）**；金鑰不見，加密的資料就再也打不開了。

## 裝工具：丟一個 pack 進來

一個功能＝一個 pack（一個資料夾：`pack.json`、`SKILL.md`、`README.md`、程式），壓成 `.synoxpack` 給人裝。
SYNOX 出廠不帶任何工具；官方的工具都在 **SYNOX 工具庫（SYNOX_Libs）**：一堆 `.synoxpack`＋一份目錄 `index.json`（名稱、版本、說明、
建議組合、雜湊），挑你要的裝。發佈版把它放在 SYNOX 資料夾裡的 `tools\`，SYNOX 不用設定就找得到（相對位置，整個資料夾搬家也不會斷）；
放別處就寫進 `config.json`：`"packs": {"library": "<打包好的工具庫資料夾>"}`（相對於 SYNOX 資料夾，或絕對路徑；網址只會顯示、不會自動下載）。
`synox init`、`synox tools list｜install` 從這裡列出、對雜湊、再走同一條安全檢查。

拿到 `.synoxpack`，四種裝法（詳細：[docs/install-packs.md](docs/install-packs.md)）：

1. **點兩下**檔案（`Setup.bat` 已經替這個 Windows 使用者登記好檔案類型與圖示，不用管理員）；
2. **拖到** SYNOX 資料夾的 `Install-Pack.bat` 上；
3. **拖進** SYNOX 網頁（任何一頁都行），或在「設定 → 功能與安裝」（`#packs`）選檔按「上傳並檢查」；
4. 命令列 `.venv\Scripts\python.exe -m synox install <檔>`。

不管哪一種，SYNOX 都先檢查、把報告給你看，你按確認才裝（還沒決定的會留在「等你核准」，7 天沒處理自動清掉）。裝好 `/help` 就多一組，AI 也會自己學會怎麼用。
每個工具會宣告它照哪一版 SDK 寫（`requires.sdk`）；跟這台不合的會明說、不裝。
每個工具也標了**穩定度**（`stage`）：🔧 test（測試中）、🧪 alpha（早期版）、🚧 beta（公測版）、⭐ stable（穩定版），
`/help`、網頁工具頁、安裝報告、`doctor` 都看得到；沒標的當 alpha。

更新：同名再裝一次就是升級（會列「改了什麼」，權限變大標紅字），退回用 `… -m synox packs rollback <名字>`；移除在網頁設定頁。
找、裝、更新（`synox tools check`／`synox tools update`）、移除的完整說明，以及之後的路線（目錄簽章、其他線上目錄、一鍵安裝：都還是提案）：[docs/ecosystem.md](docs/ecosystem.md)。

**想自己寫工具接進來**（任何語言的命令列程式、MCP 伺服器、別人架好的遠端 MCP）：從 [docs/tools.md](docs/tools.md) 開始——
怎麼選接入方式、十行入門、權限怎麼宣告、怎麼測試與打包；範例在 [examples/](examples/)。全部文件的索引：[docs/README.md](docs/README.md)。

不想要某個 pack：`config.json` 的 `"packs": {"disabled": ["money"]}`。
pack 放在別的地方（例如另一個 repo 裡、要用那個 repo 自己的 Python）：
`"packs": {"dirs": ["<你的資料夾>/synox-pack"]}`——每一項可以是一個 pack 的資料夾，或裝了很多 pack 的資料夾。

**接這台電腦上已經有的程式**（不打包、不複製；開發中，[ADR 0067](docs/adr/0067-local-service-bridge.md) 提案）：在那個程式的資料夾放
`skills/<名字>/pack.json`＋`SKILL.md`，然後在這台電腦上的網頁「設定 → 功能與安裝 → 🔗 接本機服務」貼上路徑按「檢查」，
或 `python -m synox link <資料夾>`。連接之後只能讀，要讓它改資料再打開寫入權。說明：[docs/install-packs.md](docs/install-packs.md)「連接的本機服務」。

## 還沒有（v0 不做的）

- 多支 bot 分流、服務別人的角色商店、Remote Control／派工、AI 的情境（persona）與長期記憶。
- 伺服器版：個人版的舊資料不會自動搬過去；「連架設的人都看不到」的版本（另一份規格）；網頁介面對外開放（要自己架反向代理＋TLS）。
- 匯入前身專案的資料；換電腦的匯出（備份綁這個 Windows 帳號）、還原按鈕；網頁看圖／下載檔案。
- 接外面服務的工具（工具庫的 `notion`、`todoist`、`google-calendar`、`apple-reminders`）都做好了（設定步驟見工具庫裡各自的 README），
  但都只用假傳輸測過，還沒對真的服務跑過（所以標 🧪 alpha）。
  到另一台電腦用真的帳號測（含 Discord）：[docs/handoff/](docs/handoff/README.md)（教學＋煙霧測試 `scripts/smoke_real.py`）。
  Apple 提醒事項要注意：iCloud 升級過的提醒事項 Apple 不開放 CalDAV，見工具庫的 `packs/apple-reminders/README.md`。
- macOS／Linux 的安裝器（程式本身跨平台，但 `Setup.bat` 只有 Windows）。Windows 安裝程式（`SYNOX-Setup-<版本>.exe`）每一版由 GitHub Actions 建好、
  放在[發佈頁](https://github.com/ChouYangEn/SYNOX/releases)，但**還沒在空白電腦上完整試過**（[docs/handoff/clean-machine-test.md](docs/handoff/clean-machine-test.md)）。
- AI 的對話紀錄只放在記憶體（重開 bot 就忘了），每個聊天留最近 6 輪。
- 工具目錄（`index.json`）的簽章與撤銷清單、官方工具庫以外的線上目錄、評分、從介紹頁一鍵安裝：都還是提案（[docs/ecosystem.md](docs/ecosystem.md)「之後的路」）。每個 `.synoxpack` 的簽章與標章、官方工具庫的線上清單已經有了（[docs/adr/0028](docs/adr/0028-pack-signatures-official-badge.md)）。

## 文件與教學

| 給誰 | 看哪裡 |
|---|---|
| 想先看長什麼樣 | 介紹頁 [docs/landing/index.html](docs/landing/index.html)（線上版 <https://claude.ai/artifact/SNsSkbcVQm7BU22BBZN3gW#synox>） |
| 第一次裝、接 Telegram | [docs/tutorials/telegram/](docs/tutorials/telegram/) |
| 接 Discord | [docs/tutorials/discord/](docs/tutorials/discord/)；名詞解釋 [docs/discord-concepts.md](docs/discord-concepts.md)；現況與多 bot 設定 [docs/discord.md](docs/discord.md) |
| 多裝幾個工具、做工具給人 | [docs/ecosystem.md](docs/ecosystem.md)、[docs/tools.md](docs/tools.md) |
| 資料在哪、誰看得到 | [docs/security.md](docs/security.md) |
| 全部文件 | [docs/README.md](docs/README.md) |

## 給開發的人

**先讀 [docs/HANDOFF.md](docs/HANDOFF.md)**（全貌、架構、目錄地圖、雲端 session 注意事項）與 [docs/development.md](docs/development.md)（Linux／Windows 建環境、跑測試、不用金鑰的開發設定、交 PR、開發 pack、改核心的規則）；AI 程式助理的短版規則在 [AGENTS.md](AGENTS.md)。

用 `git clone`：發佈 ZIP、安裝程式、GitHub 的 Download ZIP 都不帶 `tests/`、`evals/`、`docs/lab/`、上面這幾份交接文件這類開發用的檔案
（清單在 `scripts/make_zip.py` 的 `INTERNAL`）。

```
.venv\Scripts\python.exe -m pytest -q          測試（不連網、不開埠、不連 Telegram）
.venv\Scripts\python.exe -m synox console      終端機模式（沒有 config.json 時用示範設定＋假 AI）
.venv\Scripts\python.exe -m synox doctor --offline
.venv\Scripts\python.exe scripts\make_zip.py   打包給人的 zip（不含 .venv、data、config.json、開發用的檔案；--tools <工具庫 dist> 附 tools\）
.venv\Scripts\python.exe scripts\clean_room_check.py   在暫存資料夾、清掉這台的環境變數與路徑後跑一遍（--tools／--libs 連工具一起）
.venv\Scripts\python.exe scripts\vendor_sdk.py 重新複製 ISDTeleKitSDK 到 vendor/（--sdk 或 ISDTELEKIT_SDK）
```

發佈（lock、wheelhouse、安裝程式）的步驟：[docs/handoff/clean-machine-test.md](docs/handoff/clean-machine-test.md) 的 B-1。

地圖與規則在 [docs/AGENT.md](docs/AGENT.md)；版本紀錄在 [CHANGELOG.md](CHANGELOG.md)。
公開 repo 或發佈之前：[docs/AGENT.md](docs/AGENT.md) 的「公開前檢查清單」（`scripts\prepublish_check.py`）。

## 回報安全問題

請**不要**開公開 issue。回報方式、範圍與回應時程見 [SECURITY.md](SECURITY.md)。

## 授權

- **核心**：AGPL-3.0-or-later（[LICENSE](LICENSE)）。自己用、公司內部用、商用都可以；改了核心再架成網路服務給別人用，就要提供修改後的原始碼。
- **工具 SDK 與範例**：Apache-2.0（[LICENSE-APACHE](LICENSE-APACHE)）。你用 SDK 寫的工具，授權由你決定，閉源、商用都可以。
- 範圍、商業授權、貢獻者同意書與商標政策：[LICENSING.md](LICENSING.md)、[CONTRIBUTING.md](CONTRIBUTING.md)、[.github/TRADEMARK.md](.github/TRADEMARK.md)。
