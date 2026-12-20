#!/usr/bin/env bash
# Builds the Android app on this laptop and installs it on your phone. No Android Studio needed.
# Downloads what it needs (JDK 17, Android SDK) the first time. Run via:  phonetablet phone
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/common.sh"
APP="$HERE/android"
SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/.local/share/phonetablet-sdk}}"
CMDLINE_URL="https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip"

# ---- JDK 17 (the Android Gradle plugin used here needs exactly 17, not newer)
find_jdk17() {
  local d
  for d in /usr/lib/jvm/java-17-openjdk /usr/lib/jvm/java-17-openjdk-amd64 /usr/lib/jvm/jdk-17* /usr/lib/jvm/java-17-*; do
    if [ -x "$d/bin/javac" ]; then echo "$d"; return 0; fi
  done
  return 1
}
if ! JAVA_HOME="$(find_jdk17)"; then
  say "Installing JDK 17 (needed to build the app)"
  pm_install jdk17-openjdk openjdk-17-jdk java-17-openjdk-devel
  JAVA_HOME="$(find_jdk17)" || { echo "JDK 17 still not found after install."; exit 1; }
fi
export JAVA_HOME PATH="$JAVA_HOME/bin:$PATH"

# ---- Android SDK (command-line tools only)
SDKMGR="$SDK/cmdline-tools/latest/bin/sdkmanager"
if [ ! -d "$SDK/platforms/android-34" ] || [ ! -d "$SDK/build-tools/34.0.0" ]; then
  say "Downloading the Android SDK parts needed to build (one time, a few hundred MB)"
  echo "This accepts Google's Android SDK license: https://developer.android.com/studio/terms"
  ask "Continue?" || exit 1
  if [ ! -x "$SDKMGR" ]; then
    command -v unzip >/dev/null 2>&1 || pm_install unzip unzip unzip
    command -v curl >/dev/null 2>&1 || pm_install curl curl curl
    tmp="$(mktemp -d)"
    curl -fL --progress-bar "$CMDLINE_URL" -o "$tmp/cmdline.zip"
    unzip -q "$tmp/cmdline.zip" -d "$tmp"
    mkdir -p "$SDK/cmdline-tools"
    rm -rf "$SDK/cmdline-tools/latest"
    mv "$tmp/cmdline-tools" "$SDK/cmdline-tools/latest"
    rm -rf "$tmp"
  fi
  yes | "$SDKMGR" --sdk_root="$SDK" --licenses >/dev/null 2>&1 || true
  "$SDKMGR" --sdk_root="$SDK" "platform-tools" "platforms;android-34" "build-tools;34.0.0"
fi
echo "sdk.dir=$SDK" > "$APP/local.properties"

# ---- Build
say "Building the app (first run downloads Gradle and libraries - a few minutes)"
cat <<'EOF'
While it builds, get the phone ready (one time only):
  1. Settings > About phone > tap "Build number" 7 times
  2. Settings > System > Developer options > turn on "USB debugging"
  3. Plug the phone into the laptop with a USB cable
EOF
chmod +x "$APP/gradlew"
echo "(Gradle prints progress below. Long pauses while it downloads are normal.)"
( cd "$APP" && ./gradlew --console=plain assembleDebug )
APK="$APP/app/build/outputs/apk/debug/app-debug.apk"
[ -f "$APK" ] || { echo "Build finished but the APK is missing: $APK"; exit 1; }

# ---- Wait for the phone
ADB="$(command -v adb || true)"
[ -n "$ADB" ] || ADB="$SDK/platform-tools/adb"
say "Waiting for your phone"
shown=""
while true; do
  state="$("$ADB" devices 2>/dev/null | awk 'NR>1 && $1!="" && $1!="*" {print $2; exit}')"
  case "$state" in
    device) break ;;
    unauthorized) msg="Look at the phone and tap Allow on the 'Allow USB debugging?' prompt (tick 'Always allow')." ;;
    offline) msg="The phone shows as offline - unplug and replug the cable." ;;
    *) msg="Plug the phone in with a USB cable and make sure USB debugging is on." ;;
  esac
  if [ "$msg" != "$shown" ]; then echo "  $msg"; shown="$msg"; fi
  sleep 2
done

say "Installing on the phone"
"$ADB" install -r "$APK"
"$ADB" shell am start -n dev.phonetablet/.MainActivity >/dev/null 2>&1 || true
echo
echo "Done. The app is open on your phone. From now on just plug it in - it opens by itself."
