"""Interactive Zoomable & Pannable Offline/Hybrid Topographic Map widget for IRONCLAD Voice.

Embedded directly inside the Tkinter dialog box when 'Maps' mode is active.
Fixes high-zoom detail loss in three ways:
  1. Instant Parent-Tile Overzoom (PIL): If a high-zoom tile (Z6..Z16) is not yet in
     ~/OfflineLibrary/maps/topo-tiles.sqlite, immediately crops and scales the nearest
     cached parent tile so the terrain map never disappears when zooming in.
  2. Live Background Tile Fetching & Permanent Caching: Whenever connected (Spectrum/Starlink),
     background threads automatically fetch the sharp high-zoom topographic/street PNG tiles
     (OpenTopoMap + OSM fallback) for the current viewport, store them permanently in
     topo-tiles.sqlite for offline bug-out use, and refresh the canvas live.
  3. One-Click 'Cache Area Offline' Button: Pre-downloads surrounding high-detail zoom levels
     into topo-tiles.sqlite for the area currently on screen.
"""
import io
import math
import queue
import sqlite3
import sys
import threading
import time
import tkinter as tk
import urllib.request
from pathlib import Path

# Allow importing system PIL (python3-pil) inside the virtualenv
if "/usr/lib/python3/dist-packages" not in sys.path:
    sys.path.append("/usr/lib/python3/dist-packages")
try:
    from PIL import Image
except ImportError:
    Image = None

from .config import expand
from .maps import BUILTIN_PLACES
from . import gps as gpsmod
from .pmtiles_renderer import PMTilesArchive, render_mvt_to_png


def lon_to_x(lon, zoom):
    return (lon + 180.0) / 360.0 * (256.0 * (2 ** zoom))


def lat_to_y(lat, zoom):
    lat = max(-85.0511, min(85.0511, lat))
    rad = math.radians(lat)
    return (1.0 - math.log(math.tan(rad) + (1.0 / math.cos(rad))) / math.pi) / 2.0 * (256.0 * (2 ** zoom))


def x_to_lon(x, zoom):
    return (x / (256.0 * (2 ** zoom))) * 360.0 - 180.0


def y_to_lat(y, zoom):
    n = math.pi - 2.0 * math.pi * (y / (256.0 * (2 ** zoom)))
    return math.degrees(math.atan(0.5 * (math.exp(n) - math.exp(-n))))


def lon_to_tile_x(lon, z):
    return max(0, min((2 ** z) - 1, int((lon + 180.0) / 360.0 * (2 ** z))))


def lat_to_tile_y(lat, z):
    lat = max(-85.0511, min(85.0511, lat))
    rad = math.radians(lat)
    return max(0, min((2 ** z) - 1, int((1.0 - math.log(math.tan(rad) + (1.0 / math.cos(rad))) / math.pi) / 2.0 * (2 ** z))))


TOPO_ZONES = [
    (39.1, -106.4, 3.8, 6.5, 4200, "Rocky Mountains"),
    (36.6, -118.3, 1.6, 4.2, 4100, "Sierra Nevada"),
    (46.8, -121.7, 1.4, 3.5, 3400, "Cascade Range"),
    (35.6, -82.7, 2.2, 5.2, 2000, "Appalachian / Blue Ridge Mts"),
    (27.5, -107.2, 2.0, 5.5, 3100, "Sierra Madre Occidental"),
    (24.8, -100.2, 1.5, 4.2, 3400, "Sierra Madre Oriental"),
    (19.1, -98.6, 3.2, 1.4, 5400, "Eje Volcánico"),
    (17.2, -96.7, 2.5, 1.5, 3200, "Sierra Madre del Sur"),
]


def estimate_elevation_m(lat, lon):
    if lon < -125 or lon > -66 or lat < 14 or lat > 50:
        return 0
    base = 120.0
    if -105 <= lon <= -99 and 18 <= lat <= 31:
        base = 1450.0
    elif -115 <= lon <= -103 and 31 <= lat <= 48:
        base = 1350.0
    for clat, clon, rx, ry, peak, _ in TOPO_ZONES:
        d = ((lon - clon) / rx) ** 2 + ((lat - clat) / ry) ** 2
        if d < 2.5:
            base = max(base, peak * math.exp(-1.4 * d))
    return int(round(base, -1))


