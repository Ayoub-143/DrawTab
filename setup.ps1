# Phone Tablet - Windows setup. Easiest: double-click setup.bat
# Or:  powershell -ExecutionPolicy Bypass -File setup.ps1 [-Apk C:\path\to\app-debug.apk]
# Safe to re-run; re-running updates the installed copy.
param([string]$Apk = "")
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$Src = Split-Path -Parent $MyInvocation.MyCommand.Path
$Dest = Join-Path $env:LOCALAPPDATA "phonetablet"

function Say($m) { Write-Host ""; Write-Host "==> $m" -ForegroundColor Cyan }
function Fail($m) { Write-Host ""; Write-Host "ERROR: $m" -ForegroundColor Red; exit 1 }
function Ask($q) { $a = Read-Host "$q [Y/n]"; return ($a -eq "" -or $a -match '^[Yy]') }

function Try-Python($exe, $extra) {
    $cmd = Get-Command $exe -ErrorAction SilentlyContinue
    if (-not $cmd) { return $null }
    $out = & $cmd.Source @extra -c "import sys; print(sys.executable)" 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
    $p = ("$out").Trim()
    if (Test-Path $p) { return $p }
    return $null
}
function Find-Python {
    $p = Try-Python "py" @("-3");   if ($p) { return $p }
    $p = Try-Python "python" @();   if ($p) { return $p }
    $f = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($f) { return $f.FullName }
    return $null
}

# ---------------------------------------------------------------- 1. Python
Say "1/5  Python"
$py = Find-Python
if (-not $py) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "Python 3 not found - installing it with winget..."
        winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
        $py = Find-Python
    }
    if (-not $py) {
        Fail "Python 3 was not found. Install it from https://www.python.org/downloads/ (64-bit), then run setup.bat again."
    }
}
$bits = & $py -c "import struct; print(struct.calcsize('P') * 8)"
if ("$bits".Trim() -ne "64") { Fail "This needs 64-bit Python. Found: $py" }
Write-Host "Using $py"
$pyw = $py -replace 'python\.exe$', 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }

# ---------------------------------------------------------------- 2. copy files
Say "2/5  Installing to $Dest"
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*phonetablet_win.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
if ((Resolve-Path $Src).Path -ne (Resolve-Path $Dest).Path) {
    Copy-Item -Path (Join-Path $Src "*") -Destination $Dest -Recurse -Force
}
Set-Content -Path (Join-Path $Dest "python.txt") -Value $pyw -Encoding ASCII

# ---------------------------------------------------------------- 3. adb
Say "3/5  adb (Android platform-tools)"
$pt = Join-Path $Dest "platform-tools"
if (-not (Test-Path (Join-Path $pt "adb.exe")) -and -not (Get-Command adb -ErrorAction SilentlyContinue)) {
    Write-Host "Downloading Google's platform-tools (about 10 MB)..."
    $zip = Join-Path $env:TEMP "platform-tools.zip"
    try {
        Invoke-WebRequest -UseBasicParsing -Uri "https://dl.google.com/android/repository/platform-tools-latest-windows.zip" -OutFile $zip
    } catch {
        Fail "Download failed: $_"
    }
    Expand-Archive -Path $zip -DestinationPath $Dest -Force
    Remove-Item $zip -Force -ErrorAction SilentlyContinue
} else {
    Write-Host "adb is available."
}

# ---------------------------------------------------------------- 4. background service
Say "4/5  Starting the background service"
$daemonDir = Join-Path $Dest "daemon"
$script = Join-Path $daemonDir "phonetablet_win.py"
$log = Join-Path $Dest "daemon.log"
$daemonArgs = "`"$script`" --log `"$log`""

$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Startup")) "Phone Tablet.lnk"))
$lnk.TargetPath = $pyw
$lnk.Arguments = $daemonArgs
$lnk.WorkingDirectory = $daemonDir
$lnk.WindowStyle = 7
$lnk.Description = "Phone Tablet daemon"
$lnk.Save()
Write-Host "It will start automatically when you sign in."

Start-Process -FilePath $pyw -ArgumentList $daemonArgs -WorkingDirectory $daemonDir -WindowStyle Hidden
Start-Sleep -Seconds 2
$running = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*phonetablet_win.py*" }
if ($running) {
    Write-Host "Running."
} else {
    Write-Host "The daemon did not stay running. Last log lines:" -ForegroundColor Yellow
    if (Test-Path $log) { Get-Content $log -Tail 8 }
}

# make the `phonetablet` command available in new terminals
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $userPath) { $userPath = "" }
if (($userPath -split ';') -notcontains $Dest) {
    [Environment]::SetEnvironmentVariable("Path", ($userPath.TrimEnd(';') + ";" + $Dest).TrimStart(';'), "User")
    Write-Host "Added $Dest to your PATH (open a new terminal to use the 'phonetablet' command)."
}

# ---------------------------------------------------------------- 5. phone app
Say "5/5  Phone app"
if (Ask "Install the app on your phone now? (needs the phone and a USB cable)") {
    & (Join-Path $Dest "install-phone.ps1") -Apk $Apk
} else {
    Write-Host "Skipped. Later, run:  phonetablet phone"
}

Say "All set"
Write-Host "Plug in the phone and the app opens by itself. Pressure: volume keys or the slider."
Write-Host "Check the pen without a phone:  phonetablet selftest"
Write-Host "Commands: phonetablet status | logs | aspect 16:10 | selftest | phone | uninstall"
