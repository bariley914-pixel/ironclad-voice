"""A whisper.cpp server kept running for one Translate conversation, so the speech model is loaded
once per session instead of once per sentence (~0.2 s saved on every whisper pass).

Only ever listens on 127.0.0.1, on a free port in 8178-8199 (8080 is kiwix-serve). It is started
when a conversation starts and (unless whisper_resident is on) stopped when it ends, which gives its ~200 MB back. If it cannot
start, callers fall back to running whisper-cli per sentence as before.

Flash attention is OFF in the server (-nfa): with it on, a short clip after a longer one gives
different (worse) results, because the padded part of the cached audio keys still holds the
longer clip. Measured on IRONCLAD 2026-11-18: same speed, results no longer depend on history."""
import json
import os
import re
import socket
import subprocess
import threading
import time
import uuid
from http.client import HTTPConnection

_LANG_P = re.compile(r"auto-detected language:\s*([a-z]{2,3})\s*\(p\s*=\s*([0-9.]+)\)")
PORTS = range(8178, 8200)


def free_port(ports=PORTS, host="127.0.0.1"):
    """First port in the range nothing on this machine answers on (checked by connecting, so this
    module never opens a listening socket itself; whisper-server does, on 127.0.0.1 only)."""
    for p in ports:
        try:
            with socket.create_connection((host, p), timeout=0.2):
                continue            # something is listening there
        except OSError:
            return p
    return None


def multipart(fields, file_field, file_name, file_bytes):
    b = "icv" + uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    out.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{file_name}\"\r\n"
               "Content-Type: audio/wav\r\n\r\n".encode() + file_bytes + b"\r\n")
    out.append(f"--{b}--\r\n".encode())
    return b"".join(out), "multipart/form-data; boundary=" + b


class WhisperServer:
    def __init__(self, bin_path, model, threads=2, popen=subprocess.Popen, host="127.0.0.1",
                 start_timeout=15.0):
        self.bin, self.model, self.threads = bin_path, model, int(threads)
        self.popen, self.host = popen, host
        self.start_timeout = start_timeout
        self.proc = None
        self.port = None
        self._lock = threading.Lock()
        self._log_lock = threading.Lock()
        self._last_lang = None          # (lang, p) from the server's own log
        self._log_seq = 0

    # ------------------------------------------------------------------ lifecycle
    @property
    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        if self.running:
            return True
        env = dict(os.environ)
        env.setdefault("ICV_EN_ES_ONLY", "1")
        for port in PORTS:
            try:
                with socket.create_connection((self.host, port), timeout=0.1):
                    continue  # occupied
            except OSError:
                pass
            cmd = [self.bin, "-m", self.model, "--host", self.host, "--port", str(port),
                   "-t", str(self.threads), "-bo", "1", "-bs", "1", "-nf", "-nfa"]
            try:
                self.proc = self.popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE, env=env)
            except OSError:
                self.proc = None
                return False
            self.port = port
            threading.Thread(target=self._read_log, daemon=True, name="icv-whisper-log").start()
            deadline = time.monotonic() + self.start_timeout
            started = False
            while time.monotonic() < deadline:
                if not self.running:
                    break
                try:
                    with socket.create_connection((self.host, port), timeout=0.2):
                        started = True
                        break
                except OSError:
                    time.sleep(0.05)
            if started:
                return True
            self.stop()
        return False

    def stop(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=3)
                except Exception:
                    p.kill()
        except OSError:
            pass

    def rss_mb(self):
        try:
            for line in open(f"/proc/{self.proc.pid}/status"):
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
        except (OSError, AttributeError):
            return None

    def _read_log(self):
        p = self.proc
        if p is None or p.stderr is None:
            return
        for raw in iter(p.stderr.readline, b""):
            m = _LANG_P.search(raw.decode("utf-8", "replace"))
            if m:
                with self._log_lock:
                    self._last_lang = (m.group(1), float(m.group(2)))
                    self._log_seq += 1

    # ------------------------------------------------------------------ one request
    def infer(self, wav, lang="auto", audio_ctx=0, timeout=120):
        """Returns (text, detected_lang_code, {"score": .., "lang_p": ..}) like whisper-cli -ojf."""
        with open(wav, "rb") as f:
            data = f.read()
        # Timestamps stay ON like whisper-cli: without timestamp tokens the decoder does not know
        # where a short clip ends and repeats it ("Turn it off. Turn it off. ..."). The per-request
        # language-probability table is off: it re-runs the encoder (~0.2 s).
        fields = {"language": lang, "response_format": "verbose_json", "token_timestamps": "false",
                  "no_language_probabilities": "true", "temperature": "0.0", "temperature_inc": "0.0"}
        if audio_ctx:
            fields["audio_ctx"] = str(int(audio_ctx))
        body, ctype = multipart(fields, "file", os.path.basename(wav), data)
        with self._lock:
            with self._log_lock:
                seq0 = self._log_seq
            conn = HTTPConnection(self.host, self.port, timeout=timeout)
            try:
                conn.request("POST", "/inference", body=body, headers={"Content-Type": ctype})
                resp = conn.getresponse()
                raw = resp.read()
            finally:
                conn.close()
            if resp.status != 200:
                raise RuntimeError(f"whisper-server HTTP {resp.status}: {raw[:200]!r}")
            res = json.loads(raw.decode("utf-8", "replace"))
            lang_p = None
            if lang == "auto":
                # the log line is written before the reply; give the reader thread a moment
                for _ in range(20):
                    with self._log_lock:
                        if self._log_seq != seq0:
                            lang_p = self._last_lang[1]
                            break
                    time.sleep(0.005)
        return parse_server_json(res) + ({"score": word_score(res), "lang_p": lang_p},)


LANG_NAMES = {"english": "en", "spanish": "es", "portuguese": "pt", "italian": "it", "french": "fr",
              "galician": "gl", "catalan": "ca", "romanian": "ro", "latin": "la"}


def parse_server_json(res):
    text = " ".join((s.get("text") or "").strip() for s in res.get("segments") or []).strip()
    if not text:
        text = (res.get("text") or "").strip()
    name = (res.get("language") or "").lower()
    return text, LANG_NAMES.get(name, name[:2])


def word_score(res):
    ps = []
    for s in res.get("segments") or []:
        for w in s.get("words") or []:
            if any(ch.isalnum() for ch in (w.get("word") or "")) and isinstance(w.get("probability"), (int, float)):
                ps.append(float(w["probability"]))
    return round(sum(ps) / len(ps), 3) if ps else None
