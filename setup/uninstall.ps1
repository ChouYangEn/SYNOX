# uninstall.ps1 - called by Uninstall.bat (UTF-8 with BOM: PowerShell 5.1 reads a BOM-less file as cp950).
#   check      only report what is installed (changes nothing)
#   shortcuts  stop SYNOX; remove desktop shortcut, startup entry, .synoxpack association -- only the ones that point
#              to THIS folder (another SYNOX folder's shortcuts are left alone; docs/adr/0062)
#   env        shortcuts + delete .venv and runtime\  (keeps config.json and data\; Setup.bat restores it)
#              + leftovers: _previous\ (old versions kept by Update.bat), data\update\ (update staging), every
#              __pycache__\, src\*.egg-info; and this folder's line in %LOCALAPPDATA%\SYNOX\installs.json
#              runtime\ = SYNOX's own private Python (runtime\python: shipped by the installer or downloaded by
#              Setup.bat), plus anything an older build left there (runtime\uv, runtime\python-uv, runtime\uv-cache
#              from the short-lived uv version). Nothing outside the SYNOX folder.
#   all        env + delete config.json and data\    (everything starts over; data is lost)
# Never deletes the SYNOX folder itself or any source file.
# Language: -Lang <code> (not saved) / SYNOX_LANG, else lang.txt, else ask first and save (lang.ps1).
# 'all' also deletes lang.txt (everything starts over, so the next Setup.bat asks again).
param(
    [ValidateSet('', 'check', 'shortcuts', 'env', 'all')][string]$Mode = '',
    [switch]$Yes,
    [string]$Lang = ''
)
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'lang.ps1')
Import-SynoxText (Resolve-SynoxLang $Root $Lang)
$Venv = Join-Path $Root '.venv'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'
$Runtime = Join-Path $Root 'runtime'
$Config = Join-Path $Root 'config.json'
$Data = Join-Path $Root 'data'
$Desktop = [Environment]::GetFolderPath('Desktop')
$Startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
if ($env:SYNOX_UNINSTALL_SANDBOX) {   # tests only: never touch the real Desktop / Startup / registry
    $Desktop = Join-Path $env:SYNOX_UNINSTALL_SANDBOX 'Desktop'
    $Startup = Join-Path $env:SYNOX_UNINSTALL_SANDBOX 'Startup'
}
$Lnk = Join-Path $Desktop 'SYNOX.lnk'
$StartupFiles = @((Join-Path $Startup 'SYNOX.cmd'), (Join-Path $Startup 'SYNOX.lnk'))
$ClassKeys = @('HKCU:\Software\Classes\.synoxpack', 'HKCU:\Software\Classes\SYNOX.Pack')

function Say([string]$Text) { Write-Host "[SYNOX] $Text" }

function Running-Pid {
    $lock = Join-Path $Data 'host.lock'
    if (-not (Test-Path -LiteralPath $lock)) { return $null }
    try {
        $p = (Get-Content -LiteralPath $lock -Raw -Encoding UTF8 | ConvertFrom-Json).pid
        if ($p -and (Get-Process -Id $p -ErrorAction SilentlyContinue)) { return $p }
    } catch { }
    return $null
}

function Pack-Registered {
    if ($env:SYNOX_UNINSTALL_SANDBOX) { return $false }
    $k = 'HKCU:\Software\Classes\.synoxpack'
    if (-not (Test-Path -LiteralPath $k)) { return $false }
    return ((Get-ItemProperty -LiteralPath $k).'(default)' -eq 'SYNOX.Pack')
}

function Get-LnkFolder([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return '' }
    try { return (Split-Path -Parent (New-Object -ComObject WScript.Shell).CreateShortcut($Path).TargetPath) } catch { return '' }
}

