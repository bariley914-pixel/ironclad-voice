"""Hands-free Translate session: state machine, mute-while-speaking, timeouts, Esc, typed input."""
import threading
import time

from test_controller import EchoMode, FakeCoding, FakeRecorder, FakeSTT
from test_vad import silence, tone

from ironclad_voice.controller import Controller
from ironclad_voice.conversation import READY, Conversation

BOGUS = ("The Commission's proposal for a Council Regulation (EC) No 1015 / 2006 on the common "
         "organization of the market in products and products of the Union.")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeMic:
    """Plays a PCM buffer as if from a microphone. Pausing (stop) holds the position, like people
    waiting for the translation before they talk again. After the buffer: silence (or EOF)."""

    def __init__(self, pcm, clock=None, eof_at_end=False, realtime=False):
        self.pcm, self.pos, self.clock = pcm, 0, clock
        self.open, self.starts, self.eof_at_end, self.realtime = False, 0, eof_at_end, realtime

    def start(self):
        self.open = True
        self.starts += 1

    def read(self, n):
        if not self.open:
            return b""
        if self.pos >= len(self.pcm):
            if self.eof_at_end:
                return b""
            data = b"\0" * n
        else:
            data = self.pcm[self.pos:self.pos + n]
            self.pos += len(data)
        if self.clock is not None:
            self.clock.t += len(data) / 32000.0
        if self.realtime:
            time.sleep(0.005)
        return data

    def stop(self):
        self.open = False


class TurnSTT:
    def __init__(self, results):
        self.results, self.prev = list(results), []

    def transcribe_turn(self, wav, prev_lang=None, **kw):
        self.prev.append(prev_lang)
        text, lang = self.results.pop(0)
        return text, lang, {"how": "auto"}


class Translator:
    def __init__(self, bogus_for=()):
        self.bogus_for = set(bogus_for)

    def translate(self, text, src, dst):
        return BOGUS if text in self.bogus_for else f"{dst.upper()}({text})"


class TTS:
    def __init__(self, mic=None, block_on=None):
        self.said, self.mic_open_while_speaking, self.stopped = [], False, 0
        self.mic, self.block_on = mic, block_on
        self.speaking = threading.Event()
        self._cut = threading.Event()

    def say(self, text, lang):
        if self.mic is not None and self.mic.open:
            self.mic_open_while_speaking = True
        self.said.append((text, lang))
        if self.block_on and self.block_on in text:
            self._cut.clear()
            self.speaking.set()
            self._cut.wait(5)
            self.speaking.clear()
        return True

    def stop(self):
        self.stopped += 1
        self._cut.set()


def make_session(pcm, results, cfg=None, bogus_for=(), eof=False):
    clock = Clock()
    mic = FakeMic(pcm, clock, eof_at_end=eof)
    tts = TTS(mic)
    events, states, unloaded, beeps = [], [], [], []
    c = {"translate_idle_timeout_s": 5}
    c.update(cfg or {})
    s = Conversation(c, mic, TurnSTT(results), Translator(bogus_for), tts,
                     lambda e, p: events.append((e, p)), states.append, beep=beeps.append,
                     unload_llm=lambda: unloaded.append(1), clock=clock)
    return s, mic, tts, events, states, unloaded, beeps


def ev(events, kind):
    return [p for e, p in events if e == kind]


def two_speakers():
    return (silence(0.6, 40) + tone(1.0) + silence(1.2, 40, seed=7) + tone(0.8, freq=300) + silence(1.0, 40, seed=8))


