# ADR 0080：啟動時自檢——發佈時簽好每個程式檔的雜湊，開機對一次，紅燈不開

- 日期：2026-12-29
- 狀態：**提案**（有程式：分支 `feat/integrity-selfcheck`；真機行為**待實測**，見「待實測」）
- 相關：[0023](0023-updates-and-hotfixes.md) §7（發佈簽章、同一把鑰匙）、[0062](0062-one-synox-per-computer.md)（`setup/files.txt`＝哪些是程式檔）、
  [0028](0028-pack-signatures-official-badge.md)＋`packs/lock.py`（工具的逐檔雜湊）、[0067](0067-local-service-bridge.md)（綁定指紋）、
  [0069](0069-named-workers.md)（`workers.lock`）、[0070](0070-autostart-supervisor-tray.md)／[0073](0073-boot-service-low-privilege.md)（資料夾權限、常駐與服務的開啟檢查）、
  [0044](0044-data-versions-and-migrations.md)（`data/selfcheck.json` 有版本）
- 程式：`src/synox/selfcheck.py`、`scripts/release.py`（`embed_signed_files`）、`__main__.py`（`run` 的開頭、`selfcheck` 指令）、
  `supervise.py`（`SELFCHECK_EXIT`）、`autostart.check_can_enable`、`service.check_can_install`、`doctor.py`、`datastore/core.py`（`SELFCHECK`）；
  測試 `tests/test_selfcheck.py`、`tests/test_update.py::test_release_sign_round_trip`
- 使用者看的說明：[../selfcheck.md](../selfcheck.md)
- 標籤：**已查證**（一手文件、讀過的原始碼）／**推測**／**待實測**

## 背景

資料夾權限檢查（0070、0073）擋的是「別的 Windows 帳號寫得進 SYNOX 資料夾」。但同一個帳號裡跑的任何程式本來就寫得進使用者資料夾，
所以真正的問題不是「放在哪裡」，而是「程式檔被背後改了，SYNOX 知不知道、會不會照跑」。

已經有的零件（**已查證**，讀原始碼）：

| 零件 | 保護什麼 | 缺什麼 |
|---|---|---|
| `release.json`＋`.sig`（Ed25519，公鑰寫在 `update/signing.RELEASE_PUBLIC_KEYS`） | 下載的 ZIP／EXE 整個檔；Update.bat 換檔前驗 | 裝好之後沒人再看 |
| `setup/files.txt`（0062） | 「哪些是程式檔」的清單 | 沒有雜湊 |
| `data/packs.lock` 第 3 版、綁定指紋（0067）、`data/workers.lock`（0069） | 每個工具、綁定、工作者：載入時（工具另外每次叫子程序前）對雜湊，不符＝不載入＋通知 | 已經在做；本體沒有對應的東西 |

## 別人怎麼做（摘要；完整研究在維護者的私有文件庫）

| 做法 | 檢查本身能不能被換掉 | 對 SYNOX |
|---|---|---|
| Python wheel 的 `RECORD` | 跟套件放同一個資料夾；規格沒說誰在什麼時候驗；不是安全機制（**已查證**：packaging.python.org） | 只能抓意外損壞 |
| Windows App Control（WDAC）／Authenticode | 政策在系統，一般帳號換不掉；但**不管 Python 指令碼**：「允許一個沒有 enlightened 的直譯器＝允許它跑的所有指令碼」（**已查證**：Microsoft Learn「App Control script enforcement」） | 用不上 |
| 檔案完整性監控（AIDE 等） | 手冊明說程式要裝在唯讀媒體、資料庫放在入侵者改不到的地方（**已查證**：AIDE 手冊） | 老實答案：基準與檢查要在被檢查的人改不到的地方 |
| TUF | 處理下載的凍結、回滾、金鑰外洩（**已查證**） | 回滾本版不處理 |
| `.pyc` 快取 | unchecked-hash 的 .pyc Python 直接跑、不看 .py（**已查證**：`py_compile.PycInvalidationMode`） | 只對 .py 不夠，要另外看 .pyc |

## 決定

1. **發版時簽一份檔案清單**（`scripts/release.py sign`，不多一個手動步驟）：照 ZIP 裡 `SYNOX/setup/files.txt` 列的每一個檔，
   用 **ZIP 裡實際的位元組**算 sha256，做成 `setup/signed-files.json`：
   `{"kind": "synox-signed-files", "format": 1, "version", "files": {"<相對路徑>": "<sha256>"}}`；
   用**發佈鑰匙**（跟 Update.bat 驗新版的同一把；不新增鑰匙）簽成 `setup/signed-files.json.sig`（base64 一行，跟 `release.json.sig` 同格式）。
   兩個檔**放進 ZIP**（之後才算 ZIP 的 sha256 寫進 `release.json`），也另寫一份到 `dist/` 上傳；`release.json` 多一欄
   `"signed_files": {"sha256": <清單的 sha256>, "asset": "signed-files.json"}`。不同種類的文件靠 `kind` 分開（清單不能當 release.json 用，反之亦然）。
