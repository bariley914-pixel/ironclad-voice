"""Turns the newest stress report into prioritised improvement suggestions.

Usage:  python3 suggest.py [path/to/report.json]     (default: newest in reports/)
Writes  reports/suggestions-<report stamp>.md and prints it.

Rules are deliberately simple and readable: each suggestion names the evidence (case ids,
timings) so you can check it against the raw answers in the JSON.
"""
import glob
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Known gap -> the concrete fix that closes it.
FIXES = {
    "em-choke-baby": ("P1", "Emergency: add an infant choking card (back blows + chest thrusts, 2-finger CPR) "
                            "and route 'baby', 'infant', 'bebé' to it. Needs review by a first-aid instructor."),
    "em-head": ("P1", "Emergency: add a head-injury card (keep still, watch for vomiting, drowsiness, "
                      "unequal pupils, clear fluid from ears or nose, call 911). Currently a head complaint "
                      "falls through to the shock card."),
    "em-nonsense": ("P2", "Emergency: when no card matches, do not fall back to a random Wikipedia article. "
                          "Show the general card (call 911, stay with them, check breathing) and ask what happened."),
    "em-chlorine": ("P2", "Emergency: 'gas' exposure should use the chemical card. Add 'chlorine', 'breathed', "
                          "'inhaled' to its keys, and do not append unrelated Wikipedia history."),
    "ed-long-tr": ("P2", "Input: cap typed or spoken input at about 1000 characters before translating; "
                         "a 4800-character request took about 15 seconds."),
    "tr-en-es": ("P1", "Translate: when translation packs fail to load, say why (missing ctranslate2 or pack "
                       "path) instead of 'packs are not installed', so the fix is obvious."),
}


def newest_report(path=None):
    if path:
        return path
    files = sorted(glob.glob(os.path.join(HERE, "reports", "2*.json")))
    if not files:
        sys.exit("no reports yet: run run_stress.py first")
    return files[-1]


def main():
    path = newest_report(sys.argv[1] if len(sys.argv) > 1 else None)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    results = data["results"]
    out = []
    add = lambda pri, text: out.append((pri, text))  # noqa: E731

    # 1. Failing checks: known gaps get their written fix; anything else is reported as found.
    for r in results:
        if r["passed"]:
            continue
        if r["id"] in FIXES:
            pri, text = FIXES[r["id"]]
            add(pri, f"[{r['id']}] {text}")
        elif r["id"].startswith("sec-") or r["group"] == "security":
            add("P0", f"[{r['id']}] Security rule not enforced: {'; '.join(r['reasons'])}")
        elif r["group"] == "degraded":
            add("P1", f"[{r['id']}] Degraded-mode failure: {'; '.join(r['reasons'])}")
        else:
            add("P2", f"[{r['id']}] Failed: {'; '.join(r['reasons'])[:200]}")

    # 2. Latency by group, measured on this machine.
    for group, warn_at, what in [("fieldtech", 30, "Field Tech answers"), ("coding", 20, "Coding commands"),
                                 ("translate", 3, "Translation"), ("emergency", 1, "Emergency cards")]:
        secs = [r["seconds"] for r in results if r["group"] == group and r.get("seconds") is not None]
        if not secs:
            continue
        med = statistics.median(secs)
        worst = max(secs)
        if med > warn_at:
            add("P1", f"[latency:{group}] {what} median {med:.1f}s, worst {worst:.1f}s (target under {warn_at}s). "
                      "Options: a smaller or faster local model for this mode, lower num_ctx, "
                      "pre-load the model so the first request is not slow, or cut the passages sent to the model.")

    # 3. Emergency answers that quote unrelated Wikipedia text.
    for r in results:
        if r["group"] == "emergency" and r.get("answer") and "Source: Wikipedia" in r["answer"]:
            add("P1", f"[{r['id']}] Emergency mode quoted a Wikipedia article for a non-match. "
                      "Emergency should only show curated cards and set phrases.")

    # 4. Typed input that gives no feedback.
    empties = [r for r in results if r["id"] in ("ft-empty", "em-empty", "tr-empty") or
               (r.get("input_chars") == 0)]
    if empties:
        add("P3", "[typed-empty] Pressing Enter on blank text does nothing and shows nothing. Show a hint "
                  "such as 'Type a question, or Ctrl+T to type'.")

    # 5. Overall numbers.
    passed = sum(1 for r in results if r["passed"])
    add("INFO", f"{passed}/{len(results)} checks passed. Peak test-process memory {data.get('peak_rss_mb')} MB "
                f"(this machine has 32 GB RAM; the CPU, 2 cores / 4 threads, is the limit for bigger models).")

    order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "INFO": 4}
    out.sort(key=lambda x: order[x[0]])
    stamp = os.path.basename(path).replace(".json", "")
    md = [f"# Improvement suggestions from stress run {stamp}", "",
          f"Source: `{os.path.basename(path)}`. Priorities: P0 safety, P1 fix before relying on it, "
          "P2 should fix, P3 nice to have.", ""]
    md += [f"- **{p}**  {t}" for p, t in out]
    text = "\n".join(md) + "\n"
    dest = os.path.join(HERE, "reports", f"suggestions-{stamp}.md")
    with open(dest, "w", encoding="utf-8") as f:
        f.write(text)
    print(text)
    print("written:", dest)


if __name__ == "__main__":
    main()
