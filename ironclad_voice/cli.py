"""Command line entry point.

  ironclad-voice                   start the window (or raise it if already running)
  ironclad-voice run --background  start hidden in background for systemd/autostart
  ironclad-voice toggle            start/stop listening      (XFCE: Super+Space)
  ironclad-voice mode 1..4         translate|fieldtech|coding|emergency (Super+1..4)
  ironclad-voice cancel            stop speaking / cancel    (Super+Escape)
  ironclad-voice confirm           run the pending command (same as Enter in the window)
  ironclad-voice emergency         switch to Emergency and start listening
  ironclad-voice status | quit | show | hide
  ironclad-voice index           build/refresh the ~/OfflineLibrary search index
  ironclad-voice selftest        check what is installed (no microphone needed)
  ironclad-voice smoketest       real models, no mic: Piper speaks -> whisper hears -> Argos translates
  ironclad-voice ask "text"              type a question as if you had spoken it (no mic)
  ironclad-voice say "text" [en|es]      speak a sentence with Piper
  ironclad-voice translate "text" en es  translate a sentence offline
"""
import os
import subprocess
import sys
import time

from . import __version__
from .config import expand, load_config
from .ipc import COMMANDS, is_running, send

REMOTE = COMMANDS - {"ping"}


def _start_background():
    exe = os.path.expanduser("~/.local/bin/ironclad-voice")
    cmd = ([exe, "run", "--background"] if os.access(exe, os.X_OK)
           else [sys.executable, "-m", "ironclad_voice", "run", "--background"])
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    for _ in range(100):
        if is_running():
            return True
        time.sleep(0.1)
    return False


def remote(line, autostart=True):
    if not is_running():
        if not autostart or line.split()[0] in ("quit", "status", "hide"):
            print("ironclad-voice is not running")
            return 1
        if not _start_background():
            print("could not start ironclad-voice")
            return 1
    print(send(line))
    return 0


def run_app(background=False):
    if is_running():
        if not background:
            send("show")
        return 0
    cfg = load_config()
    from .app import build_controller
    from .gui import App
    App(cfg, build_controller, background=background).run()
    return 0


def _routed_search_installed():
    """The routed kiwix search (kiwix.py) is an optional module; the public release leaves it out."""
    import importlib.util
    return importlib.util.find_spec("ironclad_voice.kiwix") is not None


def selftest(cfg=None):
    from .app import build_components
    cfg = cfg or load_config()
    c = build_components(cfg)
    rows = []

    def row(name, ok, detail=""):
        rows.append((name, ok, detail))

    import shutil
    row("arecord/aplay (alsa-utils)", bool(shutil.which("arecord") and shutil.which("aplay")))
    row("whisper.cpp binary", os.access(c["stt"].bin, os.X_OK), c["stt"].bin)
    row("whisper model", c["stt"].model() is not None, c["stt"].model() or "none of " + ", ".join(c["stt"].models))
    for lang in ("en", "es"):
        row(f"piper voice {lang}", c["tts"].available(lang), c["tts"].voices.get(lang, ""))
    row("argos en->es", c["translator"].available("en", "es"))
    row("argos es->en", c["translator"].available("es", "en"))
    try:
        import tkinter  # noqa: F401
        row("python3-tk", True)
    except ImportError:
        row("python3-tk", False, "sudo apt install python3-tk")
    zl = c["zims"]
    if _routed_search_installed():
        row("library catalog.json", bool(zl.catalog), expand(cfg.get("catalog_path", "")) if zl.catalog
            else "not found: see the README (catalog.json)")
        row("kiwix-serve (routed search)", zl.retriever() is not None, cfg.get("kiwix_url", "") if zl.retriever()
            else "systemctl --user start kiwix-serve")
    try:
        import libzim  # noqa: F401
        row("libzim (fallback search)", True, f"{len(zl.zim_files())} .zim file(s) in library")
    except ImportError:
        row("libzim (fallback search)", False, "optional")
    row("pdftotext (poppler-utils)", bool(shutil.which("pdftotext")), "optional, for PDFs")
    try:
        c["client"]._post("/api/show", {"model": cfg["llm_model"]})
        row("ollama + " + cfg["llm_model"], True, cfg["ollama_url"])
    except Exception as exc:
        row("ollama + " + cfg["llm_model"], False, str(exc)[:80])
    row("ask-cmd", os.access(expand(cfg["ask_cmd"]), os.X_OK), expand(cfg["ask_cmd"]))
    row("library folder", os.path.isdir(expand(cfg["library_dir"])), expand(cfg["library_dir"]))
    row("library index", os.path.exists(expand(cfg["index_path"])), "run: ironclad-voice index")
    for name, ok, detail in rows:
        print(f"[{'OK ' if ok else '-- '}] {name:28s} {detail}")
    required = {"arecord/aplay (alsa-utils)", "whisper.cpp binary", "whisper model", "piper voice en",
                "piper voice es", "argos en->es", "argos es->en", "python3-tk"}
    missing = [n for n, ok, _ in rows if not ok and n in required]
    print("\nREADY" if not missing else "\nMISSING (required): " + ", ".join(missing))
    return 0 if not missing else 1


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("run", "--background", "-b"):
        bg = ("--background" in argv) or ("-b" in argv)
        return run_app(background=bg)
    cmd = argv[0]
    if cmd in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if cmd in ("--version", "version"):
        print(__version__)
        return 0
    if cmd == "selftest":
        return selftest()
    if cmd == "smoketest":
        from .smoke import run
        return run()
    if cmd == "index":
        from .library import LibraryIndex
        from .ollama import OllamaClient
        cfg = load_config()
        idx = LibraryIndex(cfg, client=OllamaClient(cfg["ollama_url"]))
        files, chunks = idx.build(progress=print, embed="--no-embed" not in argv)
        print(f"done: {files} new/changed file(s), {chunks} chunk(s)")
        return 0
    if cmd == "say":
        from .tts import PiperTTS
        lang = argv[2] if len(argv) > 2 else "en"
        return 0 if PiperTTS(load_config()).say(argv[1], lang) else 1
    if cmd == "translate":
        from .translate import ArgosTranslator
        src, dst = (argv[2], argv[3]) if len(argv) > 3 else ("en", "es")
        print(ArgosTranslator(load_config()).translate(argv[1], src, dst))
        return 0
    if cmd in REMOTE:
        return remote(" ".join(argv), autostart=cmd not in ("cancel", "confirm"))
    print(__doc__)
    return 2
