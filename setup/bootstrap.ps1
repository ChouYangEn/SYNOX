# bootstrap.ps1 — Setup.bat 叫的安裝步驟（UTF-8 有 BOM：PowerShell 5.1 沒 BOM 會當成 cp950）。
# 0. 先選語言（lang.ps1），每次都問、而且是第一個畫面：-Lang／SYNOX_LANG 直接用、不問；否則一定問（按 Enter＝上次選的
#    lang.txt，沒有就是 Windows 的顯示語言）；輸入被導向或 -Update 不問。存進 lang.txt，再用 --lang 交給精靈。
#    接著印「先說清楚」，再問一題：按 Enter 照建議（推薦），輸入 C 自訂（Setup.bat -Custom＝直接進自訂）。
#    建議＝只準備好 SYNOX 本身＋入門教學，開機自動啟動；工具等看完教學再自己挑。自訂可以改：開機自動啟動、
#    裝 Claude Code（這台沒有才裝）、全部工具都裝（不建議）。輸入被導向（沒有人在看）時照建議、不問。
# 1. Python（docs/adr/0003 附記「預設用 SYNOX 自己的 Python」）：
#    預設＝SYNOX 自己的 Python，全部放在 SYNOX 資料夾的 runtime\python 裡，不改 PATH、不寫登錄檔、不要管理員、
#      不碰 Conda／Microsoft Store／其他 Python。runtime\python 已經有（安裝程式附的，或上次下載的）就直接用；
#      沒有就下載 python-build-standalone 的 CPython（網址與 SHA256 都釘死，跟安裝程式附的是同一個檔案），
#      用 Windows 內建的 tar.exe 解到 runtime\python。檢查碼不對＝刪掉下載的檔案、停下來，不會改用別的來源。
#      不用 uv，也不用 python.org 的可攜版（沒有視窗元件）。
#    進階＝Setup.bat -UseSystemPython：照舊的順序找這台電腦的 Python（runtime\python → py 啟動器 → PATH 上的 python →
#      %LOCALAPPDATA%\Programs\Python → winget → 都沒有才用 SYNOX 自己的），但絕不挑 Microsoft Store 的 WindowsApps 捷徑
# 2. python -m venv 建 .venv → 裝相依：有 wheelhouse\ 就離線裝（--no-index）；有 requirements.lock 就照鎖定的版本裝；
#    都沒有才照 pyproject 的範圍裝（docs/adr/0003；lock 與 wheelhouse 由 scripts/lock_deps.py 在發佈機產生）→ pip install -e .
# 3. 照第 0 步的選擇做（Invoke-SetupPlan），再打開安裝精靈（pythonw，沒有黑色視窗）；這個 Python 沒有 tkinter
#    就在這個視窗跑文字版 `synox init`
# 重跑是安全的：已經有 .venv 就直接更新套件、打開精靈（要換 Python：Uninstall.bat env，再跑 Setup.bat）。
#    這個資料夾的 SYNOX 正在跑：先關掉（換套件時檔案不會被占著；精靈最後會再開）。
# 一台電腦一份 SYNOX（Find-OtherSynox／Invoke-OtherSynox）：語言選完、還沒動任何東西之前，先找這台電腦上**別的資料夾**
#    裝好的 SYNOX（使用者資料夾的登記檔、正在跑的 SYNOX、桌面捷徑、開機自動啟動、.synoxpack 的點兩下、桌面／下載／文件
#    往下兩層）。找到了就問：Enter＝用這次下載的檔案更新原本那一份（setup\update.ps1 -Into：設定、資料、工具都在原本那裡，
#    程式檔走 Update.bat 同一條換檔）；N＝在這裡另外裝（先關掉原本那一份，捷徑改指這裡）；Q＝結束。
#    以前沒有這一步：桌面一份在跑、下載又裝一份，兩份搶同一個埠，新那一份的登入連結送到舊那一份 →「登入連結不能用」。
#    交棒之後這個下載的資料夾就用不到了：還沒裝過（沒有 config.json）＝問要不要刪（Enter＝刪）；裝過＝要輸入 DELETE 才刪。
# 裝好之後跑 `synox install-here`：清掉舊版留下的程式檔（setup\files.txt）、捷徑指回這一份、登記這一份。
# -Update（setup\update.ps1 換完新版、套件需求變了時叫）：只建／更新 .venv 的套件，不問問題、不登記檔案關聯、不開精靈。
# 這個程序（和它開的精靈）先清掉 Conda／PYTHONHOME／PYTHONPATH 這類變數（Clear-PythonEnv），只影響這一次，不改 Windows 的設定。
param([string]$Lang = '', [switch]$UseSystemPython, [switch]$Custom, [switch]$Update)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root
. (Join-Path $PSScriptRoot 'lang.ps1')
# 語言一定是第一個畫面：這行之前什麼都不印（沒有標題、沒有 Conda 提示、沒有 [SYNOX] 字樣）。每次跑 Setup.bat 都問，
# 按 Enter＝上次選的（lang.txt）；-Lang／SYNOX_LANG（.exe 安裝程式交棒、自動化）不問；-Update（Update.bat）不問。
$LangCode = Resolve-SynoxLang $Root $Lang -SaveOverride -EveryTime -NoAsk:$Update
Import-SynoxText $LangCode
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$Venv = Join-Path $Root '.venv'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'
$VenvPyw = Join-Path $Venv 'Scripts\pythonw.exe'
$Runtime = Join-Path $Root 'runtime'
$PythonDir = Join-Path $Runtime 'python'
# SYNOX 自己的 Python：python-build-standalone（https://github.com/astral-sh/python-build-standalone）的
# install_only_stripped（Windows x64：python.exe、pip、venv、tkinter＋Tcl/Tk 8.6 都在裡面；去掉除錯符號，約 22 MB）。
# 網址與 SHA256 都釘死；SHA256 跟那個 release 的 SHA256SUMS 那一行一樣，也實際下載算過。換版本時這四行一起換，
# 並更新 tests/test_private_python.py。安裝程式（scripts/stage_installer.py）讀的也是這四行，所以兩邊是同一個 Python。
$PythonVersion = '3.12.16'
$PythonBuild = '20261026'
$PythonSha256 = '1f2ab53880fc67ea323398c6388e05af28addc99a8e389209f08a51fdff4b149'
$PythonUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/$PythonBuild/cpython-$PythonVersion%2B$PythonBuild-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
# 只有 .tar.gz（這個專案的 Windows 版沒有 .zip）：PowerShell 5.1 的 Expand-Archive 只會解 zip，所以用 Windows 10 1803
# 以後內建的 tar.exe。寫完整路徑，不用 PATH 上的 tar（Git 附的 GNU tar 會把 C: 當成遠端主機）。
$WindowsTar = Join-Path $env:SystemRoot 'System32\tar.exe'
# Claude Code 的官方安裝指令：跟精靈「一鍵安裝」同一行（src/synox/wizard/logic.py 的 CLAUDE_INSTALL_PS）
$ClaudeInstallPs = 'irm https://claude.ai/install.ps1 | iex'