2. **範圍**：`setup/files.txt` 列的檔＝發佈帶的程式檔（`src/`、`vendor/`、`setup/`、`.bat`、網頁的 html／js、文件）。
   不含 `config.json`、`data/`、`packs/`、`.venv/`、`runtime/`、`tools/`、`wheelhouse/`、`_previous/`（會變的、或另外有雜湊的）。
   另外看 `src/`、`vendor/`（Python 會從這裡 import）底下：**清單沒有的程式檔**（`.py .pyw .pyc .pyo .pyd .pth .dll .so .exe .bat .cmd .ps1 .psm1 .vbs .js`）、
   `__pycache__` 裡 **unchecked-hash 的 `.pyc`**（PEP 552 flags＝01）。
3. **什麼時候對**：`synox run` 讀完設定**之後、載入任何工具／AI／網頁之前**（`selfcheck.gate_at_start`）。約 700 個檔、13 MB，
   這台開發機約 0.6 秒（**已查證**：熱快取量的；冷開機**待實測**）。另外 `synox selfcheck`（只讀）、`synox doctor` 一行。
4. **結果與處理**：

   | 狀態 | 條件 | 處理 |
   |---|---|---|
   | 綠 `ok` | 清單簽章用**程式內建的公鑰**驗得過、版本＝裝著的版本、每個檔都一樣、沒有多的 | 照常開；`data/selfcheck.json` 記「這一版有清單」 |
   | 紅 `modified` | 有檔改過／少了／多出程式檔／unchecked .pyc | **不開**（`synox run` 回 3）；印改了哪些檔與怎麼修；寫安全紀錄 `selfcheck`（只記數量）|
   | 紅 `bad_signature` | 清單或簽章被改、只剩一半、格式不對、路徑有 `..` | 同上 |
   | 紅 `list_gone` | `data/selfcheck.json` 說這一版看過有效清單，現在不見了（或換成別版的） | 同上（刪清單不能把紅燈變黃燈；造一個 `.git` 也不能變「開發版」）|
   | 紅 `check_failed` | 有清單，但對檔時出錯 | 同上（不能說沒被改）|
   | 黃 `unsigned`／`stale` | 沒有清單（安裝程式裝的、沒簽的 ZIP、舊版）／清單是別的版本的而且沒看過這一版的 | 照常開；主控台印一行；網頁通知中心「⚠️ 安全警告」**同一版只說一次** |
   | `dev` | 沒有清單、有 `.git`（git clone、worktree）| 只記 log：從原始碼跑、自己改檔是常態，不警告 |
   | `no_layout` | 不是 `<root>/src/synox` 的版面（pip 裝進 site-packages） | 只記 log |

   紅燈時：**監工不重開**（結束碼 3＝`supervise.SELFCHECK_EXIT`，記 `last: selfcheck`、`gave_up`）；**開機服務也不重開**（`setup/service.ps1` 對結束碼 3 設
   `AppExit 3 Exit`，NSSM 讓服務停在「已停止」，其他結束碼照舊 `Default Restart`）；**登入時常駐（`autostart on`、精靈完成頁、
   `migrate_legacy`）與開機服務（`service install`）一律拒絕**（`check_can_enable` 的最後一關；`check_can_install` 在身分與資料夾權限之後、
   會寫檔的 NSSM 準備之前）。
   **沒有「略過自檢」的參數、環境變數或設定**；測試用的拋棄式公鑰只能由呼叫的人直接傳 `keys=[…]`，`SYNOX_UPDATE_TEST_PUBKEY` 這裡不看。
5. **修好的路只有一條**：下載同一版（或更新的）ZIP、解壓到新資料夾、Setup.bat、把 `config.json`、`data/`、`packs/` 搬過去（[../selfcheck.md](../selfcheck.md)）。
   不做「接受現在的檔」按鈕（那會變成最省事的繞過，見擁有者題目 2）。
6. **外部對帳**（不靠 SYNOX 的程式；「檢查本身被換掉」時唯一還算數的驗法）：[../selfcheck.md](../selfcheck.md)「外部對帳」——用 Windows 內建的
   PowerShell 算 `setup\signed-files.json` 的 sha256，跟 **GitHub 發佈頁上 `release.json` 的 `signed_files.sha256`** 比；再逐檔比清單。
   這一段的指令放在線上文件，**不要從可能被改過的 SYNOX 資料夾裡複製**。
7. **工具、綁定、工作者**：不另做一套。它們已經在載入時對各自的鎖（工具＝`packs.lock` 逐檔＋LiveCheck；綁定＝`binding_changes`；
   工作者＝`workers.lock`），不符就不載入＋通知（0028、0067、0069）。這份 ADR 只把「本體」補上同等級的檢查。
8. **資料**：`data/selfcheck.json`（`datastore.core.SELFCHECK`，版本 1；`version`、`list_sha256`、`told`、`at` 都是字串，0→1 拿掉不是字串的）。
   讀不到、看不懂、比這版新＝當作沒看過（只少了「清單不見了」那一道，**不會讓沒問題的變紅燈**）。

## 擋得住什麼、擋不住什麼（不要讓人以為萬無一失）

