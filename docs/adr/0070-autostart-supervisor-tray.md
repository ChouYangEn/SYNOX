# ADR 0070：登入時常駐（工作排程器＋監工＋托盤）；SYNOX 的程序不以系統管理員跑；不用 NSSM

- 日期：2026-12-29
- 狀態：**已採用（2026-12-29），0.3.0-alpha.8 起**（真機行為**待實測**，見「待實測」）。
- 修訂：[0067](0067-local-service-bridge.md) 決定 5 的措辭（見決定 4）；[AGENT.md](../AGENT.md) invariant 5（見決定 5）
- 相關：[0062](0062-one-synox-per-computer.md)（一台一份、登入連結只送給這個資料夾）、[0064](0064-child-process-lifecycle.md)（子程序整棵樹開與收）、
  [0047](0047-web-update-and-deps-sync.md)／[0023](0023-updates-and-hotfixes.md)（換檔交給 Update.bat）、[0044](0044-data-versions-and-migrations.md)（資料版本）、
  [0029](0029-reminder-delivery-on-notify-hub.md)（提醒哨兵也是用檔案往返、不開埠）
- 程式：`src/synox/autostart.py`（工作排程器）、`supervise.py`（監工與記號檔）、`osident.py`（身分與資料夾權限）、`tray/`（托盤）、
  `__main__.py`（`autostart`、`supervise`、`tray`、`stop --for-update`）、`web/restart.py`（`supervisor` 開法）、`web/__init__.issue_owner_link(ttl=)`、
  `setup/update.ps1`、`setup/uninstall.ps1`、`instances.relink`；測試 `tests/test_autostart.py`
- 標籤：**已查證**（一手文件或讀程式）／**推測**／**待實測**

## 背景

使用者希望 SYNOX 像服務一樣：登入就自己在背景跑、當掉會自己回來、系統匣有個小圖示看得到狀態、一鍵打開網頁介面。

在這之前（**已查證**，讀程式）：開機自動啟動＝「啟動」資料夾放 `SYNOX.cmd` → `Start.bat --no-browser`，開一個最小化的視窗；當掉不會自己回來；沒有系統匣圖示。
SYNOX 的安裝承諾「0 次系統管理員」；[0067](0067-local-service-bridge.md) 決定 5 規定 SYNOX 拿著系統管理員權杖時不載入連接的本機服務。

常見做法是用 NSSM 之類的包裝程式把程式註冊成 Windows 服務。查證：

| 事實 | 標籤 |
|---|---|
| UAC 只過濾互動式登入；**服務登入**拿到帳號的完整權杖。系統管理員帳號跑的服務＝完整系統管理員權限 | 已查證（Microsoft「Least Privilege」、UAC 說明） |
| 工作排程器的工作權限由 `RunLevel` 決定（UAC 開著時預設是一般權限），**跟登入類型無關**；只有內建 Administrator、LocalSystem、UAC 關掉時忽略 `RunLevel` | 已查證（Microsoft「Security Contexts for Tasks」） |
| 低權限程序可以替**自己**登記 `RunLevel=LeastPrivilege` 的工作（不能登記 Highest）；替自己、用 `InteractiveToken` 或 `S4U` 不需要密碼 | 已查證（同上） |
| 工作排程器預設 72 小時停掉工作；`ExecutionTimeLimit=PT0S`＝不限 | 已查證（TaskSettings.ExecutionTimeLimit） |
| 排程器預設「用電池時不啟動」「改用電池就停」 | 已查證（工作排程器 schema 預設值） |
| 建立 Windows 服務一定要系統管理員；服務在 session 0，不能顯示視窗 | 已查證 |
| 服務以使用者帳號跑要存該帳號的密碼；用 Windows Hello／無密碼登入的帳號沒有密碼可填 | 已查證 |
| NSSM 最後正式版 2.24（2014-08-31）、預覽 2.24-101（2017-04-26）；沒有程式碼簽章 | 已查證（版本）；簽章**待實測** |
| 部分防毒把 NSSM 標成可能不需要的程式 | 推測（社群回報，不是廠商公告） |
| WinSW（MIT）2026-11～12 仍連續發新版（v2.13.0、v2.14.0、v2.14.2、v2.15.0，2026-12-12）；Servy（MIT）已到 v11.2（2026-12-16），有 SignPath 專案頁 | 已查證（GitHub 發佈紀錄）；兩者的發佈檔是否都有程式碼簽章**待查** |
| pystray 最後版 0.19.5（2023-09-17）、LGPL-3.0；win32 上 `update_menu` 不是執行緒安全的（上游 issue #60） | 已查證（PyPI、上游 issue） |

