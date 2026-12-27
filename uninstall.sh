#!/usr/bin/env bash
# Removes Phone Tablet from the laptop (and the app from the phone if it is plugged in).
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/common.sh"

say "Stopping the service"
systemctl --user disable --now phonetablet 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/phonetablet.service"
systemctl --user daemon-reload 2>/dev/null || true

if command -v adb >/dev/null 2>&1 && adb devices | awk 'NR>1 && $2=="device"' | grep -q .; then
  say "Removing the app from the phone"
  adb uninstall dev.phonetablet || true
fi

if ask "Also remove the uinput permission rule (/etc/udev, /etc/modules-load.d)?"; then
  sudo rm -f /etc/udev/rules.d/60-phonetablet-uinput.rules /etc/modules-load.d/uinput.conf
  sudo udevadm control --reload-rules
fi

say "Removing files"
rm -f "$HOME/.local/bin/phonetablet"
rm -rf "$HOME/.config/phonetablet" "$HOME/.local/share/phonetablet"
echo "Gone. (Downloads from building the phone app, if any, are in ~/.local/share/phonetablet-sdk (Android SDK) and ~/.local/share/phonetablet-jdk (JDK 25) - delete them to free space.)"
