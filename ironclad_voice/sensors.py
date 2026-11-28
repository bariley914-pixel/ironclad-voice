"""Fast (<20 ms, 0 MB LLM) cross-app sensor and telemetry bridge for IRONCLAD Voice.

Reads live data from:
- Matrix Signal Console (observations.db + MiFi Guard)
- ironclad-badge (badges.jsonl)
- ironclad-serial (*.log)
- ironclad-plc (history.log)
- Hardware Thermals & Fan (hwmon dell_smm / coretemp)
- Power & Battery (BAT0 / AC)
- Network Tap & Link states (the interfaces named by network_tap_ports, network_wifi, network_mesh)
- TPM & Vault status
- System Resource Health (RAM, Load, Root Disk)
- Voice App Launcher (thermal, plc, matrix, serial, tap, rec, badge, vault)
"""
import datetime
import glob
import json
import os
import pathlib
import re
import sqlite3
import subprocess

HOME = pathlib.Path.home()
MATRIX_DB = HOME / '.local/share/matrix-console/observations.db'
GUARD_DIR = HOME / '.local/share/matrix-console/captures'
BADGE_LOG = HOME / '.local/share/ironclad-badge/badges.jsonl'
SERIAL_DIR = HOME / '.local/share/ironclad-serial'
PLC_LOG = HOME / '.local/share/ironclad-plc/history.log'
VAULT_FILE = HOME / '.local/share/ironclad-tpm/vault.json'

RF_RE = re.compile(r'\b(matrix|rf\s+status|signal\s+console|rogue\s+ap|mifi\s+guard|guard\s+status|wifi\s+threat|new\s+devices|consola\s+de\s+se[ñn]al)\b', re.I)
BADGE_RE = re.compile(r'\b(last\s+badge|badge\s*(status|reader|log)|nfc\s*(status|reader|log)|rfid\s*(status|reader|log)|smart\s*card\s*(log|status)|insignia|lector\s+nfc)\b', re.I)
SERIAL_RE = re.compile(r'\b(serial\s+status|serial\s+log|nmea\s+gps|gps\s+fix|ttyS0|ttyS1|puerto\s+serie)\b', re.I)
PLC_RE = re.compile(r'\b(plc\s+status|plc\s+log|plc\s+history|modbus\s+log|estado\s+del?\s+plc)\b', re.I)
THERMAL_RE = re.compile(r'\b(fan\s*(speed|rpm)?|cpu\s*temp(erature)?|thermal\s*(status|check)?|how\s+hot|temperatura(\s+del?\s+cpu)?|velocidad\s+del\s+ventilador|ventilador)\b', re.I)
POWER_RE = re.compile(r'\b(battery(\s+status|\s+level)?|power\s+(status|level)|are\s+we\s+on\s+ac|ac\s+power|battery\s+percentage|estado\s+de\s+(la\s+)?bater[ií]a|nivel\s+de\s+bater[ií]a|bater[ií]a)\b', re.I)
NETWORK_RE = re.compile(r'\b(network\s+status|tap\s+status|ethernet(\s+links?|\s+status)?|interface\s+status|link\s+status|ip\s+address|what\s+is\s+my\s+ip|my\s+ip|tailscale\s+(ip|status)|estado\s+de\s+(la\s+)?red|direcci[oó]n\s+ip)\b', re.I)
VAULT_RE = re.compile(r'\b(vault\s+status|tpm\s+status|secret\s+vault|estado\s+del?\s+tpm|b[oó]veda)\b', re.I)
SYSTEM_RE = re.compile(r'\b(system\s+(health|status|load)|ram\s*(status|usage)?|memory\s*(status|usage)?|free\s+(memory|ram|disk|storage)|(ram|memory|disk|storage)\s+(free|usage|status)|how\s+much\s+(ram|memory|disk|storage)|estado\s+del\s+sistema|memoria\s+(libre|usada)?|espacio\s+en\s+disco|cu[aá]nt[ao]\s+(ram|memoria|disco))\b', re.I)
TIME_RE = re.compile(r"\b(what\s+time\s+is\s+it|current\s+time|today'?s\s+date|what\s+day\s+is\s+it|system\s+uptime|qu[eé]\s+hora\s+es|fecha\s+de\s+hoy)\b", re.I)
# Questions about how/why something works go to the books even when they mention a sensor word.
HOWTO_RE = re.compile(r"\b(how\s+(to|do|can|should|does)|why|what\s+causes|replace|replacement|repair|fix|install|control|adjust|set\s+up|configure|clean|troubleshoot|c[oó]mo|por\s+qu[eé]|reparar|cambiar|reemplazar|instalar|limpiar|ajustar|configurar)\b", re.I)
LAUNCH_RE = re.compile(r'\b(launch|open|start|abrir|iniciar|lanzar)\s+(thermal|plc|matrix|serial|tap|camera|recorder|badge|vault)\b', re.I)


