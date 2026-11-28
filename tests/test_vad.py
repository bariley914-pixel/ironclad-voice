import math
import random
import struct

from ironclad_voice.vad import Endpointer, frame_rms, write_pcm_wav

RATE = 16000


def silence(secs, level=0, seed=1):
    rnd = random.Random(seed)
    n = int(RATE * secs)
    return struct.pack(f"<{n}h", *[int(rnd.gauss(0, level)) if level else 0 for _ in range(n)])


def tone(secs, amp=6000, freq=220):
    n = int(RATE * secs)
    return struct.pack(f"<{n}h", *[int(amp * math.sin(2 * math.pi * freq * i / RATE)) for i in range(n)])


def noise_burst(secs, amp=5000, seed=2):
    rnd = random.Random(seed)
    n = int(RATE * secs)
    return struct.pack(f"<{n}h", *[max(-32768, min(32767, int(rnd.gauss(0, amp)))) for _ in range(n)])


def run(ep, pcm, chunk=3200, pauses=False):
    out = []
    for i in range(0, len(pcm), chunk):
        out.extend(ep.feed(pcm[i:i + chunk]))
    return out if pauses else [e for e in out if e[0] != "pause"]


def kinds(evs):
    return [e[0] for e in evs]


def test_rms():
    assert frame_rms(b"") == 0.0
    assert frame_rms(silence(0.03)) == 0.0
    assert 4000 < frame_rms(tone(0.1, amp=6000)) < 4500   # 6000/sqrt(2)


def test_silence_only_never_triggers():
    ep = Endpointer()
    assert run(ep, silence(3.0, level=60)) == []
    assert ep.calibrated and 40 < ep.floor < 80


def test_one_utterance_with_preroll_and_tail():
    ep = Endpointer()
    pcm = silence(0.6, 50) + silence(0.5, 50, seed=3) + tone(1.0) + silence(1.2, 50, seed=4)
    evs = run(ep, pcm)
    assert kinds(evs) == ["start", "utterance"]
    utt = evs[1][1]
    secs = len(utt) / 2 / RATE
    # 1.0 s speech + ~0.3 s pre-roll + ~0.2 s tail (frame rounding allowed)
    assert 1.35 < secs < 1.65, secs
    assert evs[1][2] == "end"
    # pre-roll starts with quiet audio, so the first syllable is not clipped
    assert frame_rms(utt[:960]) < 200


def test_short_gap_inside_speech_keeps_one_utterance():
    ep = Endpointer()
    pcm = silence(0.6, 40) + tone(0.7) + silence(0.4, 40) + noise_burst(0.6) + silence(1.0, 40)
    evs = run(ep, pcm)
    assert kinds(evs) == ["start", "utterance"]


def test_long_gap_splits_into_two_utterances():
    ep = Endpointer()
    pcm = silence(0.6, 40) + tone(0.7) + silence(1.2, 40) + noise_burst(0.8) + silence(1.0, 40)
    assert kinds(run(ep, pcm)) == ["start", "utterance", "start", "utterance"]


def test_click_too_short_is_dropped():
    ep = Endpointer()
    pcm = silence(0.6, 40) + noise_burst(0.12, amp=9000) + silence(1.2, 40)
    assert kinds(run(ep, pcm)) == ["start", "short"]


def test_single_spike_does_not_start():
    ep = Endpointer()
    pcm = silence(0.6, 40) + noise_burst(0.03, amp=9000) + silence(1.0, 40)
    assert run(ep, pcm) == []


def test_max_length_cuts():
    ep = Endpointer({"vad_max_utterance_s": 2.0})
    evs = run(ep, silence(0.6, 40) + tone(5.0) + silence(1.0, 40))
    assert evs[1][0] == "utterance" and evs[1][2] == "max"
    assert abs(len(evs[1][1]) / 2 / RATE - 2.0) < 0.1


def test_adaptive_floor_ignores_steady_noise():
    """A steady background (fan, generator) learned at the start is not speech; speech over it is."""
    ep = Endpointer()
    assert run(ep, noise_burst(2.0, amp=600, seed=5)) == []
    evs = run(ep, tone(0.8, amp=8000) + noise_burst(1.2, amp=600, seed=6))
    assert kinds(evs) == ["start", "utterance"]


def test_reset_keeps_floor_and_config_keys():
    ep = Endpointer({"vad_end_silence_s": 0.3, "unrelated": 1})
    run(ep, silence(0.6, 50))
    floor = ep.floor
    ep.reset(keep_floor=True)
    assert ep.floor == floor
    evs = run(ep, tone(0.6) + silence(0.5, 50))
    assert kinds(evs) == ["start", "utterance"]   # 0.3 s of quiet was enough
    ep.reset(keep_floor=False)
    assert ep.floor is None


def test_write_wav(tmp_path):
    import wave
    p = write_pcm_wav(tmp_path / "u.wav", tone(0.5))
    with wave.open(p) as w:
        assert w.getframerate() == RATE and w.getnframes() == 8000


def test_micstream_runs_arecord_raw_and_stops():
    import io
    from ironclad_voice.audio import MicStream
    made = []

    class P:
        def __init__(self, cmd, **kw):
            self.cmd, self.stdout, self.alive, self.terminated = cmd, io.BytesIO(b"\1\0" * 100), True, False
            made.append(self)

        def poll(self):
            return None if self.alive else 0

        def terminate(self):
            self.alive, self.terminated = False, True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.alive = False

    m = MicStream("default", popen=P)
    assert m.read(10) == b""
    m.start()
    assert made[0].cmd[-2:] == ["-t", "raw"] and "16000" in made[0].cmd
    assert m.read(10) == b"\1\0" * 5
    m.stop()
    assert made[0].terminated and m.read(10) == b""


def test_pause_copy_is_byte_identical_to_the_finished_utterance():
    ep = Endpointer()
    evs = run(ep, silence(0.6, 40) + tone(1.0) + silence(1.2, 40), pauses=True)
    assert kinds(evs) == ["start", "pause", "utterance"]
    assert evs[1][1] == evs[2][1]


def test_pause_then_more_speech_gives_one_longer_utterance():
    ep = Endpointer()
    evs = run(ep, silence(0.6, 40) + tone(0.8) + silence(0.55, 40) + tone(0.8) + silence(1.2, 40), pauses=True)
    assert kinds(evs) == ["start", "pause", "pause", "utterance"]
    assert evs[1][1] != evs[3][1] and len(evs[1][1]) < len(evs[3][1])
    assert evs[2][1] == evs[3][1]


def test_pause_off_or_misconfigured():
    for c in ({"vad_early_s": 0}, {"vad_early_s": 0.9}, {"vad_early_s": 0.1}):
        ep = Endpointer(c)
        assert ep.early_frames == 0
        assert "pause" not in kinds(run(ep, silence(0.6, 40) + tone(1.0) + silence(1.2, 40), pauses=True))


def test_no_pause_for_a_click():
    ep = Endpointer()
    evs = run(ep, silence(0.6, 40) + tone(0.12) + silence(1.2, 40), pauses=True)
    assert "pause" not in kinds(evs)
