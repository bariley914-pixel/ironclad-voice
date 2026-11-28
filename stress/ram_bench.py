#!/usr/bin/env python3
"""RAM-residency benchmark: what keeping models loaded (32 GB reference laptop) saves vs the old
8 GB load-per-use behaviour. Never plays audio, never touches the ollama service itself
(only its loopback API: keep_alive 0 to force a cold start, like Ollama's idle expiry does).

Measures, on the real installed models:
  stt        push-to-talk clip via whisper-cli (model loaded per request)  vs  resident whisper-server
  llm        first Field Tech token after the model was dropped (cold)     vs  model resident (warm)
  embed      library query embedding cold                                  vs  warm
  fieldtech  full FieldTechMode.handle() answer, cold models               vs  warm models
  scenario   the real app components + start-up warm-up, old 8 GB config vs new 32 GB config:
             first push-to-talk Field Tech question after start, then one after a Translate session

Usage: ~/.local/share/ironclad-voice/venv/bin/python stress/ram_bench.py [OUT.json] [--reps N] [--only stt,ollama,fieldtech,scenario]
"""
import json
import os
import statistics
import sys
import time
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", ARGOS_STANZA_AVAILABLE="0")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from ironclad_voice import modes  # noqa: E402
from ironclad_voice.config import load_config  # noqa: E402
from ironclad_voice.library import LibraryIndex, ZimLibrary  # noqa: E402
from ironclad_voice.ollama import OllamaClient  # noqa: E402
from ironclad_voice.stt import WhisperSTT  # noqa: E402
from ironclad_voice.translate import ArgosTranslator  # noqa: E402

BENCH = Path.home() / "ironclad-translate-bench-2026-11-18"
CLIPS = ["where_does_it_hurt", "stop_the_bleeding", "agua_potable", "apague_eso", "abralo_por_favor"]
QUESTIONS = ["how to purify water with bleach", "my car is overheating, what should I check",
             "how do I treat a minor burn"]


def ms(t0):
    return round((time.perf_counter() - t0) * 1000)


def med(xs):
    return round(statistics.median(xs)) if xs else None


def clip_paths():
    meta = json.load(open(BENCH / "audio_meta.json"))
    return [meta[c]["wav"] for c in CLIPS if c in meta and os.path.exists(meta[c]["wav"])]


def bench_stt(cfg, reps):
    wavs = clip_paths()
    if not wavs:
        return {"skipped": "no benchmark clips in " + str(BENCH)}
    cold_cfg = dict(cfg, translate_whisper_server=False, whisper_resident=False)
    cli = WhisperSTT(cold_cfg)
    cold = []
    for _ in range(reps):
        for w in wavs:
            t = time.perf_counter()
            cli.transcribe(w)
            cold.append(ms(t))
    srv = WhisperSTT(dict(cfg, translate_whisper_server=True))
    t = time.perf_counter()
    ok = srv.start_session()
    start_ms = ms(t)
    warm = []
    if ok:
        srv.transcribe(wavs[0])         # first request primes the server's buffers
        for _ in range(reps):
            for w in wavs:
                t = time.perf_counter()
                srv.transcribe(w)
                warm.append(ms(t))
        rss = srv.server.rss_mb()
        srv.end_session()
    else:
        rss = None
    return {"clips": len(wavs), "cold_cli_ms": med(cold), "resident_server_ms": med(warm),
            "server_start_ms": start_ms, "server_rss_mb": rss, "model": os.path.basename(cli.model() or "")}


def bench_ollama(cfg, client, reps):
    model = cfg.get("fieldtech_model", cfg["llm_model"])
    emb = cfg["embed_model"]
    num_ctx = int(cfg.get("num_ctx", 1024))
    out = {"model": model, "embed_model": emb}

    def first_token():
        t = time.perf_counter()
        for piece in client.generate_stream(model, "Say ok.", system=modes.SYSTEM_FIELD, num_ctx=num_ctx,
                                            num_predict=4, timeout=180):
            if isinstance(piece, str) and piece:
                break
        return ms(t)

    def embed():
        t = time.perf_counter()
        client.embed(emb, ["search_query: how to purify water"])
        return ms(t)

    cold_llm, warm_llm, cold_emb, warm_emb = [], [], [], []
    for _ in range(reps):
        client.unload(model)
        client.unload(emb)
        time.sleep(0.5)
        cold_llm.append(first_token())
        warm_llm.append(first_token())
        cold_emb.append(embed())
        warm_emb.append(embed())
    out.update(llm_first_token_cold_ms=med(cold_llm), llm_first_token_warm_ms=med(warm_llm),
               embed_cold_ms=med(cold_emb), embed_warm_ms=med(warm_emb))
    return out


