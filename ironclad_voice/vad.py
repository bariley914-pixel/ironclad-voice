"""Energy-based speech endpointing for the hands-free translator. No extra dependencies.

Feed 16 kHz mono signed 16-bit little-endian PCM in chunks of any size. The endpointer learns
the room's noise floor from the first ~0.5 s, then reports when speech starts and hands back each
finished utterance, including ~0.3 s of audio from just before the start so the first syllable
is not lost. It is a loudness check, not a speech detector: a loud enough noise that lasts long
enough (a hammer, an engine revving) can count as speech."""
import array
import collections
import math
import sys
import wave

RATE = 16000

# Config keys (all can be set in ~/.config/ironclad-voice/config.json).
VAD_DEFAULTS = {
    "vad_frame_ms": 30,           # analysis frame
    "vad_calibrate_s": 0.5,       # learn the noise floor from this much audio first
    "vad_start_ratio": 3.0,       # a frame this many times louder than the floor is "loud"
    "vad_end_ratio": 2.0,         # while talking, frames above this still count as speech
    "vad_min_rms": 250,           # never call anything quieter than this speech (int16 units)
    "vad_start_frames": 3,        # this many loud frames in a row start an utterance (~90 ms)
    "vad_end_silence_s": 0.8,     # this much quiet ends the utterance
    "vad_min_utterance_s": 0.3,   # less voiced audio than this is dropped as a click/bump
    "vad_max_utterance_s": 20.0,  # cut and hand over anything longer
    "vad_preroll_s": 0.3,         # audio kept from before the start
    "vad_early_s": 0.3,           # after this much quiet, hand over a "pause" copy so work can
                                  # start early; 0 turns it off (see Endpointer docstring)
}


def frame_rms(pcm):
    """Root-mean-square level of 16-bit PCM bytes (0..32768)."""
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if sys.byteorder != "little":
        a.byteswap()
    if not a:
        return 0.0
    return math.sqrt(sum(x * x for x in a) / len(a))


def write_pcm_wav(path, pcm, rate=RATE):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return str(path)


class Endpointer:
    """feed(pcm) returns a list of events:
       ("start", None, None)            speech began
       ("short", None, None)            it was too short to be speech (dropped)
       ("utterance", pcm_bytes, why)    a finished utterance; why is "end" (silence) or "max" (too long)
       ("pause", pcm_bytes, None)       vad_early_s of quiet inside an utterance: the bytes are exactly
                                        what "utterance" will hand over if the quiet lasts to
                                        vad_end_silence_s, so the caller can start transcribing early
                                        and keep the result only if the utterance bytes match.
    """

    def __init__(self, cfg=None, rate=RATE):
        c = dict(VAD_DEFAULTS)
        c.update({k: v for k, v in (cfg or {}).items() if k in VAD_DEFAULTS})
        self.rate = rate
        self.frame_s = float(c["vad_frame_ms"]) / 1000.0
        self.frame_bytes = int(rate * self.frame_s) * 2
        fr = lambda secs: max(1, int(round(float(secs) / self.frame_s)))  # noqa: E731
        self.calib_frames = fr(c["vad_calibrate_s"])
        self.start_ratio = float(c["vad_start_ratio"])
        self.end_ratio = float(c["vad_end_ratio"])
        self.min_rms = float(c["vad_min_rms"])
        self.start_frames = max(1, int(c["vad_start_frames"]))
        self.end_frames = fr(c["vad_end_silence_s"])
        self.min_frames = fr(c["vad_min_utterance_s"])
        self.max_frames = fr(c["vad_max_utterance_s"])
        self.preroll_frames = int(round(float(c["vad_preroll_s"]) / self.frame_s))
        self.tail_frames = fr(0.2)          # quiet kept after the last word
        early = float(c.get("vad_early_s") or 0)
        self.early_frames = fr(early) if early > 0 else 0
        if self.early_frames and not (self.tail_frames <= self.early_frames < self.end_frames):
            self.early_frames = 0          # a pause copy must already end with the same tail
        self.floor = None
        self.reset(keep_floor=False)

    # ------------------------------------------------------------------
    def reset(self, keep_floor=True):
        """Forget any partial audio. With keep_floor the learned noise floor is kept
        (used when listening resumes after the translation was spoken)."""
        if not keep_floor:
            self.floor = None
        self._calib = []
        self._buf = b""
        self._pre = collections.deque(maxlen=self.preroll_frames + self.start_frames)
        self._speech = None
        self._loud_run = 0
        self._quiet_run = 0
        self._voiced = 0
        self.in_speech = False

    @property
    def calibrated(self):
        return self.floor is not None

    def thresholds(self):
        f = max(self.floor or 0.0, 1.0)
        # Adaptive ratio scaling: in quiet environments (f <= min_rms), full start_ratio (3.0x) is preserved.
        # Under loud chassis fan acoustic noise (e.g. 400-500 RMS), ratio gracefully scales down to ~1.8x
        # so human speech remains detectable without being swallowed by background fan noise.
        scale = 300.0 / (300.0 + max(0.0, f - self.min_rms))
        ratio = max(1.75, min(self.start_ratio, self.start_ratio * scale))
        start = max(self.min_rms, f * ratio)
        end = max(self.min_rms * 0.6, f * max(1.25, min(self.end_ratio, ratio * 0.7)))
        return start, min(start, end)

    def feed(self, pcm):
        events = []
        self._buf += pcm
        fb = self.frame_bytes
        while len(self._buf) >= fb:
            frame, self._buf = self._buf[:fb], self._buf[fb:]
            ev = self._frame(frame)
            if ev:
                events.append(ev)
        return events

    # ------------------------------------------------------------------
    def _frame(self, frame):
        rms = frame_rms(frame)
        if self.floor is None:
            self._calib.append(rms)
            if len(self._calib) >= self.calib_frames:
                s = sorted(self._calib)
                self.floor = s[len(s) // 2]      # median: one bang does not spoil the floor
                self._calib = []
            return None
        start_t, end_t = self.thresholds()
        if not self.in_speech:
            self._pre.append(frame)
            if rms >= start_t:
                self._loud_run += 1
                if self._loud_run >= self.start_frames:
                    self.in_speech = True
                    self._speech = list(self._pre)       # pre-roll + the loud frames
                    self._voiced = self._loud_run
                    self._quiet_run = 0
                    self._loud_run = 0
                    return ("start", None, None)
            else:
                self._loud_run = 0
                # Follow the background faster on noise changes so fan spin-up is tracked quickly.
                alpha = 0.06 if rms > self.floor else 0.2
                self.floor += alpha * (rms - self.floor)
            return None
        self._speech.append(frame)
        if rms >= end_t:
            self._quiet_run = 0
            self._voiced += 1
        else:
            self._quiet_run += 1
        if self._quiet_run >= self.end_frames:
            return self._finish("end")
        if len(self._speech) >= self.max_frames:
            return self._finish("max")
        if (self.early_frames and self._quiet_run == self.early_frames
                and self._voiced >= self.min_frames):
            q = self._quiet_run
            frames = self._speech[: len(self._speech) - q + min(q, self.tail_frames)]
            return ("pause", b"".join(frames), None)
        return None

    def _finish(self, why):
        frames, voiced, quiet = self._speech, self._voiced, self._quiet_run
        if why == "end":
            frames = frames[: len(frames) - quiet + min(quiet, self.tail_frames)]
        self.in_speech = False
        self._speech = None
        self._quiet_run = self._loud_run = self._voiced = 0
        self._pre.clear()
        if voiced < self.min_frames:
            return ("short", None, None)
        return ("utterance", b"".join(frames), why)