def _rf_summary():
    parts = []
    if MATRIX_DB.exists():
        conn = sqlite3.connect(str(MATRIX_DB))
        try:
            total = conn.execute('SELECT COUNT(*) FROM sightings').fetchone()[0]
            base = conn.execute('SELECT COUNT(*) FROM baseline').fetchone()[0]
            sess_row = conn.execute('SELECT session FROM sightings ORDER BY id DESC LIMIT 1').fetchone()
            sess = sess_row[0] if sess_row else 'none'
            parts.append(f'Matrix Signal Console has {total} sightings across sessions, {base} baseline devices, latest session {sess}.')
        finally:
            conn.close()
    guards = sorted(GUARD_DIR.glob('mifi_guard_*.json')) if GUARD_DIR.exists() else []
    if guards:
        try:
            g = json.loads(guards[-1].read_text(encoding='utf-8'))
            meta = g.get('meta', {})
            parts.append(
                f"Latest MiFi Guard capture: level {meta.get('level_name', 'INFO')}, "
                f"{len(g.get('findings', []))} findings, {len(g.get('aps', []))} remembered APs."
            )
        except Exception:
            pass
    return ' '.join(parts) or 'No Matrix Signal Console or MiFi Guard data recorded yet.'


def _badge_summary():
    if not BADGE_LOG.exists():
        return 'No badge taps recorded yet in IRONCLAD Badge Reader.'
    lines = [l.strip() for l in BADGE_LOG.read_text(encoding='utf-8').splitlines() if l.strip()]
    if not lines:
        return 'Badge log is empty.'
    last = json.loads(lines[-1])
    return (
        f"Last badge tap at {last.get('time', 'unknown')}: {last.get('card_type', 'card')} "
        f"with UID {last.get('uid', 'unknown')} ({len(lines)} total taps logged)."
    )


def _serial_summary():
    if not SERIAL_DIR.exists():
        return 'No serial logs recorded yet in IRONCLAD Serial Monitor.'
    files = sorted(SERIAL_DIR.glob('*.log'))
    if not files:
        return 'No serial log files found.'
    lines = [l.strip() for l in files[-1].read_text(encoding='utf-8', errors='replace').splitlines() if l.strip()]
    if not lines:
        return f'Latest serial log {files[-1].name} is empty.'
    gps = [l for l in lines if 'GPS ' in l]
    if gps:
        return f'Latest serial GPS fix ({files[-1].name}): {gps[-1]}'
    return f'Latest serial line ({files[-1].name}): {lines[-1][:180]}'


def _plc_summary():
    if not PLC_LOG.exists():
        return 'No PLC diagnostic sessions logged yet in IRONCLAD PLC Console.'
    lines = [l.strip() for l in PLC_LOG.read_text(encoding='utf-8').splitlines() if l.strip()]
    if not lines:
        return 'PLC history log is empty.'
    return f'Last PLC action ({len(lines)} total): {lines[-1]}'


