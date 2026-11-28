#!/usr/bin/env python3
# Usage: ~/.local/share/ironclad-voice/venv/bin/python stress/fieldtech/stream_probe.py OUT.json stress/fieldtech/questions.txt
# Streaming path (as the app runs it); records time to first spoken sentence and total time.
import json, os, sys, time
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", ARGOS_STANZA_AVAILABLE="0")
sys.path.insert(0, os.path.expanduser("~/.local/share/ironclad-voice/app"))
from ironclad_voice.config import load_config
from ironclad_voice.ollama import OllamaClient
from ironclad_voice.translate import ArgosTranslator
from ironclad_voice.library import LibraryIndex, ZimLibrary
from ironclad_voice import modes
from ironclad_voice.sensors import match_sensor_query
cfg = load_config(); client = OllamaClient(cfg["ollama_url"])
ft = modes.FieldTechMode(LibraryIndex(cfg, client=client), ZimLibrary(cfg), client, ArgosTranslator(cfg), cfg)
client.generate(ft.model, "ok", system=modes.SYSTEM_FIELD, num_ctx=ft.num_ctx, num_predict=1)
out = []
for lang, q in [l.split("|", 1) for l in open(sys.argv[2]).read().strip().splitlines()]:
    t0 = time.perf_counter(); first = [None]; parts = []
    def ev(kind, *a):
        if kind == "part":
            if first[0] is None: first[0] = round((time.perf_counter() - t0) * 1000)
            parts.append(a[1])
        return True
    r = ft.handle(q, lang, events=ev)
    total = round((time.perf_counter() - t0) * 1000)
    out.append(dict(q=q, first_ms=first[0], total_ms=total, sensor=match_sensor_query(q) is not None, display=r.display, speak=r.speak))
    print(f"first {str(first[0]):>6} ms  total {total:6d} ms  sensor={out[-1]['sensor']!s:5}  {q[:55]}", flush=True)
json.dump(out, open(sys.argv[1], "w"), indent=1, ensure_ascii=False)
