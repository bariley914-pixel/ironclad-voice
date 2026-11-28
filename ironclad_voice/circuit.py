"""Lightweight circuit breaker for local daemons (Ollama, Kiwix)."""
from __future__ import annotations

import time


class CircuitOpenError(RuntimeError):
    """Raised when a request is blocked because the downstream circuit is open."""
    pass


class CircuitBreaker:
    """Tracks daemon responsiveness and fast-fails requests when downstream stalls.

    States:
      - CLOSED: normal operation. Failures count towards threshold.
      - OPEN: fast-fail (CircuitOpenError) without network I/O.
      - HALF_OPEN: after recovery_s expires, allows a single probe request.
    """

    def __init__(self, name: str = "daemon", failure_threshold: int = 1,
                 recovery_s: float = 15.0, call_timeout_s: float = 1.5):
        self.name = name
        self.failure_threshold = max(1, int(failure_threshold))
        self.recovery_s = float(recovery_s)
        self.call_timeout_s = float(call_timeout_s)
        self.state = "CLOSED"
        self.failures = 0
        self.last_failure_time = 0.0

    def can_attempt(self) -> bool:
        if self.state == "CLOSED":
            return True
        now = time.monotonic()
        if self.state == "OPEN":
            if now - self.last_failure_time >= self.recovery_s:
                self.state = "HALF_OPEN"
                return True
            return False
        # HALF_OPEN: allow trial probe
        return True

    def record_success(self):
        self.failures = 0
        self.state = "CLOSED"

    def record_failure(self):
        self.failures += 1
        self.last_failure_time = time.monotonic()
        if self.failures >= self.failure_threshold:
            self.state = "OPEN"

    def reset(self):
        self.failures = 0
        self.state = "CLOSED"
        self.last_failure_time = 0.0