def fetch_tile_bytes(z, tx, ty, templates=()):
    """Fetch a 256x256 PNG tile from the URL templates in config 'map_online_tile_urls'.

    Off by default: the list is empty, so nothing is ever sent over the network. A template
    uses {sub}, {z}, {tx}, {ty} in the host and path (the template is written in the config file)."""
    sub = ("a", "b", "c")[(tx + ty) % 3]
    urls = [t.format(sub=sub, z=z, tx=tx, ty=ty) for t in templates]
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "IRONCLAD-Offline-Field-Map/1.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read()
                if data and data.startswith(b"\x89PNG"):
                    return data
        except Exception:
            continue
    return None


class TopographicMapCanvas(tk.Frame):
    """Interactive zoom/pan topographic map embedded inside the Ironclad Voice dialog."""

    def __init__(self, parent, cfg):
        super().__init__(parent, bg="#111418")
        self.cfg = cfg
        self.online_tile_templates = list(cfg.get("map_online_tile_urls", []) or [])
        self.maps_dir = Path(expand(cfg.get("maps_dir", "~/OfflineLibrary/maps")))
        self.tiles_db = self.maps_dir / "topo-tiles.sqlite"
        self.pmtiles_path = self.maps_dir / "us-mexico.pmtiles"
        self._pmtiles = PMTilesArchive(self.pmtiles_path)
        self._init_db()
        # Start centred on the middle of the map's area (not on any particular town).
        self.center_lat = 39.8283
        self.center_lon = -98.5795
        self.zoom = 5
        self._drag_start = None
        self._photo_cache = {}       # (z, x, y, exact_bool) -> tk.PhotoImage
        self._raw_cache = {}         # (z, x, y) -> png_bytes
        self._in_flight = set()      # (z, x, y) currently downloading
        self._dl_queue = queue.Queue()
        self._ready_queue = queue.Queue()
        self._selected_place = None
        self._auto_cache_after_id = None
        self._gps = gpsmod.get_feed(cfg) if cfg.get("gps_enabled", True) else None
        self._gps_follow = False
        self._gps_last = None            # (lat, lon) last drawn, to redraw only when it moves
        self._build_ui()
        # Start 3 background tile fetcher threads for smooth zooming
        for _ in range(3):
            t = threading.Thread(target=self._tile_worker, daemon=True)
            t.start()
        self.after(120, self._poll_ready_tiles)
        if self._gps:
            self.after(1000, self._gps_tick)

    # --------------------------------------------------------- live GPS (IroncladGo bridge)
    def gps_center(self):
        """GPS button: centre on the live position and keep following it."""
        if not self._gps:
            self.coord_lbl.configure(text="GPS disabled in config (gps_enabled)")
            return
        fx = self._gps.latest()
        if not fx["has_fix"]:
            self.coord_lbl.configure(text=self._gps.status_text() + "  -  start GPS BRIDGE on the IroncladGo")
            return
        self._gps_follow = True
        self.gps_btn.configure(bg="#c4161c", text="GPS: FOLLOW")
        self.jump_to(fx["lat"], fx["lon"], max(self.zoom, 13))

    def _gps_stop_follow(self):
        if self._gps_follow:
            self._gps_follow = False
            self.gps_btn.configure(bg="#5a189a", text="GPS")

    def _gps_tick(self):
        try:
            fx = self._gps.latest()
            self.gps_lbl.configure(text=self._gps.status_text(),
                                   fg="#7CFC9A" if fx["has_fix"] else "#f4a261")
            if fx["has_fix"]:
                pos = (round(fx["lat"], 6), round(fx["lon"], 6))
                if pos != self._gps_last:
                    self._gps_last = pos
                    if self._gps_follow:
                        self.jump_to(fx["lat"], fx["lon"])
                    elif self.winfo_ismapped():
                        self.redraw()
            elif self._gps_last is not None:
                self._gps_last = None
                self.redraw()
            if self.winfo_ismapped():
                self._draw_gps_panel(self.canvas, max(200, self.canvas.winfo_width()))
        except tk.TclError:
            return                        # window closed
        self.after(1000, self._gps_tick)

    def _draw_gps_panel(self, c, w):
        """ROADMATE GPS status box (top-right of the map). Redrawn every second under tag 'gpspanel'."""
        c.delete("gpspanel")
        if not self._gps:
            return
        fx = self._gps.latest()
        rate = fx.get("rate_bps") or 0.0
        st = fx.get("state", "no device")
        if st == "streaming" and rate > 0:
            link = f"streaming {rate:.0f} B/s"
        elif st in ("connected", "streaming"):
            link = "connected, no data"
        else:
            link = st
        if fx["has_fix"]:
            fixs, col = ("DGPS FIX" if fx.get("quality") == 2 else "GPS FIX"), "#7CFC9A"
        elif fx.get("lat") is not None:
            fixs, col = "STALE (last fix kept)", "#f4a261"
        else:
            fixs, col = "SEARCHING", "#f4a261" if rate > 0 else "#e76f51"
        if not rate:
            col = "#e76f51"
        rows = [("LINK", link), ("FIX", fixs),
                ("SATS", f"{fx.get('sats', 0)} used, {fx.get('heard', 0)} heard of {fx.get('in_view', 0)}")]
        if fx.get("lat") is not None:
            ns, ew = ("N" if fx["lat"] >= 0 else "S"), ("E" if fx["lon"] >= 0 else "W")
            rows += [("LAT", f"{abs(fx['lat']):.5f} {ns}"), ("LON", f"{abs(fx['lon']):.5f} {ew}")]
            if fx.get("alt_m") is not None:
                rows.append(("ALT", f"{fx['alt_m'] * 3.28084:.0f} ft"))
            if (fx.get("speed_kmh") or 0) > 3:
                hd = f" @ {fx['course']:.0f}\u00b0" if fx.get("course") is not None else ""
                rows.append(("SPD", f"{fx['speed_kmh'] * 0.621371:.0f} mph{hd}"))
        u = fx.get("utc")
        if u and len(u) >= 6:
            rows.append(("UTC", f"{u[0:2]}:{u[2:4]}:{u[4:6]}"))
        x1, y1, lh = w - 12, 12, 16
        x0 = x1 - 250
        y2 = y1 + 26 + lh * len(rows)
        c.create_rectangle(x0, y1, x1, y2, fill="#111418", outline=col, width=2, tags="gpspanel")
        c.create_text(x0 + 10, y1 + 12, text="ROADMATE GPS", anchor="w", fill=col,
                      font=("DejaVu Sans Mono", 10, "bold"), tags="gpspanel")
        for i, (k, v) in enumerate(rows):
            y = y1 + 30 + i * lh
            c.create_text(x0 + 10, y, text=k, anchor="w", fill="#8a929c", font=("DejaVu Sans Mono", 9, "bold"), tags="gpspanel")
            c.create_text(x0 + 56, y, text=v, anchor="w", fill="#f2f2f2", font=("DejaVu Sans Mono", 9, "bold"), tags="gpspanel")

    def _draw_gps_marker(self, c, cx, cy, w, h):
        if not self._gps:
            return
        fx = self._gps.latest()
        if fx.get("lat") is None:
            return
        px, py = self._ll_to_screen(fx["lat"], fx["lon"], cx, cy, w, h)
        if not (-30 <= px <= w + 30 and -30 <= py <= h + 30):
            return
        live = fx["has_fix"]
        col = "#1e88e5" if live else "#8d99ae"
        c.create_oval(px - 16, py - 16, px + 16, py + 16, outline=col, width=2)
        if live and fx.get("course") is not None and (fx.get("speed_kmh") or 0) > 3:
            a = math.radians(fx["course"])
            c.create_line(px, py, px + 30 * math.sin(a), py - 30 * math.cos(a), fill=col, width=4, arrow="last")
        c.create_oval(px - 7, py - 7, px + 7, py + 7, fill=col, outline="#ffffff", width=3)
        label = "YOU" if live else "LAST FIX"
        c.create_text(px + 13, py + 13, text=label, anchor="nw", fill="#111418", font=("DejaVu Sans", 9, "bold"))
        c.create_text(px + 12, py + 12, text=label, anchor="nw", fill=col, font=("DejaVu Sans", 9, "bold"))

    def _init_db(self):
        try:
            self.maps_dir.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(str(self.tiles_db)) as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS tiles (z INT, x INT, y INT, png BLOB, PRIMARY KEY (z, x, y))")
                conn.commit()
        except Exception:
            pass

    def _build_ui(self):
        bar = tk.Frame(self, bg="#1b1f24", pady=4, padx=6)
        bar.pack(fill="x")

        tk.Label(bar, text="Search:", font=("DejaVu Sans", 10, "bold"),
                 bg="#1b1f24", fg="#f2f2f2").pack(side="left", padx=(2, 4))
        self.search_var = tk.StringVar()
        ent = tk.Entry(bar, textvariable=self.search_var, font=("DejaVu Sans", 10),
                       width=18, bg="#262c34", fg="#ffffff", insertbackground="white")
        ent.pack(side="left", padx=2)
        ent.bind("<Return>", lambda e: self.search_place())
        tk.Button(bar, text="Go", font=("DejaVu Sans", 9, "bold"), bg="#00a896", fg="white",
                  command=self.search_place, padx=6).pack(side="left", padx=(2, 8))

        for label, lat, lon, z in [
            ("US + Mexico", 31.5, -99.5, 4),
            ("Southeast", 34.2, -83.5, 6),
            ("TX / Border", 28.8, -100.5, 6),
            ("Mexico", 22.5, -101.5, 5),
            ("US West", 38.5, -114.5, 5),
        ]:
            tk.Button(bar, text=label, font=("DejaVu Sans", 9), bg="#2b313a", fg="#e0e6ed",
                      command=lambda la=lat, lo=lon, zm=z: self.jump_to(la, lo, zm),
                      padx=5).pack(side="left", padx=2)

        tk.Button(bar, text="Cache Area Offline", font=("DejaVu Sans", 9, "bold"), bg="#3aa655", fg="white",
                  command=self.cache_current_area, padx=6).pack(side="left", padx=(8, 2))

        self.gps_btn = tk.Button(bar, text="GPS", font=("DejaVu Sans", 9, "bold"), bg="#5a189a", fg="white",
                                 command=self.gps_center, padx=6)
        self.gps_btn.pack(side="right", padx=(2, 8))
        tk.Button(bar, text=" + ", font=("DejaVu Sans", 11, "bold"), bg="#2d7dd2", fg="white",
                  command=lambda: self.change_zoom(1)).pack(side="right", padx=2)
        tk.Button(bar, text=" - ", font=("DejaVu Sans", 11, "bold"), bg="#2d7dd2", fg="white",
                  command=lambda: self.change_zoom(-1)).pack(side="right", padx=2)
        self.zoom_lbl = tk.Label(bar, text="Z5", font=("DejaVu Sans", 10, "bold"),
                                 bg="#1b1f24", fg="#9cc9ff", width=4)
        self.zoom_lbl.pack(side="right", padx=4)

        self.canvas = tk.Canvas(self, bg="#d8d5c8", highlightthickness=1, highlightbackground="#2b313a",
                                cursor="fleur")
        self.canvas.pack(fill="both", expand=True)

        bot = tk.Frame(self, bg="#1b1f24", pady=3, padx=8)
        bot.pack(fill="x")
        self.coord_lbl = tk.Label(bot, text="Drag to pan • Scroll wheel or +/- to zoom (Z3–Z15)",
                                  font=("DejaVu Sans", 10), bg="#1b1f24", fg="#f2f2f2", anchor="w")
        self.coord_lbl.pack(side="left")
        self.pack_lbl = tk.Label(bot, text="", font=("DejaVu Sans", 10), bg="#1b1f24", fg="#9cc9ff", anchor="e")
        self.pack_lbl.pack(side="right")
        self.gps_lbl = tk.Label(bot, text="GPS: no device", font=("DejaVu Sans", 10, "bold"),
                                bg="#1b1f24", fg="#f4a261", anchor="e")
        self.gps_lbl.pack(side="right", padx=(8, 12))

        self.canvas.bind("<Configure>", lambda e: self.redraw())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Motion>", self._on_hover)
        self.canvas.bind("<Button-4>", lambda e: self._on_wheel(e, 1))
        self.canvas.bind("<Button-5>", lambda e: self._on_wheel(e, -1))
        self.canvas.bind("<MouseWheel>", lambda e: self._on_wheel(e, 1 if e.delta > 0 else -1))

    # --------------------------------------------------------- background tile workers
    def _tile_worker(self):
        local_pm = PMTilesArchive(self.pmtiles_path)
        while True:
            z, tx, ty = self._dl_queue.get()
            try:
                data = None
                # 1. Always render 100% offline from us-mexico.pmtiles first!
                if self.pmtiles_path.exists():
                    mvt = local_pm.get_tile(z, tx, ty)
                    if mvt:
                        data = render_mvt_to_png(mvt, z)
                # 2. Only fall back to network if pmtiles had no tile for this coordinate
                if not data and self.online_tile_templates:
                    data = fetch_tile_bytes(z, tx, ty, self.online_tile_templates)
                if data:
                    with sqlite3.connect(str(self.tiles_db), timeout=10) as conn:
                        conn.execute("INSERT OR REPLACE INTO tiles (z, x, y, png) VALUES (?, ?, ?, ?)",
                                     (z, tx, ty, data))
                        conn.commit()
                    self._raw_cache[(z, tx, ty)] = data
                    self._ready_queue.put((z, tx, ty))
            except Exception:
                pass
            finally:
                self._in_flight.discard((z, tx, ty))
                self._dl_queue.task_done()

    def _poll_ready_tiles(self):
        dirty = False
        try:
            while True:
                z, tx, ty = self._ready_queue.get_nowait()
                # Clear any scaled fallback for this tile so the sharp exact tile renders
                self._photo_cache.pop((z, tx, ty, False), None)
                if z == self.zoom:
                    dirty = True
        except queue.Empty:
            pass
        if dirty and self.winfo_ismapped():
            self.redraw()
        self.after(150, self._poll_ready_tiles)

    def _get_raw_tile_bytes(self, z, tx, ty):
        key = (z, tx, ty)
        if key in self._raw_cache:
            return self._raw_cache[key]
        if not self.tiles_db.exists():
            return None
        try:
            with sqlite3.connect(str(self.tiles_db), timeout=5) as conn:
                row = conn.execute("SELECT png FROM tiles WHERE z=? AND x=? AND y=?", (z, tx, ty)).fetchone()
                if row and row[0]:
                    data = bytes(row[0])
                    if len(self._raw_cache) > 400:
                        self._raw_cache.clear()
                    self._raw_cache[key] = data
                    return data
        except Exception:
            pass
        return None

    def _get_tile_photo(self, z, tx, ty):
        """Return (tk.PhotoImage, is_exact). If exact tile is missing, queue download and
        return a cropped/scaled parent tile so the map never goes blank on zoom-in."""
        n_tiles = 2 ** z
        if tx < 0 or ty < 0 or tx >= n_tiles or ty >= n_tiles:
            return None, True

        # 1. Exact tile already in PhotoImage cache?
        if (z, tx, ty, True) in self._photo_cache:
            return self._photo_cache[(z, tx, ty, True)], True

        # 2. Exact tile in SQLite DB?
        raw = self._get_raw_tile_bytes(z, tx, ty)
        if raw:
            try:
                img = tk.PhotoImage(data=raw)
                if len(self._photo_cache) > 400:
                    self._photo_cache.clear()
                self._photo_cache[(z, tx, ty, True)] = img
                return img, True
            except Exception:
                pass

        # 3. Queue background download for this high-zoom tile
        if (z, tx, ty) not in self._in_flight and self._dl_queue.qsize() < 64:
            self._in_flight.add((z, tx, ty))
            self._dl_queue.put((z, tx, ty))

        # 4. Fallback: crop and scale nearest cached parent tile (z-1 down to 3) using PIL
        if (z, tx, ty, False) in self._photo_cache:
            return self._photo_cache[(z, tx, ty, False)], False

        if Image is not None:
            for pz in range(z - 1, 2, -1):
                scale = 2 ** (z - pz)
                ptx, pty = tx // scale, ty // scale
                praw = self._get_raw_tile_bytes(pz, ptx, pty)
                if praw:
                    try:
                        pim = Image.open(io.BytesIO(praw)).convert("RGB")
                        sub_sz = max(1, 256 // scale)
                        ox = (tx % scale) * sub_sz
                        oy = (ty % scale) * sub_sz
                        crop = pim.crop((ox, oy, min(256, ox + sub_sz), min(256, oy + sub_sz)))
                        up = crop.resize((256, 256), Image.BILINEAR)
                        buf = io.BytesIO()
                        up.save(buf, format="PNG")
                        img = tk.PhotoImage(data=buf.getvalue())
                        self._photo_cache[(z, tx, ty, False)] = img
                        return img, False
                    except Exception:
                        break
        return None, False

    def cache_current_area(self):
        """Queue tiles for current viewport at zoom levels z, z+1, z+2 into topo-tiles.sqlite."""
        w = max(200, self.canvas.winfo_width())
        h = max(160, self.canvas.winfo_height())
        cx = lon_to_x(self.center_lon, self.zoom)
        cy = lat_to_y(self.center_lat, self.zoom)
        lon_min = x_to_lon(cx - w / 2.0, self.zoom)
        lon_max = x_to_lon(cx + w / 2.0, self.zoom)
        lat_max = y_to_lat(cy - h / 2.0, self.zoom)
        lat_min = y_to_lat(cy + h / 2.0, self.zoom)

        queued = 0
        for tz in range(self.zoom, min(15, self.zoom + 3)):
            x0, x1 = lon_to_tile_x(lon_min, tz), lon_to_tile_x(lon_max, tz)
            y0, y1 = lat_to_tile_y(lat_max, tz), lat_to_tile_y(lat_min, tz)
            for tx in range(x0, x1 + 1):
                for ty in range(y0, y1 + 1):
                    if queued >= 180:
                        break
                    if not self._get_raw_tile_bytes(tz, tx, ty) and (tz, tx, ty) not in self._in_flight:
                        self._in_flight.add((tz, tx, ty))
                        self._dl_queue.put((tz, tx, ty))
                        queued += 1
        self.pack_lbl.configure(text=f"Caching {queued} high-detail topo tiles for offline use...")

    # --------------------------------------------------------- navigation & interaction
    def jump_to(self, lat, lon, zoom=None):
        self.center_lat = max(12.0, min(52.0, float(lat)))
        self.center_lon = max(-130.0, min(-64.0, float(lon)))
        if zoom is not None:
            self.zoom = max(3, min(15, int(zoom)))
        self.redraw()

    def change_zoom(self, delta):
        self.zoom = max(3, min(15, self.zoom + delta))
        self.redraw()

    def search_place(self):
        q = self.search_var.get().strip()
        if not q:
            return
        if "," in q:
            parts = [p.strip() for p in q.split(",")]
            try:
                la, lo = float(parts[0]), float(parts[1])
                self._selected_place = {"name": f"GPS ({la:.4f}, {lo:.4f})", "lat": la, "lon": lo,
                                        "elev_m": estimate_elevation_m(la, lo), "routes": "Custom Waypoint"}
                self.jump_to(la, lo, max(self.zoom, 10))
                return
            except ValueError:
                pass
        ql = q.lower()
        for pl in BUILTIN_PLACES:
            names = [pl["name"].lower()] + [a.lower() for a in pl.get("aliases", [])]
            if any(ql in n or n in ql for n in names):
                self._selected_place = pl
                self.jump_to(pl["lat"], pl["lon"], max(self.zoom, 9))
                return

    def _on_press(self, event):
        self._drag_start = (event.x, event.y, lon_to_x(self.center_lon, self.zoom), lat_to_y(self.center_lat, self.zoom))
        self._gps_stop_follow()

    def _on_drag(self, event):
        if not self._drag_start:
            return
        sx, sy, cx0, cy0 = self._drag_start
        nx = cx0 - (event.x - sx)
        ny = cy0 - (event.y - sy)
        self.center_lon = max(-132.0, min(-62.0, x_to_lon(nx, self.zoom)))
        self.center_lat = max(12.0, min(52.0, y_to_lat(ny, self.zoom)))
        self.redraw()

    def _on_release(self, event):
        self._drag_start = None

    def _on_wheel(self, event, delta):
        w = max(1, self.canvas.winfo_width())
        h = max(1, self.canvas.winfo_height())
        cx = lon_to_x(self.center_lon, self.zoom)
        cy = lat_to_y(self.center_lat, self.zoom)
        mouse_lon = x_to_lon(cx + (event.x - w / 2.0), self.zoom)
        mouse_lat = y_to_lat(cy + (event.y - h / 2.0), self.zoom)
        new_z = max(3, min(15, self.zoom + delta))
        if new_z == self.zoom:
            return
        self.zoom = new_z
        mx_new = lon_to_x(mouse_lon, self.zoom)
        my_new = lat_to_y(mouse_lat, self.zoom)
        self.center_lon = max(-132.0, min(-62.0, x_to_lon(mx_new - (event.x - w / 2.0), self.zoom)))
        self.center_lat = max(12.0, min(52.0, y_to_lat(my_new - (event.y - h / 2.0), self.zoom)))
        self.redraw()

    def _on_hover(self, event):
        w = max(1, self.canvas.winfo_width())
        h = max(1, self.canvas.winfo_height())
        cx = lon_to_x(self.center_lon, self.zoom)
        cy = lat_to_y(self.center_lat, self.zoom)
        lon = x_to_lon(cx + (event.x - w / 2.0), self.zoom)
        lat = y_to_lat(cy + (event.y - h / 2.0), self.zoom)
        elev_m = estimate_elevation_m(lat, lon)
        elev_ft = int(elev_m * 3.28084)
        self.coord_lbl.configure(
            text=f"Cursor GPS: {lat:.4f}° N, {lon:.4f}° W   |   Elev: {elev_ft:,} ft ({elev_m:,} m)   |   Zoom: Z{self.zoom}"
        )

    def _ll_to_screen(self, lat, lon, cx, cy, w, h):
        px = lon_to_x(lon, self.zoom) - cx + (w / 2.0)
        py = lat_to_y(lat, self.zoom) - cy + (h / 2.0)
        return px, py

    def redraw(self):
        c = self.canvas
        c.delete("all")
        w = max(200, c.winfo_width())
        h = max(160, c.winfo_height())
        cx = lon_to_x(self.center_lon, self.zoom)
        cy = lat_to_y(self.center_lat, self.zoom)
        self.zoom_lbl.configure(text=f"Z{self.zoom}")

        # 1. Draw Raster Topographic Tiles (exact or parent-scaled fallback)
        tx_min = int((cx - w / 2.0) // 256)
        tx_max = int((cx + w / 2.0) // 256)
        ty_min = int((cy - h / 2.0) // 256)
        ty_max = int((cy + h / 2.0) // 256)
        loading_count = 0
        for tx in range(tx_min, tx_max + 1):
            for ty in range(ty_min, ty_max + 1):
                img, is_exact = self._get_tile_photo(self.zoom, tx, ty)
                sx = tx * 256 - cx + (w / 2.0)
                sy = ty * 256 - cy + (h / 2.0)
                if img is not None:
                    c.create_image(sx, sy, image=img, anchor="nw")
                if not is_exact:
                    loading_count += 1

        # 2. Cities & Border Crossings Marker Overlay
        for pl in BUILTIN_PLACES:
            px, py = self._ll_to_screen(pl["lat"], pl["lon"], cx, cy, w, h)
            if -40 <= px <= w + 40 and -40 <= py <= h + 40:
                is_sel = self._selected_place and self._selected_place["name"] == pl["name"]
                r = 6 if is_sel else 4
                col = "#c4161c" if is_sel else "#1d3557"
                c.create_oval(px - r, py - r, px + r, py + r, fill=col, outline="#ffffff", width=2)
                if self.zoom <= 7 or is_sel:
                    short_name = pl["name"].split(",")[0]
                    c.create_text(px + 9, py - 7, text=short_name, anchor="w",
                                  fill="#111418", font=("DejaVu Sans", 9, "bold"))
                    c.create_text(px + 8, py - 8, text=short_name, anchor="w",
                                  fill="#c4161c" if is_sel else "#f8f9fa",
                                  font=("DejaVu Sans", 9, "bold"))

        # 2b. Live GPS position + ROADMATE GPS status panel (IroncladGo bridge)
        self._draw_gps_marker(c, cx, cy, w, h)
        self._draw_gps_panel(c, w)

        # 3. Selected Place Info Box
        if self._selected_place:
            sp = self._selected_place
            ft = int(sp["elev_m"] * 3.28084)
            info = f"{sp['name']}\nGPS: {sp['lat']:.4f}, {sp['lon']:.4f}  |  Elev: {ft:,} ft ({sp['elev_m']} m)\nRoutes: {sp.get('routes', 'N/A')}"
            c.create_rectangle(14, h - 78, 430, h - 14, fill="#111418", outline="#00a896", width=2)
            c.create_text(24, h - 46, text=info, anchor="w", fill="#f2f2f2", font=("DejaVu Sans", 9, "bold"))

        # 4. Map Scale Bar (bottom right)
        km_per_px = (40075.016686 * math.cos(math.radians(self.center_lat))) / (256.0 * (2 ** self.zoom))
        bar_km = 500 if self.zoom <= 4 else (200 if self.zoom == 5 else (100 if self.zoom == 6 else (50 if self.zoom == 7 else (20 if self.zoom == 8 else (5 if self.zoom <= 10 else 1)))))
        bar_px = max(40, min(220, int(bar_km / max(0.0001, km_per_px))))
        bar_mi = round(bar_km * 0.621371, 1)
        bx2 = w - 20
        bx1 = bx2 - bar_px
        by = h - 22
        c.create_rectangle(bx1 - 8, by - 18, bx2 + 8, by + 8, fill="#111418", outline="#495057")
        c.create_line(bx1, by, bx2, by, fill="#ffffff", width=3)
        c.create_line(bx1, by - 5, bx1, by + 5, fill="#ffffff", width=2)
        c.create_line(bx2, by - 5, bx2, by + 5, fill="#ffffff", width=2)
        c.create_text((bx1 + bx2) / 2, by - 9, text=f"{bar_km} km / {bar_mi} mi", fill="#f2f2f2", font=("DejaVu Sans", 8, "bold"))

        # Status readout & automatic background pre-caching of deeper zoom levels
        qsz = len(self._in_flight)
        if qsz > 0:
            self.pack_lbl.configure(text=f"Auto-saving {qsz} detailed topo tiles to offline DB...")
        else:
            self.pack_lbl.configure(text="All visible + deeper topo tiles auto-saved offline")

        if self._auto_cache_after_id is not None:
            try:
                self.after_cancel(self._auto_cache_after_id)
            except Exception:
                pass
        self._auto_cache_after_id = self.after(700, self._auto_prefetch_deeper)

    def _auto_prefetch_deeper(self):
        """Automatically pre-cache z+1 and z+2 tiles for the current view in the background."""
        self._auto_cache_after_id = None
        if not self.winfo_ismapped() or self._dl_queue.qsize() > 30:
            return
        w = max(200, self.canvas.winfo_width())
        h = max(160, self.canvas.winfo_height())
        cx = lon_to_x(self.center_lon, self.zoom)
        cy = lat_to_y(self.center_lat, self.zoom)
        lon_min = x_to_lon(cx - w / 3.0, self.zoom)
        lon_max = x_to_lon(cx + w / 3.0, self.zoom)
        lat_max = y_to_lat(cy - h / 3.0, self.zoom)
        lat_min = y_to_lat(cy + h / 3.0, self.zoom)
        queued = 0
        for tz in range(self.zoom + 1, min(15, self.zoom + 3)):
            x0, x1 = lon_to_tile_x(lon_min, tz), lon_to_tile_x(lon_max, tz)
            y0, y1 = lat_to_tile_y(lat_max, tz), lat_to_tile_y(lat_min, tz)
            for tx in range(x0, x1 + 1):
                for ty in range(y0, y1 + 1):
                    if queued >= 48:
                        return
                    if not self._get_raw_tile_bytes(tz, tx, ty) and (tz, tx, ty) not in self._in_flight:
                        self._in_flight.add((tz, tx, ty))
                        self._dl_queue.put((tz, tx, ty))
                        queued += 1
