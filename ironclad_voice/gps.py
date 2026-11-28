"""Live GPS position from the IroncladGo device (Magellan RoadMate 1430 running GpsBridge.exe).

GpsBridge switches the RoadMate's USB to its Serial_Class function (VID:PID 045e:00ce). Linux's stock
`ipaq` driver binds it as /dev/ttyUSB*, and the device streams plain NMEA 0183 at 1 Hz (SiRF Atlas GPS).
Any other NMEA serial GPS works too: set "gps_port" in config.json to its /dev path.

No pyserial needed: the tty is opened with os + termios (user must be in the `dialout` group).
Nothing here touches the network.
"""
import glob
import os
import threading
import time

GPS_DEFAULTS = {
    "gps_enabled": True,
    "gps_port": "auto",                # "auto" = find the IroncladGo device (045e:00ce) on /dev/ttyUSB*
    "gps_usb_ids": ["045e:00ce"],      # Windows CE USB serial (RoadMate GpsBridge)
    "gps_stale_s": 10,                 # a fix older than this is shown as stale
}


# ------------------------------------------------------------------ NMEA parsing (pure, testable)
def checksum_ok(line):
    """'$GPRMC,...*2B' -> True when the XOR checksum matches. Lines without '*' are rejected."""
    line = line.strip()
    if not line.startswith("$") or "*" not in line:
        return False
    body, _, cs = line[1:].partition("*")
    try:
        want = int(cs[:2], 16)
    except ValueError:
        return False
    got = 0
    for ch in body:
        got ^= ord(ch)
    return got == want