function Say([string]$Text) { Write-Host "[SYNOX] $Text" }

function Test-Python([string]$Exe, [string[]]$Pre) {
    try {
        & $Exe @Pre -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Test-StoreAlias([string]$Path) {
    # Microsoft Store 的 python 捷徑（沒裝時一執行就打開商店）與商店版 Python 都在 ...\WindowsApps\ 底下
    return ("$Path" -like '*\WindowsApps\*')
}

function Test-OldEmbedded([string]$Dir) {
    # python.org 的可攜版（embeddable）有 python3XX._pth：沒有 tkinter、沒有 venv。舊版的 Setup.bat 和安裝程式裝過這種
    return [bool](Get-ChildItem -LiteralPath $Dir -Filter 'python*._pth' -ErrorAction SilentlyContinue | Select-Object -First 1)
}

function Find-OtherPythons {
    # 這台電腦已經有的 Python（只看、不動）：要在 Clear-PythonEnv 之前叫，CONDA_PREFIX／CONDA_EXE 是線索
    $found = @()
    if ($env:CONDA_PREFIX -or $env:CONDA_EXE -or (Get-Command conda -ErrorAction SilentlyContinue)) {
        $found += (Tr 'found_conda')
    }
    if ($env:LOCALAPPDATA -and (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\python.exe'))) {
        $found += (Tr 'found_store_alias')
    }
    $other = @(Get-Command -Name py, python, python3 -CommandType Application -All -ErrorAction SilentlyContinue |
               Where-Object { -not (Test-StoreAlias $_.Source) })
    if ($other.Count -or ($env:LOCALAPPDATA -and (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'Programs\Python')))) {
        $found += (Tr 'found_other_python')
    }
    return $found
}

function Clear-PythonEnv {
    # 只清這個程序的：別人的 Python 設定不能漏進 SYNOX 的 Python（Start.bat 等用 setup\clean-python-env.bat 做同一件事）
    $names = @('PYTHONHOME', 'PYTHONPATH', 'PYTHONSTARTUP', 'PYTHONUSERBASE', 'PYTHONEXECUTABLE', 'VIRTUAL_ENV',
               '__PYVENV_LAUNCHER__', '_CE_CONDA', '_CE_M', 'PIP_USER', 'PIP_TARGET', 'PIP_PREFIX')
    foreach ($n in $names) { Remove-Item -LiteralPath "Env:$n" -ErrorAction SilentlyContinue }
    Get-ChildItem Env: | Where-Object { $_.Name -like 'CONDA_*' } |
        ForEach-Object { Remove-Item -LiteralPath "Env:$($_.Name)" -ErrorAction SilentlyContinue }
    $env:PYTHONNOUSERSITE = '1'
}

# ── 先說清楚、建議／自訂 ───────────────────────────────────────────

function Test-Interactive {
    # 輸入被導向（自動測試、沒有人在看）就不問，照建議
    try { return (-not [Console]::IsInputRedirected) } catch { return $true }
}

function Show-SetupIntro {
    Write-Host ''
    Say (Tr 'intro_title')
    foreach ($key in @('intro_1', 'intro_2', 'intro_3')) { Write-Host "        - $(Tr $key)" }
}

function Test-FromExeInstaller {
    # .exe 安裝程式（setup/installer/synox.iss）已經問過建議／自訂，結果寫在 installer-choices.json（synox.wizard.logic.installer_choices）
    try {
        $data = Get-Content -LiteralPath (Join-Path $Root 'installer-choices.json') -Raw -Encoding UTF8 | ConvertFrom-Json
        return ($data.source -eq 'exe-installer')
    } catch { return $false }
}

function Read-SetupPlan([bool]$GoCustom) {
    # 建議（按 Enter）＝只準備好 SYNOX＋入門教學、開機自動啟動；Claude Code 和全部工具都不裝（工具看完教學自己挑）。
    # 自訂的預設值跟建議一樣：一路按 Enter 結果相同。
    $plan = @{ Custom = $false; Autostart = $true; ClaudeCode = $false; AllTools = $false }
    if ($FromExe) {
        # .exe 裝的：不再問一次。開機啟動、Claude Code 安裝程式已經照使用者選的做了；「全部官方工具」由精靈完成頁照
        # installer-choices.json 裝。這裡全部不動（Autostart 也關掉，免得文字版再放一個 SYNOX.cmd 進啟動資料夾）。
        $plan.Autostart = $false
        return $plan
    }
    if (-not (Test-Interactive)) { return $plan }
    if (-not $GoCustom) {
        Write-Host ''
        Write-Host "  Enter = $(Tr 'plan_recommended')"
        Write-Host "  C     = $(Tr 'plan_custom')"
        $answer = "$(Read-Host (Tr 'plan_question'))".Trim()
        if ($answer -notmatch '^[cC]') { return $plan }
    }
    $plan.Custom = $true
    $items = @(@{ Key = 'Autostart'; Text = (Tr 'custom_autostart') },
               @{ Key = 'ClaudeCode'; Text = (Tr 'custom_claude') },
               @{ Key = 'AllTools'; Text = (Tr 'custom_all_tools') })
    while ($true) {
        Write-Host ''
        Say (Tr 'custom_title')
        for ($i = 0; $i -lt $items.Count; $i++) {
            $mark = if ($plan[$items[$i].Key]) { '[x]' } else { '[ ]' }
            Write-Host ('  {0}) {1} {2}' -f ($i + 1), $mark, $items[$i].Text)
        }
        $answer = "$(Read-Host (Tr 'custom_prompt'))".Trim()
        if (-not $answer) { return $plan }
        $n = 0
        if ([int]::TryParse($answer, [ref]$n) -and $n -ge 1 -and $n -le $items.Count) {
            $key = $items[$n - 1].Key
            $plan[$key] = -not $plan[$key]
        }
    }
}

function Install-ClaudeCode {
    # 只有自訂裡勾了才會走到這裡。這台已經有 claude 就不裝；沒有就另開一個視窗跑官方安裝指令（裝在使用者自己的資料夾，
    # 不在 SYNOX 資料夾裡、不要管理員），跟精靈的「一鍵安裝」一樣。
    $found = ''
    try { $found = "$(& $VenvPy -c "from synox.llm.claude_code import find_claude; print(find_claude() or '')" 2>$null)".Trim() } catch { }
    if ($found) { Say (Tr 'claude_found' $found); return }
    Say (Tr 'claude_opening')
    try {
        Start-Process -FilePath 'powershell.exe' -ArgumentList "-NoExit -NoProfile -ExecutionPolicy Bypass -Command `"$ClaudeInstallPs`""
    } catch { Say (Tr 'claude_failed' $_.Exception.Message) }
}

function Enable-Autostart {
    # 文字版設定（沒有精靈的完成頁可以勾）才用：跟 `synox autostart on` 同一條（工作排程器「登入時」＋監工；ADR 0070、
    # src/synox/autostart.py）。它自己說明、等使用者在這個視窗打 yes；拿著系統管理員權限、別的帳號寫得進 SYNOX 資料夾就拒絕並
    # 說怎麼修（改用桌面捷徑手動開）。開好時收掉舊的「啟動」資料夾捷徑。不再自己放 SYNOX.cmd 進「啟動」資料夾。
    # Start-Process -NoNewWindow：沿用這個主控台（輸入、輸出都是這個視窗），問題與 yes 才看得到、打得進去
    try {
        $p = Start-Process -FilePath $VenvPy -ArgumentList @('-m', 'synox', 'autostart', 'on') -WorkingDirectory $Root -NoNewWindow -Wait -PassThru
        if ($p.ExitCode -eq 0) { Say (Tr 'autostart_on' 'SYNOX (Task Scheduler)'); return }
    } catch { }
    Say (Tr 'autostart_failed')
}

function Invoke-SetupPlan($Plan) {
    # 精靈完成頁「開機自動啟動」那一格的預設勾選（src/synox/wizard/pages.py 讀這個變數；使用者在那裡還能改）
    $env:SYNOX_SETUP_AUTOSTART = if ($Plan.Autostart) { '1' } else { '0' }
    if ($Plan.ClaudeCode) { Install-ClaudeCode }
    if ($Plan.AllTools) {
        # TODO(工具庫／教學包)：「全部工具都裝」還沒有做。一次裝完整個工具庫（每個工具一樣先看安全報告、核准）的流程
        # 做好之後接在這裡，例如 & $VenvPy -m synox tools install <全部> 。現在只說一聲、不裝。
        Say (Tr 'all_tools_later')
    }
    # TODO(教學包)：建議和自訂都要在設定完之後打開入門教學（另一個工作正在做教學包）。做好之後在這裡，或在精靈的
    # 完成頁打開它（src/synox/tutorials.py：tutorials.open_local(<名字>)）。現在還沒有，所以什麼都不做、也不說。
}

# ── 一台電腦一份 SYNOX ─────────────────────────────────────────────

function Test-SynoxSetUp([string]$Dir) {
    # 裝好、用過的 SYNOX：有 Start.bat、程式、config.json、.venv（_previous\ 與更新的暫存都沒有 config.json）
    if (-not $Dir) { return $false }
    foreach ($rel in @('Start.bat', 'src\synox\__init__.py', 'config.json', '.venv\Scripts\python.exe')) {
        if (-not (Test-Path -LiteralPath (Join-Path $Dir $rel))) { return $false }
    }
    return $true
}

function Get-SameFolder([string]$A, [string]$B) {
    if (-not $A -or -not $B) { return $false }
    try {
        $a1 = [IO.Path]::GetFullPath($A).TrimEnd('\')
        $b1 = [IO.Path]::GetFullPath($B).TrimEnd('\')
        return [string]::Equals($a1, $b1, [StringComparison]::OrdinalIgnoreCase)
    } catch { return $false }
}

function Find-OtherSynox {
    # 這台電腦上別的資料夾裡裝好的 SYNOX（只看、不動）。src/synox/instances.py 的 find_installs 是 Python 版
    $cands = New-Object System.Collections.ArrayList
    try {
        # 正在跑的 SYNOX 排最前面（「原本那一份」多半就是開著的那一份）：python …\.venv\Scripts\python.exe -m synox run（或它開的 runtime\python\python.exe）往上找
        Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction Stop |
            Where-Object { "$($_.CommandLine)" -match '-m\s+synox' -and $_.ExecutablePath } | ForEach-Object {
                $d = Split-Path -Parent $_.ExecutablePath
                for ($i = 0; $i -lt 4 -and $d; $i++) { [void]$cands.Add($d); $d = Split-Path -Parent $d }
            }
    } catch { }
    if ($env:LOCALAPPDATA) {
        try {
            $reg = Get-Content -LiteralPath (Join-Path $env:LOCALAPPDATA 'SYNOX\installs.json') -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($reg.current) { [void]$cands.Add("$($reg.current)") }
            foreach ($k in @($reg.known)) { if ($k) { [void]$cands.Add("$k") } }
        } catch { }
    }
    $startup = [Environment]::GetFolderPath('Startup')
    $desktop = [Environment]::GetFolderPath('Desktop')
    try {
        $shell = New-Object -ComObject WScript.Shell
        foreach ($lnk in @((Join-Path $desktop 'SYNOX.lnk'), (Join-Path $startup 'SYNOX.lnk'))) {
            if (Test-Path -LiteralPath $lnk) { [void]$cands.Add((Split-Path -Parent $shell.CreateShortcut($lnk).TargetPath)) }
        }
    } catch { }
    $cmd = Join-Path $startup 'SYNOX.cmd'
    if (Test-Path -LiteralPath $cmd) {
        $m = Select-String -LiteralPath $cmd -Pattern 'cd /d "([^"]+)"' | Select-Object -First 1
        if ($m) { [void]$cands.Add($m.Matches[0].Groups[1].Value) }
    }
    try {
        $v = (Get-ItemProperty -LiteralPath 'HKCU:\Software\Classes\SYNOX.Pack\shell\open\command' -ErrorAction Stop).'(default)'
        if ("$v" -match '^"(.+)\\Install-Pack\.bat"') { [void]$cands.Add($Matches[1]) }
    } catch { }
    $bases = @($desktop, [Environment]::GetFolderPath('MyDocuments'), $env:USERPROFILE)
    if ($env:USERPROFILE) { $bases += (Join-Path $env:USERPROFILE 'Downloads') }
    if ($env:LOCALAPPDATA) { $bases += (Join-Path $env:LOCALAPPDATA 'Programs') }
    foreach ($base in $bases) {
        if (-not $base -or -not (Test-Path -LiteralPath $base)) { continue }
        foreach ($d1 in @(Get-ChildItem -LiteralPath $base -Directory -Force -ErrorAction SilentlyContinue)) {
            [void]$cands.Add($d1.FullName)
            foreach ($d2 in @(Get-ChildItem -LiteralPath $d1.FullName -Directory -Force -ErrorAction SilentlyContinue)) {
                [void]$cands.Add($d2.FullName)
            }
        }
    }
    $out = New-Object System.Collections.ArrayList
    foreach ($c in $cands) {
        if (Get-SameFolder $c $Root) { continue }
        if (-not (Test-SynoxSetUp $c)) { continue }
        $dup = $false
        foreach ($o in $out) { if (Get-SameFolder $o $c) { $dup = $true; break } }
        if (-not $dup) { [void]$out.Add([IO.Path]::GetFullPath($c).TrimEnd('\')) }
    }
    return @($out)
}

function Stop-SynoxIn([string]$Dir) {
    # 那個資料夾自己的 `synox stop`（停它 data\host.lock 記的那一支；沒在跑就什麼都不做）
    $py = Join-Path $Dir '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $py)) { return }
    Push-Location -LiteralPath $Dir
    try { & $py -m synox -q stop | Out-Host } catch { } finally { Pop-Location }
}

function Remove-ThisFolderLater {
    # 這個視窗（Setup.bat）關掉之後才刪得掉自己在的資料夾：另開一個看不見的 cmd，重試一分鐘
    $target = $Root.TrimEnd('\')
    Set-Location -LiteralPath $env:TEMP
    $loop = "for /l %i in (1,1,60) do @(if exist `"$target`" (rmdir /s /q `"$target`" 2>nul & ping -n 2 127.0.0.1 >nul))"
    Start-Process -FilePath "$env:SystemRoot\System32\cmd.exe" -ArgumentList "/d /c $loop" -WindowStyle Hidden -WorkingDirectory $env:TEMP
}

function Invoke-OtherSynox {
    # 回傳：'continue'（照常在這裡裝）｜'done'（交棒完成或使用者選結束：不要再往下）
    $others = @(Find-OtherSynox)
    if (-not $others.Count) { return 'continue' }
    $other = $others[0]
    Write-Host ''
    Say (Tr 'other_found' $other)
    foreach ($more in @($others | Select-Object -Skip 1)) { Say (Tr 'other_also' $more) }
    Say (Tr 'other_explain')
    if (-not (Test-Interactive)) { Say (Tr 'other_auto'); return 'continue' }
    Write-Host "  Enter = $(Tr 'other_update')"
    Write-Host "  N     = $(Tr 'other_separate')"
    Write-Host "  Q     = $(Tr 'other_quit')"
    $answer = "$(Read-Host (Tr 'other_question'))".Trim()
    if ($answer -match '^[qQ]') { return 'done' }
    if ($answer -match '^[nN]') {
        Say (Tr 'other_stopping' $other)
        Stop-SynoxIn $other
        return 'continue'
    }
    $setUpHere = Test-Path -LiteralPath (Join-Path $Root 'config.json')
    if ($setUpHere) { Stop-SynoxIn $Root }                      # 這裡也裝過、也許正開著：先關掉，免得兩份互搶
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update.ps1') -Into $other -Yes | Out-Host
    $handoff = $LASTEXITCODE
    if ($handoff -eq 4) {
        # 4＝下載的比原本那一份舊，update.ps1 沒有換（-Yes 不會換回舊版）：不是失敗。說清楚，問要不要在這裡另外裝（預設不要）
        Write-Host ''
        $answer = "$(Read-Host (Tr 'other_older_question' $other))".Trim()
        if ($answer -match '^[nN]') {
            Say (Tr 'other_stopping' $other)
            Stop-SynoxIn $other
            return 'continue'
        }
        return 'done'
    }
    if ($handoff -ne 0) { throw (Tr 'other_handoff_failed') }
    Write-Host ''
    Say (Tr 'other_done' $other)
    if ($setUpHere) {
        $answer = "$(Read-Host (Tr 'other_delete_setup' $Root))".Trim()
        if ($answer -ceq 'DELETE') { Remove-ThisFolderLater; Say (Tr 'other_deleting') } else { Say (Tr 'other_kept' $Root) }
    } else {
        $answer = "$(Read-Host (Tr 'other_delete_fresh' $Root))".Trim()
        if ($answer -notmatch '^[nN]') { Remove-ThisFolderLater; Say (Tr 'other_deleting') } else { Say (Tr 'other_kept' $Root) }
    }
    return 'done'
}

# ── Python ─────────────────────────────────────────────────────────

function Find-SystemPython {
    # -UseSystemPython：舊的找法（SYNOX 資料夾自己的 Python 還是第一個），但絕不挑 Store 的捷徑
    $rt = Join-Path $PythonDir 'python.exe'
    if ((Test-Path -LiteralPath $rt) -and -not (Test-OldEmbedded $PythonDir) -and (Test-Python $rt @())) {
        return @{ Exe = $rt; Pre = @() }
    }
    if (Get-Command py -CommandType Application -ErrorAction SilentlyContinue) {
        foreach ($v in @('-3.13', '-3.12', '-3.11')) {
            if ((Test-Python 'py' @($v)) -and -not (Test-StoreAlias (Get-PythonPath 'py' @($v)))) {
                return @{ Exe = 'py'; Pre = @($v) }
            }
        }
    }
    foreach ($cmd in @(Get-Command python -CommandType Application -All -ErrorAction SilentlyContinue)) {
        if (Test-StoreAlias $cmd.Source) { continue }               # 先擋掉再執行：那個捷徑一跑就開商店
        if (Test-Python $cmd.Source @()) { return @{ Exe = $cmd.Source; Pre = @() } }
    }
    foreach ($p in @("$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
                     "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
                     "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe")) {
        if ((Test-Path -LiteralPath $p) -and (Test-Python $p @())) { return @{ Exe = $p; Pre = @() } }
    }
    return $null
}

function Get-PythonPath([string]$Exe, [string[]]$Pre) {
    try {
        $out = & $Exe @Pre -c "import sys; print(sys.executable)" 2>$null
        return "$out".Trim()
    } catch { return '' }
}

function Get-SystemPython {
    $py = Find-SystemPython
    if (-not $py) { Install-WithWinget; $py = Find-SystemPython }
    if (-not $py) {
        # 還是沒有：改用 SYNOX 自己的（跟預設同一個：釘死網址＋SHA256，放在 runtime\python）
        try { Install-StandalonePython | Out-Null } catch { Say $_.Exception.Message }
        $py = Find-SystemPython
    }
    return $py
}

function Remove-Folder([string]$Path) {
    if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction SilentlyContinue }
}

function Install-StandalonePython {
    # 下載 → 核對 SHA256（不對就刪掉、停下來）→ 用 Windows 的 tar.exe 解開 → 搬到 runtime\python。全部在 runtime\ 裡。
    if (-not (Test-Path -LiteralPath $WindowsTar)) { throw (Tr 'py_no_tar') }
    Say (Tr 'py_download' $PythonVersion)
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'                  # PowerShell 5.1 的進度條會讓下載慢很多
    $work = Join-Path $Runtime 'python.download'
    Remove-Folder $work
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    $archive = Join-Path $work 'python.tar.gz'
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $PythonUrl -OutFile $archive
    } catch {
        Remove-Folder $work
        throw (Tr 'py_download_failed' $_.Exception.Message)
    }
    $hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash
    if ($hash -ne $PythonSha256) {                            # -ne 不分大小寫
        Remove-Folder $work                                   # 刪掉下載的檔案，絕不解開、不執行
        throw (Tr 'py_hash_bad' $hash)
    }
    Say (Tr 'py_extract')
    # 先切到下載資料夾、只給 tar 相對路徑：SYNOX 資料夾的路徑可能有中文，不交給 tar 處理
    Push-Location -LiteralPath $work
    try {
        & $WindowsTar -xzf 'python.tar.gz' | Out-Host
        $rc = $LASTEXITCODE
    } finally { Pop-Location }
    $extracted = Join-Path $work 'python'
    if ($rc -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $extracted 'python.exe'))) {
        Remove-Folder $work
        throw (Tr 'py_extract_failed' $rc)
    }
    Remove-Folder $PythonDir                                  # 舊的（可攜版或壞掉的）換掉；只在 runtime\ 裡
    if (Test-Path -LiteralPath $PythonDir) {                  # 刪不掉（有程式正在用）：不能搬進去，不然會變成 python\python
        Remove-Folder $work
        throw (Tr 'py_in_use')
    }
    Move-Item -LiteralPath $extracted -Destination $PythonDir
    Remove-Folder $work
    return (Join-Path $PythonDir 'python.exe')
}

