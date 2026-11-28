#!/usr/bin/env bash
# Removes IRONCLAD Voice. Keeps the big downloads (models, voices, packs, whisper.cpp)
# unless you pass --purge. Never touches Ollama, ask-cmd, offline-ask, ~/OfflineLibrary,
# apt packages, or the fan/power services.
set -euo pipefail
APP="$HOME/.local/share/ironclad-voice"
EXE="$HOME/.local/bin/ironclad-voice"
[[ $EUID -ne 0 ]] || { echo "Run as your normal user, not sudo."; exit 1; }

[[ -x "$EXE" ]] && "$EXE" quit >/dev/null 2>&1 || true
pkill -u "$USER" -f "python -m ironclad_voice" 2>/dev/null || true

if command -v xfconf-query >/dev/null; then
  for key in "<Super>space" "<Super>1" "<Super>2" "<Super>3" "<Super>4" "<Super>Escape"; do
    cur=$(xfconf-query -c xfce4-keyboard-shortcuts -p "/commands/custom/$key" 2>/dev/null || true)
    if [[ "$cur" == *ironclad-voice* ]]; then
      xfconf-query -c xfce4-keyboard-shortcuts -p "/commands/custom/$key" -r
      echo "removed shortcut $key"
    fi
  done
  if [[ -f "$APP/shortcuts-backup.tsv" ]]; then
    while IFS=$'\t' read -r key old; do
      [[ -n "$key" && -n "$old" ]] || continue
      xfconf-query -c xfce4-keyboard-shortcuts -p "/commands/custom/$key" -s "$old" 2>/dev/null \
        || xfconf-query -c xfce4-keyboard-shortcuts -p "/commands/custom/$key" -n -t string -s "$old"
      echo "restored $key -> $old"
    done < "$APP/shortcuts-backup.tsv"
    rm -f "$APP/shortcuts-backup.tsv"
  fi
fi

rm -f "$HOME/.config/autostart/ironclad-voice.desktop" "$HOME/.local/share/applications/ironclad-voice.desktop" "$EXE"
rm -rf "$APP/app"
echo "removed launcher, autostart and app code"

if [[ "${1:-}" == "--purge" ]]; then
  rm -rf "$APP" "$HOME/.config/ironclad-voice"
  echo "purged $APP (venv, whisper.cpp, models, voices, translation packs, index) and settings"
else
  echo "kept downloads in $APP (about 2.5 GB). Run ./uninstall.sh --purge to delete them too."
fi
