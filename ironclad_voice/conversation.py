"""Hands-free conversation translator (Translate mode).

Super+Space (or Space in the window) starts a session: it shows and says "Ready, go ahead. / Listo, adelante.", then keeps
listening. Each time someone finishes a sentence (about 0.8 s of quiet) it works out whether it was
English or Spanish, translates it to the other language, shows both on screen and speaks the
translation. The microphone is off while it speaks (there is no echo cancelling), then it listens
again.

To answer sooner it starts transcribing (and translating, and preparing the first spoken sentence)
after ~0.3 s of quiet, while still listening. If the person keeps talking that early work is thrown
away; if the quiet reaches 0.8 s the audio is byte-for-byte the same, so the early result is used.

Keys during a session:
  Super+Space (or Space) end the session
  Esc while speaking  stop the speech only; the session keeps listening
  Esc otherwise       end the session
  ~2 minutes with nobody talking ends it by itself (translate_idle_timeout_s).
"""
import os
import tempfile
import threading
import time

from .fixes import fix_spanish
from .lang import msg, other
from .translate import check_translation
from .vad import RATE, Endpointer, write_pcm_wav

SESSION_DEFAULTS = {
    "translate_conversation": True,     # Super+Space in Translate starts a hands-free session
    "translate_idle_timeout_s": 120,    # end the session after this long with no speech
    "translate_unload_llm": True,       # free the Field Tech model's RAM when a session starts
    "translate_ready_prompt": True,     # say "Ready, go ahead. / Listo, adelante." at the start
    "translate_cue_beep": True,         # short beep each time it starts listening again
    "translate_resume_skip_s": 0.15,    # ignore this much audio right after the mic reopens
    "translate_short_s": 1.2,           # clips shorter than this get a language double-check
    "translate_min_lang_p": 0.8,        # ...and so do clips whisper is less sure than this about
    "translate_lang_margin": 0.15,
    "translate_sure_lang_p": 0.95,      # short clips at or above this language probability skip the re-check
    "translate_fixes": True,            # fix a few known whisper mishearings (fixes.py), shown on screen
    "translate_whisper_server": True,   # keep whisper loaded (127.0.0.1 server) during a session
    "translate_whisper_threads": 3,     # whisper threads during a session (3 beat 2 and 4 on this i7-6600U)
}

READY = {"en": "Ready, go ahead.", "es": "Listo, adelante."}
BILINGUAL = {
    "listening": "Listening / Escuchando",
    "heard": "Hearing... / Oyendo...",
    "working": "Translating... / Traduciendo...",
    "ended": "Conversation ended / Conversación terminada",
    "timeout": "No one spoke for a while - conversation ended / Nadie habló - conversación terminada",
    "speech_stopped": "Speech stopped - still listening / Voz detenida - sigo escuchando",
    "no_mic": "Microphone not available / Micrófono no disponible",
}


def session_cfg(cfg):
    c = dict(SESSION_DEFAULTS)
    c.update({k: v for k, v in (cfg or {}).items() if k in SESSION_DEFAULTS})
    return c


class MicError(RuntimeError):
    pass