def _thermal_summary():
    fan_rpm = None
    cpu_temp = None
    for p in glob.glob('/sys/class/hwmon/hwmon*/fan1_input'):
        try:
            fan_rpm = int(pathlib.Path(p).read_text().strip())
            break
        except Exception:
            pass
    for name_path in glob.glob('/sys/class/hwmon/hwmon*/name'):
        try:
            name = pathlib.Path(name_path).read_text().strip()
            if name in ('coretemp', 'dell_smm'):
                base = pathlib.Path(name_path).parent
                for t in sorted(base.glob('temp*_input')):
                    val = int(t.read_text().strip()) // 1000
                    if cpu_temp is None or val > cpu_temp:
                        cpu_temp = val
        except Exception:
            pass

    parts = []
    if fan_rpm is not None:
        parts.append(f"Fan is running at {fan_rpm} RPM with 100% override active.")
    else:
        parts.append("Fan sensor unavailable.")
    if cpu_temp is not None:
        parts.append(f"CPU package temperature is {cpu_temp} degrees Celsius.")
    return ' '.join(parts)


def _power_summary():
    ac_online = False
    ac_path = pathlib.Path('/sys/class/power_supply/AC/online')
    if ac_path.exists():
        try:
            ac_online = ac_path.read_text().strip() == '1'
        except Exception:
            pass

    bats = []
    for bat_dir in sorted(pathlib.Path('/sys/class/power_supply').glob('BAT*')):
        cap_file = bat_dir / 'capacity'
        stat_file = bat_dir / 'status'
        if cap_file.exists():
            cap = cap_file.read_text().strip()
            stat = stat_file.read_text().strip() if stat_file.exists() else 'Unknown'
            bats.append(f"{bat_dir.name} is at {cap}% ({stat})")

    p_str = "AC adapter is connected." if ac_online else "Operating on battery power."
    if bats:
        return f"{p_str} " + ", ".join(bats) + "."
    return f"{p_str} No battery status available."


NETWORK_DEFAULTS = {
    "network_tap_ports": ["enp0s31f6"],     # wired ports to report (config.json may list more)
    "network_wifi": "wlp1s0",
    "network_mesh": "tailscale0",
}


def _network_summary(cfg=None):
    cfg = dict(NETWORK_DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k in NETWORK_DEFAULTS})
    ips = {}
    try:
        out = subprocess.check_output(['ip', '-4', '-br', 'addr'], timeout=1, text=True)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] != 'lo':
                ips[parts[0]] = parts[2].split('/')[0]
    except Exception:
        pass

    def iface_state(name):
        p = pathlib.Path(f'/sys/class/net/{name}/operstate')
        c = pathlib.Path(f'/sys/class/net/{name}/carrier')
        if not p.exists():
            return 'not installed'
        st = p.read_text().strip()
        carrier = False
        if c.exists():
            try:
                carrier = c.read_text().strip() == '1'
            except Exception:
                pass
        up = carrier or st in ('up', 'unknown')
        ip = ips.get(name)
        if up and ip:
            return f'connected ({ip})'
        return 'link connected' if up else 'no link'

    taps = [f"port {name} is {iface_state(name)}" for name in cfg["network_tap_ports"]]
    wifi = iface_state(cfg["network_wifi"])
    mesh = iface_state(cfg["network_mesh"])
    tap_text = ", ".join(taps) if taps else "no wired ports configured"
    return f"Network Tap ports: {tap_text}. Wi-Fi is {wifi}. Tailscale mesh is {mesh}."


def _time_summary():
    now = datetime.datetime.now()
    up_str = ""
    try:
        secs = int(float(pathlib.Path('/proc/uptime').read_text().split()[0]))
        hrs, rem = divmod(secs, 3600)
        mins = rem // 60
        up_str = f" System uptime is {hrs} hours {mins} minutes." if hrs else f" System uptime is {mins} minutes."
    except Exception:
        pass
    return f"It is {now.strftime('%I:%M %p on %A, %B %d, %Y')}.{up_str}"


