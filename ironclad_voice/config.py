"""Configuration: defaults merged with ~/.config/ironclad-voice/config.json."""
import json
import os
from pathlib import Path

HOME = Path.home()
DATA = "~/.local/share/ironclad-voice"

DEFAULTS = {
    "data_dir": DATA,
    # Speech in (whisper.cpp). First existing model wins: small, then base.
    "whisper_bin": DATA + "/whisper.cpp/build/bin/whisper-cli",
    "whisper_models": [DATA + "/models/ggml-small.bin", DATA + "/models/ggml-base.bin"],
    "whisper_threads": 2,
    # Speech out (Piper)
    "piper_bin": DATA + "/venv/bin/piper",
    "piper_voices": {
        "en": DATA + "/voices/en_US-lessac-medium.onnx",
        "es": DATA + "/voices/es_MX-claude-high.onnx",
    },
    # Translation (Argos packs run directly with CTranslate2)
    "argos_dirs": [DATA + "/argos", "~/.local/share/argos-translate/packages"],
    # Local LLM (existing user-service Ollama). Loopback only, enforced in code.
    "ollama_url": "http://127.0.0.1:11434",
    "ollama_timeout": 1.5,
    "llm_model": "qwen2.5:1.5b",
    "fieldtech_model": "qwen2.5:1.5b",
    "embed_model": "nomic-embed-text",
    "map_online_tile_urls": [],   # empty = fully offline. See map_canvas.fetch_tile_bytes.
    "min_similarity": 0.62,
    "index_exclude": ["README.md", "README.md.bak.20261113-081022", "CATALOG.md", "IRONCLAD-offline-ask.md"],
    "num_ctx": 1024,
    # 32 GB profile (reference machine upgraded from 8 GB): keep every model loaded instead of loading per
    # use. Measured in stress/ram_bench.py; set these to "30m" / False on an 8 GB machine.
    "ollama_keep_alive": -1,        # Ollama keeps the LLM + embedder in RAM (~1.5 GB) until it restarts
    "preload_models": True,         # load whisper, the LLM and the embedder at app start
    "whisper_resident": True,       # one whisper-server for the app's lifetime (~600 MB with small)
    "ollama_num_thread": 4,         # all 4 hardware threads: decode +20%, prefill +8% vs Ollama's 2
    # Libraries
    "library_dir": "~/OfflineLibrary",
    "maps_dir": "~/OfflineLibrary/maps",
    # Live GPS from the IroncladGo RoadMate (GpsBridge.exe -> USB serial 045e:00ce -> /dev/ttyUSB*).
    "gps_enabled": True,
    "gps_port": "auto",
    "gps_usb_ids": ["045e:00ce"],
    "gps_stale_s": 10,
    "index_path": DATA + "/library-index.sqlite",
    "emergency_zim_hints": ["wikimed", "mdwiki", "medicine", "first-aid", "firstaid"],
    # Optional routed search through a local kiwix-serve (127.0.0.1 only), using a catalog.json made by
    # a separate tool. Without the routed module or the catalog, ZIMs are opened with libzim.
    "kiwix_url": "http://127.0.0.1:8080",
    "kiwix_timeout": 1.5,
    "catalog_path": "~/OfflineLibrary/catalog.json",
    "use_kiwix_serve": True,
    # Watchdog timer
    "watchdog_timeout_s": 5.0,
    # Coding mode
    "ask_cmd": "~/.local/bin/ask-cmd",
    "coding_backend": "ollama",  # or "ask-cmd"
    "command_timeout": 120,
    # Audio
    "audio_device": "default",
    "max_record_seconds": 60,
    # Window
    "font_size": 28,
    "speak_typed_replies": True,   # set false to read typed answers on screen only
    "start_mode": "translate",
    # Hands-free conversation translator (Translate mode). See conversation.py / vad.py.
    "translate_conversation": True,
    "translate_idle_timeout_s": 120,
    "translate_unload_llm": False,  # True frees ~1 GB per session but costs a cold Field Tech reload
    "translate_ready_prompt": True,
    "translate_cue_beep": True,
    "translate_resume_skip_s": 0.15,
    "translate_short_s": 1.2,
    "translate_min_lang_p": 0.8,
    "translate_lang_margin": 0.15,
    "translate_sure_lang_p": 0.95,
    "translate_fixes": True,
    "translate_whisper_server": True,
    "translate_whisper_threads": 3,
    "vad_frame_ms": 30,
    "vad_calibrate_s": 0.5,
    "vad_start_ratio": 3.0,
    "vad_end_ratio": 2.0,
    "vad_min_rms": 250,
    "vad_start_frames": 3,
    "vad_end_silence_s": 0.8,
    "vad_min_utterance_s": 0.3,
    "vad_max_utterance_s": 20.0,
    "vad_preroll_s": 0.3,
    "vad_early_s": 0.3,
}

MODES = ["translate", "fieldtech", "coding", "maps", "emergency"]


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or str(HOME / ".config")
    return Path(base) / "ironclad-voice" / "config.json"


def expand(p):
    return str(Path(os.path.expandvars(os.path.expanduser(str(p)))))


def load_config(path=None):
    cfg = json.loads(json.dumps(DEFAULTS))
    path = Path(path) if path else config_path()
    if path.exists():
        try:
            user = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(user, dict):
                cfg.update(user)
        except (OSError, ValueError) as exc:  # bad config should never stop the app
            cfg["_config_error"] = f"{path}: {exc}"
    if cfg.get("start_mode") not in MODES:
        cfg["start_mode"] = "translate"
    return cfg
