import os
import stat

from ironclad_voice import ipc


def test_parse():
    assert ipc.parse("mode 2\n") == ("mode", "2")
    assert ipc.parse("toggle") == ("toggle", "")
    assert ipc.parse("rm -rf /") == (None, None)


def test_roundtrip_and_permissions(tmp_path):
    path = str(tmp_path / "s.sock")
    seen = []

    def handler(cmd, arg):
        seen.append((cmd, arg))
        return "pong" if cmd == "ping" else "ok"

    srv = ipc.CommandServer(handler, path)
    srv.bind()
    srv.start()
    try:
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert ipc.is_running(path)
        assert ipc.send("mode 3", path) == "ok"
        assert ipc.send("format disk", path) == "error unknown command"
        assert ("mode", "3") in seen
    finally:
        srv.close()
    assert not os.path.exists(path)
    assert not ipc.is_running(path)


def test_stale_socket_replaced(tmp_path):
    path = str(tmp_path / "s.sock")
    import socket
    s = socket.socket(socket.AF_UNIX)
    s.bind(path)
    s.close()  # leaves a dead socket file behind
    srv = ipc.CommandServer(lambda c, a: "pong", path)
    srv.bind()
    srv.start()
    try:
        assert ipc.is_running(path)
    finally:
        srv.close()
