# ADR 0062：一台電腦一份 SYNOX——第二次下載交棒給原本那一份、登入連結只送給自己、清掉舊版留下的檔

- 日期：2026-12-08
- 編號：合進 main 時從 0056 改成 0062（0056 已給「讀說明書就載入工具」）。
- 狀態：已實作（分支 `claude/exciting-hawking-d1ik9u`；**沒在真的 Windows 上跑過**，見最後一節）
- 相關：[0003](0003-distribution-git-clone-and-installer.md)（發佈方式）、[0023](0023-updates-and-hotfixes.md)（Update.bat 換檔、`_previous`）、
  [0044](0044-data-migrations.md)（資料都有版本）、[0047](0047-web-update-and-deps-sync.md)（網頁更新）

## 背景（真的發生過）

擁有者把 SYNOX 裝在桌面、開著；之後又把新的 ZIP 下載到「下載」資料夾、再跑一次 Setup.bat。結果下載那一份「一直打不開」，
網頁顯示「登入連結不能用」，桌面那一份卻登得進去。原因：

1. 兩份都用 127.0.0.1:8830。桌面那一份先開、占著埠；下載那一份的網頁開不起來（有 Telegram 時程式照跑，只是沒有網頁）。
2. 下載那一份（精靈完成頁、Open-SYNOX.bat）把擁有者的一次性登入連結寫進**它自己的** `data/web_tokens.json`，打開 8830——
   回答的是桌面那一份，它不認得這個連結 → 403「登入連結不能用」。`web-login` 只檢查「埠上有人在聽」，沒檢查「是不是我」。
3. Setup.bat 完全不知道這台電腦已經有一份；精靈還把桌面捷徑、開機自動啟動、.synoxpack 都改指新的那一份，兩份開機時互搶。
4. 新的 ZIP 直接解在舊的上面時，舊版有、新版已經刪掉的程式檔會留著（Update.bat 的整份換檔沒有這個問題）。

## 決定

### 1. 登入連結只送給「這個資料夾」的 SYNOX

- 網頁介面開起來時寫 `data/web_alive.json`（`version: 1`，這次開機的代號 boot、埠、pid）。`/alive`（本來就有、不用登入）回同一個 boot。
- `instances.port_state`：埠上的 boot＝自己的＝`ours`；沒有人聽＝`free`；其他＝`other`（別的資料夾、舊版沒有 `/alive`、別的程式）。
  代號對不上但聽埠的 pid（Windows `netstat -ano`；狀態欄會翻譯，所以看「遠端 0.0.0.0:0」）就是自己 `host.lock` 的 pid＝`ours`（舊程式碼開的自己）。
- `synox web-login`（Open-SYNOX.bat、桌面捷徑）：`other` 時**不發連結**，說出是哪一份（`instances.holder`：pid 對各份的 `host.lock`，或 boot 對 `web_alive.json`），
  問一次（Enter＝好）要不要關掉它；關了之後，這一份如果是「開著但網頁沒開」就重開。等待時也要 `state != other` 才發連結。
- 精靈完成頁：開 Start.bat 之前先查，`other` 就跳視窗問要不要關掉；連結改成等到 `ours` 才開（以前固定 6 秒後就開）。

### 2. Setup.bat 先找這台電腦上的別的 SYNOX，交棒而不是裝第二份

