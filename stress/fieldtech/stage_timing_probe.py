#!/usr/bin/env python3
# Usage: ~/.local/share/ironclad-voice/venv/bin/python stress/fieldtech/stage_timing_probe.py OUT.json stress/fieldtech/questions.txt
# Non-streaming path; records per-stage timings and Ollama prefill/decode stats per question.
"""Read-only Field Tech probe: times each stage of FieldTechMode.handle on the installed app.
Run with the app venv python. Writes nothing in the app; output JSON goes to argv[1]."""
import json, os, sys, time, functools
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", ARGOS_STANZA_AVAILABLE="0")
sys.path.insert(0, os.path.expanduser("~/.local/share/ironclad-voice/app"))
from ironclad_voice.config import load_config
from ironclad_voice.ollama import OllamaClient
from ironclad_voice.translate import ArgosTranslator
from ironclad_voice.library import LibraryIndex, ZimLibrary
from ironclad_voice import modes

cfg = load_config()
client = OllamaClient(cfg["ollama_url"])
translator = ArgosTranslator(cfg)
index = LibraryIndex(cfg, client=client)
zims = ZimLibrary(cfg)
ft = modes.FieldTechMode(index, zims, client, translator, cfg)

T = {}
def timed(name, fn):
    @functools.wraps(fn)
    def w(*a, **kw):
        t = time.perf_counter()
        try:
            return fn(*a, **kw)
        finally:
            T.setdefault(name, []).append(round((time.perf_counter() - t) * 1000))
    return w

LAST = {}
orig_post = client._post
def post(path, payload):
    t = time.perf_counter()
    d = orig_post(path, payload)
    ms = round((time.perf_counter() - t) * 1000)
    if path == "/api/generate":
        LAST.update(gen_ms=ms, load_ms=round(d.get("load_duration", 0) / 1e6),
                    prompt_tokens=d.get("prompt_eval_count"), prefill_ms=round(d.get("prompt_eval_duration", 0) / 1e6),
                    out_tokens=d.get("eval_count"), decode_ms=round(d.get("eval_duration", 0) / 1e6),
                    done_reason=d.get("done_reason"), raw=d.get("response"), prompt=payload.get("prompt"))
    else:
        T.setdefault("embed_http", []).append(ms)
    return d
client._post = post
index.search = timed("index_search", index.search)
zims.search = timed("zim_search", zims.search)
translator.translate = timed("translate", translator.translate)
ft.retrieve = timed("retrieve", ft.retrieve)

QS = [l.split("|", 1) for l in open(sys.argv[2]).read().strip().splitlines()]
out = []
# warm the model once so per-question numbers are steady-state
client.generate(ft.model, "ok", system=modes.SYSTEM_FIELD, num_ctx=ft.num_ctx, num_predict=1)
for lang, q in QS:
    T.clear(); LAST.clear()
    t = time.perf_counter()
    r = ft.handle(q, lang)
    total = round((time.perf_counter() - t) * 1000)
    row = dict(lang=lang, q=q, total_ms=total, stages={k: v for k, v in T.items()}, llm={k: v for k, v in LAST.items() if k != "prompt"},
               prompt_chars=len(LAST.get("prompt", "") or ""), sources=r.sources, display=r.display, prompt=LAST.get("prompt"))
    out.append(row)
    print(f"{total:6d} ms  {q[:60]}", flush=True)
json.dump(out, open(sys.argv[1], "w"), indent=1, ensure_ascii=False)
