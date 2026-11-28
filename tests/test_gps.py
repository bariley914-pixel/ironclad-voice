"""Live GPS feed from the IroncladGo RoadMate (GpsBridge -> USB serial NMEA)."""
import os
import time

from ironclad_voice import gps
from ironclad_voice.maps import OfflineMaps, bearing_deg, compass
from ironclad_voice.modes import MapsMode


def nmea(body):
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return f"${body}*{cs:02X}"


# Captured from the device by GpsProbe (indoors, no fix yet).
DEVICE_RMC = "$GPRMC,181047.02,V,0000.0000,N,00000.0000,E,0,0,010103,0,W,N*2B"
DEVICE_GGA = "$GPGGA,181047.02,0000.0000,N,00000.0000,E,,,60.000,0,M,0,M,0,*62"
FIX_RMC = nmea("GPRMC,123519.00,A,3344.9400,N,08423.2800,W,022.4,084.4,191126,,,A")
FIX_GGA = nmea("GPGGA,123519.00,3344.9400,N,08423.2800,W,1,08,0.9,300.0,M,-30.0,M,,")


def test_checksum_on_real_device_lines():
    assert gps.checksum_ok(DEVICE_RMC)
    assert gps.checksum_ok(DEVICE_GGA)
    assert not gps.checksum_ok(DEVICE_RMC.replace("181047", "181048"))
    assert not gps.checksum_ok("$GPRMC,no,checksum")


def test_device_lines_without_fix_give_no_position():
    r = gps.parse_line(DEVICE_RMC)
    g = gps.parse_line(DEVICE_GGA)
    assert r == {"utc": "181047", "valid": False}
    assert g["quality"] == 0 and g["sats"] == 0 and "lat" not in g


def test_parse_fix():
    r = gps.parse_line(FIX_RMC)
    assert r["valid"] and abs(r["lat"] - 33.749) < 1e-6 and abs(r["lon"] - (-84.388)) < 1e-6
    assert abs(r["speed_kmh"] - 22.4 * 1.852) < 1e-6 and r["course"] == 84.4
    g = gps.parse_line(FIX_GGA)
    assert g["quality"] == 1 and g["sats"] == 8 and g["alt_m"] == 300.0
    assert gps.dm_to_deg("3344.9400", "S") < 0


def test_feed_fix_and_staleness():
    now = [100.0]
    f = gps.GpsFeed({"gps_stale_s": 10}, port_finder=lambda c: None, clock=lambda: now[0])
    assert not f.latest()["has_fix"]
    f.feed_line(DEVICE_RMC)
    assert f.latest()["state"] == "streaming" and not f.latest()["has_fix"]
    f.feed_line(FIX_GGA)
    f.feed_line(FIX_RMC)
    fx = f.latest()
    assert fx["has_fix"] and fx["sats"] == 8 and abs(fx["lat"] - 33.749) < 1e-6
    assert "8 sats" in f.status_text()
    now[0] += 11
    assert not f.latest()["has_fix"] and f.latest()["lat"] is not None   # last fix kept, marked stale


def test_find_port_by_usb_id(tmp_path):
    dev = tmp_path / "devices" / "usb1" / "1-2"
    (dev / "1-2:1.0" / "ttyUSB3").mkdir(parents=True)
    (dev / "idVendor").write_text("045e\n")
    (dev / "idProduct").write_text("00ce\n")
    sysfs = tmp_path / "bus" / "usb-serial" / "devices"
    sysfs.mkdir(parents=True)
    os.symlink(dev / "1-2:1.0" / "ttyUSB3", sysfs / "ttyUSB3")
    assert gps.find_port({"gps_port": "auto"}, sysfs=str(sysfs)) == "/dev/ttyUSB3"
    assert gps.find_port({"gps_port": "auto", "gps_usb_ids": ["1234:5678"]}, sysfs=str(sysfs)) is None
    assert gps.find_port({"gps_port": str(tmp_path / "missing")}) is None


def test_reads_a_real_tty_end_to_end():
    master, slave = os.openpty()
    path = os.ttyname(slave)
    f = gps.GpsFeed({}, port_finder=lambda c: path).start()
    try:
        deadline = time.time() + 5
        while time.time() < deadline and not f.latest()["has_fix"]:
            os.write(master, (DEVICE_RMC + "\r\n" + FIX_GGA + "\r\n" + FIX_RMC + "\r\n").encode())
            time.sleep(0.3)
        fx = f.latest()
        assert fx["has_fix"], fx
        assert fx["port"] == path and fx["lines"] >= 2
    finally:
        f.stop()
        os.close(master)
        os.close(slave)


class FakeFeed:
    def __init__(self, fx):
        self.fx = fx

    def latest(self):
        return self.fx


def test_where_am_i_voice(cfg):
    maps = OfflineMaps(cfg)
    fx = {"has_fix": True, "lat": 33.80, "lon": -84.30, "sats": 7, "alt_m": 320.0,
          "speed_kmh": 0.0, "course": None, "state": "streaming"}
    m = MapsMode(maps, gps_feed=FakeFeed(fx))
    r = m.handle("where am I", "en")
    assert "Your location" in r.display and "Atlanta" in r.display and "7 satellites" in r.display
    assert "northeast of Atlanta" in r.speak
    r = m.handle("¿Dónde estoy?", "es")
    assert "Su ubicación" in r.display and "noreste de Atlanta" in r.speak
    m2 = MapsMode(maps, gps_feed=FakeFeed({"has_fix": False, "state": "no device"}))
    assert "No GPS fix" in m2.handle("what's my location", "en").display
    # ordinary place questions still go to the gazetteer
    assert "Atlanta" in m.handle("atlanta", "en").display


def test_compass():
    assert compass(bearing_deg(0, 0, 1, 0)) == "north"
    assert compass(bearing_deg(0, 0, 0, 1), "es") == "este"
    assert compass(225) == "southwest"


def test_gsv_heard_count_and_rate():
    now = [50.0]
    f = gps.GpsFeed({}, port_finder=lambda c: None, clock=lambda: now[0])
    # captured device GSV (no SNR yet) then one with two satellites heard
    f.feed_line("$GPGSV,5,1,20,1,27,127,,4,40,346,,6,5,,,7,42,193,*77")
    assert f.latest()["heard"] == 0 and f.latest()["in_view"] == 20
    f.feed_line(nmea("GPGSV,3,1,11,05,40,083,31,07,44,293,28,13,23,206,,15,08,042,"))
    f.note_bytes(3400)
    fx = f.latest()
    assert fx["heard"] == 2 and fx["in_view"] == 11 and fx["rate_bps"] == 680.0
    now[0] += 7
    fx = f.latest()
    assert fx["heard"] == 0 and fx["rate_bps"] == 0.0
