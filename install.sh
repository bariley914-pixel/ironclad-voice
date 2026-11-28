#!/usr/bin/env bash
# IRONCLAD Voice installer (Linux Mint 22.x XFCE).
#
# Run as your normal user, from inside the XFCE desktop session.
# Only the "apt" step uses sudo. Every step is safe to re-run: finished work is skipped.
#
#   ./install.sh all          everything, in order
#   ./install.sh <step>       one step: check apt app whisper models translate voices integrate selftest
#   ./install.sh index        optional: index ~/OfflineLibrary for Field Tech search
#
# This script never touches the fan/power setup (dell-cool-profile.service, dell-fan-override,
# dell-fan-keeper.timer, rapl-limits.service), Ollama, its models, ask-cmd, offline-ask or
# ~/OfflineLibrary contents. Downloads happen only while this script runs; the app itself is
# fully offline.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$HOME/.local/share/ironclad-voice"
BIN="$HOME/.local/bin"
WHISPER_TAG="v1.9.5"
WHISPER_REPO="https://github.com/ggml-org/whisper.cpp.git"
HF_WHISPER="https://huggingface.co/ggerganov/whisper.cpp/resolve/main"
HF_PIPER="https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0"
ARGOS_EN_ES="https://argos-net.com/v1/translate-en_es-1_0.argosmodel"
ARGOS_ES_EN="https://argos-net.com/v1/translate-es_en-1_9.argosmodel"
APT_PKGS=(git build-essential cmake ffmpeg alsa-utils pipx python3-venv python3-tk python3-pil poppler-utils curl)
BUILD_JOBS=4

