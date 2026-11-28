"""Tiny client for the existing local Ollama. Refuses anything but loopback."""
import json
import urllib.parse
import urllib.request

from .circuit import CircuitBreaker, CircuitOpenError

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class OllamaError(RuntimeError):
    pass


class OllamaCircuitOpen(OllamaError):
    pass


class OllamaClient:
    def __init__(self, url="http://127.0.0.1:11434", timeout=1.5, opener=None, circuit=None, keep_alive=None, num_thread=None):
        host = urllib.parse.urlparse(url).hostname
        if host not in LOOPBACK:
            raise ValueError(f"Ollama URL must be loopback, got {host!r}")
        self.url = url.rstrip("/")
        self.timeout = float(timeout)
        # How long Ollama keeps a model in RAM after a call. None = the old per-call defaults
        # (embed 5m, generate 30m). -1 = forever (32 GB profile: no cold reloads).
        self.keep_alive = keep_alive
        # CPU threads for generation. None = Ollama's default (physical cores: 2 on the i7-6600U).
        self.num_thread = int(num_thread) if num_thread else None
        self.circuit = circuit or CircuitBreaker("ollama", failure_threshold=1, recovery_s=15.0, call_timeout_s=self.timeout)
        # Empty ProxyHandler: never route localhost traffic through an env proxy.
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _post(self, path, payload, timeout=None):
        if not self.circuit.can_attempt():
            raise OllamaCircuitOpen(f"Ollama circuit breaker is OPEN: {self.url} is unresponsive")
        req = urllib.request.Request(self.url + path, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=timeout or self.timeout) as r:
                res = json.loads(r.read().decode("utf-8"))
                self.circuit.record_success()
                return res
        except Exception as exc:  # URLError, timeout, bad JSON
            self.circuit.record_failure()
            raise OllamaError(str(exc)) from exc

    def embed(self, model, texts, keep_alive=None):
        keep_alive = self._ka(keep_alive, "5m")
        data = self._post("/api/embed", {"model": model, "input": list(texts), "keep_alive": keep_alive})
        embs = data.get("embeddings")
        if not embs:
            raise OllamaError("no embeddings returned")
        return embs

    def _ka(self, explicit, legacy):
        if explicit is not None:
            return explicit
        return legacy if self.keep_alive is None else self.keep_alive

    def _options(self, num_ctx, num_predict):
        o = {"num_ctx": num_ctx, "temperature": 0.1, "num_predict": num_predict}
        if self.num_thread:
            o["num_thread"] = self.num_thread
        return o

    def generate(self, model, prompt, system=None, num_ctx=1024, keep_alive=None, num_predict=96):
        keep_alive = self._ka(keep_alive, "30m")
        payload = {"model": model, "prompt": prompt, "stream": False, "keep_alive": keep_alive,
                   "options": self._options(num_ctx, num_predict)}
        if system:
            payload["system"] = system
        return (self._post("/api/generate", payload).get("response") or "").strip()

    def generate_stream(self, model, prompt, system=None, num_ctx=1024, keep_alive=None, num_predict=96, timeout=None):
        """Yield text pieces as the model writes them; the last item is ("", done_reason).
        Pieces are plain strings. Closing the generator early closes the connection."""
        keep_alive = self._ka(keep_alive, "30m")
        if not self.circuit.can_attempt():
            raise OllamaCircuitOpen(f"Ollama circuit breaker is OPEN: {self.url} is unresponsive")
        payload = {"model": model, "prompt": prompt, "stream": True, "keep_alive": keep_alive,
                   "options": self._options(num_ctx, num_predict)}
        if system:
            payload["system"] = system
        req = urllib.request.Request(self.url + "/api/generate", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            r = self.opener.open(req, timeout=timeout or self.timeout)
        except Exception as exc:
            self.circuit.record_failure()
            raise OllamaError(str(exc)) from exc
        with r:
            try:
                for line in r:
                    if not line.strip():
                        continue
                    try:
                        d = json.loads(line.decode("utf-8"))
                    except ValueError as exc:
                        raise OllamaError("bad stream line") from exc
                    if d.get("error"):
                        raise OllamaError(str(d["error"]))
                    if d.get("response"):
                        yield d["response"]
                    if d.get("done"):
                        self.circuit.record_success()
                        yield ("", d.get("done_reason") or "stop")
                        return
                self.circuit.record_success()
            except Exception as exc:
                self.circuit.record_failure()
                raise OllamaError(str(exc)) from exc

    def loaded_models(self):
        """Names of the models Ollama has in memory right now (GET /api/ps)."""
        try:
            with self.opener.open(urllib.request.Request(self.url + "/api/ps"), timeout=10) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception as exc:
            raise OllamaError(str(exc)) from exc
        return [m.get("name") or m.get("model") for m in data.get("models") or [] if m.get("name") or m.get("model")]

    def unload_all(self):
        """Ask Ollama to drop every loaded model from RAM (keep_alive 0). Returns the names.
        Only talks to the loopback API; never touches the ollama service itself."""
        names = self.loaded_models()
        for m in names:
            self.unload(m)
        return names

    def unload(self, model):
        try:
            self._post("/api/generate", {"model": model, "keep_alive": 0})
        except OllamaError:
            pass
