# 程式檔自檢：SYNOX 每次開起來，先確認自己沒被偷偷改過

規格與理由在 [adr/0080](adr/0080-startup-selfcheck.md)。這一頁講你會看到什麼、紅燈怎麼辦、怎麼不靠 SYNOX 自己對一次。

## 1. 三十秒看懂

- 每一版 SYNOX 發佈時，維護者用**發佈鑰匙**（跟 Update.bat 驗新版的同一把）簽一份「每個程式檔的指紋」清單，放在 ZIP 裡的
  `setup\signed-files.json`（＋`.sig`）。
- SYNOX 每次開起來，在載入任何工具、AI、網頁**之前**，重算一次每個程式檔的指紋、跟清單比。大約一秒內。
- 你裝的工具、連接的本機服務、有名字的工作者**本來就有**自己的指紋，載入時各自比（被改過的不載入、會通知你）；這一頁講的是 SYNOX 本體。

| 你看到 | 意思 | SYNOX 會 |
|---|---|---|
| ✅ 程式檔自檢：N 個檔都跟 X 發佈時簽好的清單一樣 | 沒被改過 | 照常開 |
| ⚠️ 這一份 SYNOX 沒有簽好的檔案清單 | 用安裝程式（exe）裝的、或很舊的版本、或沒簽的 ZIP | 照常開，只說一次。下次用 Update.bat 更新就會有 |
| ⚠️ 簽好的清單是 A 的、裝著的是 B | 手動把新版解壓在舊版上，新版沒有清單 | 照常開 |
| ℹ️ 從原始碼（git clone）跑 | 開發者的 SYNOX | 不檢查 |
| ❌ SYNOX 的程式檔跟發佈時簽好的清單不一樣 | 有檔被改過、少了，或 `src\`、`vendor\` 多了程式檔 | **不開**；監工不會再開它（開機服務也一樣停在「已停止」）；登入時常駐、開機服務都開不了 |
| ❌ 簽好的檔案清單簽章對不上／不見了 | 清單本身被動過 | **不開**（同上） |

看細節：`.venv\Scripts\python.exe -m synox selfcheck`（列出每一個不一樣的檔；只看，不改任何東西）；`synox doctor` 也有一行。

## 2. 紅燈怎麼辦

1. **不是你改的**＝可能有程式動過這台電腦上的 SYNOX。先不要用它；跑一次防毒；如果 SYNOX 接了 Telegram、AI 金鑰，考慮換掉那些 token 與密碼。
2. **修好**（只有這一條路，沒有「略過」的開關）：
   1. 到 GitHub 發佈頁下載同一版（或更新的）`SYNOX-<版本>.zip`。
   2. 解壓到**新的資料夾**，雙擊 `Setup.bat`。
   3. 把舊資料夾的 `config.json`、`data\`、`packs\` 複製到新的資料夾（覆蓋），再開 SYNOX。
   4. 舊資料夾確認不用了再刪。
3. 想自己確認是哪些檔、或想確認 SYNOX 的自檢本身沒被換掉：照第 3 節做。

## 3. 外部對帳（不靠 SYNOX 的程式）

自檢是 SYNOX 自己的程式在做。如果有東西連自檢都改了，它會說「沒問題」——同一個 Windows 帳號能改程式，就能改檢查程式，
這是所有「程式自己檢查自己」的做法都逃不掉的（[adr/0080](adr/0080-startup-selfcheck.md)「擋不住」）。
這一節用的是 **Windows 內建的 PowerShell** 和 **GitHub 發佈頁**，兩樣都不在 SYNOX 資料夾裡。

**這一段指令請從線上的這一頁複製（GitHub 上的 docs/selfcheck.md），不要從你電腦上的 SYNOX 資料夾裡的這份複製**——那一份也可能被改過。

1. 打開 GitHub 上**你裝的那一版**的發佈頁，下載 `release.json`，用記事本打開，找到 `"signed_files"` 底下的 `"sha256"`（64 個字）。
2. 開「Windows PowerShell」（開始功能表搜尋），貼上下面這段。第一行改成你的 SYNOX 資料夾：

   ```powershell
   $root = 'C:\SYNOX'                                   # ← 改成你的 SYNOX 資料夾
   $list = Join-Path $root 'setup\signed-files.json'
   (Get-FileHash -Algorithm SHA256 -LiteralPath $list).Hash.ToLower()
   $doc = [IO.File]::ReadAllText($list, [Text.Encoding]::UTF8) | ConvertFrom-Json
   $bad = 0
   foreach ($p in $doc.files.PSObject.Properties) {
     $f = Join-Path $root ($p.Name -replace '/', '\')
     if (-not (Test-Path -LiteralPath $f)) { "MISSING  $($p.Name)"; $bad++; continue }
     if ((Get-FileHash -Algorithm SHA256 -LiteralPath $f).Hash.ToLower() -ne $p.Value) { "CHANGED  $($p.Name)"; $bad++ }
   }
   "different files: $bad"
   ```

3. 看結果：
   - 印出來的**第一行**要跟第 1 步的 `sha256` 一字不差——對上了，清單就是維護者簽的那一份（不用驗簽章：GitHub 上的 release.json 本身有簽，
     而且你是從 GitHub 直接看的）。對不上＝清單被換過。
   - 最後一行 `different files: 0`＝每個程式檔都跟發佈時一樣；有 `CHANGED`／`MISSING` 的就是被改過／不見的檔。
   - `synox selfcheck` 印的「總指紋」應該跟第一行一樣；不一樣＝SYNOX 的自檢本身被動過。

這一段只讀檔案、不改任何東西、不連網。

## 4. 它擋不住的（請不要當成萬無一失）

- 用你的帳號在跑的惡意程式，可以連自檢一起改（所以有第 3 節）。真正改不了的做法是讓程式檔歸另一個帳號擁有（例如裝在 Program Files），目前沒有這樣做。
- `.venv` 裡的套件、`runtime\python` 不在清單裡。
- 有心人可以退回一整份**舊的、有簽章的** SYNOX（清單也是舊的，驗得過）。
- SYNOX 開著的時候被改，要到下次開機才會發現。
- 系統管理員權限的惡意程式什麼都能改。

## 5. 給維護者

- 不用多做任何事：`scripts/release.py sign` 會自動把清單放進 ZIP、另寫 `dist\signed-files.json(.sig)`、在 `release.json` 記清單的 sha256；
  上傳時照 [release-playbook.md](release-playbook.md) 第 1 節第 6 步多傳那兩個檔。
- 清單的範圍是 `setup/files.txt`（`scripts/make_manifest.py`）；新增、搬動、刪掉進 git 的檔之後照舊跑 `make_manifest.py`，自檢就跟著對。
- 自檢沒有略過的參數、設定或環境變數；測試用拋棄式金鑰直接傳 `keys=[…]`（`tests/test_selfcheck.py`）。
