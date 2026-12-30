# Pack 格式

一個 pack＝一個資料夾，放在 `packs/`（使用者裝的工具）。SYNOX 啟動時掃
`packs/*/pack.json`（＋`config.json` 的 `packs.dirs`），一個壞掉只跳過那一個（`python -m synox doctor` 會列出原因）。
**SYNOX 出廠不帶任何工具**（2026-11-12 起；以前的 `connectors/` 也搬走了，[legacy/connectors.md](legacy/connectors.md)）：
官方工具全部在 **SYNOX 工具庫（SYNOX_Libs）**，下面的 `money` 是那裡的例子。

```
<SYNOX_Libs>/packs/money/
  pack.json     宣告（下面）
  SKILL.md      給 AI 看：什麼時候用哪個指令
  README.md     給人看：有哪些指令、資料存哪
  pack.py       kind=python 時：install(app, pack)
```

## pack.json

```json
{
  "name": "money", "title": "💰 記帳", "summary": "記一筆、看這個月、設預算",
  "version": "0.1.0", "kind": "python",
  "group": "money",
  "category": "生活",
  "access": "owner",
  "surfaces": ["dm"],
  "data": "user",
  "order": 20,
  "python": { "module": "pack" },
  "requires": { "pip": [], "config": [], "env": {} },
  "skill": "SKILL.md",
  "storage": "vault"
}
```

