"""Builds the real Tk window against fake components (needs tkinter + an X display)."""
import os
import threading
import time

import pytest

tk = pytest.importorskip("tkinter")
if not os.environ.get("DISPLAY"):
    pytest.skip("no X display", allow_module_level=True)

from test_controller import FakeCoding, FakeRecorder, FakeSTT, FakeTTS, EchoMode  # noqa: E402
from ironclad_voice import ipc  # noqa: E402
from ironclad_voice.controller import Controller  # noqa: E402


def pump(app, secs=0.4):
    end = time.time() + secs
    while time.time() < end:
        app.root.update()
        time.sleep(0.02)


def test_window_buttons_socket_and_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from ironclad_voice.gui import App
    made = {}

    def build(cfg, emit):
        handlers = {m: EchoMode(m) for m in ("translate", "fieldtech", "emergency")}
        handlers["coding"] = FakeCoding("ls")
        ctl = Controller(cfg, FakeRecorder(), FakeSTT([("bleeding", "en"), ("hola", "es")]), FakeTTS(), handlers,
                         emit, sync=True)
        made["ctl"] = ctl
        return ctl, {}

    app = App({"font_size": 20, "start_mode": "translate"}, build)
    ctl = made["ctl"]
    try:
        pump(app)
        assert "Translate" in app.mode_lbl.cget("text")
        app.emerg_btn.invoke()                       # big red button: emergency + listening
        pump(app)
        assert ctl.mode == "emergency" and ctl.state == "listening"
        assert "LISTENING" in app.listen_bar.cget("text")
        assert app.phrase_frame.winfo_manager() == "pack"   # phrase buttons shown in emergency
        threading.Thread(target=lambda: ipc.send("toggle")).start()   # Super+Space via socket
        pump(app, 0.8)
        assert "emergency:bleeding" in app.answer.get("1.0", "end")
        assert app.transcript.cget("text") == "[EN] bleeding"
        threading.Thread(target=lambda: ipc.send("mode 1")).start()
        pump(app, 0.6)
        assert ctl.mode == "translate" and app.phrase_frame.winfo_manager() == ""
        assert ipc.send("status").startswith("mode=translate")
        # Translate shows the chat panel; a turn lands at the bottom with heard text + translation
        assert app.chat.winfo_manager() == "pack" and app.answer.winfo_manager() == ""
        app.q.put(("turn", {"heard": "Me duele aquí", "lang": "es", "translation": "It hurts here"}))
        app.q.put(("answer", "It hurts here"))
        pump(app, 0.3)
        chat = app.chat.get("1.0", "end")
        assert "ES → EN   Me duele aquí" in chat and "It hurts here" in chat
        assert "tr_es" in app.chat.tag_names("end-3c")
        threading.Thread(target=lambda: ipc.send("mode 2")).start()
        pump(app, 0.4)
        assert app.chat.winfo_manager() == "" and app.answer.winfo_manager() == "pack"
    finally:
        app.quit()
    assert not os.path.exists(str(tmp_path / "ironclad-voice.sock"))
