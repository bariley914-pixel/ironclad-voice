"""Text to speech with Piper (English + Spanish voices), streamed raw to aplay."""
import json
import os
import subprocess
import threading

from .config import expand


def _voice_rate(model_path):
    try:
        meta = json.loads(open(model_path + ".json", encoding="utf-8").read())
        return int(meta.get("audio", {}).get("sample_rate") or meta.get("sample_rate") or 22050)
    except (OSError, ValueError, TypeError):
        return 22050


def _flatten(parts):
    """[chunk, iterable-of-chunks, ...] -> chunks, in order."""
    for p in parts:
        if hasattr(p, "audio_int16_bytes"):
            yield p
        else:
            yield from p


class PiperTTS:
    def __init__(self, cfg, popen=subprocess.Popen):
        self.bin = expand(cfg["piper_bin"])
        self.voices = {k: expand(v) for k, v in cfg["piper_voices"].items()}
        self.popen = popen
        self._procs = []
        self._lock = threading.Lock()
        self._voice_lock = threading.Lock()
        self._loaded_voices = {}
        self._cancel = threading.Event()

    def available(self, lang="en"):
        return os.access(self.bin, os.X_OK) and os.path.isfile(self.voices.get(lang, ""))

    def _get_voice(self, lang):
        if self.popen is not subprocess.Popen:
            return None
        with self._voice_lock:
            if lang not in self._loaded_voices:
                try:
                    from piper.voice import PiperVoice
                    self._loaded_voices[lang] = PiperVoice.load(self.voices[lang])
                except Exception:
                    self._loaded_voices[lang] = None
            return self._loaded_voices[lang]

    def warmup(self):
        for lang in ("en", "es"):
            if self.available(lang):
                self._get_voice(lang)

    def _track(self, p):
        with self._lock:
            self._procs.append(p)
        return p

    def _untrack(self, *procs):
        with self._lock:
            for p in procs:
                if p in self._procs:
                    self._procs.remove(p)

    def prepare(self, text, lang="en"):
        """Synthesize just the first sentence now (nothing is played), so say(..., prepared=)
        can start the sound at once. None when Piper runs as a separate process."""
        if not text or not text.strip() or not self.available(lang):
            return None
        voice = self._get_voice(lang)
        if voice is None:
            return None
        chunks = iter(voice.synthesize(text))
        first = next(chunks, None)
        return {"text": text, "lang": lang, "first": first, "rest": chunks}

    def say(self, text, lang="en", prepared=None):
        """Blocking. Streams raw PCM from piper into aplay. Returns True if spoken."""
        self._cancel.clear()
        if not text or not text.strip() or not self.available(lang):
            return False
        model = self.voices[lang]
        voice = self._get_voice(lang)
        if voice is not None:
            if prepared and prepared.get("text") == text and prepared.get("lang") == lang:
                first = prepared.get("first")
                chunks = ([first] if first is not None else []) + [prepared["rest"]]
            else:
                chunks = [voice.synthesize(text)]
            rate = getattr(getattr(voice, "config", None), "sample_rate", None) or _voice_rate(model)
            a = self._track(self.popen(
                ["aplay", "-q", "-t", "raw", "-r", str(rate), "-f", "S16_LE", "-c", "1"],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))
            try:
                for chunk in _flatten(chunks):
                    if self._cancel.is_set():
                        break
                    if a.stdin:
                        a.stdin.write(chunk.audio_int16_bytes)
                        a.stdin.flush()
                if a.stdin:
                    a.stdin.close()
                try:
                    a.wait(timeout=max(5.0, len(text) * 0.15))
                except Exception:
                    a.kill()
                return (not self._cancel.is_set()) and a.returncode == 0
            except Exception:
                self.stop()
                return False
            finally:
                self._untrack(a)

        rate = _voice_rate(model)
        p = self._track(self.popen(
            [self.bin, "-m", model, "--output-raw"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ))
        a = self._track(self.popen(
            ["aplay", "-q", "-t", "raw", "-r", str(rate), "-f", "S16_LE", "-c", "1"],
            stdin=p.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ))
        if p.stdout is not None:
            p.stdout.close()
        try:
            wait_s = max(8.0, len(text) * 0.15)
            p.communicate(text.encode("utf-8"), timeout=wait_s)
            try:
                a.wait(timeout=wait_s)
            except Exception:
                a.kill()
            return (not self._cancel.is_set()) and a.returncode == 0 and p.returncode == 0
        except Exception:
            self.stop()
            return False
        finally:
            self._untrack(p, a)

    def stop(self):
        self._cancel.set()
        with self._lock:
            procs, self._procs = self._procs, []
        for p in procs:
            try:
                if p.poll() is None:
                    p.terminate()
            except OSError:
                pass
