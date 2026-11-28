"""Piper: a prepared first sentence is played first, then the rest; nothing reaches a real speaker."""
import os

from ironclad_voice.tts import PiperTTS


class Chunk:
    def __init__(self, b):
        self.audio_int16_bytes = b


class Voice:
    class config:
        sample_rate = 22050

    def __init__(self):
        self.calls = 0

    def synthesize(self, text):
        self.calls += 1
        for i, part in enumerate(text.split(". ")):
            yield Chunk(f"<{i}:{part}>".encode())


class Pipe:
    def __init__(self):
        self.data = b""

    def write(self, b):
        self.data += b

    def flush(self):
        pass

    def close(self):
        pass


class Aplay:
    def __init__(self, *a, **k):
        self.stdin, self.returncode = Pipe(), 0

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return 0


def make(cfg, tmp_path):
    for p in [cfg["piper_bin"], cfg["piper_voices"]["en"]]:
        open(p, "w").write("x")
    os.chmod(cfg["piper_bin"], 0o755)
    played = []

    def popen(cmd, **kw):
        a = Aplay()
        played.append(a)
        return a
    t = PiperTTS(cfg, popen=popen)
    v = Voice()
    t._get_voice = lambda lang: v
    return t, v, played


def test_prepared_first_sentence_then_rest(cfg, tmp_path):
    t, v, played = make(cfg, tmp_path)
    prep = t.prepare("One. Two. Three", "en")
    assert prep["first"].audio_int16_bytes == b"<0:One>" and v.calls == 1
    assert t.say("One. Two. Three", "en", prepared=prep)
    assert played[-1].stdin.data == b"<0:One><1:Two><2:Three>" and v.calls == 1


def test_prepared_for_other_text_is_ignored(cfg, tmp_path):
    t, v, played = make(cfg, tmp_path)
    prep = t.prepare("Old", "en")
    assert t.say("New. Text", "en", prepared=prep)
    assert played[-1].stdin.data == b"<0:New><1:Text>" and v.calls == 2


def test_prepare_nothing_for_empty_or_missing_voice(cfg, tmp_path):
    t, v, played = make(cfg, tmp_path)
    assert t.prepare("", "en") is None and t.prepare("Hola", "es") is None and played == []
