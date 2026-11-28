"""Pure-Python PMTiles v3 reader + Mapbox Vector Tile (MVT) decoder + PIL 256x256 tile renderer.

Reads ~/OfflineLibrary/maps/us-mexico.pmtiles (or any *.pmtiles in ~/OfflineLibrary/maps/)
100% offline with zero external servers or Docker containers, decodes water, parks, buildings,
highways, side streets, and place/street labels for any (z, x, y) tile up to Zoom 15+,
and renders a 256x256 PNG image on the fly for Tkinter.
"""
import gzip
import io
import math
import struct
import sys
import zlib
from pathlib import Path

if "/usr/lib/python3/dist-packages" not in sys.path:
    sys.path.append("/usr/lib/python3/dist-packages")
try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # no Pillow: the map view still starts; offline PNG rendering is then unavailable
    Image = ImageDraw = ImageFont = None


# --------------------------------------------------------- PMTiles v3 Z/X/Y -> TileID (Hilbert curve)
def _rot(n, x, y, rx, ry):
    if ry == 0:
        if rx == 1:
            x = n - 1 - x
            y = n - 1 - y
        x, y = y, x
    return x, y


def zxy_to_tile_id(z, x, y):
    if z == 0:
        return 0
    acc = ((4 ** z) - 1) // 3
    n = 1 << z
    rx = ry = d = 0
    s = n >> 1
    tx, ty = x, y
    while s > 0:
        rx = 1 if (tx & s) > 0 else 0
        ry = 1 if (ty & s) > 0 else 0
        d += s * s * ((3 * rx) ^ ry)
        tx, ty = _rot(s, tx, ty, rx, ry)
        s >>= 1
    return acc + d


def _read_varint(buf, pos):
    shift = 0
    result = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
    return result, pos


def _decompress(data, comp_type):
    if comp_type == 1:  # none
        return data
    if comp_type == 2:  # gzip
        return gzip.decompress(data)
    try:
        return zlib.decompress(data)
    except Exception:
        return data


def _deserialize_dir(raw_bytes):
    pos = 0
    n_entries, pos = _read_varint(raw_bytes, pos)
    tile_ids = []
    last_id = 0
    for _ in range(n_entries):
        delta, pos = _read_varint(raw_bytes, pos)
        last_id += delta
        tile_ids.append(last_id)
    run_lengths = []
    for _ in range(n_entries):
        rl, pos = _read_varint(raw_bytes, pos)
        run_lengths.append(rl)
    lengths = []
    for _ in range(n_entries):
        ln, pos = _read_varint(raw_bytes, pos)
        lengths.append(ln)
    offsets = []
    for i in range(n_entries):
        v, pos = _read_varint(raw_bytes, pos)
        if v == 0 and i > 0:
            offsets.append(offsets[i - 1] + lengths[i - 1])
        else:
            offsets.append(v - 1)
    return list(zip(tile_ids, offsets, lengths, run_lengths))


def _find_entry(entries, target_id):
    lo, hi = 0, len(entries) - 1
    idx = -1
    while lo <= hi:
        mid = (lo + hi) >> 1
        if entries[mid][0] <= target_id:
            idx = mid
            lo = mid + 1
        else:
            hi = mid - 1
    if idx == -1:
        return None
    tid, off, ln, rl = entries[idx]
    if rl == 0:
        return (off, ln, 0)  # leaf directory
    if target_id < tid + rl:
        return (off, ln, 1)  # tile data
    return None


class PMTilesArchive:
    """Lightweight offline reader for a local .pmtiles v3 file."""

    def __init__(self, path):
        self.path = Path(path)
        self._fp = None
        self._header = None
        self._root_entries = None
        self._leaf_cache = {}

    def _open(self):
        if self._fp is not None:
            return True
        if not self.path.exists():
            return False
        self._fp = open(self.path, "rb")
        hdr = self._fp.read(127)
        if len(hdr) < 127 or hdr[:7] != b"PMTiles":
            self._fp.close()
            self._fp = None
            return False
        root_off, root_len, meta_off, meta_len, leaf_off, leaf_len, tile_off, tile_len = struct.unpack("<8Q", hdr[8:72])
        internal_comp = hdr[97]
        tile_comp = hdr[98]
        min_z = hdr[100]
        max_z = hdr[101]
        self._header = {
            "root_off": root_off, "root_len": root_len,
            "leaf_off": leaf_off, "leaf_len": leaf_len,
            "tile_off": tile_off, "tile_len": tile_len,
            "internal_comp": internal_comp, "tile_comp": tile_comp,
            "min_z": min_z, "max_z": max_z,
        }
        self._fp.seek(root_off)
        root_raw = _decompress(self._fp.read(root_len), internal_comp)
        self._root_entries = _deserialize_dir(root_raw)
        return True

    def get_tile(self, z, x, y):
        """Return uncompressed MVT protobuf bytes for (z, x, y), or None."""
        try:
            if not self._open():
                return None
            target = zxy_to_tile_id(z, x, y)
            entries = self._root_entries
            for _ in range(4):
                hit = _find_entry(entries, target)
                if not hit:
                    return None
                off, ln, is_tile = hit
                if is_tile:
                    self._fp.seek(self._header["tile_off"] + off)
                    raw = self._fp.read(ln)
                    return _decompress(raw, self._header["tile_comp"])
                leaf_key = (off, ln)
                if leaf_key not in self._leaf_cache:
                    self._fp.seek(self._header["leaf_off"] + off)
                    leaf_raw = _decompress(self._fp.read(ln), self._header["internal_comp"])
                    if len(self._leaf_cache) > 64:
                        self._leaf_cache.clear()
                    self._leaf_cache[leaf_key] = _deserialize_dir(leaf_raw)
                entries = self._leaf_cache[leaf_key]
        except Exception:
            return None
        return None


