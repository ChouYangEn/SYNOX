# ADR 0073：開機服務（NSSM）只用低權限的虛擬帳號；session 0 只放行「這個資料夾的服務身分」；跟登入時常駐二選一

- 日期：2026-12-29
- 狀態：**已採用（2026-12-30），0.3.0-alpha.9 起**；真機行為待實測，見「待實測」。擁有者之後可能再檢討這一條的例外。
- 修訂：[0070](0070-autostart-supervisor-tray.md)（「不做服務」改成「服務是另一個選項，二選一」；登入時常駐本身不變）；
  [0067](0067-local-service-bridge.md) 決定 5（0070 決定 4 的措辭再收一條：session 0 的唯一例外見決定 2）；[AGENT.md](../AGENT.md) invariant 5、41、新增 50
- 相關：[0044](0044-data-versions-and-migrations.md)（`data/service.json` 有版本）、[0047](0047-web-update-and-deps-sync.md)／[0023](0023-updates-and-hotfixes.md)（換檔交給 Update.bat）、
  [0062](0062-one-synox-per-computer.md)（一台一份）
- 程式：`src/synox/service.py`、`setup/service.ps1`、`osident.py`（`virtual_sid`、`service_identity`）、`vault/keyring.py`（交棒）、
  `__main__.py`（`service`、`run` 的守門、`stop`）、`autostart.py`（二選一、`resume`）、`web/restart.py`（`service` 開法）、
  `web/autostart_api.py`、`tray/`、`doctor.py`、`wizard/pages.py`、`setup/uninstall.ps1`；測試 `tests/test_service.py`
- 標籤：**已查證**（一手文件、讀過的原始碼、這台開發機上的唯讀指令）／**推測**／**待實測**

## 背景

[0070](0070-autostart-supervisor-tray.md) 選了「登入時常駐」：不用系統管理員、權杖就是使用者登入時那份一般權杖。缺點是要登入 Windows 之後才跑。
使用者想要的是「開機以後自己起來、不用登入」——那只有真的 Windows 服務做得到，而常見的做法（NSSM 包 python、用使用者自己的帳號跑）
在使用者是系統管理員時等於整支程式拿著完整系統管理員權杖（UAC 不管服務登入）。

SYNOX 的身分判斷（`osident.elevated_reason`）把 session 0（服務）一律當成提權：綁定的本機服務、收件夾、外部入口都不載入。這個設計是對的，
不能為了服務整個拿掉；要做的是**只對一個確定低權限的身分**開一條縫。

## 查證：服務能用哪些身分

| 身分 | 開機不登入就跑 | 密碼 | 設定檔與資料 | 讀得到使用者資料夾裡的 SYNOX？ | 保管箱（DPAPI 綁帳號） | 托盤怎麼跟它講話 | 結論 |
|---|---|---|---|---|---|---|---|
| **虛擬帳號** `NT SERVICE\<服務名>` | 可以（**已查證**：Microsoft「Service Accounts」） | **沒有**，Windows 自己管（**已查證**） | Windows 替它建設定檔（位置**待實測**） | 要給 ACL：SYNOX 資料夾「修改」、`.venv` 指到的 Python「讀取＋執行」（**推測**：路徑上層靠「略過周遊檢查」權，預設所有人都有——這台開發機的一般權杖有 `SeChangeNotifyPrivilege`，**已查證**） | 解不開使用者的 `.synox.key` → 安裝時交棒，服務用自己的 DPAPI 包一份（決定 7） | 同一個 `data/`（兩個帳號都寫得進去）；不開埠、不開管道 | **採用** |
| `LocalService` | 可以 | 沒有 | 共用的服務設定檔 | 同上要 ACL | 同上 | 同上 | **不用**：很多 Windows 服務共用這個身分，給它 SYNOX 資料夾的修改權＝給所有用 LocalService 的服務 |
| 專用的標準本機帳號（例如 `synox-svc`） | 可以 | **要**：交給服務管理員保管；本機帳號預設會過期（**推測**） | 一般使用者設定檔 | 同上要 ACL | 同上，或用那個帳號登入一次 | 同上 | **不做**（第一版）：要建帳號、管密碼、給「以服務登入」權；好處（可以在那個帳號做 AI 訂閱登入）不值得這些負擔。之後真的需要再另開 ADR |
| 使用者本人的帳號 | 可以 | 要（本人的） | 本人的 | 本來就讀得到 | 本來就解得開 | — | **禁止**：本人在 Administrators 時，服務登入拿到**完整**系統管理員權杖（**已查證**：Microsoft「Least Privilege」：UAC 只過濾互動登入） |
| `LocalSystem` | 可以 | 沒有 | 系統的 | 什麼都讀得到 | 系統的 | — | **禁止**：整台電腦的權限交給一支會接網路訊息、會叫 AI 的程式 |
| 對照：工作排程器「不管有沒有登入都執行」＋最低權限（S4U） | 可以（開機觸發要系統管理員建） | 不存 | 本人的 | 本來就讀得到 | **推測**：S4U 拿不到使用者的 DPAPI 與網路認證 | 同一個 `data/` | 不做：權杖是本人的「過濾後」權杖但跑在 session 0；本人仍在 Administrators（只拒絕），決定 2 的規則不會放行它，而且多一條不同的路要守 |

