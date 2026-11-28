#!/usr/bin/env python3
"""Clip-level speech-to-text benchmark for Translate turns. Never plays audio.

Each benchmark clip (the baseline's 42 + the extra hard short phrases) gets the same light hiss as
the session check and is cut by the real Endpointer, so whisper sees exactly what a session hands
it (pre-roll + tail). Then WhisperSTT.transcribe_turn runs with the previous speaker set to the
other language (people take turns). A variant is a JSON dict of config overrides.

Usage: venv/bin/python stress/translate/stt_bench.py NAME '{"translate_whisper_threads": 3}' [--server]
Writes ~/ironclad-translate-opt-2026-11-18/stt/NAME.jsonl and prints a summary line.
"""
import json
import random
import statistics
import struct
import sys
import time
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from ironclad_voice.config import load_config  # noqa: E402
from ironclad_voice.lang import norm  # noqa: E402
from ironclad_voice.stt import WhisperSTT  # noqa: E402
from ironclad_voice.vad import Endpointer, write_pcm_wav  # noqa: E402

BENCH = Path.home() / "ironclad-translate-bench-2026-11-18"
OPT = Path.home() / "ironclad-translate-opt-2026-11-18"
RATE = 16000


def read_pcm(p):
    with wave.open(str(p)) as w:
        return w.readframes(w.getnframes())


def hiss(pcm, rnd, sigma=30):
    n = len(pcm) // 2
    v = struct.unpack(f"<{n}h", pcm)
    return struct.pack(f"<{n}h", *[max(-32768, min(32767, x + int(rnd.gauss(0, sigma)))) for x in v])


def clips():
    meta = dict(json.load(open(BENCH / "audio_meta.json")))
    hard = OPT / "hard" / "hard_meta.json"
    if hard.exists():
        meta.update(json.load(open(hard)))
    return meta


def cut(meta, cache):
    """Endpointer-cut WAV per clip (cached)."""
    cache.mkdir(parents=True, exist_ok=True)
    out = {}
    for k, m in meta.items():
        p = cache / f"{k}.wav"
        if not p.exists():
            rnd = random.Random(hash(k) & 0xffff)
            stream = b"\0\0" * int(RATE * 0.8) + read_pcm(m["wav"]) + b"\0\0" * int(RATE * 1.2)
            stream = hiss(stream, rnd)
            ep = Endpointer({})
            utts = []
            for i in range(0, len(stream), 3200):
                utts += [pcm for kind, pcm, _ in ep.feed(stream[i:i + 3200]) if kind == "utterance"]
            if not utts:
                continue
            write_pcm_wav(p, max(utts, key=len))
        out[k] = str(p)
    return out


def wer(ref, hyp):
    r, h = norm(ref).split(), norm(hyp).split()
    if not r:
        return 0.0 if not h else 1.0
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev = cur
    return d[len(h)] / len(r)


def p90(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))] if xs else None


def run(name, overrides, server=False, only=None):
    cfg = load_config()
    cfg.update(overrides)
    meta = clips()
    wavs = cut(meta, OPT / "cut")
    stt = WhisperSTT(cfg)
    if server and hasattr(stt, "start_session"):
        stt.start_session()
    rows = []
    try:
        for k, m in meta.items():
            if k not in wavs or (only and not any(o in k for o in only)):
                continue
            prev = "es" if m["lang"] == "en" else "en"
            t0 = time.monotonic()
            # the same language thresholds a live Translate session uses (config keys)
            text, lang, info = stt.transcribe_turn(
                wavs[k], prev_lang=prev, short_s=float(cfg["translate_short_s"]),
                min_lang_p=float(cfg["translate_min_lang_p"]), margin=float(cfg["translate_lang_margin"]),
                sure_lang_p=float(cfg["translate_sure_lang_p"]))
            dt = time.monotonic() - t0
            rows.append({"id": k, "src_lang": m["lang"], "src": m["text"], "group": m["length"],
                         "heard": text, "lang": lang, "secs": info.get("secs"), "passes": info.get("passes"),
                         "how": info.get("how"), "lang_p": info.get("lang_p"), "fixed": info.get("fixed"),
                         "stt_s": round(dt, 3), "wer": round(wer(m["text"], text), 3),
                         "lang_ok": m["lang"] in ("any", lang)})
    finally:
        if server and hasattr(stt, "end_session"):
            stt.end_session()
    (OPT / "stt").mkdir(parents=True, exist_ok=True)
    with open(OPT / "stt" / f"{name}.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return summarize(name, rows)


def summarize(name, rows):
    def grp(f):
        return [r for r in rows if f(r)]
    base = grp(lambda r: r["group"] != "hard")
    hard = grp(lambda r: r["group"] == "hard")
    s = {"name": name, "n": len(rows),
         "stt_median": round(statistics.median(r["stt_s"] for r in rows), 3),
         "stt_p90": round(p90([r["stt_s"] for r in rows]), 3),
         "extra_pass_turns": sum(1 for r in rows if (r["passes"] or 1) > 1),
         "extra_passes": sum((r["passes"] or 1) - 1 for r in rows),
         "lang_wrong": [r["id"] for r in rows if not r["lang_ok"]],
         "wer42_es": round(statistics.mean(r["wer"] for r in base if r["src_lang"] == "es"), 3),
         "wer42_en": round(statistics.mean(r["wer"] for r in base if r["src_lang"] == "en"), 3),
         "werhard_es": round(statistics.mean(r["wer"] for r in hard if r["src_lang"] in ("es", "any")), 3) if hard else None,
         "werhard_en": round(statistics.mean(r["wer"] for r in hard if r["src_lang"] == "en"), 3) if hard else None,
         "hard_exact": f"{sum(1 for r in hard if r['wer'] == 0)}/{len(hard)}"}
    return s


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    name = args[0]
    ov = json.loads(args[1]) if len(args) > 1 else {}
    only = None
    for a in sys.argv[1:]:
        if a.startswith("--only="):
            only = a.split("=", 1)[1].split(",")
    s = run(name, ov, server="--server" in sys.argv, only=only)
    print(json.dumps(s, ensure_ascii=False))
