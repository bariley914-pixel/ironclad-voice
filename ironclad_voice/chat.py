"""Chat-style transcript for Translate mode, kept free of Tk so it can be tested without a display.

Each turn becomes text segments with a style tag. English speakers are on the left in blue,
Spanish speakers on the right in orange. What was heard is small (so a misheard word is easy to
spot); the translation is large. A translation that looked made up is shown with '?'."""
import time

SIDE = {"en": "left", "es": "right"}
FLAG = {"en": "EN", "es": "ES"}


def turn_segments(turn):
    """[(text, tag), ...] for one turn. Tags: heard_en/heard_es, tr_en/tr_es, unc_en/unc_es, gap."""
    lang = turn.get("lang") if turn.get("lang") in SIDE else "en"
    dst = "es" if lang == "en" else "en"
    heard = turn.get("heard", "")
    if turn.get("heard_raw"):
        heard = f"{heard}   (heard / oído: \"{turn['heard_raw']}\", corrected / corregido)"
    segs = [(f"{FLAG[lang]} → {FLAG[dst]}   {heard}\n", f"heard_{lang}")]
    if turn.get("uncertain"):
        segs.append((f"? {turn.get('translation', '')}\n", f"unc_{lang}"))
        segs.append(("Unsure - asked to repeat / Dudoso - se pidió repetir\n", f"heard_{lang}"))
    else:
        segs.append((f"{turn.get('translation', '')}\n", f"tr_{lang}"))
    segs.append(("\n", "gap"))
    return segs


def divider(text, now=None):
    stamp = time.strftime("%H:%M", time.localtime(now)) if now is not None else time.strftime("%H:%M")
    return [(f"— {text}  {stamp} —\n", "divider")]


class ChatLog:
    """The list of segments shown on screen, newest at the bottom; old turns drop off the top."""

    def __init__(self, max_turns=100):
        self.max_turns = max_turns
        self.blocks = []          # one list of segments per turn or divider

    def add_turn(self, turn):
        segs = turn_segments(turn)
        self._push(segs)
        return segs

    def add_divider(self, text, now=None):
        segs = divider(text, now)
        self._push(segs)
        return segs

    def _push(self, segs):
        self.blocks.append(segs)
        dropped = []
        while len(self.blocks) > self.max_turns:
            dropped.append(self.blocks.pop(0))
        return dropped

    def segments(self):
        return [s for b in self.blocks for s in b]

    def text(self):
        return "".join(t for t, _ in self.segments())

    def clear(self):
        self.blocks = []
