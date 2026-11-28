#!/usr/bin/env python3
"""Make the extra hard short-phrase clips (Piper voices -> WAV files, 16 kHz mono). Never plays audio.

Two takes per phrase (normal speed and ~20% slower with a different noise setting) so a fix
that only works on one exact waveform shows up as a half-pass.
Usage: venv/bin/python stress/translate/make_hard_clips.py [OUT_DIR]
Writes OUT_DIR/hard_meta.json in the same format as the baseline audio_meta.json.
"""
import json
import subprocess
import sys
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from ironclad_voice.config import load_config, expand  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "ironclad-translate-opt-2026-11-18" / "hard"

# lang "any": the word is the same in both languages ("No"); only the transcript is judged.
PHRASES = [
    ("es", "como_te_llamas", "¿Cómo te llamas?"),
    ("es", "como_se_llama", "¿Cómo se llama usted?"),
    ("es", "apague_eso", "Apague eso."),
    ("es", "llame_al_doctor", "Llame al doctor."),
    ("es", "si", "Sí."),
    ("any", "no", "No."),
    ("es", "gracias", "Gracias."),
    ("es", "me_duele_aqui", "Me duele aquí."),
    ("es", "no_entiendo", "No entiendo."),
    ("es", "espere_aqui", "Espere aquí."),
    ("es", "tiene_agua", "¿Tiene agua?"),
    ("es", "mas_despacio", "Más despacio, por favor."),
    ("es", "esta_bien", "¿Está bien?"),
    ("es", "ayudeme", "Ayúdeme."),
    ("es", "donde_le_duele", "¿Dónde le duele?"),
    ("en", "yes", "Yes."),
    ("en", "thank_you", "Thank you."),
    ("en", "whats_your_name", "What's your name?"),
    ("en", "wait_here", "Wait here."),
    ("en", "slow_down", "Slow down."),
]
TAKES = [("a", 1.0, None), ("b", 1.2, 0.5)]


def main():
    from piper import SynthesisConfig
    from piper.voice import PiperVoice
    cfg = load_config()
    OUT.mkdir(parents=True, exist_ok=True)
    voices = {}
    meta = {}
    for lang, pid, text in PHRASES:
        vlang = "es" if lang in ("es", "any") else "en"
        if vlang not in voices:
            voices[vlang] = PiperVoice.load(expand(cfg["piper_voices"][vlang]))
        v = voices[vlang]
        for tag, ls, ns in TAKES:
            name = f"hard_{pid}_{tag}"
            raw, w16 = OUT / f"{name}.src.wav", OUT / f"{name}.16k.wav"
            sc = SynthesisConfig(length_scale=ls, noise_scale=ns)
            pcm = b"".join(c.audio_int16_bytes for c in v.synthesize(text, syn_config=sc))
            with wave.open(str(raw), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(v.config.sample_rate); w.writeframes(pcm)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(raw), "-ar", "16000", "-ac", "1",
                            str(w16)], check=True)
            with wave.open(str(w16)) as w:
                secs = w.getnframes() / 16000.0
            meta[name] = {"lang": lang, "length": "hard", "text": text, "wav": str(w16), "audio_s": round(secs, 3)}
    json.dump(meta, open(OUT / "hard_meta.json", "w"), indent=1, ensure_ascii=False)
    print(len(meta), "clips ->", OUT)


if __name__ == "__main__":
    main()