def test_two_turns_translate_both_ways_then_idle_timeout():
    s, mic, tts, events, states, unloaded, beeps = make_session(
        two_speakers(), [("Where does it hurt", "en"), ("Me duele aquí", "es")])
    s.start(threaded=False)
    assert tts.said == [(READY["en"], "en"), (READY["es"], "es"),
                        ("ES(Where does it hurt)", "es"), ("EN(Me duele aquí)", "en")]
    turns = ev(events, "turn")
    assert [(t["heard"], t["lang"], t["dst"], t["uncertain"]) for t in turns] == [
        ("Where does it hurt", "en", "es", False), ("Me duele aquí", "es", "en", False)]
    assert s.stt.prev == [None, "en"]                     # previous speaker's language is passed on
    assert not tts.mic_open_while_speaking                # mic is closed while it talks
    assert s.end_reason == "timeout" and ev(events, "session") == ["start", "end"]
    assert "listening" in states and "working" in states and "speaking" in states
    assert mic.starts == 3 and beeps.count("start") == 3   # listens again after every turn
    time.sleep(0.05)
    assert unloaded == [1]
    assert "No one spoke" in ev(events, "status")[-1]


def test_uncertain_translation_is_marked_and_speaker_asked_to_repeat():
    s, mic, tts, events, *_ = make_session(
        silence(0.6, 40) + tone(0.9) + silence(1.0, 40), [("Pade eso", "es")],
        bogus_for={"Pade eso"}, cfg={"translate_ready_prompt": False})
    s.start(threaded=False)
    t = ev(events, "turn")[0]
    assert t["uncertain"] and t["why"] == "too long"
    assert tts.said == [("Repita, por favor.", "es")]       # never reads the made-up sentence


def test_nothing_heard_keeps_listening():
    s, mic, tts, events, *_ = make_session(
        silence(0.6, 40) + tone(0.9) + silence(1.0, 40), [("", "en")], cfg={"translate_ready_prompt": False})
    s.start(threaded=False)
    assert ev(events, "turn") == [] and tts.said == [] and s.end_reason == "timeout"


def test_mic_failure_ends_session_with_message():
    s, mic, tts, events, *_ = make_session(b"", [], eof=True, cfg={"translate_ready_prompt": False})
    s.start(threaded=False)
    assert s.end_reason == "no_mic" and any("Micr" in e for e in ev(events, "error"))


def test_no_unload_when_disabled():
    s, mic, tts, events, states, unloaded, _ = make_session(
        b"", [], cfg={"translate_unload_llm": False, "translate_ready_prompt": False, "translate_idle_timeout_s": 1})
    s.start(threaded=False)
    time.sleep(0.05)
    assert unloaded == []


# ------------------------------------------------------------------ through the controller
def make_ctl(pcm, results, tts=None, cfg=None, block_on=None):
    events = []
    handlers = {m: EchoMode(m) for m in ("translate", "fieldtech", "emergency")}
    handlers["coding"] = FakeCoding()
    made = {}
    c = {"start_mode": "translate", "translate_idle_timeout_s": 30}
    c.update(cfg or {})

    def factory(ctl):
        mic = FakeMic(pcm, realtime=True)
        made["mic"] = mic
        made["tts"].mic = mic
        s = Conversation(c, mic, TurnSTT(results), Translator(), made["tts"], ctl.emit, ctl._set_state)
        made["session"] = s
        return s

    made["tts"] = TTS(block_on=block_on)
    ctl = Controller(c, FakeRecorder(), FakeSTT([("hello", "en")]), made["tts"], handlers,
                     lambda e, p: events.append((e, p)), conversation=factory)
    return ctl, events, made


def wait_for(cond, secs=5):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_ctrl_space_starts_and_ends_session():
    ctl, events, made = make_ctl(b"", [], cfg={"translate_ready_prompt": False})
    ctl.command("toggle")
    assert ctl.session is not None and "session=on" in ctl.command("status")
    assert wait_for(lambda: ctl.state == "listening")
    ctl.command("toggle")
    assert ctl.session is None
    made["session"].join(2)
    assert ctl.state == "idle" and made["session"].end_reason == "user"
    assert "session=off" in ctl.command("status")


