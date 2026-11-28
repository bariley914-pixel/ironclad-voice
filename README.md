# IRONCLAD Voice

An offline English/Spanish voice assistant for a Dell Latitude 7414 Rugged Extreme (reference machine),
Linux Mint 22.3 XFCE, i7-6600U 2C/4T, 32 GB RAM). It needs no network at runtime. The only socket it
opens is a private Unix socket. It talks only to loopback services on this machine: Ollama on
`127.0.0.1:11434`, and kiwix-serve (`127.0.0.1:8080`) and whisper-server (127.0.0.1, ports 8178-8199) when
they are running. The code refuses any other host.

**Install:** follow [INSTALL-STEPS.md](INSTALL-STEPS.md) (numbered single commands), or run `./install.sh all`.
Before the first use, pull the two Ollama models the defaults use: `ollama pull qwen2.5:1.5b` and
`ollama pull nomic-embed-text`.

## What it does
| Mode | Key | You say | It does |
|------|-----|---------|---------|
| Translate | Super+1 | anything in English or Spanish | Hands-free conversation: Super+Space starts it, then each turn is heard, translated to the other language with Argos, shown in a chat view and spoken with Piper (see below) |
| Field Tech | Super+2 | "R-404A pressure at 35 degrees", "conveyor VFD fault OC1" | Searches `~/OfflineLibrary` (PDF/text index plus Kiwix ZIMs), summarizes with qwen2.5:1.5b, cites the source, and speaks it |
| Coding | Super+3 | "find files bigger than a gig" | Gets a command from `ask-cmd` (or from Ollama directly) and shows it. It **never auto-runs**: say "run it" / "ejecútalo" or press Enter |
| Emergency | Super+4 or the red button | "he's bleeding", "no respira", "ask where it hurts" | No LLM, for speed. Built-in bilingual first-aid steps, then WikiMed passages read directly, plus set phrases spoken in the other language |

- **Listening:** Super+Space toggles recording (beep and red LISTENING bar). On stop, whisper.cpp
  transcribes and detects English or Spanish, and the answer comes back in the language you spoke.
- **Hands-free Translate (conversation):** in Translate mode, Super+Space (or Space in the window) starts a session. It shows and
  says "Ready, go ahead. / Listo, adelante." and then listens by itself: when someone stops talking
  (~0.8 s of quiet) it detects English or Spanish, translates to the other language, shows the turn
  (what it heard small, the translation large; English speaker left/blue, Spanish speaker right/orange)
  and speaks it. The mic is off while it speaks, then it listens again (beep + "Listening / Escuchando").
  - **Super+Space** (or Space) again ends the session. **Esc while it is speaking** stops the speech only and it keeps
    listening; **Esc while listening** ends the session. Two minutes with nobody talking ends it too.
  - A translation that is far longer than what was said, or loops, is shown with "?" and it says
    "Please repeat" / "Repita, por favor" to the speaker instead of reading it out.
  - Short or unsure clips (under 1.2 s, e.g. a lone "Sí") are transcribed a second time forced to the
    other language and the better one is picked (known short words, then whisper confidence, then
    turn-taking). A clip whose transcript already has known words of its own language and none of the
    other is accepted without the second pass.
  - Speech is answered as soon as the speaker pauses (about 0.3 s of quiet): the words are recognised,
    translated and the first sentence is prepared while the person is still pausing, and used if they
    stop. Measurements, the model trade-off and the experiments that were rejected: `docs/TRANSLATE.md`.
  - Models stay loaded through a session (32 GB profile), so Field Tech answers right after it without a
    reload. On an 8 GB machine set `translate_unload_llm` to true to free ~1 GB per session instead. Typed text during a session is added to the chat but not spoken.
  - Speech detection is a loudness check (no extra software): loud steady noise (engine, hammering)
    can trigger it, and there is no echo cancelling. Tune with the `vad_*` and `translate_*` keys in
    `~/.config/ironclad-voice/config.json` (defaults in `config.py`). Set `translate_conversation`
    to false to go back to push-to-talk translate.
  - Each turn is also appended to `~/.local/share/ironclad-voice/translate.log` (what was heard, the
    translation and the direction). Set `"translate_log": ""` in the config to stop that.
- **Emergency phrase board:** in Emergency mode, the window shows 22 buttons (¿Está herido?, ¿Dónde le duele?, …).
  Click one and it speaks the Spanish phrase out loud.
- **Cancel:** Super+Esc (global) or Esc (in the window) stops speech, recording and any pending command.

## Live GPS (IroncladGo RoadMate)
Map mode can show where you are, using the Magellan RoadMate 1430 (IroncladGo) as a USB GPS.
1. On the RoadMate: **TOOLS > GPS TO LAPTOP**, plug the USB cable into the laptop, tap OK.
   `GpsBridge.exe` switches the RoadMate's USB to serial (045e:00ce) and streams NMEA from its SiRF GPS (`COM7:`).
2. Linux's stock `ipaq` driver makes it `/dev/ttyUSB*` (you must be in `dialout`). `ironclad_voice/gps.py` finds it by USB id.
3. Map view: **GPS** button centres on you and follows (drag to stop following); the bottom bar shows fix/satellites.
   Maps voice: "where am I" / "¿dónde estoy?" gives coordinates, nearest city, distance and direction.
4. Tap **STOP** on the RoadMate to get its drives back. Config keys: `gps_enabled`, `gps_port` ("auto" or a /dev path), `gps_usb_ids`, `gps_stale_s`.

The first-aid cards in `ironclad_voice/phrases.py` are unreviewed drafts. They are not medical advice:
have a qualified person review them before anyone relies on them.

