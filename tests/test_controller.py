import os

from conftest import write_wav
from ironclad_voice.controller import Controller
from ironclad_voice.modes import Response


class FakeRecorder:
    def __init__(self, seconds=1.0):
        self.seconds, self.path, self.started = seconds, None, 0

    def start(self, path):
        self.started += 1
        self.path = path

    def stop(self, discard=False):
        p, self.path = self.path, None
        if discard or p is None:
            return None
        return write_wav(p, self.seconds)


class FakeSTT:
    def __init__(self, results):
        self.results = list(results)

    def available(self):
        return True

    def transcribe(self, wav):
        assert os.path.exists(wav)
        return self.results.pop(0)


class FakeTTS:
    def __init__(self):
        self.said, self.stopped = [], 0

    def say(self, text, lang):
        self.said.append((text, lang))
        return True

    def stop(self):
        self.stopped += 1


class EchoMode:
    def __init__(self, name):
        self.name, self.seen = name, []

    def handle(self, text, lang):
        self.seen.append((text, lang))
        return Response(display=f"{self.name}:{text}", speak=f"{self.name} says", speak_lang=lang)


class FakeCoding(EchoMode):
    def __init__(self, cmd="ls", needs_key=False):
        super().__init__("coding")
        self.cmd, self.needs_key, self.executed = cmd, needs_key, []

    def handle(self, text, lang):
        return Response(display=self.cmd, speak="ready", speak_lang=lang, pending_command=self.cmd,
                        needs_key=self.needs_key)

    def execute(self, cmd):
        self.executed.append(cmd)
        return 0, "out"


def make(results, coding=None, seconds=1.0, start_mode="translate"):
    events = []
    handlers = {m: EchoMode(m) for m in ("translate", "fieldtech", "emergency")}
    handlers["coding"] = coding or FakeCoding()
    beeps = []
    ctl = Controller({"start_mode": start_mode}, FakeRecorder(seconds), FakeSTT(results), FakeTTS(), handlers,
                     lambda e, p: events.append((e, p)), beep=beeps.append, sync=True)
    return ctl, events, handlers, beeps


def ev(events, kind):
    return [p for e, p in events if e == kind]


def test_toggle_flow_translate():
    ctl, events, h, beeps = make([("hello", "en")])
    ctl.command("toggle")
    assert ctl.state == "listening" and "listening" in ev(events, "state")
    ctl.command("toggle")
    assert beeps == ["start", "stop"]
    assert h["translate"].seen == [("hello", "en")]
    assert ev(events, "answer")[-1] == "translate:hello"
    assert ctl.tts.said == [("translate says", "en")] and ctl.state == "idle"


def test_mode_keys_and_language_follow_speaker():
    ctl, events, h, _ = make([("hola", "es")])
    assert ctl.command("mode", "2").startswith("ok") and ctl.mode == "fieldtech"
    assert ctl.command("mode", "9") == "error unknown mode"
    ctl.toggle(); ctl.toggle()
    assert h["fieldtech"].seen == [("hola", "es")] and ctl.tts.said[-1][1] == "es"


def test_emergency_button_switches_and_listens():
    ctl, events, h, beeps = make([("bleeding", "en")])
    ctl.emergency()
    assert ctl.mode == "emergency" and ctl.state == "listening" and beeps == ["start"]
    ctl.toggle()
    assert h["emergency"].seen == [("bleeding", "en")]


def test_voice_mode_switch():
    ctl, events, h, _ = make([("modo emergencia", "es")])
    ctl.toggle(); ctl.toggle()
    assert ctl.mode == "emergency" and "EMERGENCIA" in ctl.tts.said[-1][0]
    assert h["translate"].seen == []


def test_coding_requires_confirmation_voice():
    coding = FakeCoding("ls -la")
    ctl, events, h, _ = make([("list files", "en"), ("run it", "en")], coding=coding, start_mode="coding")
    ctl.toggle(); ctl.toggle()
    assert ctl.pending == ("ls -la", False) and coding.executed == []
    ctl.toggle(); ctl.toggle()
    assert coding.executed == ["ls -la"] and ctl.pending is None
    assert "ls -la" in ev(events, "answer")[-1]


def test_risky_command_needs_enter_key():
    coding = FakeCoding("rm -rf ~/x", needs_key=True)
    ctl, events, h, _ = make([("delete x", "en"), ("run it", "en")], coding=coding, start_mode="coding")
    ctl.toggle(); ctl.toggle()
    ctl.toggle(); ctl.toggle()            # voice "run it" refused
    assert coding.executed == [] and ctl.pending is not None
    ctl.command("confirm")                # Enter key / socket confirm
    assert coding.executed == ["rm -rf ~/x"]


def test_cancel_clears_pending_and_stops_speech():
    coding = FakeCoding("ls")
    ctl, events, h, _ = make([("list", "en")], coding=coding, start_mode="coding")
    ctl.toggle(); ctl.toggle()
    ctl.command("cancel")
    assert ctl.pending is None and ctl.tts.stopped >= 1
    ctl.command("confirm")
    assert coding.executed == []


def test_cancel_while_listening_discards():
    ctl, events, h, _ = make([("x", "en")])
    ctl.toggle()
    ctl.cancel()
    assert ctl.state == "idle" and h["translate"].seen == []


def test_too_short_recording():
    ctl, events, h, _ = make([("x", "en")], seconds=0.1)
    ctl.toggle(); ctl.toggle()
    assert h["translate"].seen == [] and "didn't catch" in ev(events, "answer")[-1]


def test_handler_exception_does_not_crash():
    ctl, events, h, _ = make([("x", "en")])

    class Boom:
        def handle(self, t, l):
            raise ValueError("bad")
    ctl.handlers["translate"] = Boom()
    ctl.toggle(); ctl.toggle()
    assert ev(events, "error") == ["bad"] and ctl.state == "idle"


def test_status_and_ping():
    ctl, *_ = make([])
    assert ctl.command("ping") == "pong"
    assert "mode=translate" in ctl.command("status")


def test_blank_typed_input_gets_a_hint_not_silence():
    ctl, events, *_ = make([])
    ctl.submit_text("   ")
    statuses = ev(events, "status")
    assert statuses and "Ctrl+T" in statuses[-1]
    assert not ev(events, "answer") and not ev(events, "transcript")
    assert ctl.state == "idle"


def test_hint_is_bilingual_when_speaking_spanish():
    ctl, events, *_ = make([])
    ctl.lang = "es"
    ctl.type_hint()
    assert "Ctrl+T" in ev(events, "status")[-1] and "Escriba" in ev(events, "status")[-1]


def test_fieldtech_sentences_are_spoken_as_they_arrive():
    from ironclad_voice.modes import Response

    class Streaming:
        streams = True

        def handle(self, text, lang, events=None):
            events("status", "Searching the books...")
            events("part", "One.\n\n[1] a.pdf", "One.", lang)
            events("part", "One. Two.\n\n[1] a.pdf", "Two.", lang)
            return Response(display="One. Two.\n\n[1] a.pdf", speak="Source: a.pdf", speak_lang=lang)

    ctl, events, h, _ = make([], start_mode="fieldtech")
    h["fieldtech"] = Streaming()
    ctl.submit_text("why", "en")
    assert ctl.tts.said == [("One.", "en"), ("Two.", "en"), ("Source: a.pdf", "en")]
    assert "Searching the books..." in ev(events, "status")
    assert ev(events, "answer") == ["One.\n\n[1] a.pdf", "One. Two.\n\n[1] a.pdf", "One. Two.\n\n[1] a.pdf"]
    assert ctl.state == "idle"
