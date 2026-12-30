#Requires -Version 5.1
<#
SYNOX 開機服務（NSSM）的「要系統管理員的那一步」（docs/adr/0073、docs/service.md）。

不要直接雙擊：由 `synox service install|uninstall` 用 UAC（以系統管理員身分）叫起來，參數都是它帶的。

    install    1. 把 -Nssm 指的 nssm.exe 複製到 %ProgramFiles%\SYNOX Service\nssm-2.24-101\（只有系統管理員改得到），
                  **複製之後**再比對釘死的 SHA-256，對不上就刪掉、什麼都不裝（不在使用者寫得到的位置執行提權的程式）
               2. nssm install／set：python -m synox run、工作資料夾＝SYNOX 資料夾、開機延遲自動啟動、結束就重開（節流；結束碼 3＝自檢紅燈或套件壞了，不重開）、
                  身分＝虛擬帳號 NT SERVICE\<名稱>（沒有密碼、不在 Administrators）
               3. sc sidtype unrestricted；給虛擬帳號：SYNOX 資料夾「修改」、Python 資料夾「讀取＋執行」
               4. sc sdset：給本人（-OwnerSid）這個服務的「查詢／啟動／停止」權（之後不用每次跳 UAC）
               5. 啟動服務
    repair     （更新後）重新給虛擬帳號 SYNOX 資料夾「修改」、Python「讀取＋執行」（含既有的子檔），不動服務設定
    uninstall  停止 → nssm remove（沒有 nssm 就 sc delete）→ 拿掉上面加的權限 → 沒有別的 SYNOX 服務在用就刪掉複製的 nssm

這個檔不下載任何東西、不改防火牆、不開埠、不碰使用者的密碼（虛擬帳號沒有密碼）。
存成 UTF-8 有 BOM（Windows PowerShell 5.1 才讀得懂中文）。
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('install', 'uninstall', 'repair')][string]$Action,
    [Parameter(Mandatory = $true)][string]$Root,
    [Parameter(Mandatory = $true)][ValidatePattern('^SYNOX-[0-9a-f]{8}$')][string]$Name,
    [Parameter(Mandatory = $true)][ValidatePattern('^S-1-5-80(-\d+){5}$')][string]$Sid,
    [Parameter(Mandatory = $true)][string]$Log,
    [ValidatePattern('^(S-1-[0-9-]+)?$')][string]$OwnerSid = '',
    [string]$Nssm = '',
    [ValidatePattern('^([0-9a-f]{64})?$')][string]$NssmSha256 = '',
    [string]$Python = '',
    [string]$PythonHome = ''
)

$ErrorActionPreference = 'Stop'
$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new()

# 跟 src/synox/service.py 的 NSSM_EXE_SHA256 同一份（兩邊都要對得上才執行）
$Pinned = @{
    'eee9c44c29c2be011f1f1e43bb8c3fca888cb81053022ec5a0060035de16d848' = 'win64';
    '682f1025b4c410ae78b1c5bdc4de7ad315f2eff292c66947c13969930028c98d' = 'win32'
}
$System32 = Join-Path $env:SystemRoot 'System32'
$Sc = Join-Path $System32 'sc.exe'
$Icacls = Join-Path $System32 'icacls.exe'
$NssmHome = Join-Path $env:ProgramFiles 'SYNOX Service\nssm-2.24-101'
$NssmExe = Join-Path $NssmHome 'nssm.exe'

