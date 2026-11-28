"""Microphone recording (arecord) and playback (aplay). No network, no daemons."""
import math
import os
import signal
import struct
import subprocess
import wave


class Recorder:
    """Records 16 kHz mono WAV, which is what whisper.cpp wants."""

    def __init__(self, device="default", max_seconds=60, popen=subprocess.Popen, fallback_device="default"):
        self.device = device
        self.fallback_device = fallback_device
        self.active_device = device
        self.max_seconds = int(max_seconds)
        self.popen = popen
        self.proc = None
        self.path = None

    @property
    def recording(self):
        return self.proc is not None and self.proc.poll() is None

    def _spawn(self, dev, path):
        cmd = ["arecord", "-q", "-D", dev, "-f", "S16_LE", "-r", "16000",
               "-c", "1", "-t", "wav", "-d", str(self.max_seconds), path]
        return self.popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)

    def start(self, path):
        self.stop(discard=True)
        self.path = path
        self.active_device = self.device
        self.proc = self._spawn(self.active_device, path)
        if self.proc.poll() is not None and self.proc.poll() != 0 and self.active_device != self.fallback_device:
            self.active_device = self.fallback_device
            self.proc = self._spawn(self.active_device, path)
        return self.proc

    def stop(self, discard=False):
        """Stop recording; returns the WAV path (or None if discarded/nothing)."""
        proc, path = self.proc, self.path
        self.proc = None
        if proc is None:
            return None
        if proc.poll() is None:
            try:
                proc.send_signal(signal.SIGINT)  # arecord finalises the WAV header on SIGINT
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
        if discard:
            if path and os.path.exists(path):
                os.unlink(path)
            return None
        return path


class MicStream:
    """Continuous raw 16 kHz mono capture from arecord's stdout, for the hands-free translator.
    start() opens the mic, read(n) blocks for up to n bytes (b"" when stopped), stop() closes it.
    Self-healing: if the active capture device disconnects or dies with error,
    it automatically falls back to fallback_device without raising stream errors."""

    def __init__(self, device="default", rate=16000, popen=subprocess.Popen, fallback_device="default"):
        self.device = device
        self.fallback_device = fallback_device
        self.active_device = device
        self.rate = rate
        self.popen = popen
        self.proc = None

    def _spawn(self, dev):
        cmd = ["arecord", "-q", "-D", dev, "-f", "S16_LE", "-r", str(self.rate), "-c", "1", "-t", "raw"]
        return self.popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def start(self):
        self.stop()
        self.active_device = self.device
        self.proc = self._spawn(self.active_device)
        if self.proc.poll() is not None and self.proc.poll() != 0 and self.active_device != self.fallback_device:
            self.active_device = self.fallback_device
            self.proc = self._spawn(self.active_device)
        return self.proc

    def read(self, n):
        p = self.proc
        if p is None or p.stdout is None:
            return b""
        try:
            chunk = p.stdout.read(n) or b""
            if chunk:
                return chunk
            # If stdout gave EOF and arecord died with error, self-heal to fallback device
            if p.poll() is not None and p.poll() != 0:
                self._self_heal()
                if self.proc and self.proc.stdout:
                    return self.proc.stdout.read(n) or b""
            return b""
        except (OSError, ValueError):
            self._self_heal()
            return b""

    def _self_heal(self):
        self.stop()
        target = self.fallback_device if self.active_device != self.fallback_device else "default"
        self.active_device = target
        self.proc = self._spawn(self.active_device)

    def stop(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=2)
                except Exception:
                    p.kill()
        except OSError:
            pass
        try:
            if p.stdout is not None:
                p.stdout.close()
        except OSError:
            pass


def make_beep(path, freq=880, ms=150, rate=16000, volume=0.4):
    n = int(rate * ms / 1000)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(n):
            env = min(1.0, i / 200, (n - i) / 200)  # avoid clicks
            frames += struct.pack("<h", int(32767 * volume * env * math.sin(2 * math.pi * freq * i / rate)))
        w.writeframes(bytes(frames))
    return path


def wav_seconds(path):
    try:
        with wave.open(path, "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except (OSError, wave.Error, EOFError):
        return 0.0


class Player:
    def __init__(self, popen=subprocess.Popen):
        self.popen = popen
        self.proc = None

    def play(self, path, wait=True):
        self.stop()
        self.proc = self.popen(["aplay", "-q", path], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if wait:
            self.proc.wait()
        return self.proc

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None
