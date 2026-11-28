#!/usr/bin/env python3
"""Headless end-to-end check of the hands-free Translate session. Never plays audio.

Feeds the baseline benchmark's Piper WAVs (concatenated with silences plus light background
noise) as a fake microphone, paced in real time, through the real session pipeline: energy VAD ->
whisper base (per utterance) -> language pick -> Argos -> sanity check -> Piper synthesis to FILES.
Like real people, the fake speaker waits while the translation is being spoken (the stream pauses
while the mic is closed).

Usage: venv/bin/python stress/translate/session_e2e.py [OUT_DIR] [--hard] [--set key=json ...]
Default OUT_DIR: ~/ironclad-translate-bench-2026-11-18/after
--hard also plays the 40 extra hard short phrases (make_hard_clips.py) after the 42 baseline ones.
--set overrides a config key for this run, e.g. --set translate_whisper_server=false
"""
import json
import os
import random
import re
import statistics
import struct
import sys
import threading
import time
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from ironclad_voice.config import load_config  # noqa: E402
from ironclad_voice.conversation import Conversation  # noqa: E402
from ironclad_voice.lang import norm  # noqa: E402
from ironclad_voice.ollama import OllamaClient  # noqa: E402
from ironclad_voice.stt import WhisperSTT  # noqa: E402
from ironclad_voice.translate import ArgosTranslator  # noqa: E402
from ironclad_voice.tts import PiperTTS  # noqa: E402

BENCH = Path.home() / "ironclad-translate-bench-2026-11-18"
ARGS = [a for a in sys.argv[1:] if not a.startswith("--") and "=" not in a]
OUT = Path(ARGS[0]) if ARGS else BENCH / "after"
HARD = Path.home() / "ironclad-translate-opt-2026-11-18" / "hard" / "hard_meta.json"
SETS = {}
for i, a in enumerate(sys.argv[1:]):
    if a == "--set":
        k, v = sys.argv[i + 2].split("=", 1)
        SETS[k] = json.loads(v)
RATE = 16000
GAP_S = 1.5
NOISE = 30          # int16 sigma of background hiss added everywhere


def meminfo():
    d = {}
    for line in open("/proc/meminfo"):
        k, v = line.split(":", 1)
        d[k] = int(v.split()[0]) / 1024.0
    return {"available_mb": round(d["MemAvailable"], 1), "swap_used_mb": round(d["SwapTotal"] - d["SwapFree"], 1)}


def rss_mb():
    for line in open("/proc/self/status"):
        if line.startswith("VmRSS:"):
            return round(int(line.split()[1]) / 1024.0, 1)


def read_pcm(path):
    with wave.open(str(path)) as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2
        return w.readframes(w.getnframes())


def add_noise(pcm, rnd):
    n = len(pcm) // 2
    vals = struct.unpack(f"<{n}h", pcm)
    return struct.pack(f"<{n}h", *[max(-32768, min(32767, v + int(rnd.gauss(0, NOISE)))) for v in vals])


def build_stream(meta, order):
    rnd = random.Random(7)
    pcm, spans = bytearray(), []
    gap = b"\0\0" * int(RATE * GAP_S)
    pcm += b"\0\0" * int(RATE * 1.0)
    for pid in order:
        m = meta[pid]
        a = read_pcm(m["wav"])
        start = len(pcm)
        pcm += a
        spans.append({"id": pid, "lang": m["lang"], "text": m["text"], "start": start, "end": len(pcm)})
        pcm += gap
    pcm += b"\0\0" * int(RATE * 3.0)
    return add_noise(bytes(pcm), rnd), spans


class PacedMic:
    """Real-time fake microphone. Stopping it pauses the 'speaker'."""

    def __init__(self, pcm):
        self.pcm, self.pos, self.open, self.base = pcm, 0, False, 0.0
        self.delivered = []     # (end_offset, wall time)
        self.lock = threading.Lock()

    def start(self):
        self.open = True
        self.base = time.monotonic() - self.pos / (2.0 * RATE)

    def read(self, n):
        if not self.open:
            return b""
        target = self.base + (self.pos + n) / (2.0 * RATE)
        d = target - time.monotonic()
        if d > 0:
            time.sleep(d)
        if not self.open:
            return b""
        data = self.pcm[self.pos:self.pos + n] or b"\0" * n
        self.pos += len(data)
        self.delivered.append((self.pos, time.monotonic()))
        return data

    def time_of(self, offset):
        for end, t in self.delivered:
            if end >= offset:
                return t
        return None

    def stop(self):
        self.open = False


