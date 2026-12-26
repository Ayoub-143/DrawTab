# Control the Phone Tablet background service on Windows. Use via phonetablet.cmd:
#   phonetablet status | logs | start | stop | restart | aspect 16:10 | area | selftest | phone [rebuild] | uninstall
param([Parameter(Position = 0)][string]$Cmd = "status", [Parameter(Position = 1)][string]$Arg = "")
$Dest = Split-Path -Parent $MyInvocation.MyCommand.Path
$Script = Join-Path $Dest "daemon\phonetablet_win.py"
$Log = Join-Path $Dest "daemon.log"

function Get-Daemon {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*phonetablet_win.py*" -and $_.Name -match '^pythonw?\.exe$' }
}
function Get-Pyw {
    $f = Join-Path $Dest "python.txt"
    if (Test-Path $f) { return (Get-Content $f -Raw).Trim() }
    return $null
}
function Start-Daemon {
    $pyw = Get-Pyw
    if (-not $pyw) { Write-Host "Not set up yet. Run setup.bat first."; return }
    $a = "`"$Script`" --log `"$Log`""
    Start-Process -FilePath $pyw -ArgumentList $a -WorkingDirectory (Join-Path $Dest "daemon") -WindowStyle Hidden
}
function Stop-Daemon {
    Get-Daemon | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

switch ($Cmd) {
    "status" {
        if (Get-Daemon) { Write-Host "Phone Tablet is running." -ForegroundColor Green } else { Write-Host "Phone Tablet is NOT running. Start it with: phonetablet start" -ForegroundColor Yellow }
        if (Test-Path $Log) { Write-Host "--- last log lines"; Get-Content $Log -Tail 8 }
    }
    "logs"    { if (Test-Path $Log) { Get-Content $Log -Wait -Tail 30 } else { Write-Host "No log yet." } }
    "start"   { if (Get-Daemon) { Write-Host "Already running." } else { Start-Daemon; Write-Host "Started." } }
    "stop"    { Stop-Daemon; Write-Host "Stopped." }
    "restart" { Stop-Daemon; Start-Sleep -Seconds 1; Start-Daemon; Write-Host "Restarted." }
    "aspect" {
        if (-not $Arg) { Write-Host "usage: phonetablet aspect 16:10   (or: auto)"; break }
        $f = Join-Path $Dest "args.txt"
        if ($Arg -eq "auto") { Remove-Item $f -ErrorAction SilentlyContinue } else { Set-Content -Path $f -Value "--aspect $Arg" -Encoding ASCII }
        Stop-Daemon; Start-Sleep -Seconds 1; Start-Daemon
        Write-Host "Pad shape set to $Arg."
    }
    "selftest" {
        $was = [bool](Get-Daemon)
        Stop-Daemon
        $pyw = Get-Pyw
        $py = $pyw -replace 'pythonw\.exe$', 'python.exe'
        & $py $Script --selftest --no-adb
        if ($was) { Start-Daemon }
    }
    "area" {
        # phonetablet area            drag a box on screen
        # phonetablet area reset      whole screen again
        # phonetablet area 200,100,800,500   exact box (X,Y,W,H)
        $py = (Get-Pyw) -replace 'pythonw\.exe$', 'python.exe'
        $ar = Join-Path $Dest "daemon\areasel.py"
        if (-not $Arg -or $Arg -eq "select") { & $py $ar ctl select }
        elseif ($Arg -in @("reset", "full", "status")) { & $py $ar ctl $Arg }
        else { & $py $ar ctl set $Arg }
    }
    "phone" {
        if ($Arg -eq "rebuild") { & (Join-Path $Dest "install-phone.ps1") -Rebuild } else { & (Join-Path $Dest "install-phone.ps1") }
    }
    "uninstall" { & (Join-Path $Dest "uninstall.ps1") }
    default { Write-Host "usage: phonetablet [status|logs|start|stop|restart|aspect W:H|area|selftest|phone [rebuild]|uninstall]" }
}
