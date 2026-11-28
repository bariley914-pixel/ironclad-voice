"""Retrieval check for Field Tech: does the passage list the model sees contain the right source,
and is anything unrelated let in?

Usage:  python3 retrieval_eval.py            (runs the labelled cases, writes reports/retrieval-<stamp>.md)
        python3 retrieval_eval.py --dump     (prints raw cosine scores of local hits, to calibrate the threshold)

Runs under the app venv (re-execs itself), so it uses the same libraries and config as the app.
Field Tech's prompt is built from the local index first, then the Kiwix retriever; this mirrors that order.
"""
import argparse
import datetime
import json
import os
import sys

APP = os.path.expanduser("~/.local/share/ironclad-voice/app")
VENV_PY = os.path.expanduser("~/.local/share/ironclad-voice/venv/bin/python")
HERE = os.path.dirname(os.path.abspath(__file__))

if os.path.realpath(sys.executable) != os.path.realpath(VENV_PY) and os.path.exists(VENV_PY):
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", ARGOS_STANZA_AVAILABLE="0")
    os.execv(VENV_PY, [VENV_PY, "-I", os.path.abspath(__file__)] + sys.argv[1:])

sys.path.insert(0, APP)
from ironclad_voice.config import load_config  # noqa: E402
from ironclad_voice.library import LibraryIndex, cosine  # noqa: E402
from ironclad_voice.ollama import OllamaClient  # noqa: E402
from ironclad_voice.kiwix import Retriever  # noqa: E402
import array  # noqa: E402

# Each case: the question, the words that a correct source must contain (any one counts),
# and what the answer is: "found" (a real source exists) or "none" (the library has nothing on it).
CASES = [
    dict(id="balun", q="what is a balun", want=["balun"], kind="found"),
    dict(id="water", q="how do I purify water in an emergency", want=["purif", "boil"], kind="found"),
    dict(id="swr", q="what does SWR mean on a radio", want=["swr", "standing wave"], kind="found"),
    dict(id="fingerprint", q="fingerprint reader on linux", want=["fingerprint"], kind="found"),
    dict(id="knot", q="how do I tie a bowline knot", want=["bowline"], kind="found"),
    dict(id="vfd", q="conveyor VFD fault OC1", want=[], kind="none"),
    dict(id="r404a", q="R-404A pressure at 35 degrees", want=[], kind="none"),
    dict(id="es-rcp", q="¿cómo se hace la RCP?", want=["rcp", "reanimacion", "compresion"], kind="found"),
    dict(id="es-quemadura", q="¿qué es una quemadura de segundo grado?", want=["quemadur"], kind="found"),
    dict(id="es-kit", q="¿cómo preparo un kit de emergencia?", want=["emergencia", "kit", "botiquin"], kind="found"),
    dict(id="nonsense", q="xq zz pplk", want=[], kind="none"),
]
TOP_FOR_MODEL = 6   # Field Tech sends about this many passages (k + 2)
LOCAL_K = 4


def local_hits(idx, client, q, k=LOCAL_K):
    """Local index hits with their raw cosine, so the threshold can be judged."""
    qv = client.embed(idx.embed_model, ["search_query: " + q])[0]
    db = idx._db()
    try:
        rows = db.execute("SELECT path,title,text,emb FROM chunks WHERE emb IS NOT NULL").fetchall()
    finally:
        db.close()
    scored = []
    for path, title, text, blob in rows:
        v = array.array("f")
        v.frombytes(blob)
        scored.append((cosine(qv, v), os.path.basename(path), text))
    scored.sort(reverse=True)
    return scored[:k]


def run(dump=False):
    cfg = load_config()
    client = OllamaClient()
    idx = LibraryIndex(cfg, client=client)
    retr = Retriever()
    rows, lines = [], []
    for c in CASES:
        local = local_hits(idx, client, c["q"])
        if dump:
            lines.append(f"{c['id']}: " + ", ".join(f"{s}={cos:.3f}" for cos, s, _ in local))
            continue
        # the app's own search path (threshold and exclusions included), not a copy of it
        loc = idx.search(c["q"], k=LOCAL_K)
        passages, _info = retr.retrieve(c["q"])
        kiwix = [(p.book_title, p.title, p.text) for p in passages]
        # what the model would see: local first (as Field Tech does), then Kiwix, top TOP_FOR_MODEL
        seen = [("local", p.source, p.text) for p in loc] + [("kiwix", f"{b}: {t_}", tx) for b, t_, tx in kiwix]
        seen = seen[:TOP_FOR_MODEL]
        hay = " ".join((src + " " + tx).lower() for _, src, tx in seen)
        junk_local = [s for k_, s, _ in seen if k_ == "local"]
        if c["kind"] == "found":
            ok = any(w in hay for w in c["want"])
        else:
            # nothing on this topic exists: passing means no local file was sent as a source
            ok = not junk_local
        rows.append(dict(id=c["id"], q=c["q"], kind=c["kind"], ok=ok, local=[(round(x, 3), s) for x, s, _ in local],
                         sent=[f"{src}" for _, src, _ in seen], local_sent=len(junk_local)))
        print(f"{'PASS' if ok else 'FAIL'} {c['id']:<12} local_sent={len(junk_local)} "
              f"top={seen[0][1][:60] if seen else '-'}", flush=True)
    if dump:
        print("\n".join(lines))
        return
    write_report(rows)


def write_report(rows):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(HERE, "reports", f"retrieval-{stamp}.md")
    md = [f"# Retrieval check {stamp}", "", "| case | kind | result | local cos (top 4) | sent to model |",
          "|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['id']} | {r['kind']} | {'PASS' if r['ok'] else 'FAIL'} | "
                  f"{', '.join(f'{s} {x}' for x, s in r['local'])} | {'; '.join(r['sent'])} |")
    text = "\n".join(md) + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print(text)
    print("written:", path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", action="store_true", help="print raw local cosines for calibration")
    a = ap.parse_args()
    run(dump=a.dump)
