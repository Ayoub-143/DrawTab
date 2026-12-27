# Installs the Android app on your phone from Windows.
#   - If an APK is available (-Apk, phonetablet.apk next to this script, or an earlier build), it installs that.
#     Easiest: copy the app-debug.apk that the Linux build produced and pass it with -Apk.
#   - Otherwise it builds the app here (downloads JDK 25 + Android SDK the first time, ~1 GB).
# Run via:  phonetablet phone      (add 'rebuild' to ignore an existing APK and build again)
param([string]$Apk = "", [switch]$Rebuild)
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Sdk = Join-Path $env:LOCALAPPDATA "phonetablet-sdk"

function Say($m) { Write-Host ""; Write-Host "==> $m" -ForegroundColor Cyan }
function Fail($m) { Write-Host ""; Write-Host "ERROR: $m" -ForegroundColor Red; exit 1 }
function Ask($q) { $a = Read-Host "$q [Y/n]"; return ($a -eq "" -or $a -match '^[Yy]') }

function Find-Adb {
    $local = Join-Path $env:LOCALAPPDATA "phonetablet\platform-tools\adb.exe"
    if (Test-Path $local) { return $local }
    $c = Get-Command adb -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $sdkAdb = Join-Path $Sdk "platform-tools\adb.exe"
    if (Test-Path $sdkAdb) { return $sdkAdb }
    return $null
}

function Test-Jdk25($dir) {
    # a real JDK 25 has bin\javac.exe and a "release" file saying JAVA_VERSION="25..."
    if (-not $dir) { return $false }
    if (-not (Test-Path (Join-Path $dir "bin\javac.exe"))) { return $false }
    $rel = Join-Path $dir "release"
    if (-not (Test-Path $rel)) { return $false }
    return [bool](Select-String -Path $rel -Pattern '^JAVA_VERSION="25' -Quiet)
}

function Find-Jdk25 {
    $roots = @($env:JAVA_HOME)
    foreach ($base in @("$env:ProgramFiles\Eclipse Adoptium", "$env:ProgramFiles\Microsoft", "$env:ProgramFiles\Java")) {
        $roots += Get-ChildItem $base -Directory -Filter "jdk-25*" -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty FullName
    }
    foreach ($r in $roots) {
        if (Test-Jdk25 $r) { return $r }
    }
    return $null
}

# ---------------------------------------------------------------- pick or build the APK
if ($Apk -and -not (Test-Path $Apk)) { Fail "APK not found: $Apk" }
if (-not $Apk -and -not $Rebuild) {
    foreach ($cand in @((Join-Path $Here "phonetablet.apk"),
                        (Join-Path $Here "android\app\build\outputs\apk\debug\app-debug.apk"))) {
        if (Test-Path $cand) { $Apk = $cand; Write-Host "Using existing APK: $cand"; break }
    }
}

if (-not $Apk) {
    Say "Building the app (one-time downloads of about 1 GB; the first build takes several minutes)"
    Write-Host "While it builds, get the phone ready (one time only):"
    Write-Host "  1. Settings > About phone > tap 'Build number' 7 times"
    Write-Host "  2. Settings > System > Developer options > turn on 'USB debugging'"
    Write-Host "  3. Plug the phone into the PC with a USB cable"

    # JDK 25 (Gradle 9.1+ is the first Gradle that runs on it; the app itself is still compiled for Java 17 bytecode)
    $jdk = Find-Jdk25
    if (-not $jdk) {
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            Fail "JDK 25 is needed. Install 'Temurin 25' from https://adoptium.net and run this again."
        }
        Say "Installing JDK 25"
        winget install -e --id EclipseAdoptium.Temurin.25.JDK --silent --accept-package-agreements --accept-source-agreements
        $jdk = Find-Jdk25
        if (-not $jdk) { Fail "JDK 25 was installed but not found. Open a new terminal and run: phonetablet phone" }
    }
    $env:JAVA_HOME = $jdk
    $env:Path = "$jdk\bin;$env:Path"

    # Android SDK
    $sm = Join-Path $Sdk "cmdline-tools\latest\bin\sdkmanager.bat"
    if (-not (Test-Path (Join-Path $Sdk "platforms\android-34")) -or -not (Test-Path (Join-Path $Sdk "build-tools\36.0.0"))) {
        Say "Downloading the Android SDK parts needed to build"
        Write-Host "This accepts Google's Android SDK license: https://developer.android.com/studio/terms"
        if (-not (Ask "Continue?")) { exit 1 }
        if (-not (Test-Path $sm)) {
            $zip = Join-Path $env:TEMP "cmdline-tools.zip"
            $tmp = Join-Path $env:TEMP "cmdline-tools-extract"
            try {
                Invoke-WebRequest -UseBasicParsing -Uri "https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip" -OutFile $zip
            } catch {
                Fail "Download failed: $_"
            }
            if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
            Expand-Archive -Path $zip -DestinationPath $tmp -Force
            New-Item -ItemType Directory -Force -Path (Join-Path $Sdk "cmdline-tools") | Out-Null
            $latest = Join-Path $Sdk "cmdline-tools\latest"
            if (Test-Path $latest) { Remove-Item $latest -Recurse -Force }
            Move-Item (Join-Path $tmp "cmdline-tools") $latest
            Remove-Item $zip -Force -ErrorAction SilentlyContinue
        }
        1..60 | ForEach-Object { "y" } | & $sm "--sdk_root=$Sdk" --licenses | Out-Null
        & $sm "--sdk_root=$Sdk" "platform-tools" "platforms;android-34" "build-tools;36.0.0"
    }

    # Build
    $props = "sdk.dir=" + ($Sdk -replace '\\', '/')
    Set-Content -Path (Join-Path $Here "android\local.properties") -Value $props -Encoding ASCII
    Push-Location (Join-Path $Here "android")
    & .\gradlew.bat --console=plain assembleDebug
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { Fail "The build failed (see the messages above)." }
    $Apk = Join-Path $Here "android\app\build\outputs\apk\debug\app-debug.apk"
    if (-not (Test-Path $Apk)) { Fail "Build finished but the APK is missing: $Apk" }
}

# ---------------------------------------------------------------- wait for the phone
$adb = Find-Adb
if (-not $adb) { Fail "adb was not found. Run setup.bat again." }
Say "Waiting for your phone"
$shown = ""
while ($true) {
    $lines = & $adb devices 2>$null | Select-Object -Skip 1 | Where-Object { $_ -match '\S' -and $_ -notmatch '^\*' }
    $state = ""
    if ($lines) { $state = (($lines | Select-Object -First 1) -split '\s+')[1] }
    if ($state -eq "device") { break }
    switch ($state) {
        "unauthorized" { $msg = "Look at the phone and tap Allow on the 'Allow USB debugging?' prompt (tick 'Always allow')." }
        "offline"      { $msg = "The phone shows as offline - unplug and replug the cable." }
        default        { $msg = "Plug the phone in with a USB cable and make sure USB debugging is on. (If it never shows up, install your phone maker's USB driver.)" }
    }
    if ($msg -ne $shown) { Write-Host "  $msg"; $shown = $msg }
    Start-Sleep -Seconds 2
}

Say "Installing on the phone"
& $adb install -r $Apk
& $adb shell am start -n dev.phonetablet/.MainActivity | Out-Null
Write-Host ""
Write-Host "Done. The app is open on your phone. From now on just plug it in - it opens by itself."
