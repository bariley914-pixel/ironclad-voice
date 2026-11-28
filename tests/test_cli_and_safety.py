"""CLI behaviour plus static safety checks on the whole package."""
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "ironclad_voice")


def run_cli(*args, env=None):
    e = dict(os.environ, PYTHONPATH=ROOT, XDG_RUNTIME_DIR=env or os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
    return subprocess.run([sys.executable, "-m", "ironclad_voice", *args], capture_output=True, text=True, env=e, timeout=60)


def test_help_and_version():
    assert "Super+Space" in run_cli("--help").stdout
    assert run_cli("--version").stdout.strip() == "0.1.0"


def test_status_when_not_running(tmp_path):
    r = run_cli("status", env=str(tmp_path))
    assert "not running" in r.stdout


def test_selftest_reports_missing_without_crashing(tmp_path):
    e = dict(os.environ, PYTHONPATH=ROOT, HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / "cfg"))
    r = subprocess.run([sys.executable, "-m", "ironclad_voice", "selftest"], capture_output=True, text=True, env=e, timeout=60)
    assert r.returncode == 1 and "MISSING (required)" in r.stdout and "whisper model" in r.stdout


def sources():
    for dp, _, files in os.walk(PKG):
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(dp, f), open(os.path.join(dp, f), encoding="utf-8").read()


def test_no_network_listeners_or_remote_hosts():
    for path, src in sources():
        assert "AF_INET" not in src, path                      # only AF_UNIX sockets
        assert not re.search(r"\.bind\(\(", src), path          # no (host, port) binds
        for url in re.findall(r"https?://[^\s\"']+", src):
            assert re.match(r"https?://(127\.0\.0\.1|localhost)", url), (path, url)


def test_no_shell_true_and_single_bash_exec():
    for path, src in sources():
        assert "shell=True" not in src, path
        assert "os.system" not in src, path
    # the only place a user command is executed is CodingMode.execute
    hits = [p for p, s in sources() if '"bash", "-c"' in s]
    assert [os.path.basename(h) for h in hits] == ["modes.py"]


def test_install_scripts_never_touch_fan_or_power():
    for name in ["install.sh", "uninstall.sh"]:
        src = open(os.path.join(ROOT, name)).read()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert not re.search(r"dell-cool|dell-fan|fan-keeper|rapl|ollama\s+(rm|stop|pull)|systemctl", code), name
        assert "OfflineLibrary" not in code.replace('"$BIN/ironclad-voice" index', "") or name == "install.sh"


def test_scripts_parse():
    for name in ["install.sh", "uninstall.sh", "bin/ironclad-voice"]:
        assert subprocess.run(["bash", "-n", os.path.join(ROOT, name)]).returncode == 0


def test_gui_imports_if_tk_available():
    pytest.importorskip("tkinter")
    import ironclad_voice.gui  # noqa: F401