def bench_fieldtech(cfg, client):
    translator = ArgosTranslator(cfg)
    ft = modes.FieldTechMode(LibraryIndex(cfg, client=client), ZimLibrary(cfg), client, translator, cfg)
    model, emb = ft.model, cfg["embed_model"]
    ft.handle("warm up the library", "en")      # loads translator/ZIM handles once (not RAM-related)
    cold, warm = [], []
    for q in QUESTIONS:
        client.unload(model)
        client.unload(emb)
        time.sleep(0.5)
        t = time.perf_counter()
        ft.handle(q, "en")
        cold.append(ms(t))
        t = time.perf_counter()
        ft.handle(q, "en")
        warm.append(ms(t))
    return {"questions": len(QUESTIONS), "answer_cold_ms": med(cold), "answer_warm_ms": med(warm),
            "cold_each": cold, "warm_each": warm}


OLD_8GB = {"ollama_keep_alive": None, "ollama_num_thread": None, "preload_models": False, "whisper_resident": False,
           "translate_unload_llm": True}
NEW_32GB = {"ollama_keep_alive": -1, "ollama_num_thread": 4, "preload_models": True, "whisper_resident": True,
            "translate_unload_llm": False}


def run_scenario(cfg, variant, wav, q1, q2, settle_s=0):
    from ironclad_voice.app import build_components, warm_components
    cfg = dict(cfg, **variant)
    OllamaClient(cfg["ollama_url"], timeout=30).unload_all()   # every run starts with nothing loaded
    time.sleep(1)
    c = build_components(cfg)
    ft = c["handlers"]["fieldtech"]
    t = time.perf_counter()
    warm_components(cfg, c)          # the app runs this in a thread while the window opens
    warm_ms = ms(t)
    time.sleep(settle_s)

    def ask(q):
        """Push-to-talk turn as the app runs it: whisper, then the Field Tech answer."""
        t0 = time.perf_counter()
        c["stt"].transcribe(wav)
        t1 = time.perf_counter()
        ft.handle(q, "en")
        return {"stt_ms": round((t1 - t0) * 1000), "answer_ms": ms(t1), "total_ms": ms(t0)}

    first = ask(q1)
    # a Translate conversation: what the app does at session start / end
    if cfg["translate_unload_llm"]:
        c["client"].unload_all()
    c["stt"].start_session()
    c["stt"].end_session()
    after = ask(q2)
    if hasattr(c["stt"], "close"):
        c["stt"].close()
    return {"startup_warm_ms": warm_ms, "first_question": first, "after_translate": after}


def bench_scenario(cfg, rounds=2):
    """Old vs new config, alternating order each round so neither always runs on a hotter CPU."""
    wavs = clip_paths()
    if not wavs:
        return {"skipped": "no clips"}
    runs = {"old_8gb": [], "new_32gb": []}
    order = [("old_8gb", OLD_8GB), ("new_32gb", NEW_32GB)]
    for i in range(rounds):
        for name, variant in (order if i % 2 == 0 else order[::-1]):
            runs[name].append(run_scenario(cfg, variant, wavs[0], QUESTIONS[0], QUESTIONS[1]))
    summary = {}
    for name, rs in runs.items():
        summary[name] = {phase: {k: med([r[phase][k] for r in rs]) for k in rs[0][phase]}
                         for phase in ("first_question", "after_translate")}
        summary[name]["startup_warm_ms"] = med([r["startup_warm_ms"] for r in rs])
    return {"rounds": rounds, "median": summary, "runs": runs}


def main():
    args = sys.argv[1:]
    reps = 3
    if "--reps" in args:
        i = args.index("--reps")
        reps = int(args[i + 1])
        del args[i:i + 2]
    only = set()
    if "--only" in args:
        i = args.index("--only")
        only = set(args[i + 1].split(","))
        del args[i:i + 2]
    out_path = Path(args[0]) if args else REPO / "stress" / "ram_bench_report.json"
    cfg = load_config()
    # generous timeout: a cold 1.5B load on this CPU can exceed the app's 1.5 s circuit timeout
    client = OllamaClient(cfg["ollama_url"], timeout=180)
    report = {"when": time.strftime("%Y-%m-%d %H:%M"), "mem_total_gb": round(
        os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)}
    for name, fn in (("stt", lambda: bench_stt(cfg, reps)), ("ollama", lambda: bench_ollama(cfg, client, reps)),
                     ("fieldtech", lambda: bench_fieldtech(cfg, client)),
                     ("scenario", lambda: bench_scenario(cfg))):
        if only and name not in only:
            continue
        t = time.perf_counter()
        try:
            report[name] = fn()
        except Exception as exc:
            report[name] = {"error": repr(exc)}
        print(f"{name}: {json.dumps(report[name])}  ({ms(t)} ms)", flush=True)
    out_path.write_text(json.dumps(report, indent=2))
    print("wrote", out_path)


if __name__ == "__main__":
    main()