其他查證：

| 事實 | 標籤 |
|---|---|
| 虛擬帳號的 SID＝`S-1-5-80-`＋SHA-1(大寫服務名稱的 UTF-16LE) 切成五個小端 DWORD；任何名稱都算得出來，**只有系統管理員能建出用它跑的服務** | 已查證（用 TrustedInstaller 的 SID 對過；Windows `sc showsid` 唯讀查詢一致） |
| NSSM 2.24-101 支援 `ObjectName "NT Service\<servicename>"`、不用密碼；虛擬帳號不會被 NSSM 加「以服務登入」權（交給服務管理員） | 已查證（2.24-101 套件裡的 README 與 `account.cpp`、`settings.cpp`，當資料讀，沒有執行） |
| 虛擬帳號預設就能「以服務登入」（`NT SERVICE\ALL SERVICES` 有這個權） | 推測（Windows 10／11 的預設；**待實測**） |
| 官方 zip `nssm-2.24-101-g897c7ad.zip` 的 SHA-256＝`99f5045f…07b8`；裡面 `win64\nssm.exe`＝`eee9c44c…d848`、`win32\nssm.exe`＝`682f1025…c98d` | 已查證（zip 值取自 winget 官方清單 `NSSM.NSSM` 2.24-101-g897c7ad；exe 值是 winget 驗過 zip 後解出的檔，在開發機上唯讀算雜湊） |
| NSSM 沒有程式碼簽章；2017 年之後官方沒有新版 | 已查證（版本）；簽章**待實測**（0070 已記） |
| 服務在 session 0：沒有桌面，提醒視窗、要在電腦上跳出來的確認做不到 | 已查證（Microsoft「Interactive Services」） |
| 一般帳號（UAC 過濾後）的權杖有 `SeShutdownPrivilege`（重開機） | 已查證（開發機 `whoami /priv`，唯讀） |
| 一般權限的程序對**別的帳號**的程序 `OpenProcess` 會被拒（ERROR_ACCESS_DENIED）；isdtelekit 的鎖檔判斷會把它當成「不在了」 | 推測（Windows 預設的程序 DACL；**待實測**）——所以決定 6 |

## 決定

