# IRONCLAD Voice: install steps (one command at a time)

Do this at home on Wi-Fi, logged in to the XFCE desktop as your own user, in one terminal window.
Paste **one** command, wait for it to finish, then paste the next. If a step fails, just paste
that same step again: every step skips work that's already done and resumes downloads.

Before step 1, `ironclad-voice.tar.gz` needs to be in `~/Downloads` (Grok Bot copies it there).

Sizes are **estimates** unless marked *measured*. The total download is about **1.4 to 1.6 GB**,
and the install takes about **2.5 GB** of disk.

| # | Paste this | What it does | Download |
|---|-----------|--------------|----------|
| 1 | `tar -xzf ~/Downloads/ironclad-voice.tar.gz -C ~/Downloads` | Unpacks the installer | none |
| 2 | `cd ~/Downloads/ironclad-voice && ./install.sh check` | Checks disk space, Ollama and ask-cmd. Changes nothing | none |
| 3 | `./install.sh apt` | **Asks for your sudo password.** Installs git, build-essential, cmake, ffmpeg, alsa-utils, pipx, python3-venv, python3-tk, poppler-utils, curl | est. 150 to 300 MB |
| 4 | `./install.sh app` | Copies the app to `~/.local/share/ironclad-voice` and builds its own Python environment | ~137 MB *measured* |
| 5 | `./install.sh whisper` | Downloads whisper.cpp v1.9.5 and compiles it (est. 3 to 8 minutes, fan stays on full) | ~15 MB |
| 6 | `./install.sh models` | Whisper speech models: `small` (main) and `base` (fallback) | ~636 MB *measured* |
| 7 | `./install.sh translate` | English to Spanish and Spanish to English translation packs, plus a test translation | ~373 MB *measured* |
| 8 | `./install.sh voices` | Piper voices: English (US) and Spanish (Mexico) | ~126 MB *measured* |
| 9 | `./install.sh integrate` | Starts the app at login and sets the keyboard shortcuts | none |
| 10 | `./install.sh selftest` | Lists what's installed. It should end in **READY** | none |
| 11 | `ironclad-voice smoketest` | Real test with no mic: Piper speaks, whisper hears, Argos translates, in both languages | none |
| 12 | `arecord -d 3 -f S16_LE -r 16000 /tmp/mic.wav && aplay /tmp/mic.wav` | Mic check: talk for 3 seconds, then it plays you back | none |
| 13 | `setsid -f ironclad-voice` | Starts the app now. After this it starts on its own at every login | none |
| 14 | *(optional)* `ironclad-voice index` | Indexes the PDFs and text files in `~/OfflineLibrary` for Field Tech search. Re-run it after adding files | none |

If you open a new terminal after step 2, run `cd ~/Downloads/ironclad-voice` first.

Field Tech and Emergency search the Kiwix books through the `kiwix-serve` service that is already running on 127.0.0.1:8080, using `~/OfflineLibrary/catalog.json` (medical questions go to WikiMed and the field-medicine books first). In step 10 the lines **library catalog.json** and **kiwix-serve (routed search)** should both say OK. If kiwix-serve is stopped, the app falls back to opening the ZIM files directly.

## Using it
- **Super+Space** (Windows key + Space): start listening (beep and red bar). Press it again to stop, and it answers.
- **Super+1** Translate · **Super+2** Field Tech · **Super+3** Coding · **Super+4** Emergency (switches mode and starts listening right away)
- **Big red EMERGENCY button** on the window: same as Super+4, for the mouse or trackpad.
- **Super+Esc**: shut it up or cancel, from anywhere. **Esc** works too while the window has focus.
- **Coding mode:** it only shows the command. Say "run it" / "ejecútalo", or press **Enter** in the window. Risky commands (delete, format, kill, reboot) run on **Enter only**.
- You can switch modes by voice: "emergency mode" / "modo emergencia", "field tech mode" / "modo técnico", and so on.

## Undo
- `./uninstall.sh` removes the app, autostart and shortcuts, and puts back any shortcut it replaced. It keeps the ~2.5 GB of downloads.
- `./uninstall.sh --purge` also deletes the downloads.
- Neither one touches Ollama, ask-cmd, offline-ask, `~/OfflineLibrary`, apt packages, or the fan/power setup.