class FileTTS:
    """Piper synthesis to WAV files, timing the first audio chunk (what aplay would start on)."""

    def __init__(self, cfg, outdir):
        self.p = PiperTTS(cfg)
        self.outdir = Path(outdir)
        self.outdir.mkdir(parents=True, exist_ok=True)
        self.log, self.n = [], 0

    def prepare(self, text, lang):
        return self.p.prepare(text, lang)

    def say(self, text, lang, prepared=None):
        from ironclad_voice.tts import _flatten
        voice = self.p._get_voice(lang)
        t0, first, chunks = time.monotonic(), None, []
        if prepared and prepared.get("text") == text and prepared.get("lang") == lang:
            parts = ([prepared["first"]] if prepared.get("first") is not None else []) + [prepared["rest"]]
        else:
            parts = [voice.synthesize(text)]
        for ch in _flatten(parts):
            if first is None:
                first = time.monotonic()
            chunks.append(ch.audio_int16_bytes)
        self.n += 1
        rate = getattr(getattr(voice, "config", None), "sample_rate", 22050)
        path = self.outdir / f"{self.n:02d}-{lang}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(b"".join(chunks))
        self.log.append({"text": text, "lang": lang, "t_start": t0, "t_first": first, "t_end": time.monotonic()})
        return True

    def stop(self):
        pass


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


