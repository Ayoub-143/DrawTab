#!/usr/bin/env bash
# Phone Tablet - one-command setup for the laptop (Linux). Safe to re-run; re-running updates it.
#
#   ./setup.sh
#
# Afterwards the daemon runs in the background by itself. Just plug the phone in.
set -euo pipefail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$SRC/common.sh"
DEST="$HOME/.local/share/phonetablet"
BIN="$HOME/.local/bin"
UNIT_DIR="$HOME/.config/systemd/user"

say "1/5  Checking tools (adb, python3)"
command -v python3 >/dev/null 2>&1 || pm_install python python3 python3
command -v adb >/dev/null 2>&1 || pm_install android-tools adb android-tools
# area picker for "phonetablet area" (Wayland); optional, so never stop setup if it fails
if [ -n "${WAYLAND_DISPLAY:-}" ] && ! command -v slurp >/dev/null 2>&1; then
  ( pm_install slurp slurp slurp ) || echo "Could not install slurp - the area picker needs it (phonetablet area X,Y,W,H still works)."
fi
# screen capture for the "Screen view" (Wayland); optional too
if [ -n "${WAYLAND_DISPLAY:-}" ] && ! command -v grim >/dev/null 2>&1; then
  ( pm_install grim grim grim ) || echo "Could not install grim - the phone's Screen view needs it (sudo pacman -S grim)."
fi

say "2/5  Allowing virtual tablets (uinput) - needs sudo once"
echo uinput | sudo tee /etc/modules-load.d/uinput.conf >/dev/null
if [ -e /dev/uinput ] || grep -qs '/uinput' "/lib/modules/$(uname -r)/modules.builtin"; then
  echo "uinput is already available."
elif ! sudo modprobe uinput; then
  echo
  echo "!! Could not load the uinput kernel module for the running kernel ($(uname -r))."
  echo "   This usually means the kernel was updated but the PC was not rebooted yet"
  echo "   (the running kernel's module files are gone). Reboot, then run ./setup.sh again."
  exit 1
fi
echo 'KERNEL=="uinput", SUBSYSTEM=="misc", OPTIONS+="static_node=uinput", TAG+="uaccess"' \
  | sudo tee /etc/udev/rules.d/60-phonetablet-uinput.rules >/dev/null
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=misc --sysname-match=uinput || true
# Takes effect immediately for this session (the udev rule makes it permanent):
command -v setfacl >/dev/null 2>&1 && sudo setfacl -m "u:$USER:rw" /dev/uinput || true

say "3/5  Installing to $DEST"
mkdir -p "$DEST" "$BIN" "$UNIT_DIR"
if [ "$SRC" != "$DEST" ]; then
  cp -a "$SRC/." "$DEST/"
fi
chmod +x "$DEST"/*.sh "$DEST/daemon/phonetablet.py" "$DEST/android/gradlew" 2>/dev/null || true

cat > "$BIN/phonetablet" <<'EOF'
#!/usr/bin/env bash
# Control the Phone Tablet background service.
SHARE="$HOME/.local/share/phonetablet"
case "${1:-status}" in
  status)  systemctl --user status phonetablet --no-pager ;;
  logs)    journalctl --user -u phonetablet -f ;;
  start|stop|restart) systemctl --user "$1" phonetablet ;;
  aspect)
    [ -n "${2:-}" ] || { echo "usage: phonetablet aspect 16:10   (or: auto)"; exit 1; }
    mkdir -p "$HOME/.config/phonetablet"
    echo "PHONETABLET_ARGS=--aspect $2" > "$HOME/.config/phonetablet/env"
    systemctl --user restart phonetablet && echo "aspect set to $2" ;;
  area)
    # limit the pen to part of the screen:  area (drag a box) | area reset | area status | area X,Y,W,H
    case "${2:-select}" in
      select|reset|full|status) exec python3 "$SHARE/daemon/areasel.py" ctl "${2:-select}" ;;
      *) exec python3 "$SHARE/daemon/areasel.py" ctl set "${@:2}" ;;
    esac ;;
  phone)   exec "$SHARE/install-phone.sh" ;;
  uninstall) exec "$SHARE/uninstall.sh" ;;
  *) echo "usage: phonetablet [status|logs|start|stop|restart|aspect W:H|area|phone|uninstall]" ;;
esac
EOF
chmod +x "$BIN/phonetablet"

say "4/5  Starting the background service"
cat > "$UNIT_DIR/phonetablet.service" <<EOF
[Unit]
Description=Phone Tablet (use an Android phone as a pen tablet)
StartLimitIntervalSec=0

[Service]
EnvironmentFile=-%h/.config/phonetablet/env
ExecStart=/usr/bin/env python3 $DEST/daemon/phonetablet.py \$PHONETABLET_ARGS
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF
if systemctl --user daemon-reload 2>/dev/null; then
  systemctl --user enable phonetablet >/dev/null 2>&1
  systemctl --user restart phonetablet
  sleep 1
  if systemctl --user is-active --quiet phonetablet; then
    echo "Service is running and will start at every login."
  else
    echo "Service did not start yet - if /dev/uinput is not writable, log out and in once. Check: phonetablet logs"
  fi
else
  echo "systemd user services are not available here. Run the daemon by hand: $DEST/daemon/run.sh"
fi
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) echo "Note: add $BIN to your PATH to use the 'phonetablet' command." ;;
esac

say "5/5  Phone app"
if ask "Build and install the app on your phone now? (needs the phone and a USB cable)"; then
  "$DEST/install-phone.sh"
else
  echo "Skipped. Later, run:  phonetablet phone"
fi

say "All set"
echo "Plug in the phone and the app opens by itself. Pressure: volume keys or the slider."
echo "Commands: phonetablet status | logs | area | aspect 16:10 | phone | uninstall"