function Get-PrivatePython {
    # 預設：只用 SYNOX 資料夾裡的 Python（runtime\python：安裝程式附的，或上次下載的）
    $exe = Join-Path $PythonDir 'python.exe'
    if (Test-Path -LiteralPath $exe) {
        if (Test-OldEmbedded $PythonDir) { Say (Tr 'py_old_embedded') }
        elseif (Test-Python $exe @()) { return @{ Exe = $exe; Pre = @() } }
    }
    Say (Tr 'private_python')
    $exe = Install-StandalonePython
    if (-not (Test-Python $exe @())) { throw (Tr 'py_does_not_run' $exe) }
    return @{ Exe = $exe; Pre = @() }
}

function Test-VenvHome {
    # 舊版 Setup.bat 用這台電腦的 Python 建的 .venv：照樣用，但說一聲怎麼換成 SYNOX 自己的
    $cfg = Join-Path $Venv 'pyvenv.cfg'
    if (-not (Test-Path -LiteralPath $cfg)) { return }
    $line = Get-Content -LiteralPath $cfg -Encoding UTF8 | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
    if (-not $line) { return }
    $home_ = ($line -split '=', 2)[1].Trim()
    $inside = $Runtime.TrimEnd('\') + '\'
    if (-not $home_.StartsWith($inside, [StringComparison]::OrdinalIgnoreCase)) { Say (Tr 'venv_outside' $home_) }
}

function Test-Window {
    # 沒有 tkinter（-UseSystemPython 挑到的 Python 沒裝 tcl/tk，或舊的可攜版建的 .venv）：精靈開不了視窗，改用文字版
    try {
        & $VenvPy -c "import tkinter, _tkinter" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Install-Packages {
    $wheels = Join-Path $Root 'wheelhouse'
    $lock = Join-Path $Root 'requirements.lock'
    $pip = @('-m', 'pip', 'install', '--disable-pip-version-check', '-q')
    if (Test-Path -LiteralPath $wheels) {
        Say (Tr 'offline_wheels')
        $offline = $pip + @('--no-index', '--find-links', $wheels)
        if (Test-Path -LiteralPath $lock) {
            & $VenvPy @offline -r $lock | Out-Host
            if ($LASTEXITCODE -ne 0) { throw (Tr 'pip_failed') }
            & $VenvPy @offline --no-deps -e $Root | Out-Host
        } else {
            & $VenvPy @offline -e $Root | Out-Host
        }
    } elseif (Test-Path -LiteralPath $lock) {
        & $VenvPy @pip --upgrade pip | Out-Host
        & $VenvPy @pip -r $lock | Out-Host
        if ($LASTEXITCODE -ne 0) { throw (Tr 'pip_failed') }
        & $VenvPy @pip --no-deps -e $Root | Out-Host
    } else {
        # 連網、照 pyproject 的範圍裝：連 llm 組（ntu_easy_llm 的官方 release wheel 網址）一起裝，用金鑰的 AI 裝完就能用。
        # 上面兩條（wheelhouse 離線、requirements.lock）不變：鎖與 wheelhouse 不含 llm 組（scripts/lock_deps.py）。
        & $VenvPy @pip --upgrade pip | Out-Host
        & $VenvPy @pip -e "$Root[llm]" | Out-Host
    }
    if ($LASTEXITCODE -ne 0) { throw (Tr 'pip_failed') }
}

function Install-WithWinget {
    # 只有 -UseSystemPython 會走到這裡（會改這台電腦的 Python 與 PATH）
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { return }
    Say (Tr 'no_python_winget')
    try {
        & winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements | Out-Host
    } catch { Say (Tr 'winget_failed' $_.Exception.Message) }
}

function Update-PackagesOnly {
    # -Update：Update.bat（setup\update.ps1）換完檔、這版的套件有變時叫。只更新 .venv 的套件（沒有 .venv 就照預設建一個）；
    # 不問問題、不登記檔案關聯、不開精靈
    if (-not (Test-Path -LiteralPath $VenvPy)) {
        $py = if ($UseSystemPython) { Get-SystemPython } else { Get-PrivatePython }
        if (-not $py) { throw (Tr 'cannot_install_python') }
        & $py.Exe @($py.Pre) -m venv $Venv | Out-Host
        if (-not (Test-Path -LiteralPath $VenvPy)) { throw (Tr 'venv_failed') }
    }
    Say (Tr 'installing')
    Install-Packages
    & $VenvPy -m synox.envcheck | Out-Host                  # 同上：檔案雜湊不對的套件同版本重裝
}

try {
    $others = @(Find-OtherPythons)
    Clear-PythonEnv
    if ($Update) { Update-PackagesOnly; exit 0 }
    $FromExe = Test-FromExeInstaller
    if (-not $FromExe -and (Invoke-OtherSynox) -eq 'done') { exit 0 }
    if (-not $UseSystemPython -and -not $FromExe) {
        Show-SetupIntro
        if ($others.Count) { Say (Tr 'env_note' ($others -join ', ')) }
    }
    $plan = Read-SetupPlan $Custom.IsPresent
    Write-Host ''
    Say (Tr 'prep')
    if (-not (Test-Path -LiteralPath $VenvPy)) {
        if ($UseSystemPython) {
            Say (Tr 'system_python')
            Say (Tr 'system_python_warning')
            $py = Get-SystemPython
        } else {
            $py = Get-PrivatePython
        }
        if (-not $py) { throw (Tr 'cannot_install_python') }
        Say (Tr 'creating_venv' ("$($py.Exe) $($py.Pre -join ' ')".Trim()))   # 括號：參數模式不會叫 .Trim()
        & $py.Exe @($py.Pre) -m venv $Venv | Out-Host
        if (-not (Test-Path -LiteralPath $VenvPy)) { throw (Tr 'venv_failed') }
    } else {
        if (-not $UseSystemPython) { Test-VenvHome }
        Stop-SynoxIn $Root                                      # 重跑 Setup.bat 時這一份可能正開著：先關掉再換套件
    }
    Say (Tr 'installing')
    Install-Packages
    # pip 只看版本號：「版本對、檔案卻一半新一半舊」它會說已經裝好。所以再比一次每個檔的雜湊，壞了就同版本重裝（src/synox/envcheck.py）
    & $VenvPy -m synox.envcheck | Out-Host
    if ($LASTEXITCODE -eq 3) { throw (Tr 'pip_failed') }
    # 清掉舊版留下的檔（新 ZIP 直接解在舊的上面時）、捷徑指回這一份、登記這一份（src/synox/instances.py）
    try { & $VenvPy -m synox -q install-here | Out-Host } catch { }
    # .synoxpack 檔案關聯（圖示＋點兩下＝Install-Pack.bat）：只寫 HKCU，重跑一樣；每一行印動了哪個機碼。失敗不擋安裝
    Say (Tr 'assoc_register')
    & $VenvPy -m synox filetype register | Out-Host
    if ($LASTEXITCODE -ne 0) { Say (Tr 'assoc_failed') }
    Invoke-SetupPlan $plan
    if (-not (Test-Window)) {
        Say (Tr 'no_window_text')
        & $VenvPy -m synox init
        $rc = $LASTEXITCODE
        if ($rc -eq 0 -and $plan.Autostart) { Enable-Autostart }
        exit $rc
    }
    Say (Tr 'opening_wizard')
    $exe = if (Test-Path -LiteralPath $VenvPyw) { $VenvPyw } else { $VenvPy }
    Start-Process -FilePath $exe -ArgumentList @('-m', 'synox', 'wizard', '--lang', $LangCode) -WorkingDirectory $Root
    exit 0
} catch {
    Write-Host "[SYNOX] ❌ $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "[SYNOX] $(Tr 'failed')"
    exit 1
}