# --------------------------------------------------------- Minimal MVT Protobuf Decoder
def _zigzag(n):
    return (n >> 1) ^ -(n & 1)


def _iter_pb_fields(buf):
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 7
        if wire_type == 0:
            val, pos = _read_varint(buf, pos)
            yield field_num, wire_type, val
        elif wire_type == 2:
            ln, pos = _read_varint(buf, pos)
            yield field_num, wire_type, buf[pos:pos + ln]
            pos += ln
        elif wire_type == 5:
            yield field_num, wire_type, buf[pos:pos + 4]
            pos += 4
        elif wire_type == 1:
            yield field_num, wire_type, buf[pos:pos + 8]
            pos += 8
        else:
            break


def _decode_packed_uints(buf):
    out = []
    pos = 0
    n = len(buf)
    while pos < n:
        v, pos = _read_varint(buf, pos)
        out.append(v)
    return out


def _decode_value(buf):
    for fnum, wtype, val in _iter_pb_fields(buf):
        if fnum == 1 and wtype == 2:
            return val.decode("utf-8", "replace")
        if fnum in (4, 5) and wtype == 0:
            return val
        if fnum == 6 and wtype == 0:
            return _zigzag(val)
        if fnum == 7 and wtype == 0:
            return bool(val)
    return None


def _decode_geometry(geom_uints, scale):
    """Return list of rings/lines [(x, y), ...] scaled to 0..256 pixels."""
    lines = []
    cur = []
    cx = cy = 0
    i = 0
    n = len(geom_uints)
    while i < n:
        cmd_int = geom_uints[i]
        i += 1
        cmd = cmd_int & 7
        count = cmd_int >> 3
        if cmd == 1:  # MoveTo
            for _ in range(count):
                if i + 1 >= n:
                    break
                if cur:
                    lines.append(cur)
                cx += _zigzag(geom_uints[i])
                cy += _zigzag(geom_uints[i + 1])
                i += 2
                cur = [(cx * scale, cy * scale)]
        elif cmd == 2:  # LineTo
            for _ in range(count):
                if i + 1 >= n:
                    break
                cx += _zigzag(geom_uints[i])
                cy += _zigzag(geom_uints[i + 1])
                i += 2
                cur.append((cx * scale, cy * scale))
        elif cmd == 7:  # ClosePath
            if cur and len(cur) >= 3:
                cur.append(cur[0])
                lines.append(cur)
                cur = []
    if cur:
        lines.append(cur)
    return lines


def decode_mvt_layers(mvt_bytes):
    """Parse MVT bytes into a dict of layer_name -> list of (geom_type, props_dict, paths)."""
    layers = {}
    for fnum, wtype, lbuf in _iter_pb_fields(mvt_bytes):
        if fnum != 3 or wtype != 2:
            continue
        lname = ""
        extent = 4096
        keys = []
        values = []
        raw_feats = []
        for lf, lw, lval in _iter_pb_fields(lbuf):
            if lf == 1 and lw == 2:
                lname = lval.decode("utf-8", "replace")
            elif lf == 2 and lw == 2:
                raw_feats.append(lval)
            elif lf == 3 and lw == 2:
                keys.append(lval.decode("utf-8", "replace"))
            elif lf == 4 and lw == 2:
                values.append(_decode_value(lval))
            elif lf == 5 and lw == 0:
                extent = max(1, lval)
        scale = 256.0 / float(extent)
        parsed_feats = []
        for fbuf in raw_feats:
            gtype = 0
            tags = []
            geom = []
            for ff, fw, fval in _iter_pb_fields(fbuf):
                if ff == 2 and fw == 2:
                    tags = _decode_packed_uints(fval)
                elif ff == 3 and fw == 0:
                    gtype = fval
                elif ff == 4 and fw == 2:
                    geom = _decode_packed_uints(fval)
            props = {}
            for j in range(0, len(tags) - 1, 2):
                k_idx, v_idx = tags[j], tags[j + 1]
                if k_idx < len(keys) and v_idx < len(values):
                    props[keys[k_idx]] = values[v_idx]
            paths = _decode_geometry(geom, scale)
            if paths:
                parsed_feats.append((gtype, props, paths))
        layers[lname] = parsed_feats
    return layers


