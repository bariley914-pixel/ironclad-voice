"""Session whisper-server: loopback only, falls back to whisper-cli, stops with the session."""
import json
import os
import sys
import textwrap

from conftest import write_wav

from ironclad_voice.stt import WhisperSTT
from ironclad_voice.whisper_server import PORTS, WhisperServer, free_port, parse_server_json, word_score

FAKE_SERVER = textwrap.dedent('''\
    #!{py}
    import json, sys
    from http.server import BaseHTTPRequestHandler, HTTPServer
    a = sys.argv
    host, port = a[a.index("--host") + 1], int(a[a.index("--port") + 1])
    open({log!r}, "w").write(json.dumps(a))
    class H(BaseHTTPRequestHandler):
        def log_message(self, *x):
            pass
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            lang = "auto" if b'name="language"\\r\\n\\r\\nauto' in body else "forced"
            if lang == "auto":
                sys.stderr.write("whisper_full_with_state: auto-detected language: es (p = 0.912345)\\n")
                sys.stderr.flush()
            out = {{"language": "spanish", "text": " Hola", "segments": [{{"text": " Hola",
                   "words": [{{"word": " Hola", "probability": 0.8}}, {{"word": ".", "probability": 0.1}}]}}]}}
            data = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    HTTPServer((host, port), H).serve_forever()
''')


def make_fake_server(tmp_path):
    log = str(tmp_path / "argv.json")
    p = tmp_path / "whisper-server"
    p.write_text(FAKE_SERVER.format(py=sys.executable, log=log))
    os.chmod(p, 0o755)
    return str(p), log


def test_parse_and_score():
    res = {"language": "spanish", "segments": [{"text": " Me duele", "words": [
        {"word": " Me", "probability": 0.9}, {"word": " duele", "probability": 0.5}, {"word": ".", "probability": 0.1}]}]}
    assert parse_server_json(res) == ("Me duele", "es")
    assert parse_server_json({"language": "portuguese", "text": " x"}) == ("x", "pt")
    assert word_score(res) == 0.7
    assert word_score({"segments": [{"text": ""}]}) is None


def test_ports_never_kiwix():
    assert 8080 not in PORTS and min(PORTS) > 8080
    assert free_port() in PORTS


def test_real_process_loopback_lang_p_and_stop(tmp_path):
    bin_path, log = make_fake_server(tmp_path)
    srv = WhisperServer(bin_path, "model.bin", threads=3)
    assert srv.start() and srv.running
    argv = json.load(open(log))
    assert argv[argv.index("--host") + 1] == "127.0.0.1"
    assert argv[argv.index("-t") + 1] == "3" and "-nfa" in argv
    assert int(argv[argv.index("--port") + 1]) != 8080
    wav = write_wav(tmp_path / "a.wav", 1.0)
    text, lang, meta = srv.infer(wav, "auto", audio_ctx=192)
    assert (text, lang) == ("Hola", "es") and meta["lang_p"] == 0.912345 and meta["score"] == 0.8
    assert srv.infer(wav, "es")[2]["lang_p"] is None
    srv.stop()
    assert not srv.running


class FakeSrv:
    def __init__(self, results=None, ok=True, fail=False):
        self.results, self.ok, self.fail = list(results or []), ok, fail
        self.running, self.stopped, self.calls = False, 0, []

    def start(self):
        self.running = self.ok
        return self.ok

    def stop(self):
        self.running = False
        self.stopped += 1

    def infer(self, wav, lang, audio_ctx=0):
        self.calls.append(lang)
        if self.fail:
            raise RuntimeError("boom")
        return self.results.pop(0)


def stt_with(cfg, srv, run=None, resident=False):
    from test_stt import setup_bin
    setup_bin(cfg)
    sb = os.path.join(os.path.dirname(cfg["whisper_bin"]), "whisper-server")
    open(sb, "w").write("#!/bin/sh\n")
    os.chmod(sb, 0o755)
    cfg = dict(cfg, translate_whisper_server=True, whisper_resident=resident)
    stt = WhisperSTT(cfg, run=run) if run else WhisperSTT(cfg)
    stt.server_factory = lambda *a, **k: srv
    return stt


