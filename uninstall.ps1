# Removes Phone Tablet from Windows (and the app from the phone if it is plugged in).
$ErrorActionPreference = "Continue"
$Dest = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "==> Stopping the daemon" -ForegroundColor Cyan
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*phonetablet_win.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Remove-Item (Join-Path ([Environment]::GetFolderPath("Startup")) "Phone Tablet.lnk") -Force -ErrorAction SilentlyContinue

$adb = Join-Path $Dest "platform-tools\adb.exe"
if (-not (Test-Path $adb)) { $c = Get-Command adb -ErrorAction SilentlyContinue; if ($c) { $adb = $c.Source } else { $adb = $null } }
if ($adb) {
    $dev = & $adb devices 2>$null | Select-Object -Skip 1 | Where-Object { $_ -match '\tdevice$' }
    if ($dev) {
        Write-Host "==> Removing the app from the phone" -ForegroundColor Cyan
        & $adb uninstall dev.phonetablet
    }
    & $adb kill-server 2>$null | Out-Null
}

Write-Host "==> Removing files" -ForegroundColor Cyan
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($userPath) {
    $new = (($userPath -split ';') | Where-Object { $_ -and $_ -ne $Dest }) -join ';'
    [Environment]::SetEnvironmentVariable("Path", $new, "User")
}
Set-Location $env:TEMP
Remove-Item $Dest -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "Gone. (The Android SDK, if the build downloaded one, is in $env:LOCALAPPDATA\phonetablet-sdk - delete it to free space.)"