## 考慮過的選項

| 選項 | 沒登入也跑 | 權限 | 要系統管理員安裝 | 存密碼 | 第三方執行檔 | 結論 |
|---|---|---|---|---|---|---|
| **A 工作排程器「登入時」**（`InteractiveToken`＋`LeastPrivilege`）＋監工＋托盤 | 否 | 登入時那份一般權杖 | 否 | 否 | 無 | **這次做** |
| A2 工作排程器 `S4U`＋`LeastPrivilege`＋開機觸發 | 可能 | 一般權杖（RunLevel 決定） | 開機觸發要 | 否 | 無 | **不做，列為待實測的後續選項**：標準帳號預設沒有「以批次工作登入」權；跑在 session 0（視窗、提醒做不到）；拿不到使用者的 DPAPI 與網路認證（AI 登入等可能讀不到） |
| B Windows 服務，**專用的標準使用者帳號**或虛擬帳號 `NT SERVICE\…` | 是 | 那個帳號 | 要（一次） | 專用帳號要、虛擬帳號不用 | 一支包裝程式（WinSW／Servy／pywin32） | **不做**；真的需要「沒登入也跑」時另開 ADR |
| C NSSM＋使用者本人帳號的服務 | 是 | 本人是系統管理員時＝完整管理員權杖 | 要 | 要（本人的） | NSSM（沒簽章） | **不做**：撞 0067 決定 5、要存密碼、要捆綁沒簽章的程式 |
| 「啟動」資料夾（舊做法）、HKCU `Run` 機碼 | 否 | 一般 | 否 | 否 | 無 | 當掉不會回來；被 A 取代（開 A 時收掉舊的） |

## 決定

