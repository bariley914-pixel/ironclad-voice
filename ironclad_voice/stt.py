"""Speech to text with whisper.cpp. Auto-detects English/Spanish.
With "whisper_resident" (default on the 32 GB profile) a loopback whisper-server (see
whisper_server.py) is started once and keeps the model loaded for every mode, saving the model
load on each request. Without it, whisper-cli runs per request (RAM freed in between) and the
server is only kept for the length of a Translate conversation. Any server failure falls back
to whisper-cli for that request."""
import atexit
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

from .audio import wav_seconds
from .config import expand
from .lang import norm, normalize_lang, other
from .whisper_server import WhisperServer


class SpeechToTextUnavailable(RuntimeError):
    pass


def _audio_ctx(wav):
    secs = wav_seconds(wav)
    if secs <= 0:
        return 0
    # 50 mel frames/sec + ~1.5s margin, rounded up to a multiple of 64 (min 192, max 1500)
    frames = int(math.ceil(secs * 50.0)) + 75
    return min(1500, max(192, ((frames + 63) // 64) * 64))


class WhisperSTT:
    def __init__(self, cfg, run=subprocess.run):
        self.bin = expand(cfg["whisper_bin"])
        self.models = [expand(m) for m in cfg["whisper_models"]]
        self.threads = int(cfg.get("whisper_threads", 2))
        self.run = run
        self.server_bin = expand(cfg.get("whisper_server_bin") or os.path.join(os.path.dirname(self.bin), "whisper-server"))
        self.use_server = bool(cfg.get("translate_whisper_server", False))
        self.session_threads = int(cfg.get("translate_whisper_threads", self.threads))
        self.server_factory = WhisperServer
        self.server = None
        self._session_lock = threading.Lock()
        self._session_wanted = False
        self.resident = bool(cfg.get("whisper_resident", False)) and self.use_server
        self._restart_after = 0.0
        os.environ.setdefault("ICV_EN_ES_ONLY", "1")

    # ------------------------------------------------------------------ resident / session server
    def warm(self):
        """App start (resident mode): load whisper once and keep it for the app's lifetime.
        Returns True if the server is up."""
        if not self.resident:
            return False
        with self._session_lock:
            if self.server is not None and self.server.running:
                return True
        srv = self._spawn()
        if srv is None:
            self._restart_after = time.monotonic() + 30
            return False
        with self._session_lock:
            if self.server is None:
                self.server = srv
                atexit.register(self.close)
                return True
        srv.stop()          # another thread won the race
        return True

    def close(self):
        """Stop any server (app exit)."""
        with self._session_lock:
            srv, self.server = self.server, None
        if srv is not None:
            srv.stop()

    def _spawn(self):
        model = self.model()
        if model is None or not os.access(self.server_bin, os.X_OK):
            return None
        srv = self.server_factory(self.server_bin, model, threads=self.session_threads)
        if srv.start():
            return srv
        srv.stop()
        return None

    def _maybe_restart(self):
        """Resident server died: bring it back in the background (at most every 30 s)."""
        if not self.resident or time.monotonic() < self._restart_after:
            return
        self._restart_after = time.monotonic() + 30
        threading.Thread(target=self.warm, daemon=True, name="icv-whisper-restart").start()

    def start_session(self):
        """Translate conversation start: keep whisper loaded in a loopback server for the session.
        Returns True if the server is up; otherwise every pass keeps using whisper-cli."""
        with self._session_lock:
            self._session_wanted = True
        if not self.use_server or self.server is not None:
            return self.server is not None
        if self.resident:
            return self.warm()
        srv = self._spawn()
        with self._session_lock:
            if srv is not None and self._session_wanted:
                self.server = srv
                return True
        if srv is not None:
            srv.stop()      # the session already ended while it was starting
        return False

    def end_session(self):
        with self._session_lock:
            self._session_wanted = False
            if self.resident:
                return      # resident server stays loaded for push-to-talk and the next session
            srv, self.server = self.server, None
        if srv is not None:
            srv.stop()

    def model(self):
        for m in self.models:
            if os.path.isfile(m):
                return m
        return None

    def available(self):
        return os.access(self.bin, os.X_OK) and self.model() is not None

    def _whisper(self, wav, lang, full=False):
        """One whisper-cli run. full=True also returns token confidence and the
        auto-detect probability: (text, lang, {"score": .., "lang_p": ..})."""
        model = self.model()
        if not os.access(self.bin, os.X_OK) or model is None:
            raise SpeechToTextUnavailable("whisper.cpp or its model is missing")
        ac = _audio_ctx(wav)
        srv = self.server
        if srv is not None and srv.running:
            try:
                text, detected, meta = srv.infer(wav, lang, audio_ctx=ac)
                return (text, detected, meta) if full else (text, detected)
            except Exception as exc:
                # a dead or stuck server must not lose the sentence: drop it, use whisper-cli
                sys.stderr.write(f"ironclad-voice: whisper-server failed ({exc}); using whisper-cli\n")
                self.server = None
                srv.stop()
                self._maybe_restart()
        with tempfile.TemporaryDirectory(prefix="icv-stt-") as tmp:
            base = os.path.join(tmp, "out")
            cmd = [self.bin, "-m", model, "-f", wav, "-l", lang, "-t", str(self.threads),
                   "-bo", "1", "-bs", "1", "-nf", "-of", base]
            # -np hides the "auto-detected language: xx (p = ..)" line we need in full mode.
            cmd += ["-ojf"] if full else ["-oj", "-np"]
            if ac > 0:
                cmd.extend(["-ac", str(ac)])
            timeout_s = max(20, int(wav_seconds(wav) * 5))
            proc = self.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout_s)
            if getattr(proc, "returncode", 0) != 0 or not os.path.exists(base + ".json"):
                raise RuntimeError("whisper.cpp failed: " + (proc.stderr or b"")[-300:].decode("utf-8", "replace"))
            with open(base + ".json", encoding="utf-8", errors="replace") as f:
                data = json.load(f)
            text, detected = parse_whisper_json(data)
            if not full:
                return text, detected
            err = proc.stderr or b""
            if isinstance(err, bytes):
                err = err.decode("utf-8", "replace")
            return text, detected, {"score": token_score(data), "lang_p": detected_lang_p(err)}

    def transcribe(self, wav):
        """Returns (text, lang) with lang in {'en','es'}."""
        text, detected = self._whisper(wav, "auto")
        lang = normalize_lang(detected, text)
        if detected not in ("en", "es") and text.strip():
            # Whisper picked a third language (e.g. Portuguese for accented Spanish):
            # re-run forced to the closest of English/Spanish.
            text, _ = self._whisper(wav, lang)
        return clean_transcript(text), lang

    def transcribe_turn(self, wav, prev_lang=None, short_s=1.2, min_lang_p=0.8, margin=0.15, sure_lang_p=0.95):
        """Conversation turn: like transcribe(), but double-checks the language of short or
        low-confidence clips (whisper base hears a lone "Si" as English).
        Returns (text, lang, info) where info says how the language was chosen."""
        text, detected, meta = self._whisper(wav, "auto", full=True)
        lang = normalize_lang(detected, text)
        info = {"detected": detected, "lang_p": meta.get("lang_p"), "passes": 1, "how": "auto",
                "secs": round(wav_seconds(wav), 2)}
        # lang_p is whisper's probability for the chosen language over ALL languages (the patched
        # build only picks between English and Spanish, so this stays low when other languages
        # are plausible). That low value is what flags a clip for a second look.
        if detected not in ("en", "es") and text.strip():
            text, _, meta = self._whisper(wav, lang, full=True)
            info["passes"] += 1
        text_c = clean_transcript(text)
        lp = meta.get("lang_p")
        if not text_c and lp is not None and lp < min_lang_p:
            # Unsure auto-detect sometimes returns nothing for real speech in background noise
            # (e.g. "Llame al doctor"); a pass forced to the detected language usually gets it.
            text, _, meta2 = self._whisper(wav, lang, full=True)
            info["passes"] += 1
            text_c = clean_transcript(text)
            meta = dict(meta, score=meta2.get("score"))
        if not text_c:
            return "", lang, info
        # Re-check when whisper is unsure, or when the clip is short and it is not very sure.
        doubtful = (detected not in ("en", "es") or (lp is not None and lp < min_lang_p)
                    or (info["secs"] < short_s and (lp is None or lp < sure_lang_p)))
        if not doubtful:
            return text_c, lang, info
        if settled_by_words(text_c, lang):
            # Its own language's words and none of the other's: a second look can only win by a
            # stray word, so it is not run (one whisper pass saved; ~1 s with the small model).
            return text_c, lang, info
        alt_lang = other(lang)
        alt_text, _, alt_meta = self._whisper(wav, alt_lang, full=True)
        info["passes"] += 1
        cands = [{"lang": lang, "text": text_c, "score": meta.get("score")},
                 {"lang": alt_lang, "text": clean_transcript(alt_text), "score": alt_meta.get("score")}]
        # Turn-taking only breaks a tie when the auto-detect itself was unsure.
        unsure = lp is None or lp < min_lang_p or detected not in ("en", "es")
        best, how = pick_language(cands, prev_lang if unsure else None, margin)
        info["how"] = how
        info["candidates"] = cands
        return best["text"], best["lang"], info


# Words that settle the language of a short clip: short replies plus common function words.
# Words used in both languages ("a", "no", "me", "he") are left out.
SHORT_WORDS = {
    "en": set("""yes yeah yep ok okay hi hello hey thanks thank please stop wait help here there good fine
sorry what why where when who how now right left sure bye water pain hurts hurt done ready go
the an of and in is are was to for with not my your it this that do does you we they i""".split()),
    "es": set("""si hola gracias aqui alli alla alto espere ayuda ayudame bueno vale listo claro agua dolor
ya bien mal perdon que donde cuando como quien ahora derecha izquierda adios favor nada mucho poco
vamos venga oiga mire duele el la los las un una de del al y en es esta estoy por para con se le lo
mi su sus muy pero usted hay tengo necesito eso esto""".split()),
}


def known_word_hit(text, lang):
    return any(w in SHORT_WORDS.get(lang, ()) for w in norm(text).split())


def word_hits(text):
    """Known short words in a transcript: (Spanish, English)."""
    ws = norm(text).split()
    return sum(w in SHORT_WORDS["es"] for w in ws), sum(w in SHORT_WORDS["en"] for w in ws)


def settled_by_words(text, lang):
    """True when the transcript has known words of its own language and none of the other one."""
    es_hits, en_hits = word_hits(text)
    return (es_hits > 0 and en_hits == 0) if lang == "es" else (en_hits > 0 and es_hits == 0)


def word_lean(text):
    """+n: the words look Spanish, -n: English, 0: can't tell."""
    ws = norm(text).split()
    return sum(w in SHORT_WORDS["es"] for w in ws) - sum(w in SHORT_WORDS["en"] for w in ws)


def pick_language(cands, prev_lang=None, margin=0.10):
    """Choose between an English and a Spanish transcript of the same short clip.
    1) the words: if neither transcript leans the other way and at least one clearly looks
       Spanish (or English), take that language ("Si", "pare del sangrado", "Turn it off")
    2) whisper's token confidence differs -> the more confident one
    3) otherwise keep the auto-detected one (first candidate). Never force alternating turns."""
    usable = [c for c in cands if c.get("text")]
    if not usable:
        return cands[0], "auto"
    if len(usable) == 1:
        return usable[0], "only-text"
    leans = [word_lean(c["text"]) for c in usable]
    for lang, sign in (("es", 1), ("en", -1)):
        if any(x * sign > 0 for x in leans) and not any(x * sign < 0 for x in leans):
            for c in usable:
                if c["lang"] == lang:
                    return c, "words"
    a, b = usable[0], usable[1]
    sa, sb = a.get("score"), b.get("score")
    if sa is not None and sb is not None and sa != sb:
        return (a if sa > sb else b), "confidence"
    return a, "auto"


_LANG_P = re.compile(r"auto-detected language:\s*([a-z]{2,3})\s*\(p\s*=\s*([0-9.]+)\)")


def detected_lang_p(stderr_text):
    m = _LANG_P.search(stderr_text or "")
    return float(m.group(2)) if m else None


def token_score(data):
    """Mean probability of the word tokens (not timestamps/special tokens/punctuation) in a
    whisper -ojf JSON, or None if the JSON has no token detail."""
    ps = []
    for seg in data.get("transcription") or []:
        for t in seg.get("tokens") or []:
            txt = (t.get("text") or "").strip()
            if not txt or txt.startswith("[_") or not any(ch.isalnum() for ch in txt):
                continue
            if isinstance(t.get("p"), (int, float)):
                ps.append(float(t["p"]))
    return round(sum(ps) / len(ps), 3) if ps else None


def parse_whisper_json(data):
    lang = (data.get("result") or {}).get("language", "")
    segs = data.get("transcription") or []
    text = " ".join((s.get("text") or "").strip() for s in segs).strip()
    return text, lang


NOISE = {"[blank_audio]", "[music]", "(music)", "[silence]", "[ silence ]", "(silence)", "[no speech]"}


def clean_transcript(text):
    t = " ".join((text or "").split())
    for n in NOISE:
        t = t.replace(n, "").replace(n.upper(), "")
    t = t.strip(" .")
    return t if any(c.isalnum() for c in t) else ""
