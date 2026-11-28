"""Offline Maps & Gazetteer handler for IRONCLAD Voice (US Lower 48 + Mexico).

Searches local map packs (.pmtiles, .mbtiles, .osm.pbf, .gpx) in ~/OfflineLibrary/maps,
looks up offline coordinates/elevations/highways from the built-in US & Mexico gazetteer
(plus ~/OfflineLibrary/maps/gazetteer.json if present), and can open the local map viewer.
"""
import json
import math
import os
from pathlib import Path

from .config import expand
from .lang import norm

# Built-in offline emergency & regional gazetteer (US Lower 48 + Mexico hubs & corridors)
BUILTIN_PLACES = [
    {"name": "Atlanta, Georgia, USA", "aliases": ["atlanta", "ga", "georgia"], "lat": 33.7490, "lon": -84.3880, "elev_m": 320, "routes": "I-75, I-85, I-20"},
    {"name": "Charlotte, North Carolina, USA", "aliases": ["charlotte", "nc", "north carolina"], "lat": 35.2271, "lon": -80.8431, "elev_m": 229, "routes": "I-77, I-85"},
    {"name": "Nashville, Tennessee, USA", "aliases": ["nashville", "tn", "tennessee"], "lat": 36.1627, "lon": -86.7816, "elev_m": 182, "routes": "I-40, I-65, I-24"},
    {"name": "Dallas / Fort Worth, Texas, USA", "aliases": ["dallas", "fort worth", "dfw", "tx", "texas"], "lat": 32.7767, "lon": -96.7970, "elev_m": 131, "routes": "I-35E, I-20, I-30, I-45"},
    {"name": "Houston, Texas, USA", "aliases": ["houston"], "lat": 29.7604, "lon": -95.3698, "elev_m": 15, "routes": "I-10, I-45, I-69"},
    {"name": "San Antonio, Texas, USA", "aliases": ["san antonio"], "lat": 29.4241, "lon": -98.4936, "elev_m": 198, "routes": "I-10, I-35, I-37"},
    {"name": "El Paso, Texas / Ciudad Juárez, Chihuahua", "aliases": ["el paso", "juarez", "ciudad juarez", "chihuahua border"], "lat": 31.7619, "lon": -106.4850, "elev_m": 1140, "routes": "I-10, US-54, MX-45"},
    {"name": "Laredo, Texas / Nuevo Laredo, Tamaulipas", "aliases": ["laredo", "nuevo laredo", "tamaulipas"], "lat": 27.5036, "lon": -99.5076, "elev_m": 134, "routes": "I-35, US-83, MX-85D"},
    {"name": "McAllen / Reynosa Border Crossing", "aliases": ["mcallen", "reynosa"], "lat": 26.2034, "lon": -98.2300, "elev_m": 37, "routes": "I-2, US-281, MX-40D"},
    {"name": "Tucson / Nogales Border Corridor, Arizona / Sonora", "aliases": ["tucson", "nogales", "sonora", "arizona"], "lat": 31.3404, "lon": -110.9342, "elev_m": 1179, "routes": "I-19, I-10, MX-15"},
    {"name": "San Diego, California / Tijuana, Baja California", "aliases": ["san diego", "tijuana", "baja", "baja california"], "lat": 32.5420, "lon": -117.0290, "elev_m": 20, "routes": "I-5, I-8, MX-1, MX-2D"},
    {"name": "Monterrey, Nuevo León, México", "aliases": ["monterrey", "nuevo leon"], "lat": 25.6866, "lon": -100.3161, "elev_m": 540, "routes": "MX-85, MX-40, MX-57"},
    {"name": "Ciudad de México (CDMX), México", "aliases": ["mexico city", "ciudad de mexico", "cdmx", "df"], "lat": 19.4326, "lon": -99.1332, "elev_m": 2240, "routes": "MX-57D, MX-95D, MX-150D"},
    {"name": "Guadalajara, Jalisco, México", "aliases": ["guadalajara", "jalisco"], "lat": 20.6597, "lon": -103.3496, "elev_m": 1566, "routes": "MX-15D, MX-54D, MX-80D"},
    {"name": "Querétaro, Querétaro, México", "aliases": ["queretaro"], "lat": 20.5888, "lon": -100.3899, "elev_m": 1820, "routes": "MX-57D, MX-45D"},
    {"name": "Puebla, Puebla, México", "aliases": ["puebla"], "lat": 19.0414, "lon": -98.2063, "elev_m": 2135, "routes": "MX-150D, MX-140D"},
    {"name": "Mérida, Yucatán, México", "aliases": ["merida", "yucatan", "cancun"], "lat": 20.9674, "lon": -89.5926, "elev_m": 10, "routes": "MX-180, MX-261"},
    {"name": "Chihuahua, Chihuahua, México", "aliases": ["chihuahua"], "lat": 28.6353, "lon": -106.0889, "elev_m": 1415, "routes": "MX-45, MX-16"},
    {"name": "Hermosillo, Sonora, México", "aliases": ["hermosillo"], "lat": 29.0729, "lon": -110.9559, "elev_m": 210, "routes": "MX-15, MX-16"},
    {"name": "Denver, Colorado, USA", "aliases": ["denver", "colorado"], "lat": 39.7392, "lon": -104.9903, "elev_m": 1609, "routes": "I-25, I-70"},
    {"name": "Phoenix, Arizona, USA", "aliases": ["phoenix"], "lat": 33.4484, "lon": -112.0740, "elev_m": 331, "routes": "I-10, I-17"},
    {"name": "Miami, Florida, USA", "aliases": ["miami", "florida"], "lat": 25.7617, "lon": -80.1918, "elev_m": 2, "routes": "I-95, I-75"},
    {"name": "Chicago, Illinois, USA", "aliases": ["chicago", "illinois"], "lat": 41.8781, "lon": -87.6298, "elev_m": 181, "routes": "I-90, I-94, I-55, I-80"},
    {"name": "Seattle, Washington, USA", "aliases": ["seattle", "washington"], "lat": 47.6062, "lon": -122.3321, "elev_m": 53, "routes": "I-5, I-90"},
]


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def bearing_deg(lat1, lon1, lat2, lon2):
    """Initial compass bearing from point 1 to point 2, 0-360."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


COMPASS_EN = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"]
COMPASS_ES = ["norte", "noreste", "este", "sureste", "sur", "suroeste", "oeste", "noroeste"]


def compass(deg, lang="en"):
    names = COMPASS_ES if lang == "es" else COMPASS_EN
    return names[int(((deg % 360) + 22.5) // 45) % 8]


class OfflineMaps:
    def __init__(self, cfg):
        self.cfg = cfg
        self.maps_dir = Path(expand(cfg.get("maps_dir", "~/OfflineLibrary/maps")))
        self.places = list(BUILTIN_PLACES)
        gaz = self.maps_dir / "gazetteer.json"
        if gaz.exists():
            try:
                extra = json.loads(gaz.read_text(encoding="utf-8"))
                if isinstance(extra, list):
                    self.places.extend(extra)
            except Exception:
                pass

    def installed_packs(self):
        if not self.maps_dir.exists():
            return []
        exts = (".pmtiles", ".mbtiles", ".pbf", ".gpx", ".geojson", ".sqlite", ".obf", ".mwm")
        out = []
        for p in sorted(self.maps_dir.iterdir()):
            if p.is_file() and any(p.name.lower().endswith(e) for e in exts):
                mb = p.stat().st_size / (1024 * 1024)
                out.append(f"{p.name} ({mb:.1f} MB)")
        return out

    def search_places(self, query):
        q = norm(query)
        hits = []
        for pl in self.places:
            names = [norm(pl["name"])] + [norm(a) for a in pl.get("aliases", [])]
            if any(n in q or q in n for n in names if n):
                hits.append(pl)
        return hits

    def nearest_place(self, lat, lon):
        best = None
        for pl in self.places:
            d = haversine_km(lat, lon, pl["lat"], pl["lon"])
            if best is None or d < best[0]:
                best = (d, pl)
        return best

    def format_position(self, fx, lang="en"):
        """'Where am I?' answer from a gps.GpsFeed.latest() snapshot."""
        if not fx or not fx.get("has_fix"):
            state = (fx or {}).get("state", "no device")
            if lang == "es":
                return (f"Sin posición GPS todavía ({state}).\n"
                        "Inicie GPS BRIDGE en el IroncladGo y conéctelo por USB; al aire libre tarda unos minutos.",
                        "Todavía no tengo posición GPS.")
            return (f"No GPS fix yet ({state}).\n"
                    "Start GPS BRIDGE on the IroncladGo and plug it in by USB; outdoors a first fix can take a few minutes.",
                    "I don't have a GPS fix yet.")
        lat, lon = fx["lat"], fx["lon"]
        lines = [f"{lat:.5f}, {lon:.5f}"]
        spk = ""
        near = self.nearest_place(lat, lon)
        if near:
            km, pl = near
            mi = km * 0.621371
            frm = compass(bearing_deg(pl["lat"], pl["lon"], lat, lon), lang)
            city = pl["name"].split(",")[0]
            if lang == "es":
                lines.append(f"• A {km:.0f} km ({mi:.0f} mi) al {frm} de {pl['name']}")
                spk = f"Está a {km:.0f} kilómetros al {frm} de {city}."
            else:
                lines.append(f"• {mi:.0f} mi ({km:.0f} km) {frm} of {pl['name']}")
                spk = f"You are about {mi:.0f} miles {frm} of {city}."
        if fx.get("alt_m") is not None:
            lines.append(f"• {'Altitud' if lang == 'es' else 'Altitude'}: {fx['alt_m'] * 3.28084:.0f} ft ({fx['alt_m']:.0f} m)")
        if (fx.get("speed_kmh") or 0) > 3:
            mph = fx["speed_kmh"] * 0.621371
            hd = compass(fx["course"], lang) if fx.get("course") is not None else ""
            lines.append(f"• {'Velocidad' if lang == 'es' else 'Speed'}: {mph:.0f} mph ({fx['speed_kmh']:.0f} km/h) {hd}".rstrip())
        lines.append(f"• GPS: {fx.get('sats', 0)} {'satélites' if lang == 'es' else 'satellites'}")
        head = "Su ubicación" if lang == "es" else "Your location"
        return head + "\n" + "\n".join(lines), spk or ("Tengo su posición." if lang == "es" else "I have your position.")

    def format_response(self, query, lang="en"):
        packs = self.installed_packs()
        hits = self.search_places(query)
        if len(hits) >= 2:
            p1, p2 = hits[0], hits[1]
            km = haversine_km(p1["lat"], p1["lon"], p2["lat"], p2["lon"])
            mi = km * 0.621371
            if lang == "es":
                disp = (f"Distancia en línea recta: {p1['name']} -> {p2['name']}\n"
                        f"• {km:.0f} km ({mi:.0f} millas)\n"
                        f"• {p1['name']}: {p1['lat']:.4f}, {p1['lon']:.4f} (Rutas: {p1['routes']})\n"
                        f"• {p2['name']}: {p2['lat']:.4f}, {p2['lon']:.4f} (Rutas: {p2['routes']})")
                spk = f"De {p1['name']} a {p2['name']} son {km:.0f} kilómetros o {mi:.0f} millas."
            else:
                disp = (f"Straight-line distance: {p1['name']} -> {p2['name']}\n"
                        f"• {mi:.0f} miles ({km:.0f} km)\n"
                        f"• {p1['name']}: {p1['lat']:.4f}, {p1['lon']:.4f} (Routes: {p1['routes']})\n"
                        f"• {p2['name']}: {p2['lat']:.4f}, {p2['lon']:.4f} (Routes: {p2['routes']})")
                spk = f"From {p1['name']} to {p2['name']} is {mi:.0f} miles, or {km:.0f} kilometers."
            return disp, spk

        if len(hits) == 1:
            p = hits[0]
            ft = int(p["elev_m"] * 3.28084)
            if lang == "es":
                disp = (f"{p['name']}\n"
                        f"• Coordenadas GPS: {p['lat']:.4f}, {p['lon']:.4f}\n"
                        f"• Elevación: {p['elev_m']} m ({ft} pies)\n"
                        f"• Corredores principales: {p['routes']}")
                spk = f"{p['name']}. Coordenadas {p['lat']:.2f}, {p['lon']:.2f}. Rutas principales: {p['routes']}."
            else:
                disp = (f"{p['name']}\n"
                        f"• GPS Coordinates: {p['lat']:.4f}, {p['lon']:.4f}\n"
                        f"• Elevation: {ft} ft ({p['elev_m']} m)\n"
                        f"• Major Routes: {p['routes']}")
                spk = f"{p['name']}. Coordinates {p['lat']:.2f}, {p['lon']:.2f}. Major routes: {p['routes']}."
            if packs:
                disp += "\n• Map packs: " + ", ".join(packs[:4])
            else:
                disp += "\n• Map packs: Base gazetteer active. Run ~/OfflineLibrary/maps/download-us-mexico-maps.sh to download full US + Mexico street tiles."
            return disp, spk

        # General status if no specific city matched
        if packs:
            pack_str = ", ".join(packs)
            if lang == "es":
                return f"Mapas sin conexión instalados:\n{pack_str}", "Mapas sin conexión listos."
            return f"Installed offline map packs:\n{pack_str}", "Offline map packs are ready."
        if lang == "es":
            return ("Índice base de EE. UU. y México activo (coordenadas y carreteras).\n"
                    "Los mapas detallados de calles (12 GB) aún no están descargados.\n"
                    "Ejecute ~/OfflineLibrary/maps/download-us-mexico-maps.sh cuando quiera descargarlos."), \
                   "El índice de coordenadas de Estados Unidos y México está activo. Los mapas detallados de calles están listos para descargarse."
        return ("US Lower 48 & Mexico coordinate/highway index is active.\n"
                "Full street map tiles (~12 GB) are not downloaded yet.\n"
                "Run ~/OfflineLibrary/maps/download-us-mexico-maps.sh whenever you want to download them."), \
               "The US and Mexico coordinate index is active. Full street map tiles are ready to download whenever you want them."