| # | 題目 | 決定 |
|---|---|---|
| 1 | 常駐的做法 | **只做 A**。`synox autostart on` 建一個工作排程器工作：觸發＝本人（SID）登入（延遲 15 秒）；身分＝本人 SID、`LogonType=InteractiveToken`、`RunLevel=LeastPrivilege`；`ExecutionTimeLimit=PT0S`、`MultipleInstancesPolicy=IgnoreNew`、電池不擋、`RestartOnFailure` 3 次／1 分鐘（監工自己掛了的保險；**待實測**它在程式以非 0 結束時會不會觸發）；**不隱藏**（`Hidden=false`：使用者在工作排程器看得到、自己刪得掉）。動作＝`<SYNOX>\.venv\Scripts\pythonw.exe -m synox supervise`、工作目錄＝SYNOX 資料夾。工作名稱 `SYNOX (<資料夾路徑的 SHA-256 前 8 碼>)`，放在根資料夾。用 `schtasks /Create /XML`（UTF-16），不指定 `/RU`、`/RP`。`off` 刪掉；`status` 只讀；開啟時收掉「啟動」資料夾的舊 `SYNOX.cmd`／`.lnk`（不要兩個一起開） |
| 2 | 誰能開 | **只有本人在這台電腦前**：要在命令列打 `yes` 確認（輸入被導向、`pythonw`、沒有主控台＝拒絕）；以下任何一項＝拒絕並說怎麼修：拿著系統管理員權杖（含 UAC 關掉的管理員帳號）、LocalSystem／LocalService／NetworkService、session 0、讀不到權杖；**SYNOX 資料夾、`.venv`、`.venv\Scripts`、`site-packages`、`src\synox`、`vendor`、`config.json`、`data/`、`data/web_tokens.json` 任何一個，有「不是本人、SYSTEM、Administrators、TrustedInstaller」的帳號或群組寫得進去（或擁有者是別人、或 DACL 是 NULL、或讀不到權限）**。理由：工作會以本人身分執行那裡的程式；放在 `C:\` 底下的資料夾預設「已驗證的使用者」可以修改，別的帳號就能換掉程式或自己發登入連結。網頁只顯示狀態與教學，**不能從網頁、聊天開**（`off` 只會變少，不用確認） |
| 3 | 監工 | `synox supervise`：一份（`data/supervise.lock`）。開 `synox run`（`procs.spawn_tree`，Job Object：監工死了本體也收，0064）；環境 `SYNOX_LAUNCHER=supervisor`。沒有記號就結束＝當掉：等 5、30、120、300 秒再開（本體跑滿 10 分鐘才歸零），一小時最多 6 次，超過就放棄、監工結束（狀態寫 `data/supervise.json`）。別的地方開的 SYNOX（`host.lock` 有人）在跑就不開第二支、等它結束。每次重開、放棄、停止都寫一行安全紀錄（`security_audit.jsonl`，`origin=supervise`；只有原因代碼、結束碼、次數）。監工不提權、不跳 UAC |
| 4 | 修訂 0067 決定 5 | 「拿著系統管理員權杖**或**以 LocalSystem／LocalService／NetworkService 身分跑」→ 連接的服務不載入（`blocked-elevated`）。以**非管理員的專用帳號**在 session 0 跑**不算**提權（權限就是那個帳號）。UAC 被關掉的電腦，管理員帳號的互動權杖就是完整權杖 → 一樣擋。判斷在 `osident.probe()`／`blocked()`（`TokenElevation`、使用者 SID、工作階段、`EnableLUA`），`doctor` 顯示（不印 SID） |
| 5 | 看得到（修訂 invariant 5「沒有隱藏的背景程式」） | 常駐是本人在電腦前開的、工作排程器裡看得到、`synox autostart status` 與 `doctor` 看得到。**有托盤**：SYNOX 不開視窗，狀態在托盤，訊息寫 `data/logs/supervise-run.log`（超過 2 MB 換一份）。**沒裝托盤**：監工把 SYNOX 開在自己的最小化視窗（標題 SYNOX，跟 Start.bat 一樣）；使用者關掉那個視窗（結束碼 `STATUS_CONTROL_C_EXIT`）＝停止，不重開。監工本身沒有視窗（`pythonw`） |
| 6 | 停止與溝通：**只用 `data/` 裡的記號檔**（不開埠、不開具名管道） | `data/supervise.stop`：`synox stop`、Stop.bat、托盤「停止」、Update.bat 在監工在跑時**先寫記號再停本體**，監工看到就不重開、自己結束（`synox stop` 也等監工結束；逾時就停掉它）。`data/supervise.restart`：托盤「重新啟動」、網頁「🔄 重新啟動」（`web/restart.py` 的 `supervisor` 開法：不開小幫手，寫記號後自己正常結束）；監工看到就停本體、馬上再開，不算當掉（網頁那條的限速照舊）。`data/update.inprogress`：見決定 8。記號比監工晚寫才算（監工開始時清掉之前留下的）。信任根跟 `synox web-login` 一樣是「寫得進 `data/` 的人」，所以決定 2 的資料夾權限檢查是前提 |
| 7 | 托盤 | 選裝 `synox[tray]`＝`pystray==0.19.5`＋`Pillow>=10`（`python -m synox deps sync --add tray`）；沒裝：`synox tray` 說怎麼裝，SYNOX 照常可用。監工開機時順便開托盤（不在監工的 Job 裡：停了 SYNOX 托盤還在）。一份（`data/tray.lock`）。圖示字母 S：綠＝在跑（`/alive` 對得上這個資料夾）、灰＝停了、黃＝說不準（正在開、更新中、埠被別人占、監工放棄）。選單：打開網頁介面、狀態一行、啟動、停止、重新啟動、打開記錄資料夾、說明；**沒有「結束」**（關掉就找不回來；登出時跟著結束）。**所有改圖示、改選單在同一條執行緒做**：按鈕只把動作丟進佇列。狀態只看 `/alive`（不用登入）與鎖檔，不呼叫要登入的 API、不帶 cookie、不收任何輸入、不顯示驗證碼。邏輯（`snapshot`／`menu_model`／`run_action`）與畫圖分開，邏輯有測試 |
| 8 | 托盤打開網頁 | 跟 `synox web-login` 同一段：一次性擁有者連結、只送給這個資料夾的 SYNOX（0062）。效期 **15 分鐘**（原本 120 秒；2026-12-29 擁有者在看板決定改成 15 分鐘，見文末「擁有者的調整」）：`issue_owner_link(config, ttl=900, tray=True)` 用 `LoginTokens(path, ttl=…)` 建構子，效期逐筆存在 `data/web_tokens.json`，在確認頁按「登入」那一刻檢查（確認頁自己的 600 秒不會延長它）；`ttl` 只能比預設（7 天）短。登入失敗的訊息不再寫死「7 天」，改成兩種效期都說。不開新埠、不開具名管道、不保存 cookie、不提供免登入模式，**不用來源 IP 判斷** |
| 9 | 更新換檔 | `update.ps1` 的停止改成 `synox stop --for-update`：寫 `data/update.inprogress` →（監工在跑）寫停止記號 → 停本體 → **等監工與托盤的程序真的結束**（各最多 20 秒；逾時就停掉它們，都是 SYNOX 自己的）→ 換檔。換完（或退回）先跑 `synox autostart resume`：刪掉更新記號；這一份有工作就請工作排程器開（監工會開 SYNOX 與托盤），沒有才照舊開 Start.bat。更新記號超過 1 小時當作殘骸（更新中途當掉留下的），不擋監工。`uninstall.ps1` 先 `autostart off` 再 `stop --for-update` |
| 10 | 一台一份（0062） | `synox install-here`（Setup.bat／Update.bat 換好檔之後）與 `autostart on` **刪掉**指著別的 SYNOX 資料夾的工作（名稱 `SYNOX (…)`、工作目錄或程式不在這一份底下），不是改指；這一份要常駐就自己 `autostart on`。`host.lock` 仍是最後一道防線 |
| 11 | 資料 | `data/supervise.json`（`schema_version: 1`，Chain `supervise`，讀時升級，太新＝不讀不寫）；記號檔與鎖檔是短命的，不版本化 |

## 理由

- 使用者要的「登入就開、當掉回來、看得到、按得到、一鍵打開網頁」，A 全部做得到，而且**不放寬任何一條規則**；B、C 只多「沒登入也跑」，卻要系統管理員安裝、存密碼或捆綁第三方程式。
- 用使用者本人的帳號跑服務看起來最方便，但在系統管理員帳號上等於整支 SYNOX 以系統管理員跑——SYNOX 會接網路訊息、叫 AI、跑連接的服務，權限必須是一般使用者。**這台電腦的安全高於好用。**
- 不開新的本機通道：托盤、監工、本體是同一個帳號，`data/` 的檔案權限本來就是 `synox web-login` 的信任根；多開具名管道或埠只是多一個要守的入口。也因為這樣，開常駐前一定要確認 SYNOX 資料夾只有本人寫得進去。
- 「拒絕」而不是「警告後仍可開」：資料夾別人寫得進去時，常駐會變成「每次登入都以本人身分執行別人放的程式」；修法（搬到使用者資料夾，或收緊權限）對使用者是一次性的。

## 不做

- 不捆綁 NSSM、WinSW、Servy 或任何包裝程式；不以 LocalSystem 或使用者本人帳號註冊服務；這次不做 A2 與 B。
- 不設 `Hidden=true`（不是安全措施，只會讓使用者找不到）。
- 不用「請求來自 127.0.0.1」判斷免登入；托盤不提供免登入模式、不收密碼、不顯示驗證碼。（別的程式可以畫一個一樣的「S」：同帳號的惡意程式本來就能做更多，托盤不收任何秘密就不會被拿來騙。）
- 不在網頁、Telegram、Discord 裡開「登入時自動啟動」。
- 第一版不把托盤與提醒哨兵（0029）合成一支。（精靈與 Setup.bat 的勾選原本這裡寫「這次不改」，已由下面的補記改掉。）

## 補記（2026-12-29，分支 `feat/autostart-ui`）：網頁狀態卡、精靈與 Setup.bat 的勾選

| # | 題目 | 決定 |
|---|---|---|
| 12 | 網頁「🔁 登入時常駐」卡（`web/autostart_api.py`，`/api/settings/autostart`，只有擁有者） | GET 只看：工作、監工、托盤（在不在、裝了沒）、上次怎麼結束、上次當掉重開的時間、這個程序的身分、資料夾權限檢查與修法、舊捷徑還在不在；位置寫成相對 SYNOX 資料夾、不帶 SID。POST `stop`／`restart`（要 `confirm`）**只收這台電腦上的網頁**：`guard.web_api.is_local`（對方真的是 loopback、Host 是本機、沒有代理標頭、沒設對外網址、不在容器裡——看有沒有經過中繼，不只看來源 IP）；手機、經中繼＝403、只能看。`stop`＝寫 `data/supervise.stop`、回應送出去後 SYNOX 自己正常結束（監工不在跑＝409，請用 Stop.bat）；`restart`＝使用者選單同一個 Restarter（同一套限速與記號）。手機驗證器照 `/api/settings/` 的規則。**開啟永遠不在網頁**：卡片只顯示命令列的指令；關掉也只給指令（網頁只碰 `data/` 的記號檔，不碰工作排程器） |
| 13 | 精靈、Setup.bat、.exe 安裝程式的「開機自動啟動」 | 不再放「啟動」資料夾捷徑。精靈完成頁勾了＝`autostart.enable_from_setup`：決定 2 的身分與資料夾權限檢查**全部照舊**；「在命令列打 yes」換成「本人在這台電腦的桌面上親手勾、按完成」（精靈是本機的視窗程式，沒有網路、聊天、AI 進得來的入口）。檢查不過＝不建、寫出原因與修法、請使用者先用桌面捷徑手動開。沒勾＝刪掉工作。兩種都收掉舊捷徑（檢查不過也收：不留一條沒檢查過的路）。Setup.bat 文字版在同一個主控台跑 `synox autostart on`（打 yes）。.exe 的 autostart 工作只當完成頁那一格的預設，完成頁也對 .exe 安裝顯示那一格 |

## 擁有者的調整（2026-12-29，看板決定；0.3.0-alpha.9）

| # | 改了什麼 | 原本 | 為什麼可以 |
|---|---|---|---|
| A1 | 托盤「打開網頁介面」的一次性連結 **15 分鐘**（`tray/logic.LINK_TTL`＝`web.tokens.TRAY_TOKEN_TTL`；只有 `issue_owner_link(…, tray=True)` 拿得到這個上限，其他呼叫照舊最多 10 分鐘） | 120 秒 | 擁有者明確選的放寬。連結仍然一次性、只寫進這個資料夾的 `data/web_tokens.json`、按「登入」那一刻檢查、綁發的那個瀏覽器的確認流程不變。這是規則 44「只能更短」唯一的例外，再加例外要先問擁有者 |
| A2 | **更新時自動把舊的「啟動」資料夾捷徑換成登入時常駐**（`autostart.migrate_legacy`，`synox install-here` 叫；Setup.bat、Update.bat 換好檔之後都會跑 install-here）。條件：「啟動」資料夾有 **SYNOX 自己的**捷徑（`SYNOX.cmd` 有精靈寫的那一行、或 `SYNOX.lnk` 的目標在這一份）**而且指著這一份**；開機服務模式（0073）一律不動。檢查＝`check_can_enable`（決定 2 的身分、資料夾權限、二選一全部照舊），只有「打 yes」不用；工作＝同一個 `task_xml`（本人 SID、InteractiveToken、LeastPrivilege）。建好讀回來確認指著這一份、LeastPrivilege、InteractiveToken，才收舊捷徑；**任何一步不行＝舊捷徑留著**（剛建的工作刪掉，不會兩個一起開、也不會變成沒有自動啟動）。結果寫 `data/autostart_migrated.json`，SYNOX 下次開起來通知擁有者一次（讀了就刪） | 只在網頁卡提醒 | 擁有者明確選「更新時自動換（不打 yes）」。只少了「打 yes」這一步：更新是本人做的、舊捷徑本來就會在登入時開 SYNOX，換成的新工作權限一樣低、還多了當掉重開；身分與資料夾權限檢查一條都沒放寬。測試只用假的排程器（`tests/test_autostart.py`） |

## 待實測（真機或沙盒，不在開發機上做）

- 標準使用者、系統管理員帳號（UAC 開）各自 `autostart on`：不跳 UAC、工作建在根資料夾、執行起來是一般權杖（`doctor` 顯示「一般權限」）；UAC 關的電腦 `on` 被拒。
- 登出再登入：監工、SYNOX、托盤都起來；有托盤時沒有視窗，沒裝托盤時有最小化的 SYNOX 視窗，關掉它不會再開回來。
- 用工作管理員結束 SYNOX：監工在 5 秒後開回來；一直當掉時一小時 6 次後放棄、托盤變黃。
- 跑超過 72 小時不被工作排程器停掉；筆電拔掉電源不被停掉。
- Stop.bat、托盤「停止」之後不會被開回來；網頁「🔄 重新啟動」、托盤「重新啟動」會回來。
- 網頁一鍵更新：監工與托盤先結束、換檔沒有被 `.venv` 的檔案鎖住、換完由工作排程器開回來（托盤也回來）。
- `schtasks /Query /XML` 在中文 Windows、路徑有中文時讀得懂（`status`、`install-here` 刪別份工作）。
- 放在 `C:\SYNOX` 這種位置時 `on` 被拒、訊息看得懂；搬到使用者資料夾後可以開。
- 托盤：高 DPI、深色工作列、點兩下打開網頁、15 分鐘後連結失效；Defender 不報建立排程工作。
- `RestartOnFailure` 在監工以非 0 結束時會不會觸發。
- （後續選項）A2：標準帳號能不能登記 S4U＋開機觸發、session 0 下 SYNOX 少了什麼。