def test_esc_while_speaking_stops_speech_only_then_esc_ends():
    pcm = silence(0.6, 40) + tone(1.0) + silence(1.0, 40)
    ctl, events, made = make_ctl(pcm, [("Stop the bleeding", "en")], block_on="ES(",
                                 cfg={"translate_ready_prompt": False})
    ctl.command("toggle")
    assert made["tts"].speaking.wait(5)                     # it is saying the translation
    ctl.command("cancel")                                   # first Esc: cut the speech
    assert ctl.session is not None
    assert any("still listening" in (p or "") for e, p in events if e == "status")
    assert wait_for(lambda: ctl.state == "listening")       # and it listens again
    assert not made["tts"].mic_open_while_speaking
    ctl.command("cancel")                                   # second Esc: end the session
    assert ctl.session is None
    made["session"].join(2)
    assert ctl.state == "idle"


def test_mode_switch_and_emergency_end_session():
    ctl, events, made = make_ctl(b"", [], cfg={"translate_ready_prompt": False})
    ctl.toggle()
    ctl.set_mode("fieldtech")
    assert ctl.session is None and made["session"].end_reason == "user"
    ctl.set_mode("translate")
    ctl.toggle()
    first = made["session"]
    ctl.emergency()
    assert ctl.session is None and first.end_reason == "user" and ctl.mode == "emergency"


def test_typed_text_during_session_is_shown_not_spoken():
    ctl, events, made = make_ctl(b"", [], cfg={"translate_ready_prompt": False})
    ctl.toggle()
    ctl.submit_text("¿Dónde está el agua?")
    assert wait_for(lambda: ev(events, "turn"))
    t = ev(events, "turn")[0]
    assert t["lang"] == "es" and t["translation"] == "EN(¿Dónde está el agua?)"
    assert made["tts"].said == []
    ctl.toggle()


def test_push_to_talk_when_conversation_disabled():
    ctl, events, made = make_ctl(b"", [], cfg={"translate_conversation": False})
    ctl.sync = True
    ctl.toggle()
    assert ctl.state == "listening" and ctl.session is None
    ctl.toggle()
    assert ctl.handlers["translate"].seen == [("hello", "en")]


def test_push_to_talk_translation_also_emits_chat_turn():
    from ironclad_voice.modes import TranslateMode
    events = []
    handlers = {m: EchoMode(m) for m in ("fieldtech", "emergency")}
    handlers["translate"] = TranslateMode(Translator(bogus_for={"Mecesito ayuda"}))
    handlers["coding"] = FakeCoding()
    from test_controller import FakeTTS
    ctl = Controller({"start_mode": "translate"}, FakeRecorder(), FakeSTT([]), FakeTTS(), handlers,
                     lambda e, p: events.append((e, p)), sync=True)
    ctl.submit_text("Where is the exit?", "en")
    ctl.submit_text("Mecesito ayuda", "es")
    turns = ev(events, "turn")
    assert turns[0]["translation"] == "ES(Where is the exit?)" and not turns[0]["uncertain"]
    assert turns[1]["uncertain"] and turns[1]["translation"] == BOGUS
    assert ctl.tts.said[-1] == ("Repita, por favor.", "es")


class SessionSTT(TurnSTT):
    def __init__(self, results):
        super().__init__(results)
        self.sessions = []

    def start_session(self):
        self.sessions.append("start")
        return True

    def end_session(self):
        self.sessions.append("end")


def test_whisper_kept_loaded_for_the_session_and_released_at_end():
    s, *_ = make_session(silence(0.6, 40) + tone(0.9) + silence(1.0, 40), [("Hola", "es")],
                         cfg={"translate_ready_prompt": False})
    s.stt = SessionSTT([("Hola", "es")])
    s.start(threaded=False)
    time.sleep(0.05)
    assert s.stt.sessions[0] == "start" and s.stt.sessions[-1] == "end"


class CountingSTT(TurnSTT):
    def __init__(self, results):
        super().__init__(results)
        self.calls = 0

    def transcribe_turn(self, wav, prev_lang=None, **kw):
        self.calls += 1
        return super().transcribe_turn(wav, prev_lang=prev_lang, **kw)


