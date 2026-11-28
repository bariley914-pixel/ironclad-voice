"""Local control socket. A Unix socket only (no TCP), owner-only permissions.

The XFCE shortcuts run `ironclad-voice toggle` etc., which send one line here.
"""
import os
import socket
import threading
from pathlib import Path

COMMANDS = {"toggle", "start", "stop", "cancel", "confirm", "emergency", "mode", "ask",
            "status", "show", "hide", "quit", "ping"}


def socket_path():
    run = os.environ.get("XDG_RUNTIME_DIR")
    if run and Path(run).is_dir():
        return str(Path(run) / "ironclad-voice.sock")
    d = Path("/tmp") / f"ironclad-voice-{os.getuid()}"
    d.mkdir(mode=0o700, exist_ok=True)
    return str(d / "ironclad-voice.sock")


def parse(line):
    parts = (line or "").strip().split(None, 1)
    if not parts or parts[0] not in COMMANDS:
        return None, None
    return parts[0], (parts[1].strip() if len(parts) > 1 else "")


class CommandServer(threading.Thread):
    """Accepts one-line commands and calls handler(cmd, arg) -> reply string."""

    def __init__(self, handler, path=None):
        super().__init__(daemon=True, name="ironclad-ipc")
        self.handler = handler
        self.path = path or socket_path()
        self._halt = threading.Event()
        self.sock = None

    def bind(self):
        if os.path.exists(self.path):
            if is_running(self.path):
                raise RuntimeError("already running")
            os.unlink(self.path)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            s.bind(self.path)
        finally:
            os.umask(old)
        os.chmod(self.path, 0o600)
        s.listen(8)
        s.settimeout(0.5)
        self.sock = s

    def run(self):
        if self.sock is None:
            self.bind()
        while not self._halt.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2)
                try:
                    data = conn.recv(1024).decode("utf-8", "replace")
                    cmd, arg = parse(data)
                    reply = "error unknown command" if cmd is None else (self.handler(cmd, arg) or "ok")
                    conn.sendall((reply + "\n").encode())
                except OSError:
                    pass

    def close(self):
        self._halt.set()
        try:
            if self.sock:
                self.sock.close()
        finally:
            if os.path.exists(self.path):
                try:
                    os.unlink(self.path)
                except OSError:
                    pass


def send(line, path=None, timeout=3.0):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path or socket_path())
        s.sendall((line.strip() + "\n").encode())
        return s.recv(4096).decode("utf-8", "replace").strip()
    finally:
        s.close()


def is_running(path=None):
    try:
        return send("ping", path, timeout=1.0) == "pong"
    except OSError:
        return False