# --------------------------------------------------------- PIL Tile Renderer
def render_mvt_to_png(mvt_bytes, z):
    """Render an uncompressed MVT tile into 256x256 PNG bytes with topographic & street styling."""
    layers = decode_mvt_layers(mvt_bytes)
    im = Image.new("RGB", (256, 256), (236, 232, 218))  # warm topographic paper base
    draw = ImageDraw.Draw(im)

    # 1. Landuse / Parks / Forests / Natural
    for lname in ("landuse", "landcover", "park", "natural"):
        for gtype, props, paths in layers.get(lname, []):
            kind = str(props.get("pmap:kind") or props.get("kind") or props.get("class") or "")
            col = (210, 228, 200) if any(k in kind for k in ("park", "forest", "wood", "grass", "nature")) else (228, 224, 210)
            if gtype == 3:
                for ring in paths:
                    if len(ring) >= 3:
                        draw.polygon(ring, fill=col)

    # 2. Water polygons & waterways
    for gtype, props, paths in layers.get("water", []):
        if gtype == 3:
            for ring in paths:
                if len(ring) >= 3:
                    draw.polygon(ring, fill=(162, 205, 232))
        elif gtype == 2:
            for line in paths:
                if len(line) >= 2:
                    draw.line(line, fill=(140, 190, 225), width=2)

    # 3. Buildings (Zoom 13+)
    if z >= 13:
        for gtype, props, paths in layers.get("buildings", []):
            if gtype == 3:
                for ring in paths:
                    if len(ring) >= 3:
                        draw.polygon(ring, fill=(214, 206, 194), outline=(192, 184, 172))

    # 4. Roads & Side Streets (Protomaps 'roads' or OpenMapTiles 'transportation')
    road_feats = layers.get("roads", []) + layers.get("transportation", [])
    # Pass 1: Minor / residential side streets & trails
    for gtype, props, paths in road_feats:
        if gtype != 2:
            continue
        kind = str(props.get("pmap:kind") or props.get("kind") or props.get("class") or "")
        if kind in ("highway", "motorway", "trunk", "primary", "secondary", "major_road", "medium_road"):
            continue
        for line in paths:
            if len(line) >= 2:
                w = 1 if z < 13 else (2 if z == 13 else (3 if z == 14 else 4))
                col = (255, 255, 255) if z >= 13 else (205, 198, 186)
                if z >= 13:
                    draw.line(line, fill=(175, 168, 156), width=w + 2)
                draw.line(line, fill=col, width=w)

    # Pass 2: Major roads, arterials, highways
    for gtype, props, paths in road_feats:
        if gtype != 2:
            continue
        kind = str(props.get("pmap:kind") or props.get("kind") or props.get("class") or "")
        if kind not in ("highway", "motorway", "trunk", "primary", "secondary", "major_road", "medium_road"):
            continue
        is_hwy = kind in ("highway", "motorway", "trunk")
        w = (3 if is_hwy else 2) if z < 11 else ((5 if is_hwy else 3) if z < 14 else (7 if is_hwy else 5))
        fill_col = (238, 148, 92) if is_hwy else (252, 214, 128)
        case_col = (168, 85, 42) if is_hwy else (180, 145, 75)
        for line in paths:
            if len(line) >= 2:
                draw.line(line, fill=case_col, width=w + 2)
                draw.line(line, fill=fill_col, width=w)

    # 5. Boundaries
    for gtype, props, paths in layers.get("boundaries", []):
        if gtype == 2:
            for line in paths:
                if len(line) >= 2:
                    draw.line(line, fill=(150, 120, 145), width=1)

    # 6. Road Names & Street Labels (Zoom 12+)
    if z >= 12:
        placed = []
        for gtype, props, paths in road_feats:
            name = props.get("name") or props.get("ref")
            if not name or not isinstance(name, str):
                continue
            pts = paths[0]
            mx, my = pts[len(pts) // 2]
            if 16 <= mx <= 230 and 12 <= my <= 242:
                if all(abs(mx - px) + abs(my - py) > 55 for px, py in placed):
                    placed.append((mx, my))
                    draw.text((mx + 1, my + 1), name[:22], fill=(255, 255, 255))
                    draw.text((mx, my), name[:22], fill=(45, 45, 45))

    # 7. Places / Cities / Towns / POIs
    place_feats = layers.get("places", []) + layers.get("place", []) + layers.get("pois", [])
    placed_p = []
    for gtype, props, paths in place_feats:
        name = props.get("name")
        if not name or not isinstance(name, str):
            continue
        px, py = paths[0][0]
        if 10 <= px <= 235 and 10 <= py <= 242:
            if all(abs(px - ox) + abs(py - oy) > 48 for ox, oy in placed_p):
                placed_p.append((px, py))
                draw.ellipse((px - 2, py - 2, px + 2, py + 2), fill=(180, 35, 35))
                draw.text((px + 5, py - 5), name[:24], fill=(255, 255, 255))
                draw.text((px + 4, py - 6), name[:24], fill=(20, 25, 30))

    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()