## Layout
```
ironclad_voice/
  cli.py        ironclad-voice CLI (run, toggle, mode N, cancel, confirm, emergency, index, selftest, smoketest)
  gui.py        Tkinter window (keyboard and mouse; touchscreen not needed)
  ipc.py        Unix socket ($XDG_RUNTIME_DIR/ironclad-voice.sock, mode 0600) used by the XFCE shortcuts
  controller.py state machine: record > transcribe > mode handler > screen and speech
  audio.py      arecord/aplay, beeps
  stt.py        whisper.cpp: a loopback whisper-server kept loaded (or one process per request), small then base
  translate.py  Argos packs run directly with CTranslate2 (no torch/stanza); translation sanity check
  conversation.py hands-free Translate session (listen > detect turn > translate > show > speak)
  vad.py        energy-based speech start/end detection (adaptive noise floor, pre-roll)
  chat.py       Translate chat view model (no Tk, testable)
  tts.py        Piper (en_US-lessac-medium, es_MX-claude-high)
  ollama.py     loopback-only Ollama client
  library.py    SQLite FTS5 + nomic-embed-text hybrid index; ZIM search (routed kiwix.py first, libzim fallback)
  kiwix.py      topic-routed search over kiwix-serve (127.0.0.1:8080) + the zimgit PDF index, using
                ~/OfflineLibrary/catalog.json (vendored copy of offline-ask's offline_library.py)
  modes.py      the four modes + command safety classifier
  gps.py        live NMEA GPS feed (IroncladGo RoadMate over USB serial), no pyserial
  phrases.py    built-in bilingual first-aid cards + set phrases
  smoke.py      real-model end-to-end test with no microphone
tests/          unit tests using mocks (no models needed): python -m pytest -q tests
install.sh / uninstall.sh / INSTALL-STEPS.md
```
Installed to: `~/.local/share/ironclad-voice/` (app, venv, whisper.cpp, models, voices, argos, index),
`~/.local/bin/ironclad-voice`, `~/.config/autostart/ironclad-voice.desktop`, `~/.config/ironclad-voice/config.json`.

## Memory (32 GB profile)
The reference machine went from 8 GB to 32 GB RAM. RAM is no longer the limit, so the app keeps every model
loaded instead of loading it per use (about 2 GB resident in total). The CPU (2 cores / 4 threads) is
still the limit, which is why the models themselves did not get bigger.

| Setting (config.py) | 32 GB default | Old 8 GB behaviour |
|---|---|---|
| `whisper_resident` | one whisper-server for the app's lifetime (~600 MB, `small`) | whisper-cli loaded per request |
| `ollama_keep_alive` | `-1`: LLM + embedder never expire | LLM dropped after 30 min idle, embedder after 5 min |
| `preload_models` | whisper, LLM, Coding LLM and embedder loaded at app start | only the Field Tech LLM |
| `translate_unload_llm` | `false`: Field Tech stays loaded through Translate | unloaded at every session start |
| `ollama_num_thread` | `4` (all hardware threads) | Ollama default, 2 |

Measured with `stress/ram_bench.py` on the reference machine, 2026-11-23 (qwen2.5:1.5b, whisper small;
report in `stress/ram_bench_report.json`):

| What the user waits for | Before | After |
|---|---|---|
| LLM first token once the model had been dropped | 7.1–7.8 s | 0.29 s |
| Library query embedding once dropped (any question >5 min after the last) | 0.7–1.1 s | 0.06 s |
| Push-to-talk speech-to-text, short clip | 2.0–2.2 s | 1.4–1.7 s |
| Field Tech question right after a Translate session | 19.6 s | 13.0 s |
| LLM speed with 4 threads | — | decode about 20% faster, prompt reading about 7% faster |

What did not change: a new Field Tech answer still spends ~12 s reading its ~400-token prompt
(retrieved passages) at ~32 tokens/s. That is CPU-bound; more RAM does not help it.

On an 8 GB machine set `whisper_resident`/`preload_models` to false, `translate_unload_llm` to true
and `ollama_keep_alive` to `"30m"`. If Ollama is down, keyword search still works, and Field Tech reads
the best passage instead of summarizing. Emergency mode never loads an LLM.

## Safety rules built in
- Coding never auto-runs. Voice confirmation works only for short "run it" / "ejecútalo" replies.
- These commands are **blocked**: anything with `sudo`/`su`/`pkexec`; anything touching the fan/power setup
  (dell-cool-profile, dell-fan-*, fan-keeper, rapl, powercap, i8k); and anything that uses the network
  (curl, wget, ssh, scp, git push/pull, ping, nmap…).
- These commands are **risky** and run on the Enter key only: rm -r/-f, dd, mkfs, shred, kill, systemctl stop/disable/restart, reboot, apt remove…
- Unit tests check statically that there are no TCP sockets, no `shell=True`, no non-localhost URLs in the app,
  and that the install/uninstall scripts never touch the fan/power services, Ollama or systemctl.
- The built-in first-aid text is short, standard lay guidance in the style of Red Cross/AHA public advice.
  It is **not** medical training. Every serious card says to call 911. Please read through `phrases.py` once.

## Config
Edit `~/.config/ironclad-voice/config.json`. Any key from `ironclad_voice/config.py` `DEFAULTS` can be overridden,
for example `"start_mode": "emergency"`, `"font_size": 32`, or `"coding_backend": "ollama"` to skip ask-cmd.

## Tests
```
python3 -m pytest -q tests        # no models, mic or Ollama needed
```

## License
MIT, see [LICENSE](LICENSE). The third-party components this app uses keep their own licences: whisper.cpp,
Piper, Argos Translate, Ollama and Kiwix are installed from their publishers, and the speech, voice and
language-pack files that `install.sh` downloads are not redistributed in this repository.
