"""No-microphone end-to-end test with the real models:
Piper speaks a sentence -> ffmpeg resamples to 16 kHz -> whisper.cpp transcribes and detects
the language -> Argos translates. Run: ironclad-voice smoketest"""
import os
import subprocess
import tempfile
import time

from .config import load_config
from .stt import WhisperSTT
from .translate import ArgosTranslator

SAMPLES = [("en", "Where is the nearest hospital? My friend cut his hand."),
           ("es", "¿Dónde está el hospital más cercano? Mi amigo se cortó la mano.")]


def run(cfg=None, out=print):
    cfg = cfg or load_config()
    from .config import expand
    piper = expand(cfg["piper_bin"])
    stt, tr = WhisperSTT(cfg), ArgosTranslator(cfg)
    failures = 0
    with tempfile.TemporaryDirectory(prefix="icv-smoke-") as tmp:
        for lang, text in SAMPLES:
            raw, wav = os.path.join(tmp, f"{lang}22.wav"), os.path.join(tmp, f"{lang}.wav")
            subprocess.run([piper, "-m", expand(cfg["piper_voices"][lang]), "-f", raw], input=text.encode(),
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", raw, "-ar", "16000", "-ac", "1", wav], check=True)
            t0 = time.time()
            heard, got = stt.transcribe(wav)
            t1 = time.time()
            dst = "es" if got == "en" else "en"
            trans = tr.translate(heard, got, dst)
            t2 = time.time()
            ok = got == lang and bool(trans)
            failures += not ok
            out(f"[{'OK' if ok else 'FAIL'}] said({lang}): {text}\n     heard({got}, {t1 - t0:.1f}s): {heard}\n"
                f"     {dst} ({t2 - t1:.1f}s): {trans}")
    return 1 if failures else 0