| 欄位 | 必填 | 說明 |
|---|---|---|
| `name` | ✅ | 小寫英數字、`-`、`_`，32 字內。`config.json` 的 `packs.disabled` 用它 |
| `title`、`summary` | ✅ | `/help` 那一頁的標題與說明；也進 AI 的系統提示 |
| `version` | ✅ | `0.1.0` 這種 |
| `kind` | ✅ | `python`｜`cli`｜`connector`｜`mcp`｜`theme`（外觀包，[themes.md](themes.md)）（下面） |
| `group` | | 指令群組，小寫英數字 16 字內；沒寫＝`name` 去掉 `-`、`_`。`group: money` → `/money`（主要動作）、`/money_list`… （這是**指令的前綴**，不是網頁工具頁的群組；那個是下一列的 `category`） |
| `category` | | 網頁「工具」頁**建議**把這個 pack 放在哪個群組（給人看的名字，例如 `"生活"`、`"待辦與行程"`；一行、24 字內）。沒寫＝「未分類」。**使用者自己排過的優先**（每個人的排法存在自己的偏好，不寫進 pack 資料夾）；同名的 category 會放進同一個群組。安裝時格式不對＝拒裝；已裝的舊 pack 寫壞了＝當作沒寫。見 [tools.md](tools.md)「網頁工具頁」 |
| `stage` | | 這個工具**多穩定**（作者自己標）：`test`｜`alpha`｜`beta`｜`stable`，**沒寫＝`alpha`**。只收這四個小寫字：安裝時寫錯＝拒裝；已裝的寫壞了＝當作 `alpha`。`/help` 那一頁的標題（「💰 記帳（🧪 alpha）」）、網頁工具頁（`/api/tools` 回 `stage`／`stage_label`／`stage_text`，工具名旁一個小標籤）、安裝報告（「穩定度」一行；不是 `stable` 的另外在提醒清單寫一句意思）、`doctor` 都會顯示「符號＋字」：🔧 test（測試中）、🧪 alpha（早期版）、🚧 beta（公測版）、⭐ stable（穩定版）。意思與升級條件見 SYNOX 工具庫的 README「穩定度」 |
| `access` | | `owner`（預設：只有安裝時配對的那個人，別人打了跟不存在一樣）｜`member`（伺服器版：成員以上；個人版＝`owner`）｜`everyone`（任何人，伺服器版的訪客也算） |
| `surfaces` | | 在哪裡能用：`["dm"]`（預設：只能私訊，群組／頻道裡打了 SDK 回「請私訊」）｜`["dm", "channel"]`（也能在頻道用）。一定要有 `dm`。見下面「權限宣告」 |
| `data` | | 資料屬於誰：`none`｜`user`（每個人自己一份）｜`shared`（大家共用一份）。沒寫照預設推（下面「權限宣告」）；第 2 關照它檢查程式 |
| `order` | | `/help` 的排序（小的在前，預設 100） |
| `python.module`、`python.package` | | kind=python：`module` 是資料夾裡的主模組（預設 `pack`，即 `pack.py`）；`package: true`＝多檔工具（子模組用相對 import，見下面「三種 kind → python → 多檔工具」）；沒寫＝單檔 |
| `skill` | | SKILL.md 的檔名（要存在） |
| `storage` | | `vault`（`pack.store` 落地是密文 `data/<name>.json.enc`；伺服器版 `pack.store.of(user)` 是 `data/users/<id>/<name>.json.enc`）｜`plain`（`data/<name>.json`，預設） |
| `requires.config` | | `config.json` 要有的欄位；缺了就不載入（doctor 會說缺什麼） |
| `requires.env` | | 要有的環境變數（清單或 `{名字: 說明}`）；缺了就不載入。kind=cli 時**這些名字也是子程序唯一看得到的密鑰**：SYNOX 叫工具時會把像密鑰的變數（`*_TOKEN`、`*_API_KEY`、`*_SECRET`、`*_PASSWORD`…）拿掉，只放行這裡（和 `auth.fields[].env`）列的 |
| `requires.synox` | | SYNOX 最低版本，例如 `">=0.3"`（逗號接好幾個：`">=0.3,<1.0"`；只寫 `"0.3"`＝`>=0.3`）。寫錯＝pack.json 不合；這台的 SYNOX 不合＝**不載入**（狀態「SYNOX 版本不合」），doctor、`packs status`、安裝報告會說要哪一版、這台是哪一版 |
| `requires.sdk` | | **建議一定寫**：這個工具照哪一版 SYNOX SDK（給工具的介面合約，`synox_sdk.SDK_VERSION`，見 [sdk.md](sdk.md)「SDK 版本」）寫的，例如 `">=0.2,<0.3"`（0.x 寫到下一個 MINOR）。寫法同 `requires.synox`；寫錯＝pack.json 不合；這台的 SDK 不在範圍內＝**不裝**（安裝報告列原因）、**不載入**（狀態「版本不合」）。`synox-sdk init` 會自動寫好 |
| `requires.packs` | | 相依的其他工具（含版本），例如 `["notes>=0.2"]`。缺了、版本不合、或沒載入成功＝**不載入**（狀態 `missing`，doctor 說缺哪個）。見下面「`requires.packs`／`requires.system`」 |
| `requires.system` | | 要的 SYNOX 系統能力，例如 `["notify", "schedule"]`；這台的 SYNOX 沒有＝不載入。見下面「`requires.packs`／`requires.system`」 |
| `agent` | | **選填、建議寫**：給 AI 的登記——「什麼時候找我」一行、觸發字、說明書主題、能背書的未來承諾。沒寫＝AI 能力清單用 `summary`，行為跟以前一樣。見下面「`agent` 區塊」 |
| `requires.pip` | | 要的 Python 套件。`runtime.python` 是 `"auto"`（只給 kind=cli）時，安裝會建 venv 照這份裝，每一項都要是 `名字==版本`（見下面「依賴與環境自動建置」）；沒有 `auto`＝SYNOX 不會幫你裝，只是給人看 |
| `web.panel` | | Web UI 工具頁的面板：pack 資料夾裡的一個 `.html`（不能用 `..`、絕對路徑）。**一律隔開**（官方的也一樣，ADR 0028 §5）：工具頁先替看得到這個 pack 的人拿一張票（綁這個 pack＋那個登入，8 小時、登出就作廢），再用 `<iframe sandbox="allow-scripts">`（沒有 `allow-same-origin`）掛 `/packs/<name>/panel/<票>/`；回應的 CSP 也帶 `sandbox allow-scripts`。面板是「沒有來源」的小頁：沒有 cookie、讀不到登入、打不到 `/api/`、碰不到主頁，也不能開新視窗、送表單、導頁。要資料只能打**相對網址** `fetch("api/<route>")`（＝`/packs/<name>/panel/<票>/api/<route>`，只有 `web.api` 宣告的 GET，以拿票的那個人的身分）；**舊的 `fetch("/api/packs/<name>/<route>", {credentials: …})` 從面板打會被擋（401），要改成相對網址**。面板上方一定有 SYNOX 自己畫的一行說明與標章（「這個小畫面是工具作者做的…」），面板蓋不到。舊網址 `/packs/<name>/panel` 不再提供 |
| `web.app` | | **完整的網頁畫面（工具服務，ADR 0024）**：只給 kind=python。擁有者在 SYNOX 開服務之後，在另一個本機位址（`127.0.0.2`）上看這個工具自己的畫面。規則見下面「完整網頁畫面（`web.app`）」與 [docs/tool-apps.md](tool-apps.md) |
| `web.glance` | | **摘要卡（ADR 0060）**：`{"route": "today", "actions": ["checkin"]}`（或只寫 route 字串＝沒有按鈕）。使用者「放到面板」之後，🔔 面板多一個這個工具的分頁：route 回 `glance: 1` 的資料（SYNOX 自己畫、截斷、不給 AI），`actions` 是卡片上可以按的自己的指令（白名單）。kind=cli 的 route 由同名、`READ`、沒有必填欄位的 command 回答，`actions` 要每個都在 `commands` 裡。格式、上限、輸入格、按下去驗什麼：[sdk.md「摘要卡」](sdk.md#摘要卡webglance讓你的工具出現在--面板) |
| `web.api` | | 面板能打的資料：`["GET /summary"]`（只支援 GET，名字小寫英數字）。pack 在 `install` 裡用 `pack.web_route("summary", fn)` 掛，`fn(user)` 回可以轉 JSON 的東西（**只回這個人自己的**：用 `pack.store.of(user)`）。沒宣告的 route 掛了也打不到 |
| `health.check` | | **建議寫**：`{"check": "<這個 pack 的一個唯讀指令名>"}`。工具連續失敗被暫停、冷卻到了，SYNOX 用它**重新檢查**（不叫 AI；過了才放回 AI 的工具清單）。一定要是唯讀、不用填參數的指令：kind=cli 是 `cli.commands` 裡 `effect: READ`、沒有沒預設值的必填欄位、不是 `background`／`confirm`；kind=mcp 是 `tools_allow` 裡 `mcp.effects` 寫 `READ` 的工具；kind=python 寫指令名（執行時再確認是 READ）。安裝時寫錯＝拒裝；已裝的寫壞了＝當作沒寫（沒有自我檢查的工具冷卻結束後放回清單試用一次，每天最多 4 次）。見 [tool-health.md](tool-health.md) |
| `quota.sources` | | 選填，只給 kind=python（SDK 0.2.7 起）：這個工具提供**額度查詢**——某個 AI 來源（`claude_code`、`anthropic`、`openai`、`gemini`、`openai_compat`、`local`）的額度用完了沒、幾點恢復。例：`"quota": {"sources": ["claude_code"]}`，再在 `install` 裡 `pack.quota_oracle(fn)` 登記。AI 叫不動、延後佇列要探測之前，SYNOX 先問它；說用完了＝晚點再試（最多 6 小時一定真的試一次），說還有＝照樣真的試。安裝時寫錯＝拒裝；載入時寫壞的＝當作沒寫。見 [sdk.md](sdk.md)「額度查詢」、[adr/0066](adr/0066-quota-oracle-hook.md) |
| `schedule`、`on` | | kind=cli／python：**宣告的排程與事件觸發**（SDK 0.2.6 起）。`schedule`＝每天／平日／每週幾的幾點、或每 N 分鐘（≥ 15）／N 小時跑這個工具自己的一個 READ／WRITE 指令；`on`＝某個任務（例如 `pack.diary` 的 `diary-image`）變成 ok 時跑。到點以擁有者的身分、經權限判斷與第 4 關；要確認卡的指令不自己跑，排進「等你處理」。安裝時寫錯＝拒裝；已裝的寫壞了＝那一條不排。格式與例子見 [sdk.md](sdk.md)「排程與自動化」、[adr/0061](adr/0061-agenda-and-pack-automation.md) |

面板範例：SYNOX 工具庫的 `packs/money/panel.html`（這個月的總額＋預算條，打相對網址 `fetch("api/summary")`；不要帶 `credentials`，面板沒有 cookie）。
面板是 pack 自己的 HTML＋JS，SYNOX 把它隔開：它只看得到自己 pack 在 `web.api` 宣告的資料，不能代替你在網頁上做事。畫面裡的字和按鈕是作者寫的，不是 SYNOX 的。

`.synoxpack`＝一個 pack 資料夾壓成的 zip（`pack.json` 在最上層，或在唯一的那個資料夾裡）；`synox-sdk zip`／`scripts\pack_zip.py`
會打包並算好 `integrity.sha256`（[sdk.md](sdk.md)）。裝的路有三條，都跑同一條安全管線（[security.md](security.md)「五關」）：
Web UI 設定頁上傳、點兩下 `.synoxpack`（精靈裡勾過的話，`Install-Pack.bat`）、`python -m synox install <檔> [--yes]`。
（開發用的第四條：`config.json` 的 `packs.dirs` 直接指到一個資料夾——**沒有鎖就不載入**（2026-11-16 起），要在電腦上跑
`python -m synox packs lock --approve <name>`（跑第 1、2 關、印報告再鎖）。直接複製進 `packs/` 的也一樣不載入，設定頁會列「沒有經過安裝頁」＋「送去安裝頁檢查」鈕。）
**簽章**：`synox-sdk zip` 之後可以 `synox-sdk sign <檔>.synoxpack --key <你的私鑰>.pem`，zip 裡多一個 `pack.sig.json`（其他每個檔的 sha256 清單＋Ed25519 簽章＋公鑰）。
簽章檔 `pack.sig.json` 在**所有種類**的 pack 都允許（包括檔案有白名單的外觀包）：只認 pack 根目錄、一字不差的這個檔名，它不算 pack 的內容。
安裝報告第一列是 SYNOX 自己驗出來的標章：✅ 官方（擁有者的鑰匙）／✍️ 作者簽章（你的鑰匙；不是官方）／⚠️ 不是官方（沒簽）／⛔ 被改過（驗不過，拒裝）。
不是官方的（✍️、⚠️）標章旁邊一定寫「裝了就由你自己負責」；遠端 MCP（連到別人的伺服器）的報告多一行「⚠️ 外部來源」；連接的本機服務的報告也寫「做什麼由你自己負責」
（擁有者 2026-12-29 決定：裝不是官方的工具、用外部來源時都要明確警告）。
`name`、`title`、`summary`、`publisher`、SKILL.md 的 description 裡寫「官方」「official」「SYNOX」「✅」而不是官方鑰匙簽的 → 報告紅字（不拒裝）；
安裝時 `title`／`summary`／`publisher` 不能有看不見的字元（雙向控制、零寬）或換行。細節：[adr/0028](adr/0028-pack-signatures-official-badge.md)、[sdk.md](sdk.md)「簽章」。
官方工具的 `.synoxpack` 由 SYNOX 工具庫（SYNOX_Libs）的 `scripts/build.py` 產生，旁邊有一份目錄 `index.json`；
`config.json` 的 `packs.library`（資料夾或網址）告訴 SYNOX 工具庫在哪，`/help`、`doctor`、網頁在還沒裝工具時會提示（`src/synox/packs/library.py`）。
檢查 zip（沒有絕對路徑、`..`、符號連結；檔名不能是 Windows 保留名（`CON`、`NUL`、`COM1`…，加副檔名也算）、不能有冒號（NTFS 資料流 `x.py::$DATA`）或 `< > " | ? *`、結尾不能是空白或句點；5 MB／解開 20 MB／300 個檔以內）→ 第 1 關宣告 → 第 2 關靜態掃描 → 給人看報告 →
按確認 → 第 3 關寫 `data/packs.lock` → 搬進 `packs/`。移除＝搬到 `packs/_removed/<name>-<版本>-<時間>`（不刪），鎖的那一筆一起拿掉
（旁邊留一份 `<那個資料夾>.lock.json`，`packs rollback` 用）。

### 升級（同名再裝一次）

已經裝了同名的 pack，再裝＝**升級**（`src/synox/packs/upgrade.py`）。一樣先跑第 1、2 關，報告多一段「改了什麼」：

- 新增／移除的 command（cli 的 `commands`、mcp 的 `tools_allow`；python pack 的指令寫在程式裡，比不出來，看檔案差異與掃描報告）
- **紅字（醒目）**：effect 變寬（`READ` → `WRITE` → `DANGER`）、新增 `WRITE`／`DANGER` 的 command、`capabilities` 新增、
  執行方式改了（`kind`、`runtime`、`cli.argv`／`python`／`cwd`／`env`、`python.module`、`python.package`、`mcp.url`）、`auth` 改了、
  多要密鑰環境變數、`access` 變寬、新加網頁面板、`storage` 從 `vault` 改成 `plain`、`surfaces` 多了 `channel`、
  `data` 變寬（`none` → `user` → `shared`）、這次選的 `trust` 跟裝著那一份的鎖不一樣（不管哪個方向；升級沒選＝沿用舊的）、
  `agent.promises` 新增或改了、`agent.always` 新加或改了、`agent.load` 改成 `always`（見下面「`agent` 區塊」）
- 一般字：移除 command、effect 變窄、不再要某個能力；還有每個檔改了／多了／少了

**版本**：新的 `version` 要是 semver（`1.2.3`、`1.2.3-beta.1`），而且要比裝著的大。一樣或比較小 → 明講並拒絕，
除非明確選「降級／重裝」（網頁勾選框；終端機 `--allow-downgrade`）。新版本不是 semver（例如 `1.2.3.4`）一律不升級。

按「確認升級」（終端機 `python -m synox install <檔> --yes`）：再驗一次 → 舊資料夾搬到 `packs/_removed/<name>-<舊版本>-<時間>`
（旁邊留舊的鎖）→ 新的搬進 `packs/` → `packs.lock` 換成新的一筆 → 重新載入。

**環境**（`runtime.python`／`runtime.node` = `"auto"`）：新版要環境，而且（舊版不用環境、或 `requires.pip`／`package-lock.json`
跟舊版不同、或現在的 `data/envs/<name>/` 沒建好／對不上）→ 升級報告多一段跟安裝報告一樣的「🧱 要建環境／要重建環境」清單；
確認升級之後跟全新安裝一樣建（網頁：背景建，好了／失敗都通知擁有者；終端機 `--yes`：等它建完）。建失敗**不退回升級**：
新版已經裝好，狀態 `missing`、doctor 說原因，修好後 `python -m synox packs env rebuild <name>`。套件清單沒變＝報告寫「沿用」、不重建。

**退回**：`python -m synox packs rollback <name>`：`_removed` 裡這個 pack 最近一份（升級或移除時搬走的）搬回 `packs/<name>`，
`packs.lock` 改回當時核准的那一筆（檔案跟當時的鎖對不上就不鎖，要你 `packs lock --approve`）。現在裝著的那份搬到 `_removed`；
退回時搬走的那份下次退回會跳過，所以連退兩次＝再往前一版。要回到新版就重新裝那個 `.synoxpack`。
舊版要環境、而 `data/envs/<name>/` 跟它對不上（例如升級時已經重建成新版的套件）→ 退回後會提示跑 `packs env rebuild <name>`，**不自動建**。

**資料不在 pack 資料夾裡**（`data/<name>.json.enc`／`data/<name>.json`、伺服器版 `data/users/<id>/`、cli 的 `{user_data_dir}/<name>/`），
搬資料夾、退回都不會動到資料。**資料格式要升級就宣告 `data_schema`**（ADR 0044，細節在 [data-migrations.md](data-migrations.md)）：

```json
"data_schema": {"version": 3, "files": ["store", "store:history", "dir"]}
```

- `version`：這一版工具寫出的資料版本（整數 ≥ 1）；改資料格式＝`+1`，並補一個遷移步驟。沒有持久化資料的工具不用寫。
- `files`：哪些資料跟著升級——`store`（`pack.store` 的主檔）、`store:<key>`（`pack.store.save(x, key=…)` 的檔）、`dir`（工具自己的資料夾）。
- 步驟：kind=python 放 `migrations.py`（或 `migrations/*.py`），頂層函式 `migrate_<n>_to_<n+1>(data)`（store）／`migrate_<n>_to_<n+1>_dir(path)`（dir）；
  kind=cli 實作子命令 `<cli.argv> migrate --from N --to N+1 --data <資料夾>`（只支援 `dir`）。其他 kind 不支援（安裝時拒）。
- 欄位名是 `data_schema`，不是 `data`：`data` 是下面的「資料屬於誰」。
- SYNOX 在**工具載入前**（升級後重新載入、每次啟動）把資料從登記的版本一路升到 `version`：先備份、全部在暫存跑完才寫回；
  任何一步失敗＝全部還原、工具不載入（狀態寫原因）；資料比工具新（退回舊版之後）＝不載入、不動資料。升級報告會寫「資料會從 N 升到 M」，
  新版認得的資料版本比現在的舊＝紅字。安裝時（第 1 關）與 `synox-sdk check` 用 AST 看步驟，有洞就擋。

### 權限宣告：`surfaces`、`data`、安裝時選的 `trust`

舊的 pack 沒寫照舊能用（照下面的預設）；工具庫的每個工具（含 notion、todoist、google-calendar、apple-reminders）都寫了 `"surfaces": ["dm"], "data": "user"`。

| | 值 | 沒寫的預設 | 效果 |
|---|---|---|---|
| `surfaces` | `["dm"]`｜`["dm", "channel"]` | `["dm"]` | 沒有 `channel` → loader 定義群組時加 `private_only`（SDK `authorize` 自己擋群組／頻道） |
| `data` | `none`｜`user`｜`shared` | python：有寫 `storage`＝`user`，沒寫＝`none`；cli：樣板（argv、env、cwd、stdin）用了 `{user_data_dir}`＝`user`、只用 `{data_dir}`＝`shared`、都沒有＝`none`；connector／mcp＝`none` | 第 2 關的規則（下面）；`shared` 的 `WRITE`／`DANGER` 指令在**伺服器版**最低角色自動拉到管理員（擁有者不受影響） |

- 第 1 關：`surfaces` 有 `channel` 但 `data` 是 `user` → 拒（每個人的資料不能出現在頻道；不是個人資料就寫 `shared` 或 `none`）。
- 第 2 關（`scan.py`，不合＝拒裝，列 `檔名:行號`）：
  - python、`data: user`：不准裸用 `pack.store`（`pack.store.load`／`save`／`update`…是全部人共用的那一份）——要 `pack.store.of(user)`；
    `pack.secret(name)` 一定要給 user（`pack.secret(name, user)`）；不准用 `pack.path(...)`（全部人共用的資料夾）——要 `pack.path_of(user, ...)`。
  - python、`data: none`：不准用 `pack.store`、`pack.path`、`pack.path_of`（有存資料就宣告 `user` 或 `shared`）。
  - cli、`data: user`：樣板不准 `{data_dir}`（只能 `{user_data_dir}`）；`data: none`：兩個都不准。錯誤列 `pack.json:行號`。
- **`trust` 不在 pack.json**：安裝報告上擁有者選 `core`（跟出廠的一樣信得過）或 `third-party`（預設），寫進 `data/packs.lock`
  （網頁：報告上的下拉選單；終端機：`install <檔> --yes --trust core`；`packs lock --approve <name> [--trust …]` 沒給＝沿用舊鎖的）。
  舊的鎖沒有 `trust`＝當作 `third-party`。
- **伺服器版怎麼用 trust（個人版不受影響）**：
  - kind=python 在 SYNOX 程序裡跑、沒有沙盒，所以 `trust: third-party` 的 python pack **只對擁有者可見**：成員打了跟不存在的指令一樣
    （「未知指令」）、`/help` 與 AI 工具清單都沒有。`core`（擁有者安裝時選的）照常。
  - **沒有「出廠的」了**：以前內建的 notes、money、remind 與 `connectors/` 的 4 個 connector 2026-11-12 起都在工具庫，
    跟其他工具一樣要經安裝流程、看擁有者選的 trust（`loader.BUNDLED` 是空的，機制留著；提醒 `/remind_*` 是系統指令「⏰ 提醒（系統）」，不是 pack）。
  - **沒有鎖的**（手動放進 `packs/` 或 `packs.dirs`、沒走安裝流程）**不載入**（狀態 `unapproved`，個人版也一樣；ADR 0028 §4）。
    放在 `packs/` 的：設定頁「送去安裝頁檢查」；`packs.dirs` 的：`python -m synox packs lock --approve <name> [--trust core]`。
  - 為什麼只給擁有者，`doctor` 與 `packs status` 都會寫一行 🔐。kind=cli 的第三方 pack 另外看沙盒（見 `docs/security.md`「運行空間（沙盒）」）。

### 完整網頁畫面（`web.app`，工具服務）

```json
"web": { "app": { "entry": "app/index.html", "root": "app", "title": "記帳本", "kit": 1,
                  "reads": ["month", "entries"], "actions": { "add": "WRITE", "rm": "DANGER" },
                  "exports": ["entries_csv"], "remote": false } }
```

- **選用的**：沒寫 `web.app` 的工具沒有任何畫面、沒有任何埠與路由。框架（登入、來源檢查、閒置、稽核）在 SYNOX，不在工具裡。
- `root`：pack 裡的一個子資料夾（不能是 `.`、不能有 `..`、不能是絕對路徑或網路路徑）；裡面只准 `.html .js .css .json .png .jpg .jpeg .webp .svg .ico .woff2`，
  最多 100 個檔、單檔 512 KB、合計 3 MB、不准符號連結。`entry`：`root` 裡的一個 `.html`，**第一個 `<script>` 一定是 `/_synox/kit.js`**（SYNOX 的共用元件）。
- `kit`：必填的整數，照哪一版共用元件寫的（這一版只收 `1`）。`title`：選填，一行、24 字內。
- `reads`：讀資料的名字（`GET /api/read/<名字>`）；`actions`：`{"名字": "WRITE"|"DANGER"}`，**每個動作都要有同名的指令**（`/<群組>_<名字>`），危險程度一樣——
  一個動作＝一個指令，權限、欄位檢查、稽核都照那個指令；`exports`：選填，匯出的名字（個人版下載沒加密的檔、先講清楚；伺服器版不給）。
  名字只用小寫英數字、`-`、`_`；`reads` 與 `actions` 至少一邊有東西。
- `remote`：選填的布林（預設 false）。宣告了才可能從手機用（ADR 0026，要擁有者另外打開）；升級時 false → true 是紅字。
- 不認得的鍵（例如想替自己選閒置設定）安裝時拒；已經裝好的舊工具寫壞了＝當作沒有畫面（工具照樣載入）。
- 第 2 關另外看畫面的檔：內嵌的 `<script>`、`on…` 屬性、`<base>`、`<meta http-equiv>`、`<iframe>`／`<object>`／`<embed>`、指到外面網址的 `src`／`href` → 拒；
  JS／CSS 裡的網址、`eval(`、`fetch(`、`serviceWorker`… → 只提醒。`root` 裡的這些檔不算「掃不到的檔」（不會因為有 `.js` 就變 T2）。
- 安裝報告一定寫：「這個工具附了完整的網頁畫面…可以不經你同意讀、改、匯出這個工具裡的所有資料…以 SYNOX 自己的畫面為準。」升級時新加畫面、多了動作或匯出、動作變危險＝紅字。

### 範圍：`callers`、`stepup`（只能收緊，ADR 0025 §3）

兩個**可選**的頂層欄位，寫了 SYNOX 在執行時檢查（`policy.decide`），不是相信工具自己說的：

```json
"callers": { "export": ["human"], "sync": ["human", "schedule"] },
"stepup":  ["rm_all"]
```

- `callers`：這個指令只收列出來的幾類叫法。`human`＝你本人在 Telegram／Discord／SYNOX 網頁／終端機；`remote`＝手機入口（ADR 0026）；
  `ai`＝AI 呼叫工具；`schedule`＝排程；`system`＝SYNOX 自己的背景工作。`["human"]`＝AI、排程、手機入口都不行，
  AI 的工具清單裡也看不到它；排進排程會被拒。沒寫的指令＝今天的行為。
- `stepup`：這個指令**一定要**先用手機驗證器解鎖（沒設定驗證器的人不能用它，回一句去哪裡設定），不管「危險的動作也要先解鎖」開不開。
- 安裝時（第 1 關）：指令名要是這個工具宣告過的（kind=cli／mcp 對 `commands`；kind=python 的指令寫在程式裡，安裝時只看名字的格式、
  載入時對不到的那一條當作沒寫並記 log）；`callers` 的值是上面五類的非空子集；**危險的指令不准列 `remote`**；不認得的 → 拒，訊息點名。
  已經裝好的舊工具載入時，壞掉的那一條當作沒寫。
- 安裝報告多一行白話（「/demo_export 只收你本人；/demo_rm_all 一定要先用手機驗證器解鎖」）。升級時拿掉或放寬一條＝紅字，新增或收緊＝一般字。
- 工具自己也能再檢查一次（多一層，不是邊界）：python 工具用 `kit.caller()`、`kit.require_human()`；子程序工具用 `synox_sdk` 的
  `caller()`、`require_human()`（SDK 0.2.3 起，見 docs/sdk.md）。`caller().local`＝這台電腦送來的（終端機、這台電腦的瀏覽器；
  經對外網址、反向代理、中繼的網頁不算；ADR 0067「本機的請求」）。

### `agent` 區塊（給 AI 的登記，[ADR 0030](adr/0030-tool-registration-index.md)）

工具在 pack.json 多寫一個 `agent` 區塊，說明「什麼時候想到我、我能保證什麼、我的說明書有哪些章節」。
SYNOX 載入完所有工具後，把系統能力（提醒、排程…）和每個工具的這個區塊**彙整成一份索引**（`src/synox/agent/index.py`）：
記憶體裡一份給 AI 的提示用（能力清單、技能索引），`data/agent_index.json` 一份給健康檢查、網頁看。
**整個區塊選填**：沒寫的舊工具照舊能用，能力清單那一行就是 `summary`（截到 60 字），挑工具的方式跟以前一樣。

```json
"agent": {
  "index": "記一筆支出或收入、看這個月花多少、設預算",
  "triggers": ["記帳", "花了", "收據", "預算"],
  "load": "on_trigger",
  "skill": { "file": "SKILL.md",
             "topics": { "receipt": "skills/receipt.md", "budget": "skills/budget.md" } },
  "provides": ["money.record", "money.report"],
  "promises": { "budget_alert": "watch" }
}
```

| 欄位 | 意思 | 規則（安裝時寫錯＝拒裝；已裝的寫壞了＝那一項當作沒寫、照樣載入） |
|---|---|---|
| `index` | AI 能力清單裡的那一行：「什麼時候找我」 | 一行、60 字內；沒寫＝用 `summary`（安裝報告提醒）。跟 `commands[].ai.scenario` 同一套檢查：不准網址、信箱、像在對 AI 下指令、要跳過確認、分隔符 |
| `triggers` | 使用者說到這些字時，這個工具的指令優先排進這一輪 | 最多 12 個、每個 12 字內，同上的檢查。本地模型每輪只給一部分工具（`llm.max_tools`）時，命中觸發字的工具分數加很多、排在前面。**跟別的工具的觸發字重疊**（一樣，或一個包含另一個）：使用者說到時 SYNOX 先問他要用哪一個（可以記住），安裝報告也會提醒（[ADR 0079](adr/0079-ask-rules-and-trigger-conflicts.md)）；挑別人不常用的字比較好 |
| `load` | `on_trigger`（預設：索引一行＋命中觸發字或字面相近才給工具規格）｜`on_call`（只有索引一行）｜`always`（每輪都給規格、挑工具時永遠保留） | `always` 只給**信任選「核心（core）」**的工具，規則同 `always` 欄位 |
| `skill.file`、`skill.topics` | 說明書與主題檔：AI 先讀總表（`skill_read`），要細節再帶 `topic` 讀那一章 | 檔要存在、在工具資料夾裡（相對路徑、不能有 `..`）；`file` 要跟最上層的 `skill` 一樣（沒寫＝最上層的 `skill`）；主題名小寫英數字、`-`、`_`，最多 20 個。主題檔永遠不自動進 AI 的脈絡 |
| `provides` | 能力代號（`工具.動作`），給能力自述與相依檢查 | 小寫英數字、`_`，至少一個點；最多 16 個 |
| `promises` | 哪個指令成功之後，AI 才可以說「會…／到時候…」：`schedule`（排定時間）｜`watch`（持續監看） | **只能指向這個工具宣告過的指令**（kind=cli 對 `commands`、kind=mcp 對 `tools_allow`；kind=python 的指令寫在程式裡，安裝時只看名字格式，載入後對不到的那一條丟掉並記 log）。升級時新增或改了＝升級報告**紅字** |
| `always` | 每輪都進 AI 提示的一小段（放在行為守則之後） | 200 字內（可以換行）、同上的檢查。**只給系統層與信任選「核心（core）」的工具：第三方寫了＝拒裝**（安裝、升級都拒；手放的／沒鎖的當作第三方，載入時狀態 `rejected`）。新加或改了＝升級報告紅字 |
| `prefs` | 這個工具讀的使用者習慣（soul.md「習慣與規則」的〔鍵=值〕，[ADR 0031](adr/0031-soul-habits-and-prefs.md)）：`[{"key", "type", "default", "ask"?, "min"?, "max"?, "looser"?}]`。kind=cli 用 `{prefs_file}` 拿值、kind=python 用 `pack.prefs(user, chat_id)` | `key` 小寫英數字與點（至少一個點）；`type`＝`int`｜`number`｜`bool`｜`time`｜`str`｜`regex`｜`list`｜`json`；`default` 必填且合型別；`min`／`max` 只給 int／number；`looser`（`smaller`｜`larger`，越小／越大越寬鬆）只給 int／number／time，網頁與提議卡用它標紅「放寬」；最多 40 個 |
| `trace` | `"omit"`：這個工具的結果**不寫進 AI 的追蹤檔**（`data/agent_trace/`，[ADR 0048](adr/0048-turn-kernel.md) §6）。使用者打開 `agent.trace_text` 時，追蹤照樣只記「〔不寫：N 字〕」，叫過這個工具的那一輪連 AI 的回答也不寫。結果裡有個人資料、帳務、病歷這類內容的工具建議寫 | 只收 `"omit"`。工具參數的值不管寫不寫這一鍵都不會進追蹤檔。**認得這一鍵的 SYNOX 才裝得進去**（舊版會說「agent 不認得 trace」拒裝），寫了就用 `requires.synox` 擋掉舊版 |

- **能力清單的總量上限 1,500 字**：超過就把每一行的說明從 60 字逐級縮到 40、28、20、12、0（只剩標題）；還是太多才把最後幾行併成「…另有 N 項」。
  每個人看到的清單照權限過濾（他看不到的工具不會出現）。
- **安裝報告**多一段「🧠 給 AI 的登記」：這個工具每輪會多佔約幾個字、索引那一行、觸發字、承諾；寫了 `always`／`load: always` 的另外紅字說明只有核心信任才裝得進來。
- **健康檢查**（`python -m synox doctor`）列出能力清單每輪的總量、每個工具的佔用（最大的三個標 ⚠️）、缺的相依。
- 系統能力（⏰ 提醒、🗓 排程、🔔 通知）走同一個登記口（`agent.index.register_system`），規則跟工具一樣。
- `synox-sdk init` 產生的新工具骨架已經寫好一個 `agent` 區塊（`index` 改成你的、`triggers` 填上使用者常說的字）。

#### 讀說明書就載入工具：`tools`、`also`、`not`、`confusable`、`remote`（[ADR 0056](adr/0056-skill-read-loads-tools.md)）

小模型（本地、context 小的分享來源）每輪只拿到一部分工具。`agent.skill_load` 開著時（預設 auto＝這類來源），
AI 呼叫 `skill_read(name)` 讀你的說明書，**你在這裡宣告的工具同時加進它的工具清單**，下一步就能直接叫；
還沒讀過的工具它叫了也不會執行（會被告知先讀哪一份）。全部選填：沒寫＝讀了就載入整組指令（一次最多 16 個，超過的再讀一次載入下一批）。

```json
"agent": {
  "index": "記一筆支出或收入、看這個月花多少、設預算",
  "triggers": ["記帳", "花了"],
  "skill": { "file": "SKILL.md",
             "topics": { "budget": { "file": "skills/budget.md", "tools": ["budget"] } } },
  "tools": ["add", "list"],
  "also": ["note__add"],
  "not": "要「到時間提醒我」不是這個，是提醒",
  "confusable": "writing",
  "remote": false
}
```

| 欄位 | 意思 | 規則 |
|---|---|---|
| `tools` | 讀說明書（總表）時載入的指令，照這個順序 | 這個工具自己的指令名（不帶群組）、最多 16 個；kind=cli 對 `commands`、kind=mcp 對 `tools_allow`，kind=python 載入後對不到的丟掉並記 log |
| `skill.topics.<主題>` | 原本寫檔名；也可以寫 `{"file": "…", "tools": ["指令名"]}`：帶 `topic` 讀那一章時載入那幾個（沒寫 `tools` 的章載入總表那幾個） | 同 `tools` |
| `also` | 說明書會叫到的**別組**工具 | 完整名字 `群組__指令`、最多 8 個；沒裝那個工具＝不載入（doctor 提醒）。升級時新增＝升級報告**紅字** |
| `not` | 不是什麼／容易跟誰搞混：能力清單那一行附「（不是：…）」 | 一行、60 字，同 `index` 的檢查 |
| `confusable` | 容易混淆的一組的代號（例如筆記、記事板、暫存都寫 `writing`）：讀其中一個時，結果最前面先列同組每個一行＋「分不清就先問」 | 小寫英數字、`-`、`_`，32 字內；同組只有自己一個＝doctor 提醒 |
| `remote` | `false`＝私人／機密：**遠端的 AI 來源預設看不到這個工具**（能力清單、說明書、工具都不給，叫到了也當作沒有），使用者在 config 的 `agent.remote_skills` 寫上工具名才給。本機模型照常 | 只收 true／false。拿掉 `false`＝升級報告**紅字** |

- 載入的範圍**只看這裡的宣告**，再跟「這個人、這一輪能用的工具」取交集：宣告不會多給權限，每次呼叫照舊過驗證、權限與確認卡。
  工具結果、說明書內文、使用者的話裡出現的工具名不會讓任何工具被載入。
- 「使用者會怎麼講」沿用 `triggers`。這幾鍵跟 `trace` 一樣，**認得它們的 SYNOX 才裝得進去**，寫了就用 `requires.synox` 擋掉舊版。

### `requires.packs`／`requires.system`（相依）

```json
"requires": { "packs": ["notes>=0.2", "calendar"], "system": ["notify", "schedule"] }
```

- `requires.packs`：別的工具的名字，可以接版本條件（寫法同 `requires.synox`：`>=0.2`、`>=1.0,<2.0`）；最多 16 個。
  SYNOX 會先載入被依賴的工具；**沒裝、版本不合、或那個工具自己沒載入成功＝這個工具不載入**，狀態 `missing`，
  detail 寫「缺 工具 notes>=0.2（裝的是 0.1.0）」這樣的句子；doctor 也會列。
- `requires.system`：SYNOX 的系統能力名字（小寫英數字、`_`）：這一版有 `notify`（通知中心）、`schedule`（排程）、`remind`（提醒），
  以及系統層用 `register_system` 登記過的名字。這台沒有＝不載入，detail 寫「缺 系統能力 xxx（這台的 SYNOX 沒有）」。
- 格式寫錯（不是字串清單、名字不合、版本條件看不懂）＝pack.json 不合（安裝拒、已裝的不載入）。
- 升級時相依改了＝升級報告一般字。

### 標記警告：`warnings`（[ADR 0041](adr/0041-pack-warnings.md)）

作者自己標「這個工具有什麼要先知道的風險」。選填；沒寫＝跟以前完全一樣。

```json
"warnings": [{"code": "vendor_no_security_guarantee", "text": "官方不保證安全", "advice": "建議在 docker 或 sandbox 執行"}]
```

| 欄位 | 規則 |
|---|---|
| `code` | 小寫英數字與 `_`、字母開頭、48 字內；固定的代號（確認、規則都用它）。SYNOX 認得 `vendor_no_security_guarantee`（沒寫 text／advice 就用內建的字） |
| `text` | 給人看的一句話，60 字內 |
| `advice` | 建議怎麼做，選填，120 字內 |
| 條數 | 最多 5 條；同一個 code 只留第一條 |

- **清理**：換行、控制字元、零寬字元、雙向文字控制字元一律拿掉；太長截斷加「…」。這段字也會給 AI 看：像在對 AI 下指令、要跳過確認、
  夾分隔符、或有「✅」的字會換成內建的字。
- **寫壞了不掛掉、也不靜默**：整個工具照樣能裝、能載入；看不懂的那一條換成「⚠️ 這個工具的警告寫壞了」（照樣要確認），
  不認得的欄位照收；每個問題寫進 log、安裝報告、doctor。
- **官方＋`vendor_no_security_guarantee` 不能同時成立**：官方鑰匙簽的工具標了這個 code＝拒裝、不載入。
- **第一次啟用要確認**：有警告的工具，安裝／核准／升級時要逐條確認——終端機 `--accept-warning <code>`（可以重複）、網頁在報告上逐條勾「我知道」。
  沒確認＝不裝；確認過的記在 `packs.lock` 的 `accepted_warnings`，升級時沿用（新的 code 要再確認）。鎖裡沒確認＝不載入（狀態 `unaccepted`）。
- **簽章涵蓋**：`pack.sig.json` 簽了 `pack.json` 的每個位元組，拿掉或改掉警告＝⛔ 被改過；裝好之後改＝跟 `packs.lock` 不符，不載入。
- **哪裡看得到**：安裝報告（標章正下方、紅字）、/help 標題、網頁工具頁、設定頁、doctor、`packs status`、工具庫清單；
  給 AI 的能力清單、技能索引、`skill_read`、每個指令的工具說明都附「〔⚠️警告 code：text〕」，`data/agent_index.json` 每項有 `warnings` 欄位。

## pack.json v2（架構 v1 §4）

在上面之上加的欄位；**舊的 pack 照舊能讀**。有任何一個 v2 欄位（`capabilities`、`publisher`、`integrity`、`mcp`、
`commands`、`runtime`、最上層 `env`、物件形式的 `auth`）就當 v2，cli 的每個 command 一定要寫 `effect`。
從網頁或 `synox install` 裝的時候一律用嚴格版（不管 v0 或 v2，cli 的 `effect` 都要寫）。

| 欄位 | 說明 |
|---|---|
| `capabilities` | 宣告要用的能力：`network`、`subprocess`、`filesystem:own`、`filesystem:any`（含 own）、`exec`。第 2 關的掃描看到用了、卻沒宣告 → **拒裝**。沒寫＝什麼都沒宣告（舊 pack 一樣，由掃描結果決定裝不裝得了）。`exec` 也包含：`sys.modules`、dunder 屬性（`x.__class__`、`__dict__`、`__globals__`…，用 `type(x)` 代替 `x.__class__`）、`getattr` 的屬性名不是字面字、`vars()`／`globals()`／`locals()`、呼叫對象看不出是什麼（`handlers[k](…)`、`f()(…)`：先指給一個變數再呼叫）。第 2 關攔的是直呼名與常見的間接取用，**是提醒不是門**；python pack 在 SYNOX 程序裡跑，個人版沒有任何隔離（[security.md](security.md)「五關」） |
| `publisher` | 發行者（給人看；沒寫會在報告裡提醒）。**T2 pack 一定要寫**：安裝者要一字不差地輸入這個值才裝得了（見下面「信任層級」）；升級時換了一律紅字。只是作者寫的字：「誰做的、有沒有被改過」看簽章 `pack.sig.json`（ADR 0028） |
| `integrity.sha256` | `{"檔名": "64 個 16 進位字"}`，打包時算（`synox-sdk zip`）。有寫就每個檔都要對得上、也不能多出沒列的檔（`pack.json` 本身不算） |
| `auth` | v0 的字串（`oauth`／`token`／`caldav`）照舊；v2 寫 `{"type": "none｜token｜oauth｜caldav｜file", "fields": [...]}`。`token`／`file` 的 `fields` 由 SYNOX 收，見下面「pack 的 secret」 |
| `kind: "mcp"`＋`mcp` | 只登記：`{"url": "…", "tools_allow": ["search"], "effects": {"search": "READ"}}`（不連、不能附程式檔）。**真的連**：`"transport": "stdio"`（見下面「`mcp`（stdio）」）或 `"transport": "http"`（遠端 MCP，見「`mcp`（http）」）。兩種都是 `tools_allow` 不能空、每個允許的工具都要有 effect（沒寫＝拒） |
| `commands[].effect` | cli 的每個 command：`READ`／`WRITE`／`DANGER`（大小寫都收）。`commands` 也可以放最上層（等於 `cli.commands`） |
| `commands[].ai`、`commands[].confirm` | cli 的 command：`"ai": false`＝不給 AI 當工具；`"ai": {"scenario": "使用者說『記一下…』時"}`＝給 AI，附一句使用情境（120 字內、一行、不准網址或像指令的字；給 AI 的說明變成「用途。情境：…」，不放人打的用法，[ADR 0013](adr/0013-tool-scenario-descriptions.md)）；`"confirm": true`＝AI 呼叫前先送確認卡給人按（effect 照寫的算）。`confirm` 一定要是 true／false。synox_sdk 的 `@tool(ai=…, confirm=…, scenario=…)` 會產生。跟工具執行中回的 `needs_confirm`（下一列）並存 |
| 回 `needs_confirm`（確認來回） | cli 工具最後一行印 `{"ok": true, "needs_confirm": true, "summary": "要刪 3 筆", "confirm_token": "…"}`（結束碼 0）→ SYNOX 出核准卡給下令的人（人打字、AI 呼叫都一樣），按 ✅ 用**同一組參數**重跑，那一次環境變數 `SYNOX_CONFIRMED=1`、`SYNOX_CONFIRM_TOKEN`＝你給的 `confirm_token`（只收英數字與 `. _ : -`、128 字內）；其他每一次都是 `SYNOX_CONFIRMED=0`（`cli.env` 寫了也會被蓋掉）。❌、過期、參數對不上＝不執行。任何語言都能用：自己讀這兩個環境變數。說明見 [sdk.md](sdk.md)「確認來回」 |
| `cards`、`commands[].card`、成功信封的 `card`（聊天裡的摘要卡） | cli 工具：`"cards": {"actions": ["lunch_log"]}`＝卡上可以按的自己的指令（白名單，最多 8 個）；`"card": true`＝這個指令的結果可以帶一張卡。成功信封最上層 `"card": {"card": 1, "key", "title", "lines", "buttons", "done"}`：同一個 key＝同一張卡，之後原地改；只在私訊；按鈕＝使用者自己下那個指令（同一套權限）；卡的內容不給 AI。沒宣告 `card` 的指令照舊（`card` 當一般資料）。格式與上限見 [sdk.md「摘要卡（聊天）」](sdk.md)、[ADR 0077](adr/0077-summary-cards.md) |
| 成功信封的 `ai`（給 AI 的結構化結果） | 成功時最後一行可以多帶 `"ai": {…}`（任何 JSON；SDK 0.2.4 的 `Ok(message, data, ai=…)`）。經 AI 呼叫時（以及 AI 發的核准卡按 ✅ 之後）交回 AI 的是 `message`＋一段精簡 JSON：有 `ai` 用它，沒有用 `data`，都沒有＝照舊（給人看的那幾行）。上限照 `llm.tool_result_chars`（沒有上限時 4000 字），太長結構化地截（清單留前幾項＋`{"_more": 剩幾項}`），一定是合法 JSON；使用者存的 secret 先遮掉；一樣包在第 5 關的分隔符裡。**人看到的不變**（`ai` 不進給人看的字）。說明見 [sdk.md](sdk.md)「給 AI 的結構化結果」 |
| 失敗信封 v1 | 失敗時最後一行印 `{"ok": false, "error": "<人話原因>", "code": "<類別碼>", "failure": {"v": 1, "scope": …, "retry": {"ok": …, "after_s": …}, "remedy": {"kind": …, "id": …, "summary": …}, "diag": {…}}}`（結束碼 1）。`failure` 選填（舊的只有 `code` 照舊能用，SYNOX 依類別碼補預設值）；類別碼表、各欄位的意思與上限見 [tool-health.md](tool-health.md)。SYNOX 用它決定要不要暫時把工具從 AI 的清單拿掉；`diag` 不給 AI、`remedy` 只給人看（SYNOX 不執行任何補救）。synox_sdk 的 `fail()` 會印好 |
| `commands[].summary`、`fields[].ask`、`fields[].help`、`fields[].required`、`fields[].default` | 網頁工具頁的表單與 AI 的工具說明靠這些：`summary`＝這個指令做什麼；`ask`＝欄位的名字（問人的那句話，也是 AI 看到的參數說明）；`help`＝表單上欄位下面的補充說明（例如「只放數字，例如 1200」；**只給人看**，不進 AI 的 schema）；`required`＝必填（`true`／`false`）；`default`＝沒填時用的值（字串、數字或 `true`／`false`，要合 `kind`／`choices`；SYNOX 會自己補上再交給程式；`""`＝沒有預設）。**安裝時（strict）檢查型別**：`summary`／`ask`／`help` 要是 200 字內的一行字、`required` 要是布林（`"false"` 這種字串會被當成必填）、`default` 要合格式——不合＝拒裝；已裝的舊 pack 載入時不擋。沒寫 `summary`／`ask`、或 SKILL.md 沒有 frontmatter 不擋，但安裝報告與 `synox-sdk check` 會提醒（工具頁只看得到英文名字）。synox_sdk 的 `@tool` 會把函式參數的預設值（字串、數字、布林）寫成 `default` |
| `commands[].fields[].kind` | `text`（預設）｜`int`（整數，可有千分位逗號）｜`number`（數字）｜`bool`（是／否：`yes/no`、`true/false`、`1/0`、`是/否`…）｜`path`（值一定要在使用者自己的資料夾裡，第 4 關）｜`choice`（要寫 `choices: ["Red", "Blue"]`，大小寫不拘）。對 AI 的參數 schema 一律是字串；SYNOX 在交給程式**之前**照 kind 檢查（人打字與 AI 呼叫都會），不合回一句人話（例如「次數要是整數（例如 3）」）、不執行。交給程式的值整理過：`bool` → `true`／`false`、`int`／`number` 拿掉逗號、`choice` 換成 `choices` 裡的拼法 |
| `cli.python` | `{python}` 換成什麼：絕對路徑｜`"venv"`（`<pack 資料夾>/../.venv` 的 python）｜沒寫＝看 `runtime`，再沒有＝SYNOX 自己的 Python。**一定要指到 Python 直譯器**（檔名 `python`、`python3`、`python3.12`、`pythonw`、`pypy3`…，可以有 `.exe`）、不能有 `..`；要叫別的程式請直接寫在 `cli.argv` 第一段（算 pack 外的程式、T2）。kind=mcp 寫了也照樣檢查 |
| `runtime.python`、`runtime.python_posix` | 另一種寫法（放在自己 repo 裡、用那個 repo 的 venv 的外部 pack 常用）：相對於 pack 資料夾（或絕對路徑），Windows 用 `python`、其他用 `python_posix`。`cli.python` 有寫就用它。**`"auto"`**＝安裝時自動建 venv（見下面「依賴與環境自動建置」；跟 `cli.python` 不能同時寫）。一樣要是 Python 直譯器的檔名；`..` 只收 `../.venv/Scripts/python.exe`、`../venv/bin/python` 這種「pack 旁邊的 venv」 |
| `runtime.node` | **只給 kind=cli**（kind=mcp 寫了＝pack.json 不合；mcp 的 `{node}` 一律是系統的 node）。`{node}` 換成什麼：相對於 pack 資料夾（或絕對路徑）；**`"auto"`**＝系統的 node＋安裝時照 `package-lock.json` 裝套件；沒寫＝系統的 node。用到 `{node}` 的 pack 是 T2 |
| `env`（最上層）、`cli.env` | 子程序多帶的環境變數；兩個合併，`cli.env` 優先。值可以用下面的代換。名字像密鑰的（`*_TOKEN`…）一樣會被拿掉，除非列在 `requires.env`。名字只能用英數字和 `_`；**不收**會讓直譯器先載入別的程式的名字（`manifest.env_name_problem`，不分大小寫）：`PYTHON*`（只放行 `PYTHONIOENCODING`、`PYTHONUTF8`、`PYTHONUNBUFFERED`；`PYTHONPATH` 只收 `{pack_dir}` 或 `{pack_dir}/子資料夾`）、`NODE_OPTIONS`、`NODE_PATH`（`runtime.node: auto` 由 SYNOX 自己給）、`PATH`、`PATHEXT`、`COMSPEC`、`SYSTEMROOT`、`WINDIR`、`LD_*`、`DYLD_*`、`PIP_*`、`npm_config_*`、`PERL5*`、`RUBYLIB`／`RUBYOPT`、`BASH_ENV`、`JAVA_TOOL_OPTIONS`、`DOTNET_STARTUP_HOOKS`、`COR_*`…；`mcp.env`、`auth.fields[].env` 同一條。SYNOX 開子程序時另外明寫 `PYTHONNOUSERSITE=1`（不讀使用者層的 site-packages） |
| `web.routes` | cli pack 的面板資料（`web.api`、`web.glance` 的 route）：`{"route": "command"}`；沒寫＝同名。對應的 command 要是 `READ`、沒有必填欄位 |

### 信任層級：T0／T1／T2

第 2 關只讀得懂 `.py`。SYNOX 照「掃得到多少」把 pack 分三層（`src/synox/packs/tier.py`；說明與限制見 [security.md](security.md)「信任層級」）：

- **T0** 只有宣告：connector、只登記的 mcp、外觀包（kind=theme，沒有程式；一樣要看報告、按確認才裝）。
- **T1** 原始碼：會被執行的只有第 2 關掃過的 `.py`／`.pyw`。`{python}` 要跑的 pack 內檔案**一定要是 `.py`／`.pyw`**
  （或含 `__main__.py` 的資料夾）——`./run.txt`、`./app.pyz`、沒有副檔名的 `./run` 第 2 關一律拒；
  其他檔當資料（沒有副檔名、`ast` 解析得過的也當 `.py` 掃）。T1 不等於安全：掃描是提醒不是門。
- **T2** 二進位或外部相依，只要有一項就是：
  - 資料夾裡有**掃不到內容的檔**：`.exe .dll .com .bat .cmd .ps1 .vbs .sh .so .dylib .pyd .pyc .pyo .jar .class .node .wasm .msi .scr`、
    壓縮檔 `.pyz .pyzw .zip .whl .egg`（Python 可以直接從裡面 import 或執行）、
    別的語言的原始碼（`.js .mjs .cjs .ts .tsx .jsx .rb .pl .php .lua .go .rs .java .kt .cs .psm1 .bash .zsh…`，完整清單是
    `src/synox/packs/scan.py` 的 `SOURCE_EXT`）、`node_modules/`、檔頭是 MZ+PE／ELF／Mach-O 的檔（副檔名寫什麼都一樣）、沒有副檔名但帶執行位元（zip 裡的 unix 權限）或 `#!` 開頭、
    `__pycache__` 裡對不到同一層 `.py` 的編譯檔。→ **`capabilities` 一定要有 `exec`**，不然拒裝。
  - `cli.argv`／`mcp.argv` 指到 **pack 外的程式**：`argv[0]` 不是 `{python}`／`./…`（例如 `{node}`、`npx`、`git`、`C:\…\x.exe`），
    後面一段是直譯器（`node`、`npx`、`deno`、`bun`、`ruby`、`perl`、`php`、`python3`、`cmd`、`bash`…）、看起來是檔案路徑
    （`C:/…`、`/usr/bin/x`、`..`；`/c`、`/k` 這種 Windows 旗標不算）、直譯器要跑的程式在 pack 外（`{data_dir}/x.py`、`C:/x.py`），
    或 `{python} -m 模組` 而模組不在 pack 裡。不擋，報告記解析後的路徑（只查 PATH，不執行）、標「未鎖定執行環境」。
  - `{python}` 解析到 **pack 外的直譯器**：`cli.python` 是絕對路徑或 `"venv"`（`<pack>/../.venv`）、`runtime.python` 指到 pack 外。
    SYNOX 自己的 Python、`runtime.python: "auto"` 建的 venv、pack 資料夾裡的不算。報告與鎖記解析後的路徑。
  - argv 讓直譯器**直接執行一段程式碼**：`{python} -c`／`-i`／`-`／沒指定程式（讀 stdin）、`powershell -Command`／`-EncodedCommand`／
    不是旗標的字、`cmd /c`／`/k`、`node -e`／`-p`／`-r`、`deno eval`、`bash -c`、`ruby -e`、`perl -e`、`php -r`、`osascript -e`，
    或要跑哪支程式由欄位決定（`["{python}", "{script}"]`）。旗標寫在 `commands[].argv` 裡也算。→ **一定要宣告 `exec`**，不然拒裝。
  - `runtime.python`／`runtime.node` = `"auto"`（會裝 `requires.pip`／`package-lock.json` 的套件）。

T2 的安裝報告有紅字一段（會執行什麼、會裝哪些套件、外部程式解析到哪），**`pack.json` 一定要寫 `publisher`**，安裝者要明確輸入它：
網頁勾選「我信任這個發行者」並輸入名字、終端機 `python -m synox install <檔> --yes --trust-publisher "<publisher>"`。
寫進 `packs.lock`：`tier`、`t2`（`opaque`：路徑／大小／sha256／原因、`external`、`packages`、`runs`）、`trusted_publisher`、`trusted_at`。
升級時 publisher 變了、新增 `exec`、可執行的東西變多、或 T1 → T2：紅字、要重新輸入；其他沿用。
伺服器版的 T2 pack 一定要真的沙盒（不管 trust），沒有＝只對擁有者可見。

打包時別把 `__pycache__` 放進 zip（`synox-sdk zip` 本來就不放；放了 SYNOX 也不解出來）。packs.lock 的雜湊涵蓋 pack 資料夾裡的每一個檔。

### pack 的 secret（`auth.fields`）

pack 要使用者的 API key、token、憑證檔時，寫在 `auth.fields`，**SYNOX 收、SYNOX 存**，pack 自己不用寫設定指令：

```json
"auth": {"type": "token",
         "fields": [{"name": "api_key", "label": "Todoist API token", "secret": true, "env": "TODOIST_API_KEY",
                     "help": "Todoist 設定 → 整合 → 開發者"}]}
```

| 欄位 | 說明 |
|---|---|
| `name` | 小寫英數字、`_`。保管箱裡的鍵是 `packs/<pack>/<name>` |
| `label`（或 `ask`）、`help` | 表單上給人看的字 |
| `secret` | `true`＝密碼框、**永遠不回傳值**（網頁只看到「有填」與最後 4 碼），第 4 關會擋 AI 把它當參數送出。`false`（預設）的值會回給表單 |
| `env` | kind=cli：這個值放進子程序的這個環境變數（也自動列進 `keep_env`）。**絕不放進 argv**。沒寫 env 的欄位 cli 拿不到 |
| `kind` | `text`（預設，不能換行）｜`file`（上傳一個文字檔，例如 service account JSON；最多 32000 字）。`auth.type: "file"` 時預設 `file` |
| `required` | 預設 `true`。必填的沒填＝工具頁顯示「要先設定」，cli 指令回「到網頁工具頁按『連接』」、不執行 |

- 只做 `auth.type` 是 `token`／`file`（`oauth` 這一版不做）。
- 怎麼填：Web UI 工具頁那個 pack 的「🔌 連接」（留空＝沿用原值）；或在電腦上 `python -m synox connect <pack>`（同一份）。
  **Telegram 不收**（聊天紀錄留在 Telegram 的伺服器上）。個人版只有擁有者能設；伺服器版每個人設自己的（`vault.for_user`）。
- 怎麼拿：kind=cli 從環境變數讀；kind=python 用 `pack.secret("api_key", user)`（伺服器版一定要給 user）。
- 哪些 pack 算「SYNOX 收」：kind=cli 一律；kind=python 要原始碼有呼叫 `pack.secret(...)`。`"auth": {"managed": "pack"}`＝pack 自己管
  （例如工具庫 todoist 的 `/todoist_token`），`"managed": "synox"`＝一定 SYNOX 收。工具庫的 notion／todoist／google-calendar／apple-reminders
  （以前是內建 connector）都還是自己的指令，不受影響。

### kind=cli 的代換

`cli.argv`、每個 command 的 `argv`、`env`（最上層與 `cli.env`）、`cli.cwd` 裡的這幾個字，**每一次呼叫**照下令的人換掉：

| 寫法 | 換成 |
|---|---|
| `{python}` | 上面 `cli.python`／`runtime` 決定的直譯器（`auto`＝`data/envs/<pack>/venv` 的 python；規則在 `envs.python_target`，第 2 關用同一份判斷它在不在 pack 外） |
| `{node}` | `runtime.node` 決定的 node（`auto` 或沒寫＝系統的 node） |
| `{pack_dir}` | pack 資料夾的絕對路徑 |
| `{data_dir}` | SYNOX 的 `data/` |
| `{user_data_dir}` | 伺服器版 `data/users/<tg_id>`（第一次用時建立）；個人版 `data/` |
| `{tg_id}` | 下令的人的 Telegram id（排程、網頁也是那個人） |
| `{prefs_file}` | 這個工具在 `agent.prefs` 宣告的習慣的現值：一份暫存 JSON `{"v": 1, "prefs": {鍵: 值}}`（每次呼叫一個新資料夾 `data/prefs/<pack>/<亂數>/prefs.json`，沙盒只准讀那一個資料夾，指令結束連資料夾刪；只能讀，不要寫回去）。只有擁有者自己的對話帶 soul.md 的值，其他人＝預設值。常見寫法 `"--prefs={prefs_file}"`（[ADR 0031](adr/0031-soul-habits-and-prefs.md)） |

欄位不能取這幾個名字。使用者給的值只換一次（值裡寫 `{data_dir}` 不會被換）。
**`{python} -m 模組` 時 `cli.cwd`（`mcp.cwd`）一定要在 pack 資料夾裡**（`.`、`./子資料夾`、`{pack_dir}…`）：
`python -m` 會先從 cwd 找模組，cwd 是 `{user_data_dir}` 時，使用者資料夾裡同名的 `.py` 會先被載入（沒鎖、沒掃過）。
資料要放使用者資料夾就用環境變數告訴程式（例如 `"env": {"MYTOOL_HOME": "{user_data_dir}/mytool"}`），或改成 `{python} ./tool.py`（腳本模式不受 cwd 影響）。
子程序另外一定拿到這幾個環境變數（[synox_sdk](sdk.md) 的 `context()`／`secret()` 讀它們；蓋過 pack 自己寫的同名變數）：
`SYNOX_USER_DATA_DIR`（＝`{user_data_dir}`）、`SYNOX_TG_ID`、`SYNOX_MODE`（`personal`｜`server`）、`SYNOX_PACK_DIR`、`SYNOX_PACK_NAME`、
`SYNOX_SECRET_ENV`（`auth.fields` 的「欄位名=環境變數名」，逗號分隔；只有名字，值照舊只在那個環境變數裡）。
沒填的選填欄位：`--k={v}` 那一段拿掉；單獨一段的 `{v}` 連同前面緊鄰的字面 `--旗標` 一起拿掉。
樣板規則（第 2 關）：只能是字面字、單獨一段的 `{欄位}`、或 `--k={欄位}`；`["--k", "{v}"]` 這種分兩段的會被拒（要寫成 `--k={v}`）。

### 依賴與環境自動建置（`runtime.python`／`runtime.node` = `"auto"`，只給 kind=cli）

```json
"runtime": {"python": "auto", "python_posix": "auto"},
"requires": {"pip": ["requests==2.32.3", "idna==3.7"]}
```

- **Python**：安裝時在 `data/envs/<pack>/venv` 跑 `python -m venv`，再
  `pip install --no-deps --only-binary=:all: -r requirements.txt`。`requires.pip` 每一項都要是 `名字==版本`
  （`>=`、`~=`、萬用字元、extras、環境標記、網址、`-r`／`--index-url` 之類都算 pack.json 不合）；`--no-deps` 所以相依的套件也要自己列。
  只裝現成的 wheel（不在這台電腦上跑套件的 setup.py）。
  **雜湊（建議）**：每一項後面可以加 pip 的 `--hash=sha256:<64 個 16 進位字>`（一個或幾個，例如每個平台的 wheel 各一個）：
  `"requests==2.32.3 --hash=sha256:…"`。有寫就 `pip install --require-hashes`，下載到的檔對不上就不裝；要嘛每一項都寫、要嘛都不寫
  （混著寫＝pack.json 不合）。沒寫雜湊的，T2 安裝報告會紅字寫「版本釘選不等於來源可信」。
  **來源固定 PyPI**：pip 一律 `--isolated --index-url https://pypi.org/simple`（不讀 pip.conf、`PIP_INDEX_URL`、`PIP_EXTRA_INDEX_URL`），
  pack 不能指定 index；建環境的子程序只拿到乾淨的環境變數（`envs.BUILD_ENV_KEEP`：PATH、TEMP、使用者資料夾、代理設定…，
  `PIP_*`、`npm_config_*`、`PYTHONPATH` 一律不繼承），再加 `PIP_CONFIG_FILE=os.devnull`：pip 連全機（`C:\ProgramData\pip\pip.ini`）
  與 venv 裡的設定檔都不讀（`--isolated` 只跳過使用者的那一份）。
- **Node**：pack 裡要有 `package.json`＋`package-lock.json`；複製到 `data/envs/<pack>/` 後 `npm ci --ignore-scripts`
  （套件的安裝腳本一律不跑），裝進 `data/envs/<pack>/node_modules`；子程序拿到 `NODE_PATH` 指到那裡。系統沒有 node＝doctor 說缺、pack 不載入。
  **只收官方 registry**：`package-lock.json` 每個 `resolved` 都要是 `https://registry.npmjs.org/…`，其他來源（`http://`、`file:`、
  `git+…`、別的 registry）＝拒裝；`npm ci` 固定 `--registry=https://registry.npmjs.org/`。
- pack 資料夾本身不寫任何東西（`packs.lock` 的雜湊才對得上）。
- **安裝流程**：第 2 關之後、按確認之前，報告多一段「🧱 要建環境：Python venv、裝 N 個套件：名稱 版本…」；按確認、pack 裝好之後才建
  （經 JobRunner，整個最多 10 分鐘，log 在 `data/job_logs/`）。建失敗＝pack 照樣裝好，狀態 `missing`、doctor 標「環境沒建好」並說原因
  （沒網路會直接說「連不上網路」）。重建：`python -m synox packs env rebuild <name>`。`requires.pip` 或 `package-lock.json` 改了也要重建（doctor 會說對不上）；
  經「升級」裝進來的新版會自動建／重建（見上面「升級」）。
- 建置的實作在 `src/synox/packs/envs.py`（`Builder.plan(m)`／`build(m, jobs, on_done)`；`set_factory` 可換實作）。

### 容器（`runtime.container`，kind=cli 與 kind=mcp stdio；建議提供）

作者「建議提供」：有了它，擁有者安裝時可以選「用容器跑」，伺服器版的第三方／T2 pack 選了容器、伺服器又有 podman／docker，
就能開給成員（沒提供或選不用容器，照舊只給擁有者）。做法與每個旗標防什麼：`docs/lab/discussions/2026-11-10-isolation-howto.md`。

```json
"runtime": {"container": {
  "image": "ghcr.io/作者/工具@sha256:<64 個 16 進位字>",
  "network": false,
  "resources": {"mem_mb": 512, "cpus": 1, "pids": 64},
  "mounts": {"pack": "/pack", "user_data": "/data/user", "shared_data": "/data/shared"},
  "env_passthrough": ["WEATHER_API_KEY"],
  "user": "nonroot",
  "python": "python3"
}}
```

| 欄位 | 規則（第 1 關，`packs/container.py`；不合＝拒裝） |
|---|---|
| `image` | `image`／`dockerfile` 至少一個。**一定要帶 `@sha256:` digest**（只寫 `:latest`、`:1.0` 的不收：tag 會被換成別的內容）；registry 主機一定要寫、要在白名單（`docker.io`、`ghcr.io`、`quay.io`）；不收網址、`localhost`、IP、指定埠 |
| `dockerfile`＋`base` | pack 資料夾裡的相對路徑（檔名 `Dockerfile`／`Containerfile`／`x.Dockerfile`，不能有 `..`）；`base` 是 Dockerfile 的 `FROM`，一樣要帶 digest。Dockerfile 本身在 packs.lock 的雜湊裡。**第 2 關**掃 Dockerfile：一定剛好一個 `FROM`、跟 `base` 一字不差；`ADD <網址>`、`ADD --from`、`RUN --network`／`--security`、`COPY --from=<沒有 digest 的映像>`、`ONBUILD` 拒裝；`RUN` 裡的 `curl`／`wget`／`pip install`… 列進報告（提醒不是門）。**SYNOX 這一版不會替你 build**（S3）：營運者自己 build 成 `localhost/synox-<pack>:<Dockerfile sha256 前 12 字>` |
| `entry` | 只有 `stdio`（容器的 stdin／stdout 就是 cli／MCP 的管線；SYNOX 不開埠） |
| `network` | `true`／`false`，沒寫＝`false`（`--network none`）。**要跟 `capabilities` 的 `network` 一致**（一邊有一邊沒有＝拒）；`"host"` 這類字一律拒 |
| `resources` | `mem_mb`（16–65536）、`cpus`（0.1–64）、`pids`（1–4096）；執行時跟 `policy.sandbox` 取**小的**（pack 只能把上限調低） |
| `mounts` | 只能改 **容器裡** 的路徑（`pack`、`user_data`、`shared_data` 三個鍵）。不能指定本機路徑、不能 `..`、不能 `/`、不能在 `/proc`、`/sys`、`/dev`、`/etc`、`/usr`、`/run`、`/tmp`… 底下、不能碰 `*.sock`、彼此不能重疊。本機要掛什麼由 SYNOX 照 `data` 宣告算：pack 資料夾（唯讀）＋那個人的 `<user_data_dir>/<pack>`（或共用的 `data/packs/<pack>`）可寫，其他什麼都不掛 |
| `env_passthrough` | 選填：只放行這幾個密鑰名進容器（一定要是 `requires.env`／`auth.fields[].env` 列過的）；沒寫＝那些都放行。值不進命令列（`--env 名字`，值由 podman／docker 從 SYNOX 的環境拿） |
| `user` | `nonroot`（預設：podman `--userns=keep-id`＝SYNOX 帳號的 uid；docker `--user <SYNOX 的 uid:gid>`，Windows 上 `65534:65534`）或 `"uid:gid"`（都不能是 0）。`root` 一律拒 |
| `python`、`node` | `{python}`／`{node}` 在容器裡換成什麼（預設 `python3`／`node`；指令名或 `/` 開頭的路徑） |
| 其他欄位 | **一律拒**：`privileged`、`cap_add`、`devices`、`volumes`、`security_opt`、`network_mode`、`pid`、`ipc`、`args`、`ports`… 這些都是把牆打掉的開關 |

**在容器裡跑時的代換**：`{pack_dir}`→`/pack`、`{user_data_dir}`→`/data/user`、`{data_dir}`→`/data/shared`、`{python}`→`python3`
（照 `mounts`／`python` 改），`./tool.py`→`/pack/tool.py`；`SYNOX_USER_DATA_DIR`、`SYNOX_PACK_DIR` 也是容器裡的路徑。所以 argv 不用寫兩份。
可寫的只有 `{user_data_dir}/<pack 名字>/`（data=user）或 `{data_dir}/packs/<pack 名字>/`（data=shared），`/tmp` 是關門就清空的暫存。
容器裡的根檔案系統唯讀、沒有 Linux 特權、不能提權、程序數與記憶體有上限；`HOME=/tmp`。
**信任層級不變**（容器講的是「在哪跑」，層級講的是「掃得到多少」）；映像的內容 SYNOX 不看（跟 pip／npm 套件一樣）。
建議 SDK 產生的 pack 附一份 Dockerfile（`FROM docker.io/library/python@sha256:…`、`COPY . /pack`、非 root 使用者）。

經 AI 呼叫的一般 command 會**同步**跑完，印出來的結果（攤平成文字）交回 AI 當工具結果（包在每輪的分隔符裡），由 AI 轉述給人；
人自己打的指令照舊在背景跑、結果直接回給人。`background: true` 的 command 兩條路都一樣：先回「開始了」，做完直接通知人（AI 只知道「開始了」）。

## 三種 kind

### `python`

`pack.py` 有 `install(app, pack)`。群組已經由 loader 照 pack.json 定義好，你只掛葉節點：

```python
from isdtelekit.core.registry import DANGER, WRITE, Field
from synox.packs import kit

def install(app, pack):
    def add(api, chat_id, user, values):
        n = pack.store.update(lambda d: (d.setdefault("items", []).append(values["text"]), len(d["items"]))[1],
                              {"items": []})
        api.send_message(chat_id, f"記下了（第 {n} 筆）")

    kit.command(pack.group, "add", add, "記一筆", default=True, effect=WRITE,
                fields=[Field("text", "要記的內容", required=True)])
```

- `pack.group`：SDK 的 `Group`，`.leaf(...)` 或 `kit.command(...)` 都可以；要問答／驗證碼的用 `app.forms.leaf`（SDK Forms）。
- `pack.store`：`load(default)`、`save(data)`、`update(fn, default)`（讀改寫整段持鎖）；`key=` 可以分好幾份。
- **每個人自己的資料用 `pack.store.of(user)`**（同樣的 `load`／`save`／`update`）：個人版回共用的那一份；伺服器版（`mode: server`）回這個人自己的
  `data/users/<id>/` 那一份（vault 的金鑰由主金鑰＋id 用 HKDF 衍生）。直接用 `pack.store` 是整個 pack 共用的資料（例如設定）。
- **每個人自己的檔案用 `pack.path_of(user, "x.txt")`**：伺服器版 `data/users/<id>/<name>/files/x.txt`；個人版 `data/<name>/files/x.txt`。
  資料夾會先建好；不准絕對路徑、不准用 `..` 跑出那個資料夾（丟 `PackPathError`）；伺服器版一定要給 user。
- `pack.path("x.txt")`：`data/packs/<name>/x.txt`，**全部人共用**的檔案（`data: shared`／設定）。伺服器版 `data: user` 的 pack 呼叫會丟
  `PackPathError`（會跨戶），要改用 `path_of`；個人版照舊可以用（相容）。同樣擋 `..` 逃逸。
- `effect`：`READ`（預設）／`WRITE`／`DANGER`。**DANGER 的指令 AI 一律要送確認卡**；`/help` 標 ⚠️。
- `ai=False`：不給 AI 當工具（例如放寬安全的開關）。
- 不要 import 別的 pack；共用的東西放 `synox`。

`kit.command` 照位置填：`/money 120 午餐 跟同事` → amount、category、memo（最後一個欄位吃剩下的字）；
也收 `key=value`（AI 走這條）。`positional=2` 表示只有前兩個欄位能照位置填，其餘要寫 `key=`。

#### 多檔工具（`"python": {"module": "pack", "package": true}`）

程式多到一個 `pack.py` 放不下時，pack.json 寫 `"package": true`，把其餘的模組放在工具資料夾的子資料夾裡，
`pack.py` 用**相對 import** 取用（ADR 0027）：

```
packs/demo/
  pack.json        {"kind": "python", "python": {"module": "pack", "package": true}, ...}
  pack.py          from .engine import db     /  from .bridge.table import Cmd
  engine/__init__.py
  engine/db.py     from . import util         /  from ..bridge import table
  engine/util.py
  bridge/table.py  （沒有 __init__.py 的資料夾也可以 import，當作空的套件）
```

- `pack.py` 以套件 `synox_pack_<名字>`（名字的 `-` 換成 `_`）載入，子模組是 `synox_pack_<名字>.engine.db`。
  **只有相對 import 找得到自己的模組**：`import engine` 這種絕對 import 找不到（工具資料夾不會加進 `sys.path`）。
- 子模組跟 `pack.py` 一樣**一律從 `.py` 原始碼編譯**：不讀 `__pycache__`、不收 `.pyc`／`.pyw`／`.pyd`／`.so`；
  模組名字的大小寫要跟檔名一樣；路徑（含符號連結）跑出工具資料夾＝`ImportError`。
- 有 `packs.lock` 時，每個子模組**在編譯前**對鎖裡的 sha256：被改過、或核准之後才加的檔＝`ImportError`
  （載入時第 3 關已經整個資料夾對過一次；這是「對完到真的 import 之間被換掉」也擋得到）。函式裡才 import 的也一樣。
- `pack.py` 不能再被當子模組 import 一次（`from . import pack` 會被拒）。
- 重新載入、移除、安裝失敗時，`sys.modules` 裡 `synox_pack_<名字>` 開頭的模組全部清掉。
- 第 2 關照舊掃資料夾裡**每一個** `.py`；相對 import 自己的模組不算 exec、不用多宣告能力；
  **絕對 import 另一個工具的模組（`synox_pack_別人`）一律拒裝**，宣告什麼都沒用。
- 沒寫 `package`（或 `false`）＝單檔工具，行為跟以前完全一樣。`package` 不是 `true`／`false`＝拒裝；
  只有 `kind=python` 可以寫。

### `cli`

包一支「會印 JSON 的命令列程式」，不用寫 Python：

```json
{
  "name": "diary", "title": "📔 日記", "summary": "寫一篇、看今天", "version": "0.1.0", "kind": "cli",
  "cli": {
    "argv": ["{python}", "./diary_cli.py"],
    "cwd": ".",
    "json_flag": "--json",
    "timeout": 60,
    "commands": [
      {"name": "today", "argv": ["today"], "summary": "看今天", "default": true},
      {"name": "add", "argv": ["add", "{text}"], "summary": "寫一篇", "effect": "write",
       "fields": [{"name": "text", "ask": "寫什麼", "required": true}]}
    ]
  },
  "skill": "SKILL.md"
}
```

- `{python}` 等代換見上面「kind=cli 的代換」；`./` 開頭的換成 pack 資料夾裡的路徑。
- 每個 command 的填法跟內建的 python pack 一樣：**照位置填、`key=value` 補、選填的不追問**。
  例如記帳 pack 的 `/mybook 120 午餐` 直接存。`commands[].positional`＝前幾個欄位能照位置填（沒寫＝必填的個數；最後一個位置欄位吃掉剩下的字）；
  有驗證碼欄位（`fresh_code`）的 command 才走 SDK Forms（碼永遠最後問）。值以 `-` 開頭一律拒絕；loader 自己組 argv，
  因為開頭、env、cwd 要照「這一次是誰」代換。
- `commands[].stdin`：`"{answers}"` 這種樣板——那個欄位的內容走 **stdin** 給程式、不進 argv（長文字、日記正文；不會出現在
  程序清單與 log 的 argv 那一行）。程式那端從 stdin 讀。
- 程式要做的事：子指令＋`--json`，最後一行印一個 JSON 物件，結束碼 0＝成功。**回 `{"message": "…"}` 或 `{"text": "…"}` 最好**，
  會原樣給使用者；其他結構由 SYNOX 攤平（`synox/packs/render.py`：dict 一行一個 key、list 一行一項、最多 25 行）。
- `commands[].files: true`：這個指令可以**回傳檔案與圖片**（[ADR 0074](adr/0074-tool-return-files.md)）。SYNOX 每一次給一個專用的輸出資料夾
  （環境變數 `SYNOX_OUT_DIR`；沒宣告的指令一律是空字串），程式把檔寫在那裡、結果信封最上層寫 `"files": ["chart.png", {"name": "r.pdf", "caption": "…"}]`。
  只收那個資料夾正下方、白名單類型（圖、PDF、文字、Office）、內容對得上副檔名的檔；一次 10 個、每個 10 MB、合計 25 MB；
  只送給叫的人、只在私訊；檔案不交給 AI；用完整個資料夾刪掉。連接的本機服務與裝進來的工具都可以用；容器裡跑的這一版不給。
  細節與 SDK 的 `out_file()` 見 [sdk.md](sdk.md)「回傳檔案與圖片」；程式在 `packs/outfiles.py`。

### 連接的本機服務（`python -m synox link`；[ADR 0039](adr/0039-local-project-link.md)、[ADR 0067](adr/0067-local-service-bridge.md) 提案）

這台電腦上**已經有**的命令列程式（自己的專案、別的工具），不打包、不複製，原地接進 SYNOX：服務的資料夾裡放一個**宣告資料夾**
（就是一個 kind=cli 的工具資料夾），`python -m synox link <服務的資料夾>` 在這台電腦上看報告、確認。SYNOX 只鎖宣告資料夾；
服務本體（宣告資料夾外面的程式與資料）不鎖、不掃、不搬，報告照實寫。**不需要任何 SYNOX 的套件**：服務只要會印 JSON（見上面 `cli`）。

宣告資料夾放哪（`link` 照這個順序找，前面的找到了就不看後面的；不往更深找）：

```
<服務>/pack.json                 給的就是宣告資料夾
<服務>/skills/<名字>/pack.json   synox-agent 結構：一個 Agent Skill 資料夾（SKILL.md）多一個 pack.json；可以好幾個
<服務>/synox-agent/pack.json
<服務>/synox-pack/pack.json      舊版面，相容用
```

一個最小的例子（假的服務 `todo-cli`；宣告放在 `<服務>/skills/todo/`，服務自己的環境在 `<服務>/.venv`）：

```json
{
  "name": "todo", "title": "待辦（本機）", "summary": "看清單、加一項、清掉做完的", "version": "0.1.0",
  "kind": "cli", "publisher": "example-dev", "access": "owner", "surfaces": ["dm"], "data": "none",
  "capabilities": ["subprocess"], "skill": "SKILL.md",
  "cli": {
    "python": "C:/path/to/todo-cli/.venv/Scripts/python.exe",
    "argv": ["{python}", "./run.py"], "cwd": ".", "json_flag": "--json", "timeout": 60,
    "commands": [
      {"name": "list",  "argv": ["list"], "effect": "READ", "summary": "看清單", "default": true},
      {"name": "add",   "argv": ["add", "--text={text}"], "effect": "WRITE", "summary": "加一項",
       "fields": [{"name": "text", "ask": "要加什麼", "required": true}]},
      {"name": "purge", "argv": ["purge"], "effect": "DANGER", "confirm": true, "summary": "清掉做完的"}
    ]
  }
}
```

`run.py` 是一支很短的啟動檔（在鎖裡）：把服務的根目錄放進模組搜尋路徑、呼叫服務的入口；服務自己的結束碼、參數方言也在這裡轉成
SYNOX 的契約（結束碼 0＋最後一行 JSON）。服務能把自己裝進自己的環境的話，更好的寫法是 `"argv": ["{python}", "-m", "todo_cli"]`，
宣告資料夾裡就沒有任何程式（`cli.python` 寫服務環境的絕對路徑；這個檔在你自己的資料夾裡，不進任何 repo）。

**連接的服務比裝進來的工具多守的規則**（第 1 關就查，載入時再查）：

| 規則 | 為什麼 |
|---|---|
| 只收 `kind: "cli"`（本機 HTTP 之後才有） | python 工具在 SYNOX 程序裡跑，不能原地接 |
| `access` 只能 `owner`、`surfaces` 只能 `["dm"]` | 用擁有者的帳號、在擁有者的電腦上跑；不給成員、不進頻道 |
| 一定要寫 `publisher`，**連接與每次重新核准都要一字不差輸入** | 服務本體沒掃、沒鎖，要人明確說「我信這個」 |
| 不准 `runtime.*: "auto"`、`runtime.container`、`web.app` | SYNOX 不替它建環境、裝套件；不給手機入口 |
| `cli.timeout`／`commands[].timeout` 最多 600 秒 | 跑得久的寫入指令宣告成**長工作**（下面）；要活過 SYNOX 重開的做成服務自己的背景工作＋一個查狀態的 `READ` 指令 |
| 長工作（`events: true`）只能放在 `WRITE`／`DANGER` 指令；有長工作的服務不能有叫 `jobs`／`cancel_job` 的指令 | 長工作會占著那個服務的寫入；那兩個名字留給看狀態與取消 |
| 有 `DANGER` 指令的服務要先設定手機驗證器才能連接 | 設計稿第 9 節 Q6 的建議（較嚴的那一邊） |
| `DANGER` 指令預設不能排程；要排程得在 `callers` 明寫 `"schedule"` | 危險動作不自己跑 |

**寫入權**（每個連接的服務一個開關，存在 `data/packs.lock` 那一筆，不在宣告裡）：**連接之後是關的**——只有 `READ` 指令能用，
`WRITE`／`DANGER` 在 `policy.decide` 被擋（人打了回固定的一句、AI 的工具清單沒有、排程不跑）。要開：在這台電腦上
`python -m synox links writer <名字> on`，或網頁「設定 → 功能與安裝 → 🔗 接本機服務」的「打開寫入權」（設定了手機驗證器就要輸入 6 位數）。
每次重新核准之後退回關。

**改了之後**：宣告資料夾任何一個檔（`SKILL.md` 改一個字也算）、或核准時記下的「要跑的程式」（解析後的 `{python}`、外部程式、
資料夾的真實路徑）變了＝`changed`：不載入、已經載入的下一次呼叫不執行、通知你一次。看改了什麼：`python -m synox links show <名字>`；
重新核准：`python -m synox links reapprove <名字>`（只在這台電腦；網頁那一塊的「看改了什麼」「重新核准」是同一件事）。

**長工作**（[ADR 0067](adr/0067-local-service-bridge.md)「長工作」；影片筆記、大檔下載這種要跑幾十分鐘的）：在一個寫入類指令多寫

```json
{"name": "note", "argv": ["note", "--url={url}"], "effect": "WRITE", "summary": "做影片筆記",
 "events": true, "idle_timeout": 600, "max_runtime": 21600, "cancel": "file", "grace": 15,
 "fields": [{"name": "url", "ask": "影片網址", "required": true}]}
```

| 欄位 | 意思 |
|---|---|
| `events: true` | 這個指令會邊跑邊在 stdout 印**進度事件**＝長工作。沒寫的指令完全照舊（最多 600 秒、一行事件都不看） |
| `idle_timeout`（選填） | 多久沒有新進度就停，秒；沒寫＝600，**最多 600**（寫更大的當 600） |
| `max_runtime`（選填） | 最長跑多久，秒；沒寫＝21600（6 小時），**最多 21600**（寫更大的當 21600）；程式印什麼都延不了（6 小時是擁有者 2026-12-29 決定的全 SYNOX 上限，原本 4 小時） |
| `cancel: "file"`（選填） | 這個程式會看**取消檔**：要停時 SYNOX 建立環境變數 `SYNOX_CANCEL_FILE` 指的那個檔，程式看到就該收尾、結束。只收 `"file"`（不拿 stdin 當取消的管道） |
| `grace`（選填，要配 `cancel: "file"`） | 建了取消檔之後等幾秒讓它收尾，秒；沒寫＝10，**最多 60**；到了還在跑就整棵收掉 |

**進度事件**（事件行的格式；SDK 的小幫手與之後的工具都照這一份）：結果之前，一行一個 JSON（NDJSON、UTF-8、`\n` 結尾），
**有 `"synox"` 這個鍵的行就是事件行**。欄位照 MCP 的 `notifications/progress`：

| 種類 | 欄位 | 意思 |
|---|---|---|
| `{"synox": "progress", …}` | `progress`（數字，必填，要比上一次大才算有進度）、`total`（數字，選填）、`message`（文字，選填） | 有進度：閒置計時歸零 |
| `{"synox": "heartbeat"}` | 無 | 還活著：閒置計時歸零 |
| 其他 `"synox"` 種類 | — | 這一版不認得：忽略（不算進度、也不是結果） |

不認得的欄位一律忽略（自己的欄位用 `x_` 開頭）；MCP 的 JSON-RPC 寫法也收：

```
{"synox": "progress", "progress": 3, "total": 10, "message": "轉第 3 段"}
{"synox": "heartbeat"}
{"ok": true, "message": "筆記好了", "path": "notes/2026-01-01.md"}      ← 最後一行照舊是結果
```

`{"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 3, "total": 10}}`（JSON-RPC 通知＝有 `method`、沒有 `id`，也算事件行）。

**結果＝最後一個不是事件行的 JSON 行**（結果信封本身不要有 `"synox"` 鍵）；被停掉的工作最後一行常是進度，不會被當成結果。
一行最多 4096 字元（更長的不算事件），一次讀到的事件最多算 50 個；`message` 截到 200 字、拿掉控制字元，只給人看、不給 AI。
**只有宣告了 `events: true` 的指令才解析事件行**；沒宣告的程式印再多東西也不會延長任何時間。
**完全沒改過的舊程式**（不會印進度事件）：指令照樣宣告 `"events": true`，再在這台電腦打開那個服務的「有在印東西就算活著」
（`python -m synox links output-alive <名字> on`，或網頁「🔗 接本機服務」那一列的按鈕；預設關、跟寫入權一樣要在這台電腦、要解鎖、重新核准後退回關）。
開了，它印出任何東西都讓閒置計時重來；硬上限照舊延不了。**這是暫定的做法**（擁有者 2026-12-29 決定，之後再檢討；ADR 0067 L9–L11）。

跑起來的樣子：聊天先回「⏳ 開始了（長工作 #3）」，做完把結果送回同一個對話（跟一般指令一樣的顯示與失敗說明）；
`/<群組>_jobs` 看進度、`/<群組>_cancel_job <編號>` 取消（要寫入權開著；這兩個不給 AI）。
同一個服務一次一個長工作，它在跑時同一個服務的其他寫入直接回「正在做長工作」（不排隊）；`READ` 不受影響。
停的時候一律連同它開的子程序整棵收掉：取消＝先建取消檔、等 `grace`（有宣告 `cancel: "file"` 才等）；閒置到、硬上限到、
SYNOX 關掉＝不等。**SYNOX 關掉或重開時一起停，不會接著跑**（要做請重新叫）。
`stdin` 照舊：沒宣告 `stdin` 的指令接 DEVNULL。逾時（`cli.timeout`、`commands[].timeout`）在任何工具上都不會超過 21600 秒（SYNOX 的天花板，寫更大的當 21600）。只有連接的本機服務有長工作；裝進來的工具寫了 `events` 也照一般指令跑。
程式在 `packs/link_jobs.py`（計時、收程序）與 `packs/cli_events.py`（事件格式）。

**輸出不留紀錄**（[ADR 0067](adr/0067-local-service-bridge.md)「不留紀錄的指令」；會把私人內容整篇印出來的指令，例如讀一篇日記全文）：
在那個指令多寫 `"log": false`

```json
{"name": "show", "argv": ["show", "--day={day}"], "effect": "READ", "summary": "讀一天", "log": false,
 "fields": [{"name": "day", "ask": "哪一天", "required": true}]}
```

| | 沒寫或 `"log": true`（預設） | `"log": false` |
|---|---|---|
| `data/job_logs` | 輸出整份留 30 天 | 只留一個小檔：哪個指令、何時開始與結束、狀態、結束碼、輸出幾個位元組（沒有內容） |
| 跑的時候輸出放哪 | `data/job_logs/<日期>/…` | `data/job_quiet/<亂數>.out`（備份不收），SYNOX 讀完結果就刪 |
| 「沒有回 JSON」的錯誤 | 附輸出的最後 300 字 | 只說有幾個位元組 |
| 給人看的回覆、給 AI 的結果 | 照常 | 照常（那是當次對話用的） |

成功、失敗、逾時、背景、長工作（含取消）都一樣。刪不掉的（例如它開的孫程序還開著那個檔）下一次載入這個服務時清。
注意：**參數（argv）照舊會出現在 SYNOX 主程式 log 的「started」那一行**——不想留下來的內容請走 `stdin`（`commands[].stdin`），不要放參數；
工具自己的失敗信封（`reason`／`message`）照舊顯示，不要把私人內容寫進去；對話紀錄照舊有回覆的內容。
**只有連接的本機服務有這個**；裝進來的工具寫了 `"log": false` 也照舊留紀錄。程式在 `packs/quiet_jobs.py`。

**私人輸出**（[ADR 0078](adr/0078-private-browsing-mode.md)「隱私瀏覽模式」；任何命令列工具都可以寫，不限連接的服務）：
指令寫 `"private": true`＝結果直接給本人、不交給 AI，**只在隱私瀏覽模式下才會被執行**（擁有者在這台電腦的網頁或終端機打 `/private on`）。

```json
{"name": "show", "argv": ["show", "--date={date}"], "effect": "READ", "private": true, "log": false, "summary": "看某天",
 "fields": [{"name": "date", "ask": "哪一天", "required": true}]}
```

- 隱私瀏覽以外叫（人打、AI、排程、外部入口、手機入口）：SYNOX 回「先開隱私瀏覽」、不執行；AI 在隱私瀏覽以外看不到這個指令。
- 隱私瀏覽裡：輸出不進 `data/job_logs`（同 `"log": false` 的做法，裝進來的工具也一樣）、給人看的字只放在記憶體、AI 只拿到一行「已經直接給使用者看了」
  （信封的 `ai`／`data` 也不給）；失敗的原因只給人看、隔離清單只記類別碼；子程序拿到 `SYNOX_CALLER_PRIVATE=1`（`synox_sdk.caller().private`）。
- 第 1 關只收得緊的組合：`effect` 只能 `READ`；不能跟 `confirm`、`background`、長工作（`events`…）、`card`、`files` 一起；
  `callers` 只能 `human`、`ai`；不能被 `web.api`、`web.glance.actions`、`cards.actions`、`schedule`、`on`、`health.check` 指到。
- 這一版只有 kind=cli。說明：[privacy-mode.md](privacy-mode.md)。程式在 `packs/private_out.py`。

**是不是這台電腦送來的**：工具可以看 `synox_sdk.caller().local`（環境變數 `SYNOX_CALLER_LOCAL`＝`1`／`0`；python 工具 `kit.caller().local`）。
終端機、這台電腦的瀏覽器＝`true`；經對外網址（`public_url`）、反向代理、中繼、手機入口的網頁，聊天、AI 代叫、排程＝`false`。
想讓某個指令只收這台電腦的請求，就在程式裡檢查它（多一層，不是邊界；邊界仍是 `callers` 與寫入權）。見 [sdk.md](sdk.md)「caller()」。

指令：`python -m synox link <資料夾> [--yes] [--trust-publisher <名字>]`、`python -m synox unlink <名字>`（不碰服務的任何檔）、
`python -m synox links`（狀態：✅ 核准有效／⚠️ 改過了／❓ 資料夾不見了／❌ 宣告不合／⛔ SYNOX 以系統管理員身分在跑）。
網頁：「設定 → 功能與安裝 → 🔗 接本機服務」做得到上面每一件（連接、看狀態、看改了什麼、重新核准、寫入權、取消連接），
只在這台電腦的瀏覽器；API 是 `GET /api/packs/link` 與 `POST /api/packs/link/{stage,confirm,reapprove,unlink,writer}`（`packs/link_web.py`）。

### `mcp`（stdio）

接一個 **MCP 伺服器**（任何語言寫的，包括 [synox_sdk](sdk.md) 的 `serve()` 的 `--mcp`）。SYNOX 開子程序、用 stdin／stdout 講
JSON-RPC 2.0（一行一個訊息），不開網路埠：

```json
{
  "name": "notes-mcp", "title": "📝 筆記（MCP）", "summary": "…", "version": "0.1.0", "kind": "mcp",
  "capabilities": ["subprocess"], "data": "user", "skill": "SKILL.md",
  "mcp": {"transport": "stdio", "argv": ["{python}", "./server.py", "--mcp"],
          "env": {"NOTES_DIR": "{user_data_dir}/notes-mcp"}, "cwd": ".", "timeout": 60, "start_timeout": 20,
          "tools_allow": ["search", "add_note", "delete_note"],
          "effects": {"search": "READ", "add_note": "WRITE", "delete_note": "DANGER"}}
}
```

- `argv`、`env`、`cwd` 的代換跟 kind=cli 一樣（`{python}`、`{node}`、`{pack_dir}`、`{data_dir}`、`{user_data_dir}`、`{tg_id}`；
  `./` 開頭＝pack 資料夾裡），SYNOX_* 環境變數、`auth.fields` 的 secret（只走環境變數）、像密鑰的環境變數拿掉（`requires.env`／
  `auth.fields[].env` 例外）也都一樣。`capabilities` **一定要有 `subprocess`**（沒有＝pack.json 不合）——所以預設的角色上限下，
  伺服器版只有管理員以上看得到（成員、訪客跟不存在一樣），要開給成員得在 `policy.roles` 給 member `subprocess`。
- `timeout`：每次 `tools/call` 等幾秒（預設 60）；`start_timeout`：啟動＋握手＋`tools/list` 各等幾秒（預設 20）。
- **MCP 新舊兩代都能連**（[ADR 0072](adr/0072-mcp-client-dual-era.md)）：每條新連線先送 `server/discover` 探新版（2026-07-28，
  沒有 `initialize`、每個請求的 `_meta` 帶版本）；對方回別的錯誤或 `start_timeout` 秒內不回＝舊版，照舊 `initialize`
  （2025-11-25 以前；程序在探測時結束也會換一條直接用舊版）。探到是舊版會記到 SYNOX 重開為止，之後不再等探測。
  雙方沒有共同的版本＝清楚失敗、說對方支援哪幾版。新版工具回「要 SYNOX 補資料」（多輪請求）目前不支援。
- **只有 `tools_allow` 列的工具存在**：每個變成一個指令（`/<群組>_<工具名轉成小寫英數字與 _>`，例如 `getWeather` → `get_weather`），
  伺服器列了別的也看不到、叫不到。**effect 只看 `effects`**：伺服器的 `annotations`（readOnlyHint 之類）一律不算；沒寫 effect 的當 `DANGER`。
- 參數：第一次啟動時讀 `tools/list` 的 `inputSchema`（存在 `data/mcp/<pack>.tools.json`，之後載入先用存的）：`string`→`text`、
  `integer`→`int`、`number`→`number`、`boolean`→`bool`、`enum`→`choice`；屬性名轉成小寫英數字與 `_`（`maxResults` → `max_results`），
  送出時換回原名、轉成 JSON 型別。**巢狀 `object`／`array` 平面模式不給**（`doctor` 列出來）；是必填的話整個工具不給 AI、人打也不能跑
  ——要給 AI 就把工具列進 `schema_tools`（下面「schema 模式」）。
  說明（`description` 第一段，截到 200 字）進 `/help` 與 AI 的工具說明。還沒啟動過時，指令只有一個 `args` 參數，第一次呼叫後換成真的欄位。
  打字的填法跟 cli 一樣：必填的照位置填、其他 `key=value`。
- **schema 模式**（巢狀參數，stdio 與 http 都可以）：`"schema_tools": ["add-tasks", "create-pages"]`（一定要是 `tools_allow` 裡的工具）。
  這些工具的 `inputSchema` 先在本地正規化，支援的話 **AI** 拿到保留型別的工具定義（整數、布林、陣列、物件），呼叫參數照 schema 驗過，
  原樣（原型別、原屬性名）當 `tools/call` 的 `arguments`。**只給 AI**：人在聊天裡打不出巢狀，打字照舊只有平面欄位
  （必填的是巢狀＝人打字不能用，會說「只能經 AI 呼叫」）。
  - 支援的子集：`type`（單一型別，或 `["integer", "null"]` 這種加 null）、`properties`、`required`、`items`（單一 schema）、`enum`、
    `minimum`／`maximum`／`exclusiveMinimum`／`exclusiveMaximum`、`minLength`／`maxLength`、`minItems`／`maxItems`、`pattern`，
    以及只是說明的 `description`、`title`、`default`、`examples`、`format`、`$schema`、`$comment`…。
  - **不支援＝這個工具不給 AI**（`doctor` 寫原因）：`$ref`／`$defs`、`oneOf`／`anyOf`／`allOf`／`not`、`if`／`then`、`patternProperties`、
    `additionalProperties` 不是 `false`、沒寫 `type`、tuple 型的 `items`、`format` 看起來是路徑（path、file、dir、folder）、
    屬性名不是 `[A-Za-z0-9_.-]{1,64}`、schema 比 3 層深、一個物件超過 20 個屬性、太長或有巢狀量詞的 `pattern`。
    沒寫 `additionalProperties` 的物件 SYNOX 一律當成 `false`（schema 沒列的鍵不收）。
  - 硬限制（schema 寫得再寬也一樣）：巢狀 ≤3 層（最外層的參數物件算 1，`{"tasks": [{"title": …}]}` 剛好 3）、每個物件 ≤20 鍵、
    字串 ≤2000 字、陣列 ≤50 項、整包 JSON ≤16 KB、每個字串都不能等於或夾帶已存的 secret。
  - effect、核准卡照舊：`DANGER` 的卡把參數一行一個列出來（`pages[1].title = 「第一頁」`，長字串截短並標原長度，超過 30 行才省略並說省了幾行）。
  - 升級時 `schema_tools` 多了工具＝紅字。
- **程序**：每個（pack, 使用者）一個長駐子程序，第一次呼叫才啟動、閒置 10 分鐘收掉、崩潰了下次呼叫重啟、SYNOX 關閉時全部收掉；
  `auth.fields` 的值改了，下一次呼叫換新程序。逾時、印了非 JSON 的東西、中途結束 → 回一句人話（「超過 60 秒沒有回應，已經停掉」），
  這個程序收掉，下次重啟；不會卡住 bot。伺服器的 stderr 寫進 `<user_data_dir>/logs/mcp-<pack>.log`（不給聊天）。
- 呼叫走的路跟 cli 一樣：policy.decide（角色能力上限、surfaces、bot 範圍）→ 第 4 關驗參數 → `DANGER` 先出核准卡 → 結果包分隔符交回 AI。
- **確認來回**：工具回 `structuredContent: {"needs_confirm": true, "summary": "…", "confirm_token": "…"}`（`isError: false`）→
  SYNOX 出核准卡；按 ✅ 用同一組 `arguments`、`params._meta["synox/confirm_token"]`＝那個 token 再叫一次（一次性憑證、過期、
  參數對不上＝不執行；AI 碰不到 `_meta`）。synox_sdk 的 `raise Confirm(…)` 就是這樣回。
- 第 2 關：pack 裡的 `.py` 照一般規則掃；`argv` 指到 pack 外面的程式（`npx`、`node`、`uvx`、絕對路徑…）不擋，但報告與 `doctor`
  標「⚠️ 未鎖定執行環境」：`packs.lock` 只鎖 pack 資料夾裡的檔，外面那支被換掉不會發現。`data` 的規則同 cli（看 `argv`／`env`／`cwd` 樣板）。
- 沙盒同 cli：`box.wrap(argv, env, cwd, grants)`；`grants.timeout` 是空的（程序壽命由 SYNOX 管）；`required_for` 命中又沒真隔離
  ＝伺服器版只給擁有者。

### `mcp`（http：遠端 MCP）

接一個**別人架在網路上的 MCP 伺服器**（Streamable HTTP）。這台不跑它的程式，pack 只有宣告（不能附程式檔）：

```json
{
  "name": "todoist-mcp", "title": "✅ Todoist（MCP）", "summary": "…", "version": "0.1.0", "kind": "mcp",
  "capabilities": ["network"], "access": "member", "skill": "SKILL.md",
  "auth": {"type": "token", "fields": [{"name": "token", "label": "API token", "secret": true}]},
  "mcp": {"transport": "http", "url": "https://mcp.example.com/mcp", "bearer": "token", "timeout": 60,
          "tools_allow": ["find-tasks", "add-tasks", "delete-object"],
          "effects": {"find-tasks": "READ", "add-tasks": "WRITE", "delete-object": "DANGER"}}
}
```

範例（網址與工具名是佔位，要確認）：`examples/mcp-remote-notion`（OAuth）、`examples/mcp-remote-todoist`（token）。

- **第 1 關**：`url` 一定 `https://`（`http://` 拒）、有主機、不能有 `user:pass@`、`#`、`{樣板}`；`capabilities` 一定有 `network`，
  不能有 `subprocess`／`exec`／`filesystem:any`；不能寫 `argv`／`env`／`cwd`／`start_timeout`／`headers`。
  `tools_allow` 不能空、**每個工具都要寫 effect（沒寫＝拒）**。
- **第 2 關**：只能是宣告（附 `.py` 或執行檔＝拒）。信任等級 **T0（只有宣告）**：安裝報告逐一列出 `tools_allow` 的每個工具與 effect，
  請安裝的人確認；也寫明「請求與 token 會送到哪個主機」。
- **只往宣告的主機連**：每個 JSON-RPC 訊息 POST 到 `url`（`Accept: application/json, text/event-stream`）；**不跟著轉址**
  （伺服器回 3xx 一律拒，訊息會說它想轉到哪）。
- **回應**：`application/json`（一個物件）或 `text/event-stream`（只讀這一次 POST 的串流、找到自己那個 id 的回應就停；
  夾在裡面的通知、伺服器反問不處理；不開 GET 長連線、不續傳）。
- **新舊兩代**（[ADR 0072](adr/0072-mcp-client-dual-era.md)）：先 POST `server/discover`；成功或回新版規格的錯誤＝新版（2026-07-28）：
  沒有 session，每個請求帶 `MCP-Protocol-Version`、`Mcp-Method`、`Mcp-Name` 標頭，工具 `inputSchema` 用 `x-mcp-header` 標的參數
  鏡射成 `Mcp-Param-*`（非 ASCII 用 base64 記號）；標得不合規的工具照規格不出現（跟伺服器沒列一樣）。
  回 4xx 而內容不是新版錯誤＝舊版：`initialize` 回了 `Mcp-Session-Id` 就之後每個請求都帶，
  也帶 `MCP-Protocol-Version`。帶了 session id 卻回 404＝伺服器那邊過期 → 自動重新 initialize、再試一次。閒置 10 分鐘或 SYNOX 關閉時
  送 `DELETE` 結束 session。新版連線中途說「不支援這個版本」＝重新探測、再試一次。
- **token**：`auth.type=token` → `auth.fields` 的 secret 欄位（`mcp.bearer` 指定，沒寫＝第一個 secret 欄位），網頁「連接」表單填、
  存保管箱（伺服器版每人一份）；送出時只放 `Authorization: Bearer …`。不寫 log、沒有 argv、結果與錯誤訊息裡出現會遮成 `***`。
  `auth.type=none`＝不帶 token。換了 token，下一次呼叫換一條新連線。
- **OAuth（選配，預設關）**：`auth.type=oauth`＋`auth.oauth`：
  `{"authorize_url": "https://…", "token_url": "https://…", "client_id": "…", "scope": "…", "redirect_uri": "http://127.0.0.1:47232/", "receiver": "paste"}`。
  會多三個指令（只收私訊、不給 AI）：`/<群組>_login` 給登入連結（PKCE S256＋一次性 state，15 分鐘）→ 瀏覽器最後轉到
  `redirect_uri` 顯示「無法連上」（**SYNOX 不開埠**）→ 使用者把網址列整串用 `/<群組>_code <貼上>` 傳回 → 換 token 存保管箱
  （快過期自動用 refresh token 換）；`/<群組>_logout` 拿掉。授權與換 token 都帶 `resource`＝`mcp.url`。`client_id` 要事先登記
  （這一版不做動態註冊與 metadata 探索）。`receiver: "loopback"`（SYNOX 暫時開 127.0.0.1 隨機埠收一次、最久 5 分鐘）**只有介面**：
  這一版叫它一律拒（`packs/oauth.py` 的 `LoopbackListener`）。
- 工具→指令、參數（inputSchema → fields、快取）、effect 只看 pack.json、policy／第 4 關／DANGER 核准卡／分隔符、`needs_confirm`
  確認來回（`_meta["synox/confirm_token"]`），全部跟 stdio 一樣。每個（pack, 使用者）一條連線，第一次呼叫才連。
- 角色：`capabilities` 只有 `network`，預設上限下成員看得到（`access` 要寫 `member`）、訪客看不到。

### `connector`

接外面的服務（Google 日曆、Notion…）。v0 **只登記**：一個群組、一個葉節點說「還沒接上」，不給 AI。
只寫 `mcp.url`（沒有 `transport`）的 kind=mcp 也一樣只登記。
`auth` 必填：`oauth`｜`token`｜`caldav`。設計寫在那個資料夾的 README。
（工具庫裡真的會連的 notion、todoist、google-calendar、apple-reminders 是 `kind: python`，不是這一種。）

### `theme`（外觀包）

換網頁的衣服：顏色 token、吉祥物、開場動畫、字標、分頁圖示。**沒有程式**、不進指令表、不給 AI、不用 SKILL.md。
完整的 token／slot 清單、消毒規則、怎麼從品牌頁做：[themes.md](themes.md)。

```json
{"name": "costume-b-lantern", "kind": "theme", "version": "1.0.0", "title": "提燈", "summary": "…",
 "theme": {"contract": 1,
           "tokens": {"light": {"bg": "#f5f3ef", "…": "…"}, "dark": {"bg": "#121126", "…": "…"}},
           "slots": {"mascot.idle": "slots/idle.svg", "opening": "slots/opening.svg"},
           "css": "theme.css", "fonts": ["fonts/x.woff2"]}}
```

- **第 1 關**：`theme` 的格式；`tokens.light`、`tokens.dark` 都要給齊核心 12 色；slot 名字要在合約裡、檔案在 pack 裡；
  不能寫 `python`、`cli`、`commands`、`mcp`、`runtime`、`env`、`capabilities`、`web`、`auth`、`health`、`quota`、`storage`、`group`、`surfaces`、`data`、`skill`、`callers`、`stepup`；
  `requires` 只能有 `synox`。
- **第 2 關**：只能有 `pack.json`、`.svg`、`.html`、`.css`、`.woff2`、說明文字；每個 SVG／HTML／CSS 過消毒（`synox/theme/sanitize.py`：
  `<script>`、事件屬性、`javascript:`、外部網址、`@import`、`<foreignObject>`…＝拒）；字型要真的是 woff2。
- **報告**：多一段 `theme`（淺色／深色的 token 給畫面畫色票、換了哪些 slot、消毒過的 slot 內容）；網頁另外用 `/theme/preview?staged=<token>` 給預覽。
  信任層級 T0，報告不給選 trust（沒有程式可信任）。
- **第 3 關**：一樣寫 `packs.lock`；檔案跟核准時不一樣＝外觀清單裡沒有它（畫面退回原本的 SYNOX）。
- 裝好不會自己套用：「設定 → 🎨 外觀」挑它按「套用」。

## 指令的白話說明與範例（`help` 區塊）

`/help` 的卡片、網頁對話頁的「💡 範例」、工具頁的指令卡都讀這一塊（`synox/helpui/examples.py`）。**只給人看**：
不進 AI 的提示與工具說明（給 AI 的是 `commands[].ai.scenario`，[adr/0013](adr/0013-tool-scenario-descriptions.md)）。選填；沒寫的指令照舊顯示 `summary`。

```json
"help": {
  "featured": ["add", "month", "list"],
  "commands": {
    "add": {
      "plain": "把一筆花掉的錢記下來",
      "examples": [
        {"text": "120 午餐", "note": "午餐花了 120 元"},
        "350 交通 計程車"
      ],
      "alias_suggest": ["記帳"]
    },
    "month": {"plain": "看這個月花了多少", "examples": [{"text": "", "note": "不用打別的"}]}
  }
}
```

| 欄位 | 規則（第 1 關＝安裝時；載入時壞的那一條丟掉、照樣載入，doctor 會說） |
|---|---|
| 放哪 | pack.json **最上層**（python、cli、mcp 都一樣，不用執行程式就讀得到）。鍵＝這個 pack 的指令（葉節點）名字：`/money` 的主要動作是 `add`、`/money_month` 是 `month` |
| `featured` | `/help` 工具卡「最常用」的那幾個，最多 5 個；沒寫＝主要動作＋有範例的，照宣告順序 |
| `plain` | 一句白話，40 字內、一行；**不要括號補充、不要 `=`、`<>`、`[]`**（要示範怎麼打就寫成範例） |
| `examples` | 最多 3 個；`text` **只寫參數**（不寫 `/money`：SYNOX 照每個人的叫法補上，例如 `@記帳 120 午餐`）；一行、80 字內；`note` 60 字內。只寫一段字＝`{"text": …}`；`""`＝不用參數 |
| 跑得動 | 範例要能被那個指令的參數規則解析（缺必填、格式錯＝不顯示）。cli：安裝時照 `fields[]` 檢查；python：載入後照 `kit.command` 的欄位檢查，跑不動的丟掉、log 一行 `[PACKS] …範例…跑不動` |
| 內容 | 只放假的佔位資料：不准網址、信箱、像在對 AI 下指令或要跳過確認的字、分隔符、像密鑰的字 |
| `alias_suggest` | 建議的自訂名字（每個指令最多 2 個；名字規則同使用者自己取的，[commands.md](commands.md)）。**只是建議**：使用者在「設定 → ⌨️ 我的指令」按了才變成他的 |
| 白話檢查 | `plain`／`note` 裡有明顯的術語（API、token、JSON、OAuth、CalDAV、參數、字串…）＝安裝報告的提醒，不擋安裝 |
| 危險、會寫入的指令 | 可以有範例，但只顯示；「▶️ 試試看」只出現在唯讀的指令 |

另外兩種寫法（效果一樣；同一個指令兩邊都寫，以最上層的 `help` 為準）：
- cli：`commands[].plain`、`commands[].examples`（同上的格式）。
- python：`kit.command(group, "add", add, "記一筆支出", plain="把一筆花掉的錢記下來", examples=["120 午餐"], fields=[…])`
  （寫錯在載入時就丟 `ValueError`）。

怎麼寫得好懂：[tools.md「指令的白話說明」](tools.md#指令的白話說明)。

## SKILL.md

照 [agentskills.io](https://agentskills.io) 的格式：開頭 frontmatter，`name`、`description` 必填（`when` 可選），後面是正文。

```markdown
---
name: money
description: 使用者提到花了多少錢、想記帳、問這個月花多少、或要設定每月預算時使用。
---

# 記帳
## 什麼時候用
- 「午餐 120」→ `money__add`：amount 只放數字…
```

- **AI 的系統提示只放 frontmatter**（每個約 100 token）；正文由 `skill_read` 工具在需要時才讀。
- `description` 也是網頁工具頁那個工具「說明」裡的「什麼時候用」。沒有 frontmatter（或少了 `name`／`description`）：
  AI 不會知道這個 pack，安裝報告與 `synox-sdk check` 會提醒（不擋）。
- 工具名＝節點路徑把 `.` 換成 `__`：`money.add` → `money__add`。參數名就是 Field 的 name。
- 正文寫「什麼時候用哪個工具、參數怎麼填、要注意什麼」，用繁體中文。
- 說明書太長：拆成主題檔，在 `agent.skill.topics` 宣告（見上面「`agent` 區塊」）；SKILL.md 當總表，寫「收據的細節讀主題 receipt」。
  `skill_read` 帶 `topic` 只讀那一章。
