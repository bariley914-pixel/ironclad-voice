"""Offline English<->Spanish translation using Argos Translate model packs,
run directly with CTranslate2 (no Stanza/torch, so nothing tries to go online)."""
import json
import os
import re
import threading
from collections import Counter
from pathlib import Path

from .config import expand
from .lang import split_sentences


class TranslatorUnavailable(RuntimeError):
    pass


def find_packs(dirs):
    packs = {}
    for d in dirs:
        root = Path(expand(d))
        if not root.is_dir():
            continue
        for meta in sorted(root.glob("*/metadata.json")):
            try:
                m = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            key = (m.get("from_code"), m.get("to_code"))
            if key not in packs and (meta.parent / "model").is_dir():
                packs[key] = meta.parent
    return packs


class ArgosTranslator:
    def __init__(self, cfg, backend_factory=None):
        self.dirs = cfg["argos_dirs"]
        self._packs = None
        self._loaded = {}
        self._lock = threading.Lock()
        self.backend_factory = backend_factory or _ct2_backend

    def packs(self):
        if self._packs is None:
            self._packs = find_packs(self.dirs)
        return self._packs

    def available(self, src="en", dst="es"):
        return (src, dst) in self.packs()

    def _backend(self, src, dst):
        key = (src, dst)
        with self._lock:
            if key not in self._loaded:
                if key not in self.packs():
                    raise TranslatorUnavailable(f"no {src}->{dst} pack")
                self._loaded[key] = self.backend_factory(self.packs()[key], src, dst)
            return self._loaded[key]

    def warmup(self):
        for src, dst in (("en", "es"), ("es", "en")):
            if self.available(src, dst):
                try:
                    self._backend(src, dst)
                except Exception:
                    pass

    def translate(self, text, src, dst):
        if src == dst or not (text or "").strip():
            return text
        sents = split_sentences(text)
        return " ".join(self._backend(src, dst)(sents)).strip()


def _ct2_backend(pack_dir, src, dst):
    import ctranslate2
    from argostranslate.tokenizer import BPETokenizer, SentencePieceTokenizer

    pack_dir = Path(pack_dir)
    if (pack_dir / "sentencepiece.model").exists():
        tok = SentencePieceTokenizer(pack_dir / "sentencepiece.model")
    else:
        tok = BPETokenizer(pack_dir / "bpe.model", src, dst)
    threads = max(1, min(2, os.cpu_count() or 2))
    # "auto" picks on-the-fly int8 on this CPU, which makes the es_en 1.9 OPUS-MT
    # pack loop ("mainstre" repeated). float32 is correct and the packs fit easily in RAM.
    tr = ctranslate2.Translator(str(pack_dir / "model"), device="cpu", compute_type="float32",
                                inter_threads=1, intra_threads=threads)

    def run(sentences):
        if not sentences:
            return []
        res = tr.translate_batch([tok.encode(s) for s in sentences], beam_size=1,
                                 max_decoding_length=128, replace_unknowns=True)
        return [tok.decode(r.hypotheses[0]).strip() for r in res]

    return run


_WORD = re.compile(r"[\w'’-]+", re.UNICODE)


def check_translation(src, out):
    """Catch the translation model making things up. Returns (ok, reason).
    Flags: an empty result, a result far longer than the input (more than 3x the words AND
    more than 8 extra words, e.g. 'Mecesito ayuda' -> a sentence about an EU regulation),
    or a stuck loop (a word 3 times in a row, a word pair 3 times, or a 3-word run twice when
    the output is already longer than the input)."""
    sw = _WORD.findall(src or "")
    ow = [w.lower() for w in _WORD.findall(out or "")]
    if sw and not ow:
        return False, "empty"
    if len(ow) > 3 * max(1, len(sw)) and len(ow) - len(sw) > 8:
        return False, "too long"
    run = 1
    for a, b in zip(ow, ow[1:]):
        run = run + 1 if a == b else 1
        if run >= 3:
            return False, "repeats"
    if any(n >= 3 for n in Counter(zip(ow, ow[1:])).values()):
        return False, "repeats"
    if len(ow) > 1.5 * max(1, len(sw)) and any(n >= 2 for n in Counter(zip(ow, ow[1:], ow[2:])).values()):
        return False, "repeats"
    return True, ""
