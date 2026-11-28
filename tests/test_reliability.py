import time
import pytest

from ironclad_voice.circuit import CircuitBreaker, CircuitOpenError
from ironclad_voice.controller import Controller
from ironclad_voice.library import Passage
from ironclad_voice.modes import CodingMode, FieldTechMode, Response
from ironclad_voice.ollama import OllamaCircuitOpen, OllamaClient, OllamaError


# ------------------------------------------------------------------ CircuitBreaker unit tests
def test_circuit_breaker_transitions():
    cb = CircuitBreaker("test-daemon", failure_threshold=2, recovery_s=0.1, call_timeout_s=1.0)
    assert cb.state == "CLOSED"
    assert cb.can_attempt() is True

    # 1st failure: still CLOSED (threshold is 2)
    cb.record_failure()
    assert cb.state == "CLOSED"
    assert cb.can_attempt() is True

    # 2nd failure: trips to OPEN
    cb.record_failure()
    assert cb.state == "OPEN"
    assert cb.can_attempt() is False

    # Wait for recovery timeout
    time.sleep(0.12)
    assert cb.can_attempt() is True
    assert cb.state == "HALF_OPEN"

    # Successful probe resets to CLOSED
    cb.record_success()
    assert cb.state == "CLOSED"
    assert cb.failures == 0


def test_circuit_breaker_half_open_failure_trips_again():
    cb = CircuitBreaker("test-daemon", failure_threshold=1, recovery_s=0.05)
    cb.record_failure()
    assert cb.state == "OPEN"
    time.sleep(0.06)
    assert cb.can_attempt() is True
    assert cb.state == "HALF_OPEN"
    cb.record_failure()
    assert cb.state == "OPEN"
    assert cb.can_attempt() is False


# ------------------------------------------------------------------ Ollama & Kiwix circuit tests
class FailingOpener:
    def open(self, req, timeout=None):
        raise OSError("Connection refused")


def test_ollama_client_circuit_breaker_trips():
    client = OllamaClient(opener=FailingOpener(), timeout=0.1)
    # First call fails and trips breaker
    with pytest.raises(OllamaError):
        client.generate("m", "p")
    assert client.circuit.state == "OPEN"

    # Second call fast-fails immediately with OllamaCircuitOpen
    t0 = time.monotonic()
    with pytest.raises(OllamaCircuitOpen):
        client.generate("m", "p")
    assert time.monotonic() - t0 < 0.05


def test_fieldtech_falls_back_instantly_when_circuit_open():
    class DummyTranslator:
        def translate(self, text, src, dst):
            return text

    p = Passage("guide.pdf", "Replace the fuse when blown. Rated 15A.")
    client = OllamaClient(opener=FailingOpener(), timeout=0.1)

    class DummyIndex:
        def search(self, q, k=3):
            return [p]

    mode = FieldTechMode(DummyIndex(), None, client, DummyTranslator(), {"fieldtech_model": "qwen2.5:1.5b"})

    # First call fails Ollama, falls back to direct excerpt and trips circuit
    resp1 = mode.handle("replace fuse", "en")
    assert "guide.pdf" in resp1.display
    assert client.circuit.state == "OPEN"

    # Second call fast-fails Ollama via circuit breaker in <10ms and still returns excerpt
    t0 = time.monotonic()
    resp2 = mode.handle("replace fuse", "en")
    assert time.monotonic() - t0 < 0.05
    assert "guide.pdf" in resp2.display


def test_kiwix_circuit_breaker_trips_and_fast_fails():
    kiwix = pytest.importorskip("ironclad_voice.kiwix")  # optional module, not in the public release
    k = kiwix.Kiwix(base="http://127.0.0.1:8080", timeout=0.1)
    k.opener = FailingOpener()

    assert k.up() is False
    assert k.circuit.state == "OPEN"

    t0 = time.monotonic()
    assert k.up() is False
    assert time.monotonic() - t0 < 0.05


# ------------------------------------------------------------------ State Machine Watchdog tests
class FakeTTS:
    def __init__(self):
        self.stopped = 0
        self.said = []

    def say(self, text, lang):
        self.said.append((text, lang))

    def stop(self):
        self.stopped += 1


class FakeRecorder:
    def start(self, path): pass
    def stop(self, discard=False): return None


def test_controller_watchdog_resets_hung_working_state():
    events = []
    tts = FakeTTS()
    ctl = Controller({"watchdog_timeout_s": 0.1}, FakeRecorder(), None, tts, {},
                     lambda e, p: events.append((e, p)), sync=True)

    ctl.state = "working"
    ctl._last_activity = time.monotonic() - 0.2

    # Watchdog check should detect stuck state, stop TTS, and return to idle
    recovered = ctl.check_watchdog()
    assert recovered is True
    assert ctl.state == "idle"
    assert tts.stopped == 1
    assert any("watchdog: recovered from stuck state 'working'" in p for e, p in events if e == "error")