def dm_to_deg(value, hemi):
    """NMEA ddmm.mmmm / dddmm.mmmm + N/S/E/W -> signed decimal degrees (None if empty)."""
    if not value or not hemi:
        return None
    v = float(value)
    deg = int(v // 100)
    minutes = v - deg * 100
    out = deg + minutes / 60.0
    return -out if hemi in ("S", "W") else out


def parse_line(line):
    """Parse one NMEA sentence. Returns a dict of the fields it carries, or None.
    RMC -> utc, valid, lat, lon, speed_kmh, course;  GGA -> utc, quality, sats, lat, lon, alt_m."""
    if not checksum_ok(line):
        return None
    f = line.strip()[1:].split("*")[0].split(",")
    kind = f[0][2:] if len(f[0]) == 5 else f[0]
    try:
        if kind == "RMC" and len(f) >= 9:
            out = {"utc": f[1][:6], "valid": f[2] == "A"}
            if out["valid"]:
                out["lat"] = dm_to_deg(f[3], f[4])
                out["lon"] = dm_to_deg(f[5], f[6])
                out["speed_kmh"] = float(f[7]) * 1.852 if f[7] else 0.0
                out["course"] = float(f[8]) if f[8] else None
            return out
        if kind == "GGA" and len(f) >= 10:
            q = int(f[6] or 0)
            out = {"utc": f[1][:6], "quality": q, "sats": int(f[7] or 0)}
            if q > 0:
                out["lat"] = dm_to_deg(f[2], f[3])
                out["lon"] = dm_to_deg(f[4], f[5])
                out["alt_m"] = float(f[9]) if f[9] else None
            return out
        if kind == "GSV" and len(f) >= 4:
            sats = []
            for i in range(4, len(f) - 3, 4):
                if f[i]:
                    snr = int(f[i + 3]) if f[i + 3] else 0
                    sats.append((int(f[i]), snr))
            return {"in_view": int(f[3] or 0), "gsv": sats}
    except (ValueError, IndexError):
        return None
    return None


# ------------------------------------------------------------------ port discovery
def find_port(cfg, sysfs="/sys/bus/usb-serial/devices"):
    """Return the /dev path of the GPS serial port, or None."""
    port = (cfg or {}).get("gps_port", "auto")
    if port and port != "auto":
        return port if os.path.exists(port) else None
    ids = {s.lower() for s in (cfg or {}).get("gps_usb_ids", GPS_DEFAULTS["gps_usb_ids"])}
    for tty in sorted(glob.glob(os.path.join(sysfs, "ttyUSB*"))):
        d = os.path.realpath(tty)
        for _ in range(6):                     # walk up to the USB device that has idVendor/idProduct
            d = os.path.dirname(d)
            try:
                vid = open(os.path.join(d, "idVendor")).read().strip().lower()
                pid = open(os.path.join(d, "idProduct")).read().strip().lower()
            except OSError:
                continue
            if f"{vid}:{pid}" in ids:
                return "/dev/" + os.path.basename(tty)
            break
    return None


def _open_raw(path):
    import termios
    fd = os.open(path, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0                       # iflag
        attrs[1] = 0                       # oflag
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0                       # lflag: raw
        attrs[4] = attrs[5] = termios.B38400
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except termios.error:
        pass                               # ptys in tests, odd adapters: reading still works
    return fd


# ------------------------------------------------------------------ background feed
class GpsFeed:
    """Background reader. latest() returns a snapshot dict; never blocks the GUI."""

    def __init__(self, cfg=None, port_finder=find_port, clock=time.monotonic):
        self.cfg = dict(GPS_DEFAULTS)
        self.cfg.update(cfg or {})
        self._find = port_finder
        self._clock = clock
        self._lock = threading.Lock()
        self._fix = {}
        self._port = None
        self._state = "no device"
        self._lines = 0
        self._rx = []                      # (t, nbytes) of recent reads, for the link-rate readout
        self._heard = {}                   # prn -> (t, snr) from GSV, for "satellites heard"
        self._stop = threading.Event()
        self._thread = None

    # -- public
    def start(self):
        if self._thread is None and self.cfg.get("gps_enabled", True):
            self._thread = threading.Thread(target=self._run, name="gps-feed", daemon=True)
            self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    def latest(self):
        with self._lock:
            fx = dict(self._fix)
            fx["state"] = self._state
            fx["port"] = self._port
            fx["lines"] = self._lines
            now = self._clock()
            recent = [n for (t0, n) in self._rx if now - t0 <= 5.0]
            fx["heard"] = sum(1 for (t0, snr) in self._heard.values() if snr > 0 and now - t0 <= 5.0)
            fx["rate_bps"] = sum(recent) / 5.0 if recent else 0.0
        t = fx.get("t_fix")
        fx["age_s"] = (self._clock() - t) if t is not None else None
        fx["has_fix"] = bool(t is not None and fx["age_s"] <= self.cfg["gps_stale_s"])
        return fx

    def status_text(self):
        fx = self.latest()
        if fx["has_fix"]:
            return f"GPS {fx.get('sats', 0)} sats  {fx['lat']:.5f}, {fx['lon']:.5f}"
        if fx["state"] == "streaming":
            return f"GPS searching ({fx.get('sats', 0)} sats)" if fx.get("age_s") is None else "GPS fix stale"
        return f"GPS: {fx['state']}"

    # -- internals
    def note_bytes(self, n):
        with self._lock:
            now = self._clock()
            self._rx.append((now, n))
            while self._rx and now - self._rx[0][0] > 6.0:
                self._rx.pop(0)

    def feed_line(self, line):
        """Apply one NMEA line (also used by tests)."""
        p = parse_line(line)
        if not p:
            return
        with self._lock:
            self._lines += 1
            self._state = "streaming"
            for prn, snr in p.get("gsv", []):
                self._heard[prn] = (self._clock(), snr)
            if "in_view" in p:
                self._fix["in_view"] = p["in_view"]
            for k in ("utc", "sats", "quality", "alt_m", "speed_kmh", "course"):
                if k in p and p[k] is not None:
                    self._fix[k] = p[k]
            if p.get("lat") is not None and p.get("lon") is not None:
                self._fix["lat"], self._fix["lon"] = p["lat"], p["lon"]
                self._fix["t_fix"] = self._clock()

    def _run(self):
        while not self._stop.is_set():
            path = self._find(self.cfg)
            if not path:
                with self._lock:
                    self._state, self._port = "no device", None
                self._stop.wait(2.0)
                continue
            try:
                fd = _open_raw(path)
            except OSError as e:
                with self._lock:
                    self._state = "permission denied (add user to dialout)" if e.errno == 13 else f"open failed ({e.strerror})"
                self._stop.wait(3.0)
                continue
            with self._lock:
                self._state, self._port = "connected", path
            buf = b""
            last_data = self._clock()
            try:
                while not self._stop.is_set():
                    try:
                        chunk = os.read(fd, 4096)
                    except BlockingIOError:
                        chunk = None
                    if chunk == b"":
                        break                                   # device gone
                    if chunk:
                        last_data = self._clock()
                        self.note_bytes(len(chunk))
                        buf += chunk
                        *lines, buf = buf.split(b"\n")
                        for raw in lines:
                            self.feed_line(raw.decode("ascii", "replace").strip())
                        buf = buf[-512:]
                    else:
                        if self._clock() - last_data > 15:
                            break                               # silent port: reopen
                        self._stop.wait(0.2)
            except OSError:
                pass
            finally:
                os.close(fd)
            with self._lock:
                self._state = "reconnecting"
            self._stop.wait(1.0)


_FEED = None
_FEED_LOCK = threading.Lock()


def get_feed(cfg=None):
    """Process-wide feed shared by the map view and Maps voice mode."""
    global _FEED
    with _FEED_LOCK:
        if _FEED is None:
            _FEED = GpsFeed(cfg).start()
        return _FEED