def _vault_summary():
    has_vault = VAULT_FILE.exists()
    tpm_hw = pathlib.Path('/sys/class/tpm/tpm0/tpm_version_major')
    tpm_status = "software key fallback (TPM 1.2 disabled in BIOS)"
    if tpm_hw.exists():
        try:
            act = pathlib.Path('/sys/class/tpm/tpm0/active').read_text().strip()
            if act == '1':
                tpm_status = "hardware TPM active"
        except Exception:
            pass
    v_stat = "initialized with encrypted store" if has_vault else "not initialized"
    return f"IRONCLAD Vault is {v_stat}, operating with {tpm_status}."


def _system_summary():
    free_gb = 0.0
    try:
        meminfo = pathlib.Path('/proc/meminfo').read_text()
        for line in meminfo.splitlines():
            if line.startswith('MemAvailable:'):
                free_gb = int(line.split()[1]) / (1024 * 1024)
                break
    except Exception:
        pass
    load = ""
    try:
        load = pathlib.Path('/proc/loadavg').read_text().split()[0]
    except Exception:
        pass
    disk_free_gb = 0
    try:
        st = os.statvfs('/')
        disk_free_gb = (st.f_bavail * st.f_frsize) // (1024 * 1024 * 1024)
    except Exception:
        pass

    return f"System health: {free_gb:.1f} GB RAM available, 1-minute load average is {load}, {disk_free_gb} GB root disk free."


def _local_bin(name):
    """A helper program the user installed in ~/.local/bin (resolved per user, never hard-coded)."""
    return os.path.join(os.path.expanduser('~'), '.local', 'bin', name)


def _app_launch(query):
    q = query.lower()
    mapping = {
        'thermal': ([_local_bin('ironclad-thermal')], 'IRONCLAD Fan & Thermal Monitor'),
        'plc': ([_local_bin('ironclad-plc')], 'IRONCLAD PLC Console'),
        'matrix': (['/usr/bin/python3', '/usr/local/lib/matrix-console/app.py'], 'Matrix Signal Console'),
        'serial': ([_local_bin('ironclad-serial')], 'IRONCLAD Serial Monitor'),
        'tap': ([_local_bin('ironclad-tap')], 'IRONCLAD Network Tap'),
        'camera': ([_local_bin('ironclad-rec-gui')], 'IRONCLAD Video Recorder'),
        'recorder': ([_local_bin('ironclad-rec-gui')], 'IRONCLAD Video Recorder'),
        'badge': ([_local_bin('ironclad-badge')], 'IRONCLAD Badge Reader'),
        'vault': ([_local_bin('ironclad-tpm-gui')], 'IRONCLAD TPM Vault GUI'),
    }
    for key, (cmd, label) in mapping.items():
        if key in q:
            try:
                subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return f"Launching {label} now.", label
            except Exception as e:
                return f"Failed to launch {label}: {e}", label
    return None


def match_sensor_query(text, cfg=None):
    """Return (summary_text, source_label) if text asks for local IRONCLAD sensor state or app launch, else None."""
    q = text or ''
    if LAUNCH_RE.search(q):
        launch_res = _app_launch(q)
        if launch_res:
            return launch_res
    if HOWTO_RE.search(q):
        return None   # "how to control fan speed" is a question for the books, not a live reading
    if THERMAL_RE.search(q):
        return _thermal_summary(), 'IRONCLAD Thermal Sensors'
    if POWER_RE.search(q):
        return _power_summary(), 'IRONCLAD Power Sensors'
    if NETWORK_RE.search(q):
        return _network_summary(cfg), 'IRONCLAD Network Interfaces'
    if SYSTEM_RE.search(q):
        return _system_summary(), 'IRONCLAD System Health'
    if TIME_RE.search(q):
        return _time_summary(), 'IRONCLAD System Clock'
    if VAULT_RE.search(q):
        return _vault_summary(), 'IRONCLAD TPM Vault'
    if RF_RE.search(q):
        return _rf_summary(), 'Matrix Signal Console / MiFi Guard'
    if BADGE_RE.search(q):
        return _badge_summary(), 'IRONCLAD Badge Reader'
    if SERIAL_RE.search(q):
        return _serial_summary(), 'IRONCLAD Serial Monitor'
    if PLC_RE.search(q):
        return _plc_summary(), 'IRONCLAD PLC Console'
    return None