| 情境 | 擋得住？ | 說明 |
|---|---|---|
| 檔案意外損壞、防毒誤刪、解壓不完整 | ✅ | 少了／改過 |
| 有人或程式改了某個 `src/synox/*.py`、網頁的 js、`setup/*.ps1` | ✅（下次開機） | 被改的模組在自檢之前不會被 import，**不會跑** |
| 偷放 `sitecustomize.py`、`.pth`、多一個 .py 到 `src/`／`vendor/` | ✅ | 多出來的程式檔 |
| 放一個 unchecked-hash 的 `.pyc` 讓 Python 不看 .py | ✅ | |
| 改清單、補簽、刪清單、換成舊版的清單 | ✅ | 簽章對不上／記得這一版有過 |
| 已經在跑的 SYNOX，開著的時候被改 | ⚠️ 下次開機才抓到 | 開著時不重算（工具另外有 LiveCheck） |
| 同一個帳號的程式**改自檢本身**、改 `RELEASE_PUBLIC_KEYS`、改 `__main__.py` 跳過自檢、改 `data/selfcheck.json` | ❌ | **同帳號能改程式，就能改檢查程式**（AIDE、App Control 的文件都是這個結論）。只剩第 6 點的外部對帳，或擁有者題目 1 的「程式檔給另一個帳號擁有」 |
| 偽造跟原始碼一樣時間戳記與大小的 `.pyc` | ❌ | 要每次編譯或清快取才擋得住（擁有者題目 3） |
| `.venv` 裡的第三方套件、`runtime\python` 被改 | ❌ | 不在 `files.txt`；套件的 RECORD 也不是安全機制 |
| 退回到**舊的、有簽章的**整份 SYNOX（回滾攻擊） | ❌ | 清單與版本號都是舊的、都驗得過 |
| 系統管理員權限的惡意程式 | ❌ | 整台電腦都在它手上 |
| 安裝程式（exe）裝的、還沒更新過 | ⚠️ 黃燈 | 安裝程式在簽章之前就建好了，裡面沒有清單；第一次 Update.bat 之後才有（擁有者題目 4） |

## 不做的事

- 不新增鑰匙（用發佈鑰匙）；不在 repo 放清單（清單只在發佈物裡）；不寫任何「略過」的開關。
- 不做 App Control／AppLocker 政策、不簽 python.exe、不改成裝在 Program Files（另一個量級，見擁有者題目 1）。
- 不給鎖檔（`packs.lock`、`workers.lock`）加封條（擁有者題目 5）。
- 開著的時候不定時重算本體（工具已有 LiveCheck；本體重算抓到了也只能停，下次開機一樣會抓到）。

## 要擁有者決定的（先照最嚴的做）

1. 長期要不要「程式檔給另一個帳號擁有」（裝在 Program Files，或交給開機服務的虛擬帳號擁有、本人只能讀）？這才是真正換不掉的。代價：安裝與更新要 UAC。建議：先不做，等開機服務穩定再評估。
2. 要不要「接受現在的檔」（本人在電腦前打 yes，讓改過的照樣開）？建議：不要（目前沒有）。
3. 要不要每次開機清掉 `src\` 的 `__pycache__`（擋偽造時間戳記的 .pyc；每次開機多幾秒）？建議：先不要，等量過時間再說。
4. 安裝程式（exe）沒有清單：(a) 維持黃燈到第一次更新（目前）；(b) 改成簽完再建 exe；(c) 安裝時從發佈頁抓清單（要連網）。建議 (a)，下一輪再做 (b)。
5. 要不要給 `packs.lock`、`workers.lock` 加 HMAC 封條（擋「用記事本改鎖檔補簽」）？建議：先不做（同帳號的程式解得開保管箱金鑰，**推測**），記為下一步。
6. 黃燈（沒有清單）時要不要也拒絕開登入時常駐／開機服務？目前**不拒絕**（否則安裝程式裝的人都開不了），建議維持。

## 待實測

- 冷開機時自檢花多久（目前只量過熱快取 0.6 秒）。
- 真的發一版（簽章在家做）：解開的 ZIP 是綠燈；改一個 .py 是紅燈、Start.bat 視窗看得到原因；監工不重開；`autostart on` 被拒。
- 開機服務（NSSM）遇到結束碼 3：**已處理**（整合分支 `integration/alpha9`）——原本 `AppExit Default Restart` 會照節流一直重開、每次都是紅燈；
  現在 `setup/service.ps1` 安裝時多設 `AppExit 3 Exit`（測試 `tests/test_service.py::test_exit_code_3_is_not_restarted_by_nssm`）。
  那支檔裡釘的是 NSSM 的雜湊（跟 `service.NSSM_EXE_SHA256` 一致，有測試），這次沒有變。`repair` 照舊不動服務設定：
  這一條之前就裝好的服務要移除再裝才拿得到。**待實測**：真機改一個 .py 後重開機，服務停在「已停止」、事件檢視器看得到 nssm 說結束碼 3 不重開。
- 外部對帳的 PowerShell 片段在 Windows PowerShell 5.1 跑得出跟 `synox selfcheck` 一樣的總指紋。