def test_turn_uses_session_server(cfg, tmp_path):
    srv = FakeSrv([("La bomba pierde aceite", "es", {"score": 0.9, "lang_p": 0.97})])
    stt = stt_with(cfg, srv, run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("cli used")))
    assert stt.start_session()
    wav = write_wav(tmp_path / "a.wav", 2.5)
    assert stt.transcribe_turn(wav, prev_lang="en")[:2] == ("La bomba pierde aceite", "es")
    assert srv.calls == ["auto"]
    stt.end_session()
    assert srv.stopped == 1 and stt.server is None


def test_server_failure_falls_back_to_cli(cfg, tmp_path):
    from test_stt import make_full_runner
    calls = []
    srv = FakeSrv(fail=True)
    stt = stt_with(cfg, srv, run=make_full_runner([("es", [(" Hola amigo", 0.9)], 0.99)], calls))
    assert stt.start_session()
    wav = write_wav(tmp_path / "a.wav", 2.5)
    assert stt.transcribe_turn(wav)[:2] == ("Hola amigo", "es")
    assert len(calls) == 1 and srv.stopped == 1 and stt.server is None


def test_server_off_or_missing_uses_cli(cfg):
    stt = WhisperSTT(cfg)          # translate_whisper_server off in this cfg, no binaries
    assert stt.start_session() is False and stt.server is None
    stt.end_session()


def test_session_ended_while_starting_does_not_leak(cfg):
    srv = FakeSrv()
    stt = stt_with(cfg, srv)
    orig = srv.start

    def slow_start():
        stt.end_session()          # Ctrl+Space pressed again while the server was loading
        return orig()
    srv.start = slow_start
    assert stt.start_session() is False
    assert stt.server is None and srv.stopped >= 1


def test_session_threads_default_three_push_to_talk_keeps_its_own(cfg):
    from ironclad_voice.config import DEFAULTS
    assert DEFAULTS["translate_whisper_threads"] == 3 and DEFAULTS["translate_whisper_server"] is True
    seen = {}
    srv = FakeSrv()
    stt = stt_with(dict(cfg, whisper_threads=2, translate_whisper_threads=3), srv)
    stt.server_factory = lambda b, m, threads: (seen.update(threads=threads), srv)[1]
    assert stt.start_session() and seen["threads"] == 3 and stt.threads == 2
    stt.end_session()


def test_resident_server_survives_sessions_and_serves_push_to_talk(cfg, tmp_path):
    srv = FakeSrv([("Hola", "es", {"score": 0.9, "lang_p": 0.99}),
                   ("Where does it hurt", "en", {"score": 0.9, "lang_p": 0.99})])
    stt = stt_with(cfg, srv, run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("cli used")),
                   resident=True)
    assert stt.warm() and stt.server is srv
    assert stt.start_session()                 # reuses the resident server
    stt.end_session()
    assert stt.server is srv and srv.stopped == 0
    wav = write_wav(tmp_path / "a.wav", 2.0)
    assert stt.transcribe(wav) == ("Hola", "es")          # push-to-talk, no whisper-cli
    assert stt.transcribe(wav) == ("Where does it hurt", "en")
    stt.close()
    assert stt.server is None and srv.stopped == 1


def test_resident_server_failure_falls_back_and_schedules_restart(cfg, tmp_path):
    from test_stt import make_full_runner
    calls = []
    srv = FakeSrv(fail=True)
    stt = stt_with(cfg, srv, run=make_full_runner([("es", [(" Hola amigo", 0.9)], 0.99)], calls),
                   resident=True)
    restarts = []
    stt.warm = lambda: restarts.append(1)
    stt.server = srv
    srv.running = True
    wav = write_wav(tmp_path / "a.wav", 2.5)
    assert stt.transcribe_turn(wav)[:2] == ("Hola amigo", "es")
    assert len(calls) == 1 and stt.server is None
    import time as _t
    _t.sleep(0.05)
    assert restarts == [1]
    stt._maybe_restart()                       # throttled: no second restart within 30 s
    _t.sleep(0.05)
    assert restarts == [1]


def test_resident_off_by_flag_keeps_old_session_lifecycle(cfg):
    srv = FakeSrv()
    stt = stt_with(cfg, srv, resident=False)
    assert stt.warm() is False and stt.server is None
