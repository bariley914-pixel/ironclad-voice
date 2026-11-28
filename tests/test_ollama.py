import io
import json

import pytest

from ironclad_voice.ollama import OllamaClient, OllamaError


class FakeOpener:
    def __init__(self, reply):
        self.reply, self.requests = reply, []

    def open(self, req, timeout=None):
        self.requests.append((req.full_url, json.loads(req.data)))
        if isinstance(self.reply, Exception):
            raise self.reply
        return io.BytesIO(json.dumps(self.reply).encode())


def test_rejects_non_loopback():
    for url in ["http://192.168.1.5:11434", "http://example.com", "http://0.0.0.0:11434"]:
        with pytest.raises(ValueError):
            OllamaClient(url)
    OllamaClient("http://localhost:11434")


def test_generate_and_embed():
    op = FakeOpener({"response": " df -h ", "embeddings": [[0.1, 0.2]]})
    c = OllamaClient(opener=op)
    assert c.generate("qwen2.5-coder:3b", "disk space", num_ctx=2048) == "df -h"
    url, body = op.requests[0]
    assert url == "http://127.0.0.1:11434/api/generate" and body["options"]["num_ctx"] == 2048
    assert body["stream"] is False
    assert c.embed("nomic-embed-text", ["x"]) == [[0.1, 0.2]]


def test_errors_wrapped():
    c = OllamaClient(opener=FakeOpener(OSError("refused")))
    with pytest.raises(OllamaError):
        c.generate("m", "p")
    c.unload("m")  # never raises


def test_unload_all_uses_keep_alive_zero_on_loopback():
    class PsOpener(FakeOpener):
        def open(self, req, timeout=None):
            body = json.loads(req.data) if req.data else None
            self.requests.append((req.full_url, body))
            if req.full_url.endswith("/api/ps"):
                return io.BytesIO(json.dumps({"models": [{"name": "qwen2.5:1.5b"}, {"model": "nomic-embed-text"}]}).encode())
            return io.BytesIO(b"{}")
    op = PsOpener({})
    assert OllamaClient(opener=op).unload_all() == ["qwen2.5:1.5b", "nomic-embed-text"]
    assert op.requests[0] == ("http://127.0.0.1:11434/api/ps", None)
    assert op.requests[1] == ("http://127.0.0.1:11434/api/generate", {"model": "qwen2.5:1.5b", "keep_alive": 0})
    assert op.requests[2][1] == {"model": "nomic-embed-text", "keep_alive": 0}
    with pytest.raises(OllamaError):
        OllamaClient(opener=FakeOpener(OSError("down"))).unload_all()


def test_keep_alive_default_and_resident_override():
    op = FakeOpener({"response": "ok", "embeddings": [[0.1]]})
    c = OllamaClient(opener=op)                       # old 8 GB behaviour
    c.generate("m", "x")
    c.embed("e", ["x"])
    assert op.requests[0][1]["keep_alive"] == "30m" and op.requests[1][1]["keep_alive"] == "5m"
    op2 = FakeOpener({"response": "ok", "embeddings": [[0.1]]})
    r = OllamaClient(opener=op2, keep_alive=-1)       # 32 GB profile: never expire
    r.generate("m", "x")
    r.embed("e", ["x"])
    r.generate("m", "x", keep_alive="1m")             # explicit per-call value still wins
    assert [q[1]["keep_alive"] for q in op2.requests] == [-1, -1, "1m"]


def test_config_defaults_are_32gb_profile():
    from ironclad_voice.config import DEFAULTS
    assert DEFAULTS["ollama_keep_alive"] == -1 and DEFAULTS["whisper_resident"] is True
    assert DEFAULTS["preload_models"] is True and DEFAULTS["translate_unload_llm"] is False


def test_num_thread_only_sent_when_set():
    op = FakeOpener({"response": "ok"})
    OllamaClient(opener=op).generate("m", "x")
    OllamaClient(opener=op, num_thread=4).generate("m", "x")
    assert "num_thread" not in op.requests[0][1]["options"] and op.requests[1][1]["options"]["num_thread"] == 4
