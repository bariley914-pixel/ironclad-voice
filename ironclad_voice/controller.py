"""State machine tying recorder -> whisper -> mode handler -> screen + Piper.

UI-agnostic: everything visible goes out through emit(event, payload), which the
Tk window turns into widget updates (and tests just record)."""
import atexit
import os
import shutil
import tempfile
import threading
import time

from .audio import wav_seconds
from .config import MODES
from .lang import guess_lang, msg
from .modes import MAX_INPUT_CHARS, Response, is_cancel, is_confirm, mode_label, voice_mode_switch
from .sensors import match_sensor_query


class Controller:
    def __init__(self, cfg, recorder, stt, tts, handlers, emit, beep=None, coding=None, sync=False,
                 conversation=None):
        self.cfg = cfg
        self.recorder, self.stt, self.tts = recorder, stt, tts
        self.handlers = handlers          # mode name -> object with handle(text, lang)
        self.coding = coding or handlers.get("coding")
        self.emit = emit
        self.beep = beep or (lambda kind: None)
        self.sync = sync                  # tests: run work inline instead of threads
        self.mode = cfg.get("start_mode", "translate")
        self.state = "idle"               # idle | listening | working | speaking
        self.lang = "en"
        self.pending = None               # (command, needs_key)
        self._lock = threading.RLock()
        self._job = 0
        self._muted_job = None            # typed request whose reply should not be spoken
        # Translate mode hands-free session: conversation(ctl) -> Conversation. None = push-to-talk only.
        self._conv_factory = conversation
        self.session = None
        self.tmpdir = tempfile.mkdtemp(prefix="icv-")
        atexit.register(shutil.rmtree, self.tmpdir, True)
        self._watchdog_timeout = float(cfg.get("watchdog_timeout_s", 5.0))
        self._last_activity = time.monotonic()
        self._watchdog_extended_until = 0.0
        self._watchdog_running = not self.sync
        if self._watchdog_running:
            threading.Thread(target=self._watchdog_loop, daemon=True, name="icv-watchdog").start()
        self._maybe_warm_translate()

    # ---------------------------------------------------------- helpers
    def _spawn(self, fn, *a):
        if self.sync:
            fn(*a)
        else:
            threading.Thread(target=fn, args=a, daemon=True).start()

    def _maybe_warm_translate(self):
        if self.mode == "translate" and not self.sync:
            tr = self.handlers.get("translate")
            translator = getattr(tr, "translator", None) if tr else None
            if hasattr(translator, "warmup"):
                self._spawn(translator.warmup)

    def _kick_watchdog(self):
        with self._lock:
            self._last_activity = time.monotonic()

    def check_watchdog(self, now=None):
        now = now if now is not None else time.monotonic()
        with self._lock:
            if now < self._watchdog_extended_until:
                return False
            if self.state in ("working", "speaking"):
                if now - self._last_activity > self._watchdog_timeout:
                    stuck_state = self.state
                    self._job += 1
                    self.pending = None
                    try:
                        self.tts.stop()
                    except Exception:
                        pass
                    self._set_state("idle")
                    self.emit("error", f"watchdog: recovered from stuck state '{stuck_state}' (> {self._watchdog_timeout}s)")
                    self.emit("status", "")
                    return True
        return False

    def _watchdog_loop(self):
        while getattr(self, "_watchdog_running", True):
            time.sleep(0.5)
            try:
                self.check_watchdog()
            except Exception:
                pass

    def _set_state(self, st):
        with self._lock:
            self.state = st
            self._last_activity = time.monotonic()
        self.emit("state", st)

    def status(self):
        return (f"mode={self.mode} state={self.state} pending={'yes' if self.pending else 'no'}"
                f" session={'on' if self.session is not None else 'off'}")

    # ---------------------------------------------------------- commands (socket / keys / buttons)
    def command(self, cmd, arg=""):
        if cmd == "ping":
            return "pong"
        if cmd == "status":
            return self.status()
        if cmd == "toggle":
            self.toggle()
        elif cmd == "start":
            self.start_listening()
        elif cmd == "stop":
            self.stop_listening()
        elif cmd == "cancel":
            self.cancel()
        elif cmd == "confirm":
            self.confirm(by_key=True)
        elif cmd == "emergency":
            self.emergency()
        elif cmd == "ask":
            self.submit_text(arg)
        elif cmd == "mode":
            m = {"1": "translate", "2": "fieldtech", "3": "coding", "4": "emergency", "5": "maps"}.get(arg, arg)
            if m not in MODES:
                return "error unknown mode"
            self.set_mode(m)
        elif cmd == "show":
            self.emit("show", None)
        elif cmd == "hide":
            self.emit("hide", None)
        elif cmd == "quit":
            self.emit("quit", None)
        return "ok " + self.status()

    def set_mode(self, mode, announce=True):
        if mode != "translate" and self.session is not None:
            self.end_session()
        with self._lock:
            self.mode = mode
            self.pending = None
        self.emit("mode", mode)
        self._maybe_warm_translate()
        if announce:
            self.emit("status", msg("mode", self.lang, mode_label(mode, self.lang)))

    def emergency(self):
        """Big red button: switch to Emergency and start listening immediately."""
        self.cancel(quiet=True)
        self.set_mode("emergency")
        self.start_listening()

    # ---------------------------------------------------------- hands-free translate session
    def conversation_mode(self):
        return (self.mode == "translate" and self._conv_factory is not None
                and bool(self.cfg.get("translate_conversation", True)))

    def start_session(self):
        with self._lock:
            if self.session is not None:
                return
            if self.state == "listening":
                self.recorder.stop(discard=True)
            self.tts.stop()
            self._job += 1
            self.pending = None
            s = self._conv_factory(self)
            s.on_end = self._session_ended
            self.session = s
        self.emit("show", None)
        s.start(threaded=not self.sync)

    def end_session(self, reason="user"):
        with self._lock:
            s, self.session = self.session, None
        if s is not None:
            s.stop(reason)
            self._set_state("idle")

    def _session_ended(self, s):
        with self._lock:
            if self.session is s:
                self.session = None
            idle = self.session is None
        if idle:
            self._set_state("idle")

    def toggle(self):
        if self.session is not None:
            self.end_session()
            return
        if self.conversation_mode() and self.state != "listening":
            self.start_session()
            return
        if self.state == "listening":
            self.stop_listening()
        else:
            self.start_listening()

    def start_listening(self):
        with self._lock:
            if self.state == "listening":
                return
            self.tts.stop()
            self._job += 1
            path = os.path.join(self.tmpdir, f"rec-{self._job}.wav")
            self.beep("start")
            self.recorder.start(path)
            self._set_state("listening")
            self.emit("show", None)
            self.emit("status", msg("listening", self.lang))
            self._maybe_warm_translate()

    def stop_listening(self):
        with self._lock:
            if self.state != "listening":
                return
            wav = self.recorder.stop()
            self.beep("stop")
            self._set_state("working")
            self.emit("status", msg("thinking", self.lang))
            job = self._job
        self._spawn(self._process, wav, job)

    def cancel(self, quiet=False):
        """Esc. In a translate session: first Esc while it is talking only stops the speech
        (the session keeps listening); Esc while listening ends the session. quiet=True
        (hide window, emergency, quit) always ends it."""
        s = self.session
        if s is not None:
            if not quiet and s.stop_speech():
                from .conversation import BILINGUAL
                self.emit("status", BILINGUAL["speech_stopped"])
                return
            self.end_session()
        with self._lock:
            self._job += 1                   # any in-flight result is now stale
            if self.state == "listening":
                self.recorder.stop(discard=True)
            self.tts.stop()
            had_pending = self.pending is not None
            self.pending = None
            self._set_state("idle")
        if not quiet:
            self.emit("status", msg("cancelled", self.lang))
            if had_pending:
                self.emit("answer", msg("cancelled", self.lang))

    def confirm(self, by_key=False):
        with self._lock:
            pending = self.pending
            if not pending:
                self.emit("status", msg("nothing_pending", self.lang))
                return
            cmd, needs_key = pending
            if needs_key and not by_key:
                self.emit("status", msg("cmd_needs_key", self.lang))
                self._spawn(self._say, msg("cmd_needs_key", self.lang), self.lang, self._job)
                return
            self.pending = None
            self._set_state("working")
            job = self._job
        self._spawn(self._run_command, cmd, job)

    # ---------------------------------------------------------- workers
    def _process(self, wav, job):
        try:
            if not wav or not os.path.exists(wav) or wav_seconds(wav) < 0.3:
                return self._finish(Response(display=msg("no_speech", self.lang)), job)
            if not self.stt.available():
                return self._finish(Response(display=msg("no_stt", self.lang)), job)
            text, lang = self.stt.transcribe(wav)
            if job != self._job:
                return
            self._dispatch(text, lang, job)
        except Exception as exc:  # never let a worker kill the app
            self.emit("error", str(exc))
            self._set_state("idle")
        finally:
            if wav and os.path.exists(wav):
                try:
                    os.unlink(wav)
                except OSError:
                    pass

    def _dispatch(self, text, lang, job):
        """Everything after speech-to-text (or typed input): voice commands, mode switch, mode handler."""
        self.lang = lang
        if len(text) > MAX_INPUT_CHARS:
            text = text[:MAX_INPUT_CHARS]
            self.emit("status", msg("input_trimmed", lang, MAX_INPUT_CHARS))
        self.emit("transcript", (text, lang))
        if not text:
            m = msg("no_speech", lang)
            return self._finish(Response(display=m, speak=m, speak_lang=lang), job)
        # "run it" with nothing waiting: say so, don't send it to the model as a request
        if not self.pending and is_confirm(text):
            m = msg("nothing_pending", lang)
            return self._finish(Response(display=m, speak=m, speak_lang=lang), job)
        # voice commands first
        if self.pending and is_confirm(text):
            self.confirm(by_key=False)
            return
        if self.pending and is_cancel(text):
            return self.cancel()
        new_mode = voice_mode_switch(text)
        if new_mode:
            self.set_mode(new_mode)
            label = msg("mode", lang, mode_label(new_mode, lang))
            return self._finish(Response(display=label, speak=label, speak_lang=lang), job)

        # Global sensor and hardware telemetry bridge (instantaneous response across non-translate/non-coding modes)
        sensor_hit = None if self.mode in ("translate", "coding") else match_sensor_query(text, self.cfg)
        if sensor_hit is not None:
            summary_en, src_label = sensor_hit
            spoken = summary_en
            if lang != "en":
                tr = self.handlers.get("translate")
                translator = getattr(tr, "translator", None) if tr else None
                if translator is not None:
                    try:
                        spoken = translator.translate(summary_en, "en", lang)
                    except Exception:
                        spoken = summary_en
            resp = Response(display=f"{spoken}\n\n[1] {src_label}", speak=spoken, speak_lang=lang, sources=[src_label])
            return self._finish(resp, job)

        if getattr(self.handlers[self.mode], "streams", False):
            resp = self.handlers[self.mode].handle(text, lang, events=lambda *a: self._field_event(job, *a))
        else:
            resp = self.handlers[self.mode].handle(text, lang)
        if job != self._job:
            return
        if resp.pending_command:
            self.pending = (resp.pending_command, resp.needs_key)
            self.emit("command", resp.pending_command)
        if self.mode == "translate" and resp.extra and not resp.pending_command:
            # Push-to-talk / typed translation: same chat line as a hands-free turn.
            out = resp.display[2:] if resp.uncertain and resp.display.startswith("? ") else resp.display
            self.emit("turn", {"heard": text, "lang": lang, "translation": out, "dst": "es" if lang == "en" else "en",
                               "uncertain": bool(resp.uncertain), "why": "", "info": {}, "t": {}})
        self._finish(resp, job)

    def type_hint(self):
        """Blank typed input: say how to type, instead of doing nothing."""
        self.emit("status", msg("type_hint", self.lang))

    def submit_text(self, text, lang=None):
        """Typed input: the same pipeline as speech, with no microphone involved.
        Replies are still spoken unless config 'speak_typed_replies' is false."""
        text = (text or "").strip()
        if not text:
            self.type_hint()
            return
        lang = lang or guess_lang(text)
        s = self.session
        if s is not None and self.mode == "translate":
            # Typed during a hands-free session: add it to the conversation, shown but not spoken
            # (the microphone is open, so speaking it would be heard as the next turn).
            self._spawn(s.translate_text, text, lang, None, None, None, False)
            return
        with self._lock:
            self._job += 1
            self.tts.stop()
            job = self._job
            if not self.cfg.get("speak_typed_replies", True):
                self._muted_job = job
            self._set_state("working")
        self.emit("status", msg("thinking", lang))
        self._spawn(self._run_typed, text, lang, job)

    def _run_typed(self, text, lang, job):
        try:
            self._dispatch(text, lang, job)
        except Exception as exc:  # never let a worker kill the app
            self.emit("error", str(exc))
            self._set_state("idle")

    def _finish(self, resp, job):
        if job != self._job:
            return
        self.emit("answer", resp.display)
        if resp.extra:
            self.emit("extra", resp.extra)
        if resp.sources:
            self.emit("sources", resp.sources)
        self.emit("status", "")
        self._say(resp.speak, resp.speak_lang, job)

    def _field_event(self, job, kind, *args):
        """Field Tech progress: stage status lines, and each finished sentence shown and spoken at once.
        Returns False once the job is stale (cancelled or replaced), which stops the answer."""
        if job != self._job:
            return False
        self._kick_watchdog()
        if kind == "status":
            self.emit("status", args[0])
        elif kind == "part":
            display, sentence, lang = args
            self.emit("answer", display)
            if sentence and job != self._muted_job:
                self._set_state("speaking")
                try:
                    self.tts.say(sentence, lang)
                except Exception as exc:
                    self.emit("error", f"speech: {exc}")
        return job == self._job

    def _say(self, text, lang, job):
        self._kick_watchdog()
        if text and job == self._job and job != self._muted_job:
            self._set_state("speaking")
            try:
                self.tts.say(text, lang)
            except Exception as exc:
                self.emit("error", f"speech: {exc}")
        if job == self._job and self.state != "listening":
            self._set_state("idle")

    def _run_command(self, cmd, job):
        timeout = getattr(self.coding, "timeout", 120)
        with self._lock:
            self._watchdog_extended_until = time.monotonic() + timeout + 2.0
        try:
            rc, out = self.coding.execute(cmd)
        finally:
            with self._lock:
                self._watchdog_extended_until = 0.0
                self._last_activity = time.monotonic()
        if job != self._job:
            return
        head = msg("cmd_done" if rc == 0 else "cmd_failed", self.lang)
        self.emit("answer", f"$ {cmd}\n{out.strip()}\n\n[{head} exit {rc}]")
        self._say(head, self.lang, job)