class Conversation:
    """One hands-free session. Runs its own thread; the controller only starts and stops it."""

    def __init__(self, cfg, mic, stt, translator, tts, emit, set_state, beep=None, unload_llm=None,
                 clock=time.monotonic, on_end=None, tmpdir=None, chunk_s=0.1):
        self.cfg = cfg
        self.s = session_cfg(cfg)
        self.mic, self.stt, self.translator, self.tts = mic, stt, translator, tts
        self.emit, self.set_state = emit, set_state
        self.beep = beep or (lambda kind: None)
        self.unload_llm = unload_llm
        self.clock = clock
        self.on_end = on_end
        self.tmpdir = tmpdir or tempfile.gettempdir()
        self.chunk = int(RATE * chunk_s) * 2
        self.ep = Endpointer(cfg)
        self.prev_lang = None
        self.turns = []
        self.end_reason = None
        self.speaking = False
        self._stop = threading.Event()
        self._thread = None
        self._n = 0
        self._spec = None
        self.last_activity = clock()

    # ------------------------------------------------------------------ control
    @property
    def active(self):
        return not self._stop.is_set() and self.end_reason is None

    def start(self, threaded=True):
        if threaded:
            self._thread = threading.Thread(target=self.run, daemon=True, name="icv-conversation")
            self._thread.start()
        else:
            self.run()
        return self

    def stop(self, reason="user"):
        if self.end_reason is None:
            self.end_reason = reason
        self._stop.set()
        try:
            self.mic.stop()
        except Exception:
            pass
        try:
            self.tts.stop()
        except Exception:
            pass

    def stop_speech(self):
        """Esc while it is talking: cut the speech, keep the session. True if it was talking."""
        if self.speaking:
            self.tts.stop()
            return True
        return False

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    # ------------------------------------------------------------------ loop
    def run(self):
        try:
            if self.s["translate_unload_llm"] and self.unload_llm is not None:
                threading.Thread(target=self._unload, daemon=True, name="icv-unload").start()
            if hasattr(self.stt, "start_session"):
                # whisper stays loaded for the session (starts while "Ready" is spoken)
                threading.Thread(target=self._quiet(self.stt.start_session), daemon=True,
                                 name="icv-stt-session").start()
            self.emit("session", "start")
            if self.s["translate_ready_prompt"]:
                self.emit("status", f"{READY['en']} / {READY['es']}")
                for lang in ("en", "es"):
                    if self._stop.is_set():
                        break
                    self._speak(READY[lang], lang)
            self.last_activity = self.clock()
            while not self._stop.is_set():
                pcm = self._listen_once()
                if pcm is None:
                    break
                self.handle_utterance(pcm)
                self.last_activity = self.clock()
        except MicError:
            self.end_reason = self.end_reason or "no_mic"
            self.emit("error", BILINGUAL["no_mic"])
        except Exception as exc:   # never let the session thread kill the app
            self.end_reason = self.end_reason or "error"
            self.emit("error", f"conversation: {exc}")
        finally:
            self._stop.set()
            try:
                self.mic.stop()
            except Exception:
                pass
            if hasattr(self.stt, "end_session"):
                self._quiet(self.stt.end_session)()
            if self.end_reason is None:
                self.end_reason = "user"
            self.emit("session", "end")
            self.emit("status", BILINGUAL["timeout" if self.end_reason == "timeout" else "ended"])
            if self.on_end:
                self.on_end(self)

    @staticmethod
    def _quiet(fn):
        def run():
            try:
                fn()
            except Exception:
                pass
        return run

    def _unload(self):
        try:
            self.unload_llm()
        except Exception:
            pass

    def _listen_once(self):
        """Listen until one utterance is complete. None = stopped or timed out."""
        if self.s["translate_cue_beep"]:
            self.beep("start")
        if self._stop.is_set():
            return None
        self.set_state("listening")
        self.emit("status", BILINGUAL["listening"])
        self.ep.reset(keep_floor=True)
        skip = int(RATE * float(self.s["translate_resume_skip_s"])) * 2
        self.mic.start()
        try:
            while not self._stop.is_set():
                data = self.mic.read(self.chunk)
                if not data:
                    if self._stop.is_set():
                        return None
                    raise MicError("microphone stream ended")
                if skip > 0:
                    cut = min(skip, len(data))
                    data, skip = data[cut:], skip - cut
                    if not data:
                        continue
                for kind, pcm, _why in self.ep.feed(data):
                    if kind == "pause":
                        if early_slot_free(self._spec):
                            self._spec = _Early(self, pcm)
                    elif kind == "start":
                        self.last_activity = self.clock()
                        self.emit("status", BILINGUAL["heard"])
                    elif kind == "utterance":
                        return pcm
                    elif kind == "short":
                        self.emit("status", BILINGUAL["listening"])
                if (not self.ep.in_speech and
                        self.clock() - self.last_activity > float(self.s["translate_idle_timeout_s"])):
                    self.end_reason = "timeout"
                    return None
            return None
        finally:
            self.mic.stop()

    # ------------------------------------------------------------------ one turn
    def handle_utterance(self, pcm):
        """Speech -> text -> translation -> screen -> speech. Returns the turn dict (or None)."""
        t0 = self.clock()
        self.set_state("working")
        self.emit("status", BILINGUAL["working"])
        spec, self._spec = self._spec, None
        if spec is not None and spec.pcm == pcm:
            res = spec.wait()
            early = True
        else:
            res = self.process(pcm)
            early = False
        if self._stop.is_set() or res is None:
            return None
        if not res["text"]:
            self.emit("status", msg("no_speech", self.prev_lang or "en"))
            return None
        res["info"]["early"] = early
        # timings are measured from when the turn was detected (early work counts as 0)
        res["t"] = {k: (0.0 if early else round(v - t0, 3)) for k, v in res["t"].items()}
        if early:
            res["t"]["wait"] = round(self.clock() - t0, 3)
        return self._deliver(res, speak=True)

    def process(self, pcm, prepare_speech=False):
        """Everything that does not show or say anything: STT, fixes, translation, check, and
        optionally the first spoken sentence. Safe to run early on a 'pause' copy."""
        self._n += 1
        wav = write_pcm_wav(os.path.join(self.tmpdir, f"turn-{os.getpid()}-{self._n}.wav"), pcm)
        try:
            if hasattr(self.stt, "transcribe_turn"):
                text, lang, info = self.stt.transcribe_turn(
                    wav, prev_lang=self.prev_lang, short_s=float(self.s["translate_short_s"]),
                    min_lang_p=float(self.s["translate_min_lang_p"]),
                    margin=float(self.s["translate_lang_margin"]),
                    sure_lang_p=float(self.s["translate_sure_lang_p"]))
            else:
                text, lang = self.stt.transcribe(wav)
                info = {}
        finally:
            try:
                os.unlink(wav)
            except OSError:
                pass
        t_stt = self.clock()
        res = {"text": text, "lang": lang, "info": dict(info or {}), "t": {"stt": t_stt}}
        if not text:
            return res
        if lang == "es" and self.s["translate_fixes"]:
            fixed, changed = fix_spanish(text)
            if changed:
                res["text"], res["heard_raw"] = fixed, text
        res.update(self._translate(res["text"], lang))
        res["t"]["translate"] = res["t"]["ready"] = self.clock()
        if prepare_speech and hasattr(self.tts, "prepare"):
            say, say_lang = res["say"]
            try:
                res["prepared"] = self.tts.prepare(say, say_lang)
            except Exception:
                res["prepared"] = None
        return res

    def _translate(self, text, lang):
        dst = other(lang)
        try:
            out = self.translator.translate(text, lang, dst)
            ok, why = check_translation(text, out)
        except Exception as exc:
            out, ok, why = f"({msg('no_translate', lang)} {str(exc)[:80]})", False, "error"
        return {"dst": dst, "out": out, "ok": ok, "why": why,
                "say": (out, dst) if ok else (msg("repeat", lang), lang)}

    def _deliver(self, res, speak=True):
        turn = {"heard": res["text"], "lang": res["lang"], "translation": res["out"], "dst": res["dst"],
                "uncertain": not res["ok"], "why": res["why"], "info": res["info"], "t": res["t"]}
        if res.get("heard_raw"):
            turn["heard_raw"] = res["heard_raw"]
        self.turns.append(turn)
        self._log_turn(turn)
        self.prev_lang = res["lang"]
        self.emit("turn", turn)
        self.emit("status", "")
        if speak and not self._stop.is_set():
            say, say_lang = res["say"]
            self._speak(say, say_lang, prepared=res.get("prepared"))
        return turn

    def _log_turn(self, turn):
        try:
            log_path = os.path.expanduser(self.cfg.get("translate_log", "~/.local/share/ironclad-voice/translate.log"))
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            raw_info = f" (raw: {turn['heard_raw']!r})" if turn.get("heard_raw") else ""
            how_info = f" [{turn.get('info', {}).get('how', 'auto')}]"
            src = (turn.get("lang") or "??").upper()
            dst = (turn.get("dst") or "??").upper()
            line = f"[{ts}] {src}->{dst}: {turn.get('heard')!r}{raw_info} -> {turn.get('translation')!r}{how_info}\n"
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass

    def translate_text(self, text, lang, info=None, t0=None, t_stt=None, speak=True):
        """Typed text (or a finished transcript): translate, show, and optionally speak."""
        t0 = self.clock() if t0 is None else t0
        t_stt = t0 if t_stt is None else t_stt
        res = {"text": text, "lang": lang, "info": info or {}}
        res.update(self._translate(text, lang))
        t_tr = self.clock()
        res["t"] = {"stt": round(t_stt - t0, 3), "translate": round(t_tr - t_stt, 3), "ready": round(t_tr - t0, 3)}
        return self._deliver(res, speak=speak)

    def _speak(self, text, lang, prepared=None):
        self.speaking = True
        self.set_state("speaking")
        try:
            if prepared is not None:
                self.tts.say(text, lang, prepared=prepared)
            else:
                self.tts.say(text, lang)
        except Exception as exc:
            self.emit("error", f"speech: {exc}")
        finally:
            self.speaking = False


class _Early:
    """Work started on a 'pause' copy of the audio, in its own thread. Never shows or says anything;
    handle_utterance uses the result only if the finished utterance is the same audio."""

    def __init__(self, conv, pcm):
        self.pcm = pcm
        self.result = None
        self._done = threading.Event()
        threading.Thread(target=self._run, args=(conv,), daemon=True, name="icv-early").start()

    def _run(self, conv):
        try:
            self.result = conv.process(self.pcm, prepare_speech=True)
        except Exception as exc:
            self.result = {"text": "", "lang": conv.prev_lang or "en", "info": {"error": str(exc)}, "t": {}}
        finally:
            self._done.set()

    @property
    def done(self):
        return self._done.is_set()

    def wait(self, timeout=None):
        self._done.wait(timeout)
        return self.result


def early_slot_free(spec):
    """Start early work only when no earlier early job is still running. A job queued behind a stale
    one (the speaker paused again while it ran) would make the finished utterance wait for both; the
    finished utterance then simply runs its own full pass if its audio is not the one already done."""
    return spec is None or spec.done