say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
ok()   { printf '    \033[32mOK\033[0m %s\n' "$*"; }
warn() { printf '    \033[33m!!\033[0m %s\n' "$*"; }
die()  { printf '\n\033[31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

# fetch URL DEST MIN_BYTES : resumable download, skipped if DEST is already complete
fetch() {
  local url="$1" dest="$2" min="$3" size
  if [[ -f "$dest" ]] && (( $(stat -c %s "$dest") >= min )); then ok "have $(basename "$dest")"; return; fi
  mkdir -p "$(dirname "$dest")"
  echo "    downloading $(basename "$dest") ..."
  curl -L --fail --retry 3 --retry-delay 5 -C - --progress-bar -o "$dest.part" "$url"
  size=$(stat -c %s "$dest.part")
  (( size >= min )) || die "$(basename "$dest") looks incomplete ($size bytes). Re-run this step to resume."
  mv "$dest.part" "$dest"
  ok "$(basename "$dest") ($(( size / 1048576 )) MB)"
}

step_check() {
  say "Checking this computer"
  [[ $EUID -ne 0 ]] || die "Run as your normal user, not with sudo. The script asks for sudo only for apt."
  [[ "$(uname -m)" == "x86_64" ]] || die "x86_64 only"
  local free_mb; free_mb=$(df -Pm "$HOME" | awk 'NR==2{print $4}')
  if (( free_mb < 3500 )); then warn "only ${free_mb} MB free in \$HOME; about 2.5 GB is used, plus room for temp files"; else ok "${free_mb} MB free"; fi
  if curl -s --max-time 3 http://127.0.0.1:11434/api/tags >/dev/null; then ok "Ollama is running on 127.0.0.1:11434"
  else warn "Ollama not answering on 127.0.0.1:11434 (Field Tech/Coding need it; install continues)"; fi
  if [[ -x "$BIN/ask-cmd" ]]; then ok "ask-cmd found"; else warn "ask-cmd not found (Coding mode will ask Ollama directly)"; fi
  if [[ -n "${DISPLAY:-}" ]]; then ok "desktop session detected"; else warn "no DISPLAY: run 'integrate' from a terminal inside XFCE"; fi
}

step_apt() {
  say "System packages (sudo)"
  local missing=()
  for p in "${APT_PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
  if (( ${#missing[@]} == 0 )); then ok "all apt packages already installed"; return; fi
  echo "    installing: ${missing[*]}"
  sudo apt update
  sudo apt install -y "${APT_PKGS[@]}"
}

step_app() {
  say "App + Python environment"
  mkdir -p "$APP/app" "$BIN"
  rm -rf "$APP/app/ironclad_voice"
  cp -r "$HERE/ironclad_voice" "$APP/app/"
  find "$APP/app" -name '__pycache__' -prune -exec rm -rf {} +
  cp "$HERE/requirements.txt" "$APP/requirements.txt"
  [[ -x "$APP/venv/bin/python" ]] || python3 -m venv "$APP/venv"
  "$APP/venv/bin/pip" install -q --upgrade pip
  "$APP/venv/bin/pip" install -q -r "$APP/requirements.txt"
  # tokenizers only; --no-deps keeps torch/stanza/spacy (~1.5 GB+) off this laptop
  "$APP/venv/bin/pip" install -q --no-deps argostranslate==1.11.0
  install -m 755 "$HERE/bin/ironclad-voice" "$BIN/ironclad-voice"
  "$BIN/ironclad-voice" --version >/dev/null && ok "app installed ($("$BIN/ironclad-voice" --version))"
}

step_whisper() {
  say "whisper.cpp $WHISPER_TAG with the Translate patch (build takes a few minutes)"
  local src="$APP/whisper.cpp"
  if [[ -x "$src/build/bin/whisper-cli" && -x "$src/build/bin/whisper-server" ]]; then
    ok "whisper-cli and whisper-server already built"; return
  fi
  if [[ ! -d "$src/.git" ]]; then
    git clone --depth 1 --branch "$WHISPER_TAG" "$WHISPER_REPO" "$src"
    git -C "$src" apply "$HERE/patches/whisper.cpp-icv.patch"
  fi
  cmake -S "$src" -B "$src/build" -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_TESTS=OFF
  cmake --build "$src/build" -j "$BUILD_JOBS" --config Release --target whisper-cli whisper-server
  [[ -x "$src/build/bin/whisper-cli" ]] || die "whisper-cli did not build"
  [[ -x "$src/build/bin/whisper-server" ]] || die "whisper-server did not build"
  ok "built whisper-cli and whisper-server in $src/build/bin"
}

step_models() {
  say "Whisper speech models (multilingual: English + Spanish)"
  fetch "$HF_WHISPER/ggml-small.bin" "$APP/models/ggml-small.bin" 450000000   # ~466 MiB, main model
  fetch "$HF_WHISPER/ggml-base.bin"  "$APP/models/ggml-base.bin"  140000000   # ~142 MiB, fallback
}

unpack_argos() {  # unpack_argos URL DIRNAME MIN_BYTES
  local url="$1" dir="$2" min="$3" zip
  if [[ -f "$APP/argos/$dir/metadata.json" ]]; then ok "have translation pack $dir"; return; fi
  zip="$APP/downloads/$(basename "$url")"
  fetch "$url" "$zip" "$min"
  "$APP/venv/bin/python" -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$zip" "$APP/argos"
  [[ -f "$APP/argos/$dir/metadata.json" ]] || die "pack $dir did not unpack as expected"
  rm -f "$zip"
  ok "unpacked $dir"
}

step_translate() {
  say "Argos Translate packs (English <-> Spanish)"
  [[ -x "$APP/venv/bin/python" ]] || die "run the 'app' step first"
  mkdir -p "$APP/argos" "$APP/downloads"
  unpack_argos "$ARGOS_EN_ES" "en_es" 80000000                 # ~88 MB
  unpack_argos "$ARGOS_ES_EN" "translate-es_en-1_9" 250000000  # ~285 MB
  "$BIN/ironclad-voice" translate "Where does it hurt?" en es || warn "translation test failed"
}

step_voices() {
  say "Piper voices"
  local v
  for v in "en/en_US/lessac/medium/en_US-lessac-medium" "es/es_MX/claude/high/es_MX-claude-high"; do
    fetch "$HF_PIPER/$v.onnx"      "$APP/voices/$(basename "$v").onnx" 60000000
    fetch "$HF_PIPER/$v.onnx.json" "$APP/voices/$(basename "$v").onnx.json" 1000
  done
}

set_shortcut() {  # set_shortcut "<Super>space" "command"
  local key="$1" cmd="$2" prop="/commands/custom/$1" old
  old=$(xfconf-query -c xfce4-keyboard-shortcuts -p "$prop" 2>/dev/null || true)
  if [[ -n "$old" && "$old" != *ironclad-voice* ]]; then
    printf '%s\t%s\n' "$key" "$old" >> "$APP/shortcuts-backup.tsv"
    warn "$key was '$old' (saved to shortcuts-backup.tsv; uninstall restores it)"
  fi
  xfconf-query -c xfce4-keyboard-shortcuts -p "$prop" -s "$cmd" 2>/dev/null \
    || xfconf-query -c xfce4-keyboard-shortcuts -p "$prop" -n -t string -s "$cmd"
  ok "$key -> $cmd"
}

step_integrate() {
  say "Autostart, menu entry and XFCE keyboard shortcuts"
  local exe="$BIN/ironclad-voice"
  mkdir -p "$HOME/.config/autostart" "$HOME/.local/share/applications" "$HOME/.config/ironclad-voice"
  for f in "$HOME/.config/autostart/ironclad-voice.desktop" "$HOME/.local/share/applications/ironclad-voice.desktop"; do
    sed "s#@EXE@#$exe#g" "$HERE/share/ironclad-voice.desktop" > "$f"
  done
  ok "starts at login (~/.config/autostart/ironclad-voice.desktop)"
  [[ -f "$HOME/.config/ironclad-voice/config.json" ]] || cp "$HERE/share/config.example.json" "$HOME/.config/ironclad-voice/config.json"
  if ! command -v xfconf-query >/dev/null; then warn "xfconf-query missing: shortcuts not set"; return; fi
  set_shortcut "<Super>space"  "$exe toggle"
  set_shortcut "<Super>1"      "$exe mode 1"
  set_shortcut "<Super>2"      "$exe mode 2"
  set_shortcut "<Super>3"      "$exe mode 3"
  set_shortcut "<Super>4"      "$exe emergency"
  set_shortcut "<Super>Escape" "$exe cancel"
}

step_selftest() {
  say "Self-test (no microphone needed)"
  "$BIN/ironclad-voice" selftest || warn "something above is missing; re-run that step"
}

step_index() {
  say "Indexing ~/OfflineLibrary for Field Tech search (uses Ollama nomic-embed-text)"
  "$BIN/ironclad-voice" index
}

main() {
  local s="${1:-all}"
  case "$s" in
    all) step_check; step_apt; step_app; step_whisper; step_models; step_translate; step_voices; step_integrate; step_selftest
         say "Done. Log out and back in (or run: ironclad-voice &) and press Super+Space to talk." ;;
    check|apt|app|whisper|models|translate|voices|integrate|selftest|index) "step_$s" ;;
    *) sed -n '2,20p' "$0"; exit 2 ;;
  esac
}
main "$@"
