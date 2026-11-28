import os
import struct
import sys
import wave

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ironclad_voice.config import DEFAULTS  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    c = dict(DEFAULTS)
    c.update({
        "data_dir": str(tmp_path / "data"),
        "whisper_bin": str(tmp_path / "whisper-cli"),
        "whisper_models": [str(tmp_path / "ggml-small.bin"), str(tmp_path / "ggml-base.bin")],
        "piper_bin": str(tmp_path / "piper"),
        "piper_voices": {"en": str(tmp_path / "en.onnx"), "es": str(tmp_path / "es.onnx")},
        "argos_dirs": [str(tmp_path / "argos")],
        "library_dir": str(tmp_path / "lib"),
        "index_path": str(tmp_path / "data" / "idx.sqlite"),
        "ask_cmd": str(tmp_path / "ask-cmd"),
        "ollama_url": "http://127.0.0.1:9",
        # Keep tests off the real ~/OfflineLibrary/catalog.json and any running kiwix-serve.
        "catalog_path": str(tmp_path / "lib" / "catalog.json"),
        "kiwix_url": "http://127.0.0.1:9",
    })
    (tmp_path / "lib").mkdir()
    return c


def write_wav(path, seconds=1.0, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack("<h", 0) * int(rate * seconds))
    return str(path)


class FakeProc:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def communicate(self, data=None, timeout=None):
        return self.stdout, self.stderr

    def terminate(self):
        pass

    def kill(self):
        pass

    def send_signal(self, s):
        pass
