# 開機服務（NSSM）：開機就跑、不用登入

決定與理由在 [ADR 0073](adr/0073-boot-service-low-privilege.md)。這頁是給使用者的說明（服務模式下托盤選單的「說明」打開的就是這頁）。

## 這是什麼，跟「登入時常駐」差在哪

| | [登入時常駐](autostart.md) | 開機服務（這頁） |
|---|---|---|
| 什麼時候開始跑 | 你登入 Windows 之後 | 開機就跑，**不用登入** |
| 用誰的身分 | 你自己（一般權限） | Windows 自己管的**專用帳號** `NT SERVICE\SYNOX-…`（不是系統管理員、沒有密碼） |
| 裝的時候要系統管理員嗎 | 不用 | 要按一次「是否允許」（UAC） |
| 要下載別的程式嗎 | 不用 | 要你自己準備官方的 NSSM（SYNOX 不會自己下載） |
| 提醒視窗、要在電腦上跳出來的確認 | 可以 | **不行**（服務沒有桌面） |
| AI 用「Claude 訂閱登入」 | 可以 | 服務的帳號讀不到你的登入：請改用 API 金鑰 |

**兩個只能開一個。** 大部分人用「登入時常駐」就夠了；只有真的需要「停電重開、沒人登入也要能用 Telegram 叫它」才裝服務。

## 先準備 NSSM（只要一次）

NSSM 是把一般程式包成 Windows 服務的小工具。SYNOX **不會**自己下載它：

1. 從官方網站下載 `nssm-2.24-101-g897c7ad.zip`（https://nssm.cc/ci/nssm-2.24-101-g897c7ad.zip）。
2. 在 SYNOX 資料夾裡建一個 `tools\nssm\` 資料夾，把**整個 zip** 放進去（不用解壓縮）。
   也可以只放 zip 裡的 `win64\nssm.exe`。
3. 裝的時候 SYNOX 會比對官方的 SHA-256；對不上（版本不同、檔案壞了、被換過）就不裝。

## 怎麼裝

1. 先確認 SYNOX 放在你自己的使用者資料夾底下（例如「文件」裡）。放在 `C:\` 底下這種別的帳號也寫得進去的地方會被拒絕（原因同登入時常駐）。
2. 在 SYNOX 資料夾的空白處按住 Shift＋右鍵 →「在這裡開啟 PowerShell 視窗」。**不要**用「以系統管理員身分執行」。
3. 執行：

   ```
   .venv\Scripts\python.exe -m synox service install
   ```

4. 看完說明，輸入 `yes` 再按 Enter。Windows 會問一次「是否允許這個 App 變更你的裝置」，按「是」。

它會：停掉現在開著的 SYNOX、關掉「登入時常駐」（如果開著）、把服務裝好並啟動、在「啟動」資料夾放一個只開托盤的小檔案。
安裝精靈的最後一頁也有「改裝成開機服務」那一格（跟「開機後自動啟動」二選一），檢查一模一樣。

## 看狀態、停、開

```
.venv\Scripts\python.exe -m synox service status
.venv\Scripts\python.exe -m synox service stop
.venv\Scripts\python.exe -m synox service start
```

- 停止、啟動不會跳 UAC（裝的時候只給了你「啟動／停止」這個服務的權限）。
- 停止之後它不會自己再開；**下次開機還是會跑**。要永遠不跑請移除。
- `Stop.bat`、托盤的「停止」、網頁設定頁都看得到它；網頁**不能**停服務（只能重新啟動），要停請用托盤或上面的指令。
- 系統匣的「S」：綠＝在跑、灰＝停了、黃＝正在開／停／更新。點兩下＝打開網頁介面（15 分鐘內有效、只能用一次的登入連結）。

## 移除

```
.venv\Scripts\python.exe -m synox service uninstall
```

Windows 會再問一次「是否允許」。設定、資料都不會動。之後要「登入時常駐」：`synox autostart on`。
用 `Uninstall.bat` 移除整個 SYNOX 時，它會先移除服務（也會問一次「是否允許」）。

## 常見問題

**為什麼不用我自己的帳號跑服務？** 你的帳號如果是系統管理員，服務登入會拿到**完整的**系統管理員權限（UAC 不管服務），
等於一支會接網路訊息、會叫 AI 的程式拿著整台電腦的權限。專用帳號沒有這些權限，也沒有密碼要記。

**保管箱的密碼、Token 怎麼辦？** 安裝時 SYNOX 把保管箱的金鑰交給服務一次，服務用它自己的帳號重新包好、刪掉交棒檔。
之後你在命令列、服務在背景，讀的是同一個保管箱。`synox service status` 若一直說「交棒檔還在」，表示服務還沒成功啟動過。

**服務開不起來？** 看 `data\logs\service-install.log` 與 Windows「事件檢視器」裡 nssm 的紀錄。常見原因：更新換了檔或換了
Python、資料夾權限被改過——執行 `.venv\Scripts\python.exe -m synox service repair`（按一次「是否允許」）重新給服務帳號權限；
SYNOX 資料夾被搬走了就移除再裝一次。服務自己停在「已停止」、不再重開，多半是程式檔自檢紅燈（檔案跟發佈時不一樣）：
跑 `.venv\Scripts\python.exe -m synox selfcheck` 看是哪些檔，照 [selfcheck.md](selfcheck.md) 修好再啟動。

**這台還有別份 SYNOX 的服務？** `synox service status` 與 Setup.bat 會提醒（一台只該有一份）：到那一份的資料夾 `service uninstall`。

**一直有兩個 SYNOX？** 不會：服務在跑時，桌面捷徑只會打開網頁、不會再開一支；你自己開著的 SYNOX 在跑時，服務會等它關掉才接手。