function Write-Log([string]$text) {
    try {
        $dir = Split-Path $Log -Parent
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
        Add-Content -LiteralPath $Log -Value ("{0}  [{1} {2}] {3}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Action, $Name, $text) -Encoding UTF8
    } catch { }
}
function Say([string]$text) { Write-Host $text; Write-Log $text }
function Fail([string]$text, [int]$code) {
    Write-Host "[X] $text" -ForegroundColor Red; Write-Log "[X] $text"
    Start-Sleep -Seconds 4
    exit $code
}

function Test-Admin {
    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    return $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Join-Arguments([string[]]$items) {
    # Windows PowerShell 5.1 交給原生程式的參數，有空白時引號會掉：自己組一整串、每個都加引號
    ($items | ForEach-Object { '"' + ($_ -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"' }) -join ' '
}

function Invoke-Native([string]$exe, [string[]]$arguments) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.Arguments = Join-Arguments $arguments
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $proc = [System.Diagnostics.Process]::Start($psi)
    $text = $proc.StandardOutput.ReadToEnd() + $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()
    return [pscustomobject]@{ Code = $proc.ExitCode; Text = (($text -replace "`0", '').Trim()) }
}

function Get-ServiceState {
    $svc = Get-Service -Name $Name -ErrorAction SilentlyContinue
    if ($null -eq $svc) { return $null }
    return [string]$svc.Status
}

function Install-NssmCopy {
    if (-not $Nssm -or -not (Test-Path -LiteralPath $Nssm -PathType Leaf)) { Fail "找不到 nssm.exe：$Nssm" 3 }
    New-Item -ItemType Directory -Force $NssmHome | Out-Null
    Copy-Item -LiteralPath $Nssm -Destination $NssmExe -Force
    # 複製到只有系統管理員改得到的地方「之後」才驗：驗過的就是等一下要執行的那一份
    $got = (Get-FileHash -LiteralPath $NssmExe -Algorithm SHA256).Hash.ToLowerInvariant()
    if (-not $Pinned.ContainsKey($got) -or ($NssmSha256 -and $got -ne $NssmSha256)) {
        Remove-Item -LiteralPath $NssmExe -Force -ErrorAction SilentlyContinue
        Fail "nssm.exe 的 SHA-256 對不上官方 2.24-101（$got），什麼都沒裝。" 3
    }
    Say "[OK] NSSM 驗過了（$($Pinned[$got])）：$NssmExe"
}

function Grant-OwnerControl {
    if (-not $OwnerSid) { return }
    $sd = ((& $Sc sdshow $Name) | Where-Object { $_ -match '\S' } | Select-Object -First 1).Trim()
    if (-not $sd) { Say '讀不到服務的權限設定（sc sdshow），之後啟動／停止會跳 UAC。'; return }
    if ($sd -match [regex]::Escape(";;;$OwnerSid)")) { return }
    $ace = "(A;;RPWPLCLORC;;;$OwnerSid)"            # 啟動 RP、停止 WP、查狀態 LC LO、讀設定 RC——沒有改設定、沒有刪除
    $at = $sd.IndexOf('S:')
    $new = if ($at -ge 0) { $sd.Substring(0, $at) + $ace + $sd.Substring($at) } else { $sd + $ace }
    $r = Invoke-Native $Sc @('sdset', $Name, $new)
    if ($r.Code -ne 0) { Say "給你「啟動／停止」權限失敗：$($r.Text)（之後啟動／停止會跳 UAC）" }
    else { Say '[OK] 你的帳號可以直接啟動／停止這個服務了。' }
}

function Install-SynoxService {
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { Fail "找不到 $Python" 2 }
    if (-not (Test-Path -LiteralPath $Root -PathType Container)) { Fail "找不到 $Root" 2 }
    if ($null -ne (Get-ServiceState)) { Fail "已經有一個叫 $Name 的服務了：不覆蓋。" 4 }
    Install-NssmCopy

    Say "正在註冊服務 $Name …"
    $r = Invoke-Native $NssmExe @('install', $Name, $Python)
    if ($r.Code -ne 0) { Fail "註冊失敗：$($r.Text)" 5 }
    $hash = $Name.Substring(6)
    $settings = @(
        @('AppParameters', '-m synox run'),
        @('AppDirectory', $Root),
        @('AppEnvironmentExtra', 'PYTHONUTF8=1', 'PYTHONIOENCODING=utf-8', 'SYNOX_NO_BANNER=1', 'SYNOX_NO_BROWSER=1',
          'SYNOX_LAUNCHER=service'),
        @('DisplayName', "SYNOX ($hash)"),
        @('Description', 'SYNOX: starts at boot without sign-in, as its own low-privilege virtual account. Created by "synox service install"; remove with "synox service uninstall".'),
        @('Start', 'SERVICE_DELAYED_AUTO_START'),
        @('ObjectName', "NT SERVICE\$Name"),
        @('AppExit', 'Default', 'Restart'),
        @('AppExit', '3', 'Exit'),                 # 結束碼 3：程式檔自檢紅燈（ADR 0080）或套件壞了，重開也一樣，停在這裡
        @('AppRestartDelay', '5000'),
        @('AppThrottle', '30000'),
        @('AppStopMethodConsole', '20000'),
        @('AppKillProcessTree', '1')
    )
    foreach ($one in $settings) {
        $r = Invoke-Native $NssmExe (@('set', $Name) + $one)
        if ($r.Code -ne 0) {
            Invoke-Native $NssmExe @('remove', $Name, 'confirm') | Out-Null
            Fail "設定 $($one[0]) 失敗：$($r.Text)（已經把剛註冊的服務拿掉）" 5
        }
    }
    # 不設 AppStdout／AppStderr：SYNOX 自己寫 data\logs\；開了 nssm 的轉向，服務停止時容易卡在「正在停止」
    $r = Invoke-Native $Sc @('sidtype', $Name, 'unrestricted')
    if ($r.Code -ne 0) { Say "sc sidtype 沒有設好：$($r.Text)" }

    $r = Grant-ServiceAccess
    if ($r.Code -ne 0) {
        Invoke-Native $NssmExe @('remove', $Name, 'confirm') | Out-Null
        Fail "給服務帳號 SYNOX 資料夾的權限失敗：$($r.Text)（已經把服務拿掉）" 6
    }
    Grant-OwnerControl

    Say '正在啟動服務…'
    $r = Invoke-Native $Sc @('start', $Name)
    for ($i = 0; $i -lt 30 -and (Get-ServiceState) -ne 'Running'; $i++) { Start-Sleep -Seconds 1 }
    $state = Get-ServiceState
    if ($state -ne 'Running') { Say "服務裝好了，但現在是 $state（看 data\logs\ 與 Windows 事件檢視器的 nssm 紀錄）。" }
    else { Say "[OK] 服務 $Name 在跑了（身分 NT SERVICE\$Name）。" }
    exit 0
}

function Grant-ServiceAccess {
    $r = Invoke-Native $Icacls @($Root, '/grant', "*${Sid}:(OI)(CI)M")
    if ($r.Code -ne 0) { return $r }
    if ($PythonHome -and (Test-Path -LiteralPath $PythonHome -PathType Container)) {
        $p = Invoke-Native $Icacls @($PythonHome, '/grant', "*${Sid}:(OI)(CI)RX")
        if ($p.Code -ne 0) { Say "給服務帳號 Python 的讀取權失敗：$($p.Text)（服務可能開不起來）" }
    }
    return $r
}

function Repair-SynoxService {
    # 更新換了檔、或 .venv 換了 Python 之後：只重新給權限（/T：既有的子檔也一起），不動服務設定
    if ($null -eq (Get-ServiceState)) { Fail "沒有叫 $Name 的服務。" 4 }
    $r = Invoke-Native $Icacls @($Root, '/grant', "*${Sid}:(OI)(CI)M", '/T', '/C', '/Q')
    if ($r.Code -ne 0) { Say "有些檔沒給到權限：$($r.Text)" }
    if ($PythonHome -and (Test-Path -LiteralPath $PythonHome -PathType Container)) {
        Invoke-Native $Icacls @($PythonHome, '/grant', "*${Sid}:(OI)(CI)RX", '/T', '/C', '/Q') | Out-Null
    }
    Say "[OK] 重新給了 $Name 需要的權限。"
    exit 0
}

function Uninstall-SynoxService {
    if ($null -ne (Get-ServiceState)) {
        Invoke-Native $Sc @('stop', $Name) | Out-Null
        for ($i = 0; $i -lt 30 -and (Get-ServiceState) -notin @('Stopped', $null); $i++) { Start-Sleep -Seconds 1 }
        if (Test-Path -LiteralPath $NssmExe) { $r = Invoke-Native $NssmExe @('remove', $Name, 'confirm') }
        else { $r = Invoke-Native $Sc @('delete', $Name) }
        if ($r.Code -ne 0 -and $null -ne (Get-ServiceState)) { Fail "移除失敗：$($r.Text)" 5 }
        Say "[OK] 服務 $Name 移除了。"
    }
    Invoke-Native $Icacls @($Root, '/remove:g', "*$Sid") | Out-Null
    if ($PythonHome -and (Test-Path -LiteralPath $PythonHome -PathType Container)) {
        Invoke-Native $Icacls @($PythonHome, '/remove:g', "*$Sid") | Out-Null
    }
    $others = @(Get-CimInstance Win32_Service -ErrorAction SilentlyContinue | Where-Object { $_.PathName -like "*SYNOX Service*" })
    if ($others.Count -eq 0 -and (Test-Path -LiteralPath $NssmHome)) {
        Remove-Item -LiteralPath (Split-Path $NssmHome -Parent) -Recurse -Force -ErrorAction SilentlyContinue
    }
    Say '[OK] 給服務帳號的權限拿掉了。'
    exit 0
}

if (-not (Test-Admin)) { Fail '這一步要系統管理員（由 synox service install／uninstall 用 UAC 叫起來）。' 1 }
Write-Log "start (root=$Root)"
switch ($Action) {
    'install' { Install-SynoxService }
    'uninstall' { Uninstall-SynoxService }
    'repair' { Repair-SynoxService }
}