class DurationSTT(TurnSTT):
    """Answers by clip length, so the result does not depend on which thread asks first."""

    def __init__(self, short, long, cut_s=2.0):
        super().__init__([])
        self.short, self.long, self.cut_s, self.calls = short, long, cut_s, 0

    def transcribe_turn(self, wav, prev_lang=None, **kw):
        from ironclad_voice.audio import wav_seconds
        self.calls += 1
        return (self.short if wav_seconds(wav) < self.cut_s else self.long), "es", {"how": "auto"}


class PrepTTS(TTS):
    def __init__(self, mic=None):
        super().__init__(mic)
        self.prepared, self.used = [], []

    def prepare(self, text, lang):
        self.prepared.append((text, lang))
        return ("PREP", text, lang)

    def say(self, text, lang, prepared=None):
        self.used.append(prepared)
        return super().say(text, lang)


def test_early_work_is_used_when_the_quiet_lasts():
    s, mic, tts, events, *_ = make_session(silence(0.6, 40) + tone(0.9) + silence(1.5, 40), [],
                                           cfg={"translate_ready_prompt": False})
    s.stt = CountingSTT([("Hola", "es")])
    s.tts = PrepTTS(mic)
    s.start(threaded=False)
    t = ev(events, "turn")[0]
    assert t["heard"] == "Hola" and t["info"]["early"] is True and s.stt.calls == 1
    assert s.tts.prepared == [("EN(Hola)", "en")] and s.tts.used == [("PREP", "EN(Hola)", "en")]
    assert s.tts.said == [("EN(Hola)", "en")]


def test_early_work_is_thrown_away_when_they_keep_talking():
    pcm = silence(0.6, 40) + tone(0.8) + silence(0.55, 40) + tone(0.8) + silence(1.5, 40)
    s, mic, tts, events, *_ = make_session(pcm, [], cfg={"translate_ready_prompt": False})
    s.stt = DurationSTT("Necesito", "Necesito ayuda")       # the first pause's copy is the short one
    s.start(threaded=False)
    turns = ev(events, "turn")
    assert [t["heard"] for t in turns] == ["Necesito ayuda"]       # one turn, the whole sentence
    assert tts.said == [("EN(Necesito ayuda)", "en")]


def test_early_off_still_works():
    s, mic, tts, events, *_ = make_session(silence(0.6, 40) + tone(0.9) + silence(1.5, 40), [("Hola", "es")],
                                           cfg={"translate_ready_prompt": False, "vad_early_s": 0})
    s.start(threaded=False)
    t = ev(events, "turn")[0]
    assert t["heard"] == "Hola" and t["info"]["early"] is False


def test_known_spanish_mishearing_fixed_before_translation():
    s, mic, tts, events, *_ = make_session(silence(0.6, 40) + tone(0.9) + silence(1.5, 40),
                                           [("como te llames", "es")], cfg={"translate_ready_prompt": False})
    s.start(threaded=False)
    t = ev(events, "turn")[0]
    assert t["heard"] == "¿Cómo te llamas?" and t["heard_raw"] == "como te llames"
    assert t["translation"] == "EN(¿Cómo te llamas?)"


def test_fixes_off_and_english_untouched():
    s, mic, tts, events, *_ = make_session(silence(0.6, 40) + tone(0.9) + silence(1.5, 40),
                                           [("como te llames", "es")],
                                           cfg={"translate_ready_prompt": False, "translate_fixes": False})
    s.start(threaded=False)
    assert ev(events, "turn")[0]["heard"] == "como te llames"
    s, mic, tts, events, *_ = make_session(silence(0.6, 40) + tone(0.9) + silence(1.5, 40),
                                           [("Siva", "en")], cfg={"translate_ready_prompt": False})
    s.start(threaded=False)
    assert ev(events, "turn")[0]["heard"] == "Siva"


def test_one_early_job_at_a_time():
    from ironclad_voice.conversation import early_slot_free

    class Spec:
        def __init__(self, done):
            self.done = done

    assert early_slot_free(None) is True
    assert early_slot_free(Spec(done=True)) is True      # the last job finished: its slot is free
    assert early_slot_free(Spec(done=False)) is False     # still running: do not queue another behind it