function Test-Mine([string]$Folder) {
    # 捷徑指著的資料夾是不是這一份（指著別的 SYNOX 資料夾的不動；讀不出來＝舊的捷徑，當作是這一份的）
    if (-not $Folder) { return $true }
    try {
        return [string]::Equals([IO.Path]::GetFullPath($Folder).TrimEnd('\'), [IO.Path]::GetFullPath($Root).TrimEnd('\'),
                                [StringComparison]::OrdinalIgnoreCase)
    } catch { return $true }
}

function Get-StartupFolder([string]$Path) {
    if ($Path -like '*.lnk') { return (Get-LnkFolder $Path) }
    $m = Select-String -LiteralPath $Path -Pattern 'cd /d "([^"]+)"' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($m) { return $m.Matches[0].Groups[1].Value }
    return ''
}

function Pack-Mine {
    try {
        $cmd = "$((Get-ItemProperty -LiteralPath 'HKCU:\Software\Classes\SYNOX.Pack\shell\open\command' -ErrorAction Stop).'(default)')"
        if ($cmd -match '^"(.+)\\Install-Pack\.bat"') { return (Test-Mine $Matches[1]) }
    } catch { }
    return $true
}

function Remove-Leftovers {
    # 執行時產生、不是程式也不是使用者資料的東西（.venv／runtime 之外）：舊版備份、更新暫存、Python 快取、pip -e 的 egg-info
    Remove-Path (Join-Path $Root '_previous')
    Remove-Path (Join-Path $Data 'update')
    foreach ($d in @(Get-ChildItem -LiteralPath $Root -Directory -Recurse -Force -Filter '__pycache__' -ErrorAction SilentlyContinue)) {
        if ($d.FullName -like (Join-Path $Data '*')) { continue }
        Remove-Item -LiteralPath $d.FullName -Recurse -Force -ErrorAction SilentlyContinue
    }
    foreach ($d in @(Get-ChildItem -LiteralPath (Join-Path $Root 'src') -Directory -Force -Filter '*.egg-info' -ErrorAction SilentlyContinue)) {
        Remove-Path $d.FullName
    }
    Remove-Path (Join-Path $Root 'build')
}

function Forget-ThisFolder {
    # 使用者資料夾的登記檔（src/synox/instances.py、bootstrap.ps1 讀）拿掉這一份；登記檔空了就整個刪掉
    if ($env:SYNOX_UNINSTALL_SANDBOX -or -not $env:LOCALAPPDATA) { return }
    $reg = Join-Path $env:LOCALAPPDATA 'SYNOX\installs.json'
    if (-not (Test-Path -LiteralPath $reg)) { return }
    try {
        $d = Get-Content -LiteralPath $reg -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($d.schema_version -ne 1) { return }
        $known = @(@($d.known) | Where-Object { $_ -and -not (Test-Mine $_) -and (Test-Path -LiteralPath (Join-Path $_ 'Start.bat')) })
        $current = if ($d.current -and -not (Test-Mine $d.current)) { "$($d.current)" } else { '' }
        if (-not $current -and $known.Count) { $current = "$($known[0])" }
        if (-not $current -and -not $known.Count) {
            Remove-Path $reg
            $dir = Split-Path -Parent $reg
            if (-not @(Get-ChildItem -LiteralPath $dir -Force -ErrorAction SilentlyContinue).Count) { Remove-Path $dir }
            return
        }
        $json = [pscustomobject]@{ schema_version = 1; current = $current; known = @($known) } | ConvertTo-Json
        [IO.File]::WriteAllText($reg, $json, (New-Object Text.UTF8Encoding $false))
        Say (Tr 'removed' "$reg ($Root)")
    } catch { }
}

function Show-State {
    $rows = @(
        @((Tr 'row_running'),   [string](Running-Pid)),
        @((Tr 'row_shortcut'),  $(if (Test-Path -LiteralPath $Lnk) { $Lnk } else { '' })),
        @((Tr 'row_startup'),   (($StartupFiles | Where-Object { Test-Path -LiteralPath $_ }) -join ', ')),
        @((Tr 'row_assoc'),     $(if (Pack-Registered) { Tr 'registered' } else { '' })),
        @((Tr 'row_venv'),      $(if (Test-Path -LiteralPath $Venv) { $Venv } else { '' })),
        @((Tr 'row_runtime'),   $(if (Test-Path -LiteralPath $Runtime) { $Runtime } else { '' })),
        @((Tr 'row_config'),    $(if (Test-Path -LiteralPath $Config) { $Config } else { '' })),
        @((Tr 'row_data'),      $(if (Test-Path -LiteralPath $Data) { $Data } else { '' }))
    )
    Write-Host ''
    foreach ($r in $rows) {
        $state = if ($r[1]) { "$(Tr 'present')   $($r[1])" } else { Tr 'not_found' }
        Write-Host ("  {0,-32} {1}" -f $r[0], $state)
    }
    Write-Host ''
}

function Remove-Path([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    try {
        Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction Stop
        Say (Tr 'removed' $Path)
    } catch {
        Say (Tr 'could_not_remove' $Path $_.Exception.Message)
        $script:Failed = $true
    }
}

function Remove-Runtime {
    # runtime\python-uv (left by an older dev build that used uv) has a directory junction per minor version
    # (cpython-3.12-... -> cpython-3.12.x-...). Unlink
    # junctions/symlinks first (Directory.Delete on a reparse point removes only the link, never what it points to),
    # so the recursive delete below can never follow a link out of the SYNOX folder.
    if (-not (Test-Path -LiteralPath $Runtime)) { return }
    foreach ($dir in @($Runtime, (Join-Path $Runtime 'python-uv'))) {
        if (-not (Test-Path -LiteralPath $dir)) { continue }
        $links = @(Get-ChildItem -LiteralPath $dir -Force -ErrorAction SilentlyContinue |
                   Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint })
        foreach ($link in $links) {
            try { [IO.Directory]::Delete($link.FullName, $false) } catch { Say (Tr 'could_not_remove' $link.FullName $_.Exception.Message) }
        }
    }
    Remove-Path $Runtime
}

function Stop-Synox {
    if (Test-Path -LiteralPath $VenvPy) {
        # 登入時自動啟動（docs/adr/0070）：刪掉這一份的排程工作；監工與托盤也停掉（--for-update＝等到真的結束，.venv 才刪得掉）
        $env:PYTHONIOENCODING = 'utf-8'
        # 開機服務（docs/adr/0073）：裝了才會跳一次 UAC 移除；沒裝什麼都不做（不然服務會一直指著刪掉的資料夾）
        try { & $VenvPy -m synox -q service uninstall --yes | Out-Host } catch { }
        try { & $VenvPy -m synox -q autostart off | Out-Null } catch { }
        try { & $VenvPy -m synox -q stop --for-update | Out-Null } catch { }
    }
    $p = Running-Pid
    if (-not $p) { return }
    Say (Tr 'stopping' $p)
    if (Test-Path -LiteralPath $VenvPy) {
        $env:PYTHONIOENCODING = 'utf-8'
        & $VenvPy -m synox stop | Out-Null
        Start-Sleep -Seconds 3
    }
    if (Running-Pid) {
        Say (Tr 'still_running')
        $script:Failed = $true
    }
}

function Remove-Shortcuts {
    if (Test-Mine (Get-LnkFolder $Lnk)) { Remove-Path $Lnk }
    foreach ($f in $StartupFiles) {
        if ((Test-Path -LiteralPath $f) -and (Test-Mine (Get-StartupFolder $f))) { Remove-Path $f }
    }
    if ((Pack-Registered) -and (Pack-Mine)) {
        foreach ($k in $ClassKeys) {
            if (Test-Path -LiteralPath $k) {
                Remove-Item -LiteralPath $k -Recurse -Force -ErrorAction SilentlyContinue
                Say (Tr 'removed' $k)
            }
        }
        Say (Tr 'removed_assoc')
    }
}

$Failed = $false
if (-not $Mode) {
    Show-State
    Write-Host "  0  $(Tr 'menu0')"
    Write-Host "  1  $(Tr 'menu1')"
    Write-Host "  2  $(Tr 'menu2')"
    Write-Host "  3  $(Tr 'menu3')"
    Write-Host "  q  $(Tr 'menuq')"
    $choice = Read-Host (Tr 'choose')
    $Mode = switch ($choice) { '0' { 'check' } '1' { 'shortcuts' } '2' { 'env' } '3' { 'all' } default { 'quit' } }
}
if ($Mode -eq 'quit') { exit 0 }
if ($Mode -eq 'check') { Show-State; exit 0 }

if ($Mode -eq 'all' -and -not $Yes) {
    $typed = Read-Host (Tr 'delete_prompt')
    if ($typed -ne 'DELETE') { Say (Tr 'cancelled'); exit 1 }
}

Stop-Synox
if ($Failed) { exit 1 }
Remove-Shortcuts
if ($Mode -in @('env', 'all')) {
    Remove-Path $Venv
    Remove-Runtime
    Remove-Leftovers
    Forget-ThisFolder
}
if ($Mode -eq 'all') {
    Remove-Path $Config
    Remove-Path $Data
    Remove-Path (Join-Path $Root 'lang.txt')
}
Say (Tr 'state_after')
Show-State
if ($Failed) { exit 1 }
Say (Tr 'done')
exit 0