- 來源（bootstrap.ps1 `Find-OtherSynox`，只看不動）：使用者登記檔 `%LOCALAPPDATA%\SYNOX\installs.json`、正在跑的 `python -m synox`
  （`Win32_Process` 的執行檔往上找）、桌面與啟動資料夾的 `SYNOX.lnk`／`SYNOX.cmd`、`.synoxpack` 的開啟指令、桌面／文件／使用者資料夾／下載／
  `%LOCALAPPDATA%\Programs` 往下兩層。條件：有 `Start.bat`、程式、`config.json`、`.venv`（`_previous\`、暫存都沒有 `config.json`）。
- 找到了（語言選完、還沒動任何東西之前）：**Enter＝用這次下載的檔案更新原本那一份**；N＝在這裡另外裝（先關掉原本那一份；裝好之後捷徑改指這裡）；Q＝結束。
  沒有人在看（輸入被導向）＝照舊在這裡裝、不動原本那一份。.exe 安裝程式來的不走這一步。
- 交棒＝`setup\update.ps1 -Into <原本的資料夾> -Yes`（用**下載這一份**的腳本）：把下載這一份 `$Keep` 以外的程式檔複製到原本那份的
  `data\update\folder-<時間>\stage\SYNOX`，走 Update.bat 同一個 `Invoke-Swap`（停 SYNOX → 舊檔進 `_previous\` → 換 → 重裝套件 → 檢查版本 → 不對自動退回 → 開 SYNOX）。
  下載的比原本的舊＝先問（`-Yes` 時直接不換）。git clone、.exe 裝的原本那一份照舊拒絕（叫人用 git pull／新的安裝程式）。
- 交棒之後這個下載的資料夾用不到了：沒裝過（沒有 `config.json`）＝問要不要刪（Enter＝刪）；裝過（有自己的設定與資料）＝要打 `DELETE` 才刪。
  刪法：視窗關掉之後，看不見的 cmd 重試一分鐘 `rmdir /s /q`。

### 3. `synox install-here`：這一份是這台電腦現在用的

Setup.bat 裝好套件之後、Update.bat（含交棒）換好檔之後叫。失敗不擋安裝。

- **清掉舊版留下的檔**（`instances.tidy`）：`setup/files.txt`＝這一版發出去的每個檔（`scripts/make_manifest.py` 從 `make_zip` 的清單產生，
  `tests/test_install_instances.py` 檢查是最新的）。`data/install_files.json`（`schema_version: 1`）＝上次裝好時的清單。
  只刪「上次有、這次沒有」；`config.json`、`data/`、`packs/`、`.venv/`、`runtime/`、`tools/`、`wheelhouse/`、`__pycache__`、`*.egg-info`、`..`、絕對路徑一律不刪；
  使用者自己放的檔不在任何清單裡，所以不會被刪。沒有上次的清單（這之前裝的）：只清 `src/synox/` 底下這次清單沒有的檔。git clone 的不動。
  比較新的版本寫的記錄（`schema_version` 更大）＝不讀、不覆蓋。
- 桌面捷徑、開機自動啟動、.synoxpack 的點兩下如果**指著別的** SYNOX 資料夾，改指這一份（沒有的不新增：那是使用者在精靈選的）。
- 登記到 `installs.json`（`schema_version: 1`：`current`、`known` 最多 20 筆，只留還在的 SYNOX 資料夾），並說出這台電腦還有哪幾份。

### 4. Uninstall.bat 只拿掉這一份的東西、清乾淨執行時的殘留

- 桌面捷徑、開機自動啟動、.synoxpack 的點兩下：**指著這個資料夾的才刪**（以前不管指著誰都刪：在用不到的那一份按 Uninstall.bat，
  會把原本那一份的捷徑一起拿掉）。讀不出指著哪裡的舊捷徑照舊當作是這一份的。
- `env`／`all` 另外刪：`_previous\`（Update.bat 留的舊版）、`data\update\`（更新暫存）、每個 `__pycache__\`（`data\` 裡的不動）、
  `src\*.egg-info`、`build\`；並從 `installs.json` 拿掉這一份（空了就整個檔刪掉）。

### 5. 套件壞成一半新一半舊：開之前檢查、同版本重裝（`synox/envcheck.py`）

- 真的發生過：`cryptography` 的 Python 檔是新版、`_rust.pyd` 是舊版 → `ImportError: cannot import name 'fernet'`，所有指令都開不起來，
  精靈第二步讀保管箱時出錯、整頁空白。原因：`synox run` 的 `_deps_at_start` 在**已經載入 cryptography 的程序**裡跑 pip
  （註解說「還沒 import」並不對：讀設定就載入了），Windows 上被載入的 .pyd 被鎖住，pip 換到一半。
- `python -m synox.envcheck`（Start.bat、Open-SYNOX.bat 在開 SYNOX 之前；Setup.bat、`bootstrap.ps1 -Update` 裝完套件之後）：
  乾淨的程序、不 import 被檢查的套件；有編譯檔的套件逐檔比 RECORD 的 SHA256（自己讀 RECORD：新版 Python 的 `dist.files` 會略過不存在的檔；
  site-packages 外的啟動檔不看，安裝時會改寫），壞了就 `pip install --force-reinstall --no-deps <套件>==<版本>`（有 wheelhouse 就離線），
  再比一次；接著跑 `deps.sync`。修不好＝說明「Uninstall.bat 移除環境 → Setup.bat」、結束碼 3。
  實測（Linux 真的 venv）：把 `_rust.abi3.so` 換成別的內容 → 一般 `pip install cryptography` 只說 already satisfied、import 照樣當掉；envcheck 修好。
- `deps.sync`：要補的套件在這個程序的 `sys.modules` 裡（`packages_distributions` 對應）＝不跑 pip，記成 `busy`（不算失敗、不觸發 6 小時退避），交給下次開之前補。
- `synox` 指令碰到 site-packages 裡的 ImportError：印怎麼修、結束碼 3；精靈 `report_callback_exception` 跳視窗說明；`existing_telegram_token` 保管箱打不開＝當作沒填。

### 新的持久化資料（ADR 0044）

| 檔 | 版本 | 說明 |
|---|---|---|
| `D/web_alive.json` | `version: 1` | 短命（每次開機重寫），格式改了丟掉重建即可 |
| `D/install_files.json` | `schema_version: 1` | 上次裝好時的檔案清單；沒有＝舊版裝的（只清 `src/synox/`）；比較新＝不動 |
| `%LOCALAPPDATA%\SYNOX\installs.json`（其他系統 `~/.local/share/synox/`） | `schema_version: 1` | 不在 SYNOX 資料夾裡；讀不懂＝當作空的 |

## 沒做的／限制

- 不會把另一份的設定、資料、工具**搬**過來（選 N 另外裝時兩份資料各自留在自己的資料夾）。
- `netstat`、`Win32_Process`、捷徑讀寫、刪資料夾都是 Windows 專屬：Linux 上只用假的跑過測試。**擁有者要在 Windows 上實測**：
  桌面一份開著 → 下載新 ZIP 到「下載」→ Setup.bat → 按 Enter → 原本那一份更新、重開、下載資料夾被刪；以及現在這種「兩份都裝了」的狀態下點桌面捷徑。
- `setup/files.txt` 要跟著檔案一起改：新增、搬動、刪掉進 git 的檔之後跑 `python scripts/make_manifest.py`（測試會提醒）。
