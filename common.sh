#!/usr/bin/env bash
# Shared helpers for setup.sh / install-phone.sh / uninstall.sh (sourced, not run).

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

# ask "question" -> true for Enter/y, false for n. Non-interactive runs answer yes.
ask() {
  local a
  if [ ! -t 0 ]; then return 0; fi
  read -r -p "$1 [Y/n] " a || return 0
  [[ -z "$a" || "$a" =~ ^[Yy] ]]
}

# pm_install <arch pkg> <debian pkg> <fedora pkg>
pm_install() {
  if command -v pacman >/dev/null 2>&1; then
    sudo pacman -S --needed --noconfirm "$1"
  elif command -v apt-get >/dev/null 2>&1; then
    sudo apt-get install -y "$2"
  elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y "$3"
  else
    echo "Please install '$1' with your package manager, then re-run this script."
    exit 1
  fi
}