def test_controller_watchdog_resets_hung_speaking_state():
    events = []
    tts = FakeTTS()
    ctl = Controller({"watchdog_timeout_s": 0.1}, FakeRecorder(), None, tts, {},
                     lambda e, p: events.append((e, p)), sync=True)

    ctl.state = "speaking"
    ctl._last_activity = time.monotonic() - 0.2

    recovered = ctl.check_watchdog()
    assert recovered is True
    assert ctl.state == "idle"
    assert tts.stopped == 1


def test_controller_watchdog_honors_command_extension():
    ctl = Controller({"watchdog_timeout_s": 0.1}, FakeRecorder(), None, FakeTTS(), {},
                     lambda *a: None, sync=True)

    ctl.state = "working"
    ctl._last_activity = time.monotonic() - 0.2
    # Extend watchdog deadline (e.g. while running a confirmed command)
    ctl._watchdog_extended_until = time.monotonic() + 10.0

    assert ctl.check_watchdog() is False
    assert ctl.state == "working"


# ------------------------------------------------------------------ Mic Fallback & Adaptive VAD
def test_recorder_falls_back_when_device_dead():
    import subprocess
    from ironclad_voice.audio import Recorder

    spawned = []

    class MockProc:
        def __init__(self, cmd, exit_code):
            self.cmd = cmd
            self.exit_code = exit_code

        def poll(self):
            return self.exit_code

        def send_signal(self, sig): pass
        def wait(self, timeout=None): return self.exit_code

    def popen(cmd, **kw):
        dev = cmd[cmd.index("-D") + 1]
        # Simulate bluetooth device failing immediately (exit 1), default succeeding (None)
        exit_code = 1 if dev == "bluez_headset" else None
        p = MockProc(cmd, exit_code)
        spawned.append(p)
        return p

    rec = Recorder(device="bluez_headset", fallback_device="default", popen=popen)
    rec.start("/tmp/test.wav")

    assert len(spawned) == 2
    assert spawned[0].cmd[spawned[0].cmd.index("-D") + 1] == "bluez_headset"
    assert spawned[1].cmd[spawned[1].cmd.index("-D") + 1] == "default"
    assert rec.active_device == "default"


def test_micstream_self_heals_on_stream_disconnect():
    import io
    from ironclad_voice.audio import MicStream

    spawned = []

    class MockStreamProc:
        def __init__(self, cmd, stream_data, exit_code):
            self.cmd = cmd
            self.stdout = io.BytesIO(stream_data)
            self.exit_code = exit_code

        def poll(self):
            # Once stream is exhausted, report the exit code
            return self.exit_code if self.stdout.tell() >= len(self.stdout.getvalue()) else None

        def terminate(self): pass
        def wait(self, timeout=None): return self.exit_code

    def popen(cmd, **kw):
        dev = cmd[cmd.index("-D") + 1]
        if dev == "bluez_headset":
            p = MockStreamProc(cmd, b"\1\0" * 4, exit_code=1)  # dies after 8 bytes
        else:
            p = MockStreamProc(cmd, b"\2\0" * 20, exit_code=0) # fallback device healthy
        spawned.append(p)
        return p

    stream = MicStream(device="bluez_headset", fallback_device="default", popen=popen)
    stream.start()

    # Read the 8 bytes from initial device
    chunk1 = stream.read(8)
    assert chunk1 == b"\1\0" * 4

    # Next read encounters EOF + dead proc, triggers self-healing to fallback device
    chunk2 = stream.read(8)
    assert stream.active_device == "default"
    assert chunk2 == b"\2\0" * 4
    assert len(spawned) == 2


def test_adaptive_vad_scales_ratio_under_fan_noise():
    from ironclad_voice.vad import Endpointer

    ep = Endpointer()
    # Quiet floor: 50 RMS
    ep.floor = 50.0
    start_quiet, _ = ep.thresholds()
    assert start_quiet == 250.0  # capped at min_rms

    # Elevated chassis fan floor: 450 RMS
    ep.floor = 450.0
    start_fan, end_fan = ep.thresholds()
    # Fixed 3.0x would be 1350; adaptive ratio scales down so normal speech (e.g. 900-1000 RMS) triggers
    assert start_fan < 1000.0
    assert start_fan > 450.0
    assert end_fan < start_fan