def stats(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return {}
    p90 = xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))]
    return {"n": len(xs), "median": round(statistics.median(xs), 3), "p90": round(p90, 3),
            "mean": round(statistics.mean(xs), 3), "min": round(xs[0], 3), "max": round(xs[-1], 3)}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    cfg.update({"translate_ready_prompt": False, "translate_cue_beep": False,
                "translate_idle_timeout_s": 6})
    cfg.update(SETS)
    peaks = {"whisper_server_mb": 0.0, "ollama_mb": 0.0}
    sampling = threading.Event()

    def sample_rss():
        while not sampling.is_set():
            for pid in os.listdir("/proc"):
                if not pid.isdigit():
                    continue
                try:
                    cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")[0]
                    name = os.path.basename(cmd).decode("utf-8", "replace")
                    if name not in ("whisper-server", "ollama"):
                        continue
                    for line in open(f"/proc/{pid}/status"):
                        if line.startswith("VmRSS:"):
                            key = "whisper_server_mb" if name == "whisper-server" else "ollama_mb"
                            peaks[key] = max(peaks[key], int(line.split()[1]) / 1024.0)
                except OSError:
                    pass
            sampling.wait(0.5)
    threading.Thread(target=sample_rss, daemon=True).start()
    meta = json.load(open(BENCH / "audio_meta.json"))
    ids = [k for k in meta if not k.startswith("tiny_")]
    # Alternate English and Spanish like a real conversation; put the one-word clips after an English turn.
    en = [k for k in ids if meta[k]["lang"] == "en"]
    es = [k for k in ids if meta[k]["lang"] == "es"]
    order = [x for pair in zip(en, es) for x in pair]
    order[5:5] = ["tiny_es"]            # "Sí" answering an English turn
    order[10:10] = ["tiny_en"]          # "Hi" answering a Spanish turn
    if "--hard" in sys.argv and HARD.exists():
        hard = json.load(open(HARD))
        meta.update(hard)
        h_es = [k for k in hard if hard[k]["lang"] != "en"]
        h_en = [k for k in hard if hard[k]["lang"] == "en"]
        # mostly Spanish: answer each English one with two Spanish ones
        while h_es or h_en:
            order += h_es[:2] + h_en[:1]
            h_es, h_en = h_es[2:], h_en[1:]
    pcm, spans = build_stream(meta, order)
    print(f"stream {len(pcm) / 32000:.1f}s, {len(spans)} phrases", flush=True)

    mem0 = meminfo()
    client = OllamaClient(cfg["ollama_url"])
    try:
        loaded_before = client.loaded_models()
    except Exception as exc:
        loaded_before = [f"error: {exc}"]
    translator = ArgosTranslator(cfg)
    translator.warmup()
    tts = FileTTS(cfg, OUT / "tts")
    tts.p.warmup()
    mic = PacedMic(pcm)
    events = []
    utt_marks = []
    stt = WhisperSTT(cfg)

    def emit(e, p):
        events.append((time.monotonic(), e, p))

    sess = Conversation(cfg, mic, stt, translator, tts, emit, lambda s: None,
                        unload_llm=client.unload_all, tmpdir=str(OUT))
    orig = sess.handle_utterance

    def handle(u):
        utt_marks.append({"t_detect": time.monotonic(), "pos": mic.pos, "secs": len(u) / 32000.0,
                          "said_before": len(tts.log)})
        return orig(u)
    sess.handle_utterance = handle
    t_start = time.monotonic()
    sess.start(threaded=False)
    wall = time.monotonic() - t_start
    sampling.set()
    mem1 = meminfo()
    time.sleep(1.0)
    try:
        loaded_after = client.loaded_models()
    except Exception as exc:
        loaded_after = [f"error: {exc}"]

    turns = [p for _, e, p in events if e == "turn"]
    turn_times = [t for t, e, _ in events if e == "turn"]
    rows = []
    for i, mark in enumerate(utt_marks):
        # the phrase whose end was delivered most recently before this utterance was cut
        cands = [s for s in spans if s["end"] <= mark["pos"]]
        span = cands[-1] if cands else None
        row = {"utt": i, "secs": round(mark["secs"], 2)}
        if span:
            t_eos = mic.time_of(span["end"])
            row.update({"id": span["id"], "src_lang": span["lang"], "src": span["text"],
                        "eos_to_detect": round(mark["t_detect"] - t_eos, 3) if t_eos else None})
        rows.append(row)
    # pair turns with utterances in order (an empty transcript makes no turn)
    ti = 0
    for row, mark in zip(rows, utt_marks):
        if ti >= len(turns):
            break
        t, t_turn = turns[ti], turn_times[ti]
        if t_turn < mark["t_detect"]:
            continue
        nxt = utt_marks[utt_marks.index(mark) + 1]["t_detect"] if utt_marks.index(mark) + 1 < len(utt_marks) else 1e18
        if t_turn > nxt:
            row["no_turn"] = True
            continue
        ti += 1
        said = tts.log[mark["said_before"]] if mark["said_before"] < len(tts.log) else None
        if t.get("heard_raw"):
            row.update({"fixed": True, "heard_raw": t["heard_raw"]})
        row.update({"heard": t["heard"], "lang": t["lang"], "translation": t["translation"],
                    "uncertain": t["uncertain"], "why": t["why"], "how": (t.get("info") or {}).get("how"),
                    "passes": (t.get("info") or {}).get("passes"), "lang_p": (t.get("info") or {}).get("lang_p"),
                    "stt_s": t["t"]["stt"], "translate_s": t["t"]["translate"],
                    "detect_to_ready": round(t_turn - mark["t_detect"], 3)})
        if said and said["t_first"]:
            row["detect_to_first_audio"] = round(said["t_first"] - mark["t_detect"], 3)
            row["spoken"] = said["text"]
            if row.get("eos_to_detect") is not None:
                row["eos_to_first_audio"] = round(row["eos_to_detect"] + row["detect_to_first_audio"], 3)
        if "src_lang" in row:
            row["lang_correct"] = row["src_lang"] in ("any", row["lang"])
            row["wer"] = round(wer(row["src"], row["heard"]), 3)
    with open(OUT / "session_results.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    turned = [r for r in rows if "heard" in r]
    matched_ids = [r.get("id") for r in rows]
    summary = {
        "stream_s": round(len(pcm) / 32000, 1), "phrases": len(spans), "utterances": len(utt_marks),
        "turns": len(turns), "wall_s": round(wall, 1), "end_reason": sess.end_reason,
        "missed_phrases": [s["id"] for s in spans if s["id"] not in matched_ids],
        "split_or_extra": [r for r in matched_ids if matched_ids.count(r) > 1],
        "eos_to_detect": stats([r.get("eos_to_detect") for r in rows]),
        "stt": stats([r.get("stt_s") for r in turned]),
        "translate": stats([r.get("translate_s") for r in turned]),
        "detect_to_ready": stats([r.get("detect_to_ready") for r in turned]),
        "detect_to_first_audio": stats([r.get("detect_to_first_audio") for r in turned]),
        "eos_to_first_audio": stats([r.get("eos_to_first_audio") for r in turned]),
        "lang_accuracy": {lg: f"{sum(r['lang_correct'] for r in turned if r.get('src_lang') == lg)}/"
                              f"{sum(1 for r in turned if r.get('src_lang') == lg)}" for lg in ("en", "es")},
        "two_pass_turns": sum(1 for r in turned if (r.get("passes") or 1) > 1),
        "how": {h: sum(1 for r in turned if r.get("how") == h) for h in sorted({r.get("how") for r in turned} - {None})},
        "uncertain": [(r.get("id"), r["heard"], r["why"]) for r in turned if r.get("uncertain")],
        "mean_wer": {lg: round(statistics.mean([r["wer"] for r in turned if r.get("src_lang") == lg] or [0]), 3)
                     for lg in ("en", "es")},
        "short_clips": [{k: r.get(k) for k in ("id", "heard", "lang", "how", "translation", "spoken")}
                        for r in turned if str(r.get("id", "")).startswith("tiny_")],
        "config_overrides": SETS,
        "hard_phrases": [{k: r.get(k) for k in ("id", "src", "heard", "lang", "translation", "spoken", "fixed")}
                         for r in turned if str(r.get("id", "")).startswith("hard_")],
        "mean_wer_hard": {lg: round(statistics.mean([r["wer"] for r in turned if str(r.get("id", "")).startswith("hard_")
                                                     and (r.get("src_lang") == lg or (lg == "es" and r.get("src_lang") == "any"))] or [0]), 3)
                          for lg in ("en", "es")},
        "mean_wer_42": {lg: round(statistics.mean([r["wer"] for r in turned if not str(r.get("id", "")).startswith("hard_")
                                                   and r.get("src_lang") == lg] or [0]), 3) for lg in ("en", "es")},
        "peak_rss_mb": {k: round(v, 1) for k, v in peaks.items()},
        "memory": {"start": mem0, "end": mem1, "harness_rss_mb": rss_mb(),
                   "ollama_loaded_before": loaded_before, "ollama_loaded_after": loaded_after},
    }
    json.dump(summary, open(OUT / "session_summary.json", "w"), indent=2, ensure_ascii=False)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
