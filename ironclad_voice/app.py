"""Wires real components together (kept separate so tests can use mocks)."""
import os
import threading

from .audio import MicStream, Player, Recorder, make_beep
from .config import expand
from .controller import Controller
from .conversation import Conversation
from .library import LibraryIndex, ZimLibrary
from .maps import OfflineMaps
from .modes import CodingMode, EmergencyMode, FieldTechMode, MapsMode, TranslateMode
from .ollama import OllamaClient
from .stt import WhisperSTT
from .translate import ArgosTranslator
from .tts import PiperTTS


def build_components(cfg):
    client = OllamaClient(cfg["ollama_url"], timeout=float(cfg.get("ollama_timeout", 1.5)),
                          keep_alive=cfg.get("ollama_keep_alive"), num_thread=cfg.get("ollama_num_thread"))
    translator = ArgosTranslator(cfg)
    index = LibraryIndex(cfg, client=client)
    zims = ZimLibrary(cfg)
    maps_db = OfflineMaps(cfg)
    coding = CodingMode(cfg, client, translator)
    handlers = {
        "translate": TranslateMode(translator),
        "fieldtech": FieldTechMode(index, zims, client, translator, cfg),
        "coding": coding,
        "maps": MapsMode(maps_db, zims=zims, translator=translator),
        "emergency": EmergencyMode(zims, translator),
    }
    return dict(client=client, translator=translator, index=index, zims=zims, maps=maps_db, coding=coding,
                handlers=handlers, stt=WhisperSTT(cfg), tts=PiperTTS(cfg),
                recorder=Recorder(cfg.get("audio_device", "default"), cfg.get("max_record_seconds", 60)))


def make_beeper(cfg):
    d = expand(cfg["data_dir"])
    os.makedirs(d, exist_ok=True)
    start = os.path.join(d, "beep-start.wav")
    stop = os.path.join(d, "beep-stop.wav")
    if not os.path.exists(start):
        make_beep(start, freq=880)
    if not os.path.exists(stop):
        make_beep(stop, freq=520)
    player = Player()

    def beep(kind):
        try:
            player.play(start if kind == "start" else stop, wait=(kind == "start"))
        except OSError:
            pass
    return beep


def warm_components(cfg, c):
    """Background warm-up at app start. With "preload_models" every model is loaded before the
    first request; otherwise only the Field Tech LLM is (old 8 GB behaviour)."""
    c["tts"].warmup()
    preload = bool(cfg.get("preload_models", False))
    if preload and hasattr(c["stt"], "warm"):
        try:
            c["stt"].warm()          # whisper-server up before the first push-to-talk
        except Exception:
            pass
    if not (preload or cfg.get("start_mode", "fieldtech") in ("fieldtech", "coding")):
        return
    # A cold model load can take several seconds on this CPU, well past the app's short
    # circuit-breaker timeout, so warm with a separate client that waits for the load.
    from .ollama import OllamaClient as _Client
    warm_client = _Client(cfg["ollama_url"], timeout=180, keep_alive=cfg.get("ollama_keep_alive"),
                          num_thread=cfg.get("ollama_num_thread"))
    from .modes import SYSTEM_FIELD
    num_ctx = int(cfg.get("num_ctx", 1024))
    models = [cfg.get("fieldtech_model", cfg.get("llm_model", "qwen2.5:1.5b"))]
    if preload and cfg.get("llm_model") not in models:
        models.append(cfg["llm_model"])     # Coding mode's model
    for model in models:
        try:
            warm_client.generate(model, "ok", system=SYSTEM_FIELD, num_ctx=num_ctx, num_predict=1)
        except Exception:
            pass
    if preload:
        try:
            warm_client.embed(cfg["embed_model"], ["search_query: warm up"])
        except Exception:
            pass


def build_controller(cfg, emit):
    c = build_components(cfg)
    beep = make_beeper(cfg)

    def conversation(ctl):
        return Conversation(cfg, MicStream(cfg.get("audio_device", "default")), c["stt"], c["translator"],
                            c["tts"], ctl.emit, ctl._set_state, beep=beep, unload_llm=c["client"].unload_all,
                            tmpdir=ctl.tmpdir)

    ctl = Controller(cfg, c["recorder"], c["stt"], c["tts"], c["handlers"], emit,
                     beep=beep, coding=c["coding"], conversation=conversation)

    threading.Thread(target=warm_components, args=(cfg, c), daemon=True, name="icv-warm").start()
    return ctl, c