| # | 題目 | 決定 |
|---|---|---|
| 1 | 身分 | 開機服務**只用**虛擬帳號 `NT SERVICE\SYNOX-<資料夾雜湊 8 碼>`（雜湊跟 0070 的工作名稱同一個）。**不准** LocalSystem、LocalService、NetworkService、使用者本人的帳號、任何 Administrators 成員；不存任何密碼 |
| 2 | session 0 的唯一例外（`osident.service_identity`） | `elevated_reason()` 在 session 0／系統帳號時，**只有**全部成立才回「不是提權」：使用者 SID＝**從這個 SYNOX 資料夾算出來的**虛擬帳號 SID（不讀設定檔、不讀環境變數）、不是 SYSTEM／LocalService／NetworkService、`TokenElevation`＝否、`IsUserAnAdmin`＝否、權杖群組裡**沒有** Administrators（啟用的、只拒絕的都算）。任何一項讀不到＝提權（取最嚴）。其他服務身分、排程背景、本人在 session 0 一律照舊擋。`blocked()`（開登入時常駐的檢查）不變：服務身分不能開 |
| 3 | 誰能裝、怎麼裝 | `synox service install`：本人在這台電腦前（主控台打 `yes`；精靈完成頁本人親手勾＋按完成，同 0070 決定 13），身分照 `blocked()`、SYNOX 資料夾權限照 0070 決定 2（「這個資料夾自己的服務身分」不算別人）；接著**一次 UAC** 跑 `setup/service.ps1`。網頁、聊天、AI 都裝不了（網頁卡只給指令） |
| 4 | NSSM 的來源 | **不自動下載**。使用者把官方 zip（或裡面的 `win64\nssm.exe`）放到 `tools\nssm\`，或 `--nssm <路徑>`；SYNOX 比對釘死的 SHA-256（zip 或 exe），zip 只當資料解開、解出來的檔再驗一次。提權的那一步先把 `nssm.exe` 複製到 `%ProgramFiles%\SYNOX Service\nssm-2.24-101\`（只有系統管理員改得到），**複製之後再驗一次**，才執行它：不在使用者寫得到的位置執行提權的程式 |
| 5 | 服務設定 | `python -m synox run`、工作資料夾＝SYNOX 資料夾、`SYNOX_LAUNCHER=service`、開機延遲自動啟動、結束就重開（`AppExit Default Restart`、延遲 5 秒、節流 30 秒；結束碼 3＝程式檔自檢紅燈或套件壞了，`AppExit 3 Exit` 不重開，見 [0080](0080-startup-selfcheck.md)）、停止時先送 Ctrl+C 等 20 秒、整棵收掉、不設 NSSM 的輸出轉向；`sc sidtype unrestricted`；ACL：SYNOX 資料夾給虛擬帳號「修改」、`.venv` 的 Python 給「讀取＋執行」；`sc sdset` 只給本人 `RPWPLCLORC`（啟動、停止、查詢、讀設定；沒有改設定、沒有刪除） |
| 6 | 一台一份、兩個帳號 | `synox run` 開始前（`service.run_guard`）：不是服務開的、而這一份的服務在跑 → 不開；`host.lock` 是別的帳號的程序（`OpenProcess` 被拒＝還在）→ 不開。服務自己遇到 `host.lock` 有人 → **等**它結束（不結束、不讓 NSSM 一直重開）。`web-login`／桌面捷徑：服務裝著就請服務管理員啟動服務，不另外開 Start.bat |
| 7 | 保管箱主金鑰 | 服務的帳號解不開本人的 DPAPI。安裝時本人這邊寫一次交棒檔 `data/service-handoff.key`；服務第一次讀保管箱時用**自己的** DPAPI 包成 `data/.synox.key.svc`、讀回比對、蓋掉並刪掉交棒檔。兩份是同一把金鑰（本人的命令列與服務讀同一個保管箱）。服務**不產生新金鑰**；收不到就說怎麼重新交棒。兩份都不進備份 |
| 8 | 二選一 | 服務裝著時 `autostart on`（含精靈）拒絕；`service install` 先停掉在跑的 SYNOX、關掉登入時的工作。精靈的兩格互斥 |
| 9 | 停止、重開、更新 | `synox stop`、Stop.bat、托盤「停止」：服務在跑＝請服務管理員停（本人有停止權，不跳 UAC）。網頁「🔄 重新啟動」：`service` 開法＝自己正常結束，NSSM 開回來（限速照舊）；網頁**不能停**服務（服務本身沒有停自己服務的權限，也不該有）。Update.bat：`stop --for-update` 寫更新記號＋停服務＋等托盤讓位；`autostart resume` 請服務管理員啟動服務、把托盤開回來。Uninstall.bat 先 `service uninstall --yes`（一次 UAC） |
| 10 | 托盤 | 服務模式在「啟動」資料夾放 `SYNOX-tray.cmd`（只開托盤）。狀態看服務管理員（本人有查詢權，記 10 秒）＋`/alive`；啟動／停止／重新啟動走服務管理員。「打開網頁介面」照舊：一次性連結寫進 `data/web_tokens.json`（本人與服務都寫得進 `data/`；信任根仍是「寫得進 `data/` 的人」，不看來源 IP） |
| 11 | 資料 | `data/service.json`（`schema_version: 1`，Chain `service`，讀時升級，太新＝不讀不寫）：服務名稱、身分種類、裝的時間、托盤登入項目有沒有放 |
| 12 | 更新之後、一台一份 | 更新換了檔或換了 Python 而服務開不起來：`synox service repair`（一次 UAC，`icacls /T` 重新給權限，不動服務設定）。`install-here`（Setup.bat／Update.bat）與 `service status` 列出**別份**資料夾的 `SYNOX-…` 服務並說怎麼移除（刪服務要 UAC，所以只提醒不自動刪） |

## 理由

- 「開機就跑」只有服務做得到；服務的身分決定它有多大權限。虛擬帳號是唯一「沒有密碼要管、不是系統管理員、只有這個服務用」的選項。
- session 0 的放行條件從資料夾算、看權杖本身，不看任何寫在檔案或環境變數裡的東西：能讓程序以那個身分跑的只有系統管理員建的服務。
  有一項看不出來就照舊擋——**治安優先於好用**。
- 不在使用者寫得到的位置執行提權的程式：安裝那一下是整個流程裡唯一的系統管理員權限。（UAC 不是安全邊界：本人帳號已經被入侵時，
  安裝腳本本身也可能被改。這是所有「從使用者資料夾提權」的共同限制，照實寫，不假裝解決了。）

## 不做

- 不捆綁、不自動下載 NSSM 或任何包裝程式；不用 WinSW／Servy（沒有測過、需要另一套釘版）。
- 不用 LocalSystem、LocalService、NetworkService、使用者本人的帳號；不做「專用標準帳號」（第一版）。
- 不在網頁、聊天、Telegram 裡裝、移除、停止服務；網頁卡只顯示狀態與指令。
- 不放寬 `blocked()`：服務身分不能開登入時常駐。
- 不開埠、不開具名管道、不改防火牆。

## 已知限制（照實說）

- 服務沒有桌面：提醒視窗、需要在電腦上跳出來的確認做不到（同 0070 對 B 的分析）。
- AI 用「Claude 訂閱登入」時，服務的帳號讀不到使用者的登入（**推測**；要用服務就改用 API 金鑰，存在保管箱）。
- 收件夾（ADR 0068）與外部入口（0071）放在**各自帳號**的 `%LOCALAPPDATA%`：用本人帳號跑的程式丟的紙條，服務收不到（這是隔離，不是 bug）。

## 待實測（真機或沙盒，不在開發機上做）

- 標準帳號、管理員帳號（UAC 開）各自 `service install`：UAC 只跳一次；`sc qc SYNOX-…` 的 `SERVICE_START_NAME`＝`NT SERVICE\SYNOX-…`；`doctor` 在服務裡印「開機服務的專用身分」，綁定的服務、收件夾不是 `blocked-elevated`。
- 重開機不登入：Telegram 有回、網頁開得起來；登入後托盤出現、變綠。
- 服務帳號讀不到時（`.venv` 指到的 Python、SYNOX 資料夾）的錯誤訊息；`icacls` 的 `(OI)(CI)` 有沒有套到既有的子檔。
- 保管箱交棒：第一次啟動後 `service-handoff.key` 不見、`.synox.key.svc` 在；本人的命令列與服務都讀得到同一份設定。
- 服務在跑時雙擊桌面捷徑：不會開第二支；`synox stop`、托盤「停止」不跳 UAC。
- 網頁「🔄 重新啟動」：NSSM 開回來；一鍵更新：服務停、換檔、服務回來、托盤回來。
- 一鍵更新換了 `.venv`（或 Python 換位置）之後服務帳號的權限還在不在；不在時 `service repair` 修得好。
- `service uninstall`：服務不見、ACL 拿掉、`%ProgramFiles%\SYNOX Service` 在沒有別的 SYNOX 服務時刪掉；之後 `autostart on` 可以開。
- 虛擬帳號預設有「以服務登入」權；設定檔建在哪裡。
