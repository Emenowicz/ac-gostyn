"""Kartodrom Gostyń -> Assetto Corsa track generator.

  python3 build.py import-osm [--force]   fetch centreline from OpenStreetMap -> data/centerline.csv
  python3 build.py fetch-ortho            download GUGiK orthophotos (terrain + sharper track area) -> build/cache/
  python3 build.py fetch-trees            download CC0 tree models (Poly Haven) for the tree sprites -> build/cache/
  python3 build.py fit --force            snap centreline + per-point width to the asphalt on the orthophoto
  python3 build.py fetch-elevation        GUGiK NMT heights -> z in data/centerline.csv + data/elevation.csv
  python3 build.py fit-kerbs              measure each traced kerb's painted width on the orthophoto -> features.json
  python3 build.py fetch-surroundings     GUGiK terrain + surface models and a wide photo round the track ->
                                          data/surroundings.json (distant ground, trees, buildings)
  python3 build.py ai-line REPLAY         the fastest lap of an AC replay -> data/ai_line.csv (+ ai_pit_lane.csv),
                                          written by `mod` as ai/fast_lane.ai and ai/pit_lane.ai
  python3 build.py validate               build geometry, validate, write build/mesh.json + build/preview.svg
  python3 build.py mod                    write mod folder (models.ini, surfaces.ini, ui_track.json)
  python3 build.py fbx                    validate + Blender headless -> build/fbx/<folder>.fbx + the track's .kn5
  python3 build.py all                    validate + fbx + kn5 + mod
  python3 build.py install                copy the mod folder into the game ($AC_ROOT, else Steam's default path)

Blender: $BLENDER, else `blender` on PATH, else the macOS app bundle.
"""
import argparse
import json
import math
import os
import shutil
import statistics
import struct
import subprocess
import sys
import urllib.parse
import urllib.request
import zlib
from datetime import date

import fit
import trackgen

ROOT = os.path.dirname(os.path.abspath(__file__))
TRACK_JSON = os.path.join(ROOT, "data", "track.json")
CENTERLINE = os.path.join(ROOT, "data", "centerline.csv")
BUILD = os.path.join(ROOT, "build")
CACHE = os.path.join(BUILD, "cache")
ORTHO_WMS = "https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMS/HighResolution"
NMT = "https://services.gugik.gov.pl/nmt/?request=GetHByPointList&list="
ELEVATION = os.path.join(ROOT, "data", "elevation.csv")
FEATURES = os.path.join(ROOT, "data", "features.json")
SURROUNDINGS = os.path.join(ROOT, "data", "surroundings.json")
AI_LINE = os.path.join(ROOT, "data", "ai_line.csv")  # the racing line (build.py ai-line <replay>)
AI_PIT = os.path.join(ROOT, "data", "ai_pit_lane.csv")  # the pit lane line, entry -> paddock -> exit
# GUGiK elevation models over WCS 2.0 (EPSG:2180, x = easting, y = northing): (url, coverage, native cell [m])
DTM_WCS = ("https://mapy.geoportal.gov.pl/wss/service/PZGIK/NMT/GRID1/WCS/DigitalTerrainModel", "DTM_PL-EVRF2007-NH", 1.0)
DSM_WCS = ("https://mapy.geoportal.gov.pl/wss/service/PZGIK/NMPT/GRID1/WCS/DigitalSurfaceModel", "DSM_PL-EVRF2007-NH", 0.5)
EARTH_R = 6371008.8

# OSM ways A, B. A[0]->A[1] is a 27 m chord duplicating B's last 38 m arc, so the loop is A[1:] + B[1:]
# (B ends on A[1]). The two short raceway ways nearby (558923497, 558923506) look like shortcuts - not used.
OSM_WAYS = (378990687, 558923489)

# Kunos' magione (its TARMAC 0.97-1.0, KERB, CONCRETE, PEN-GRS) as the start. Lap times on a GX270 kart (Sodi RT10
# GX270 mod, ad_sodi_rt10 - the track's rental karts are Caroli Stinger / Hammerhead, Rimo, Sodi GT4R, all Honda
# GX270 ~10 HP, kartodrom-gostyn.pl/gokarty; record 50.434 s): at 0.99 the project author, a slow driver by their
# own word, did 50.08 s on their 4th lap (2026-11-05) -> 0.95: 51.05 s, still too much grip to their feel (rental
# karts on hard, worn tyres slide) -> 0.91: best 51.04 s, typical laps ~0.8 s slower, still too planted -> 0.87,
# kerbs and pours keeping their gap: the most realistic grip, but silent tyres. AC's tyre squeal follows the grip
# (2026-11-06: none at 0.87, loud at magione's 0.97, best lap 49.90 s - under the record) -> tarmac and pit lane
# 0.92: squeals, best 50.77 s, "better" (project author); kerbs and pours kept as driven
SURFACES = [
    # no SIN on the asphalt: a texture of 0.3 and 1 mm every 0.3 m was not felt at all (project author, Simagic DD
    # wheel; vertical acc on 1ROAD unchanged), and a regular sine is not what asphalt is (2026-11-06)
    dict(KEY="ROAD", FRICTION=0.92, DAMPING=0, DIRT_ADDITIVE=0, IS_VALID_TRACK=1, SIN_HEIGHT=0, SIN_LENGTH=0,
         VIBRATION_GAIN=0, VIBRATION_LENGTH=0),
    # striped kerbs: the 5 cm hump is in the geometry, but smooth - Kunos' kerbs rumble by their ridged meshes. So a
    # physical rumble: a 3 mm sine every 0.5 m (one per red / yellow stripe), felt and heard with any controller, and
    # the vibration as on magione's CURB (1.0 / 1.5; with 0.2 and no sine the project author felt nothing)
    dict(KEY="KERB", FRICTION=0.81, DAMPING=0, WAV="kerb.wav", WAV_PITCH=1.3, FF_EFFECT=1, DIRT_ADDITIVE=0,
         IS_VALID_TRACK=1, SIN_HEIGHT=0.003, SIN_LENGTH=0.5, VIBRATION_GAIN=1.0, VIBRATION_LENGTH=1.5),
    # concrete pours (red / blue and grey) beside the asphalt: painted concrete, rumbles much less (project author)
    dict(KEY="APRON", FRICTION=0.79, DAMPING=0, DIRT_ADDITIVE=0, IS_VALID_TRACK=1, SIN_HEIGHT=0, SIN_LENGTH=0,
         VIBRATION_GAIN=0.3, VIBRATION_LENGTH=0.8),
    # the paddock and its lanes (1PIT): asphalt like the track, but pit lane (entry west, exit east, project author).
    # Not valid track: the exit joins the track ~40 m before the line (Kunos' pit exits are after it), so the first
    # crossing from the boxes made a 20 s "lap" the session's best; a lap through the paddock is now a cut
    dict(KEY="PIT", FRICTION=0.92, DAMPING=0, DIRT_ADDITIVE=0, IS_VALID_TRACK=0, IS_PITLANE=1, SIN_HEIGHT=0,
         SIN_LENGTH=0, VIBRATION_GAIN=0, VIBRATION_LENGTH=0),
    dict(KEY="GRASS", FRICTION=0.6, DAMPING=0, WAV="grass.wav", DIRT_ADDITIVE=1, IS_VALID_TRACK=0, SIN_HEIGHT=0.03,
         SIN_LENGTH=0.5, VIBRATION_GAIN=0.2, VIBRATION_LENGTH=0.6),
    # no WALL here: it is AC's built-in collision surface (Kunos tracks and system/data/surfaces.ini don't define
    # it). Defined as a surface, 1WALL / 2WALL became ground: karts drove through the tyre walls and up the low ones
    # (first drive, 2026-11-05)
]


def import_osm(cfg, force):
    if os.path.exists(CENTERLINE) and not force:
        sys.exit(f"{CENTERLINE} exists (may contain manual fixes) - use --force to overwrite")
    nodes, ways = {}, []
    for way_id in OSM_WAYS:
        elements = json.loads(fetch(f"https://api.openstreetmap.org/api/0.6/way/{way_id}/full.json"))["elements"]
        nodes.update({e["id"]: (e["lat"], e["lon"]) for e in elements if e["type"] == "node"})
        ways.append(next(e["nodes"] for e in elements if e["type"] == "way"))
    a, b = ways
    if b[-1] != a[1] or b[0] != a[-1]:
        sys.exit("OSM topology changed - re-check the way assembly in build.py")
    loop = a[1:] + b[1:-1]
    with open(CENTERLINE, "w", encoding="utf-8", newline="") as f:
        f.write(f"# Centreline: OpenStreetMap ways {' + '.join(map(str, OSM_WAYS))}, (c) OpenStreetMap contributors, ODbL\n"
                f"# x east / y north [m], equirectangular around origin_lat_lon from track.json.\n"
                f"# z and width empty = flat / default_width_m (PLACEHOLDER). Edit freely, re-run build.\n"
                "x,y,z,width\n")
        for nid in loop:
            x, y = to_local(cfg, *nodes[nid])
            f.write(f"{x:.2f},{y:.2f},,\n")
    print(f"wrote {CENTERLINE}: {len(loop)} points")


def to_local(cfg, lat, lon):
    """WGS84 -> local metres (equirectangular around origin_lat_lon; exact enough for a few hundred metres)."""
    lat0, lon0 = cfg["origin_lat_lon"]
    return (math.radians(lon - lon0) * EARTH_R * math.cos(math.radians(lat0)), math.radians(lat - lat0) * EARTH_R)


def to_latlon(cfg, x, y):
    lat0, lon0 = cfg["origin_lat_lon"]
    return lat0 + math.degrees(y / EARTH_R), lon0 + math.degrees(x / (EARTH_R * math.cos(math.radians(lat0))))


def to_pl1992(lat, lon):
    """WGS84 -> EPSG:2180 (PUWG 1992) as (x northing, y easting), Krueger series (mm accuracy)."""
    f = 1 / 298.257222101  # GRS80
    n = f / (2 - f)
    A = 6378137.0 / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    alpha = (n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16, 13 * n ** 2 / 48 - 3 * n ** 3 / 5, 61 * n ** 3 / 240)
    e = 2 * math.sqrt(n) / (1 + n)
    phi, lam = math.radians(lat), math.radians(lon - 19.0)
    t = math.sinh(math.atanh(math.sin(phi)) - e * math.atanh(e * math.sin(phi)))
    xi, eta = math.atan2(t, math.cos(lam)), math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    xs = xi + sum(a * math.sin(2 * j * xi) * math.cosh(2 * j * eta) for j, a in enumerate(alpha, 1))
    es = eta + sum(a * math.cos(2 * j * xi) * math.sinh(2 * j * eta) for j, a in enumerate(alpha, 1))
    return 0.9993 * A * xs - 5300000.0, 0.9993 * A * es + 500000.0


def nmt_heights(cfg, xy, batch=150):
    out = []
    for i in range(0, len(xy), batch):
        pl = [to_pl1992(*to_latlon(cfg, x, y)) for x, y in xy[i:i + batch]]
        body = fetch(NMT + urllib.parse.quote(",".join(f"{a:.2f} {b:.2f}" for a, b in pl))).decode().strip()
        heights = [float(p.split()[2]) for p in body.split(",")]
        if len(heights) != len(pl) or not all(0 < h < 1700 for h in heights):
            sys.exit(f"unexpected NMT reply: {body[:300]}")
        out += heights
        print(f"  NMT {min(i + batch, len(xy))}/{len(xy)}", end="\r")
    print()
    return out


def fetch_elevation(cfg):
    with open(CENTERLINE, encoding="utf-8") as f:
        lines = f.read().splitlines()
    rows = [i for i, line in enumerate(lines) if line and not line.startswith("#") and not line.startswith("x,")]
    xy = [tuple(map(float, lines[i].split(",")[:2])) for i in rows]
    for i, h in zip(rows, nmt_heights(cfg, xy)):
        x, y, _, w = lines[i].split(",")
        lines[i] = f"{x},{y},{h:.2f},{w}"
    lines.insert(next(i for i, line in enumerate(lines) if line.startswith("x,")),
                 "# z = terrain height from GUGiK NMT (m a.s.l., PL-EVRF2007-NH), fetched by `build.py fetch-elevation`.")
    with open(CENTERLINE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    with open(os.path.join(CACHE, "ortho.json")) as f:
        m = json.load(f)  # terrain grid covers the orthophoto extent
    c = cfg["terrain_cell_m"]
    grid = [(m["x0"] + i * c, m["y0"] + j * c) for j in range(int((m["y1"] - m["y0"]) / c) + 1)
            for i in range(int((m["x1"] - m["x0"]) / c) + 1)]
    with open(ELEVATION, "w", encoding="utf-8") as f:
        f.write(f"# Terrain heights, GUGiK NMT (m a.s.l., PL-EVRF2007-NH), {c} m grid, fetched {date.today()}.\nx,y,h\n")
        f.writelines(f"{x:.1f},{y:.1f},{h:.2f}\n" for (x, y), h in zip(grid, nmt_heights(cfg, grid)))
    print(f"z written to {len(rows)} centreline points, {len(grid)} terrain points -> {ELEVATION}")


FEATURES_MULTILINE = {"painted_lines", "painted_cross", "barriers", "kerbs", "extra_asphalt", "stands", "trees",
                      "tyre_groups", "cameras", "landmarks", "road_lines", "brake_lines", "cracks", "paint", "fences", "cars", "far_trees"}


def write_features(feats):
    """features.json with one item per line for the long lists (FEATURES_MULTILINE), the short ones on one line, as
    the file is laid out - so hand edits and git diffs stay readable."""
    lines = ["{"]
    keys = list(feats)
    for n, key in enumerate(keys):
        comma = "," if n < len(keys) - 1 else ""
        value = feats[key]
        if key in FEATURES_MULTILINE and isinstance(value, list) and value:
            items = [json.dumps(item, ensure_ascii=False) for item in value]
            lines.append(f'  "{key}": [\n    ' + ",\n    ".join(items) + f"\n  ]{comma}")
        else:
            lines.append(f'  "{key}": {json.dumps(value, ensure_ascii=False)}{comma}')
    with open(FEATURES, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n}\n")


def fit_kerbs(cfg):
    ortho = fit.Ortho(os.path.join(CACHE, "ortho.bmp"), os.path.join(CACHE, "ortho.json"))
    _, pts = trackgen.load(TRACK_JSON, CENTERLINE)
    feats = trackgen.load_features(FEATURES)
    for k in feats["kerbs"]:
        k.pop("width", None)  # measure from scratch, not from the previous result
    geo = trackgen.build(cfg, pts, None, feats)
    measured = fit.kerb_widths(geo["samples"], geo["left"], geo["kerb_id"], ortho.classify)
    lo, hi = cfg["kerb_width_range_m"]
    for j, k in enumerate(feats["kerbs"]):
        if j not in measured:
            print(f"  {k['name']:<22} not on the asphalt edge - width left at default")
            continue
        w, count = measured[j]
        k["width"] = round(min(max(w, lo), hi), 1)
        note = "" if lo <= w <= hi else f"  (measured {w:.2f}, clamped)"
        print(f"  {k['name']:<22} {k['width']:.1f} m from {count} samples{note}")
    write_features(feats)
    print(f"wrote kerb widths to {FEATURES}")


def fetch(url, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": "ac-gostyn-track-generator"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# CC0 tree models (Poly Haven, polyhaven.com: public domain, no attribution needed), rendered by blender_build
# (tree_bake.py) into the tree sprites; kind order = trackgen's tree kinds: two broadleaves, then the conifer (kind 3)
TREE_MODELS = ("tree_small_02", "island_tree_01", "fir_tree_01")
POLYHAVEN_RES = "1k"  # texture size inside the .blend: the sprites are 1024 px, the leaves far smaller than that


def tree_model_paths():
    """{asset: .blend path} of the tree models fetch-trees has downloaded (all of them, or none)."""
    paths = {a: os.path.join(CACHE, "polyhaven", a, f"{a}_{POLYHAVEN_RES}.blend") for a in TREE_MODELS}
    return paths if all(os.path.exists(p) for p in paths.values()) else {}


def fetch_trees():
    """Poly Haven .blend files of TREE_MODELS (+ their textures) -> build/cache/polyhaven/<asset>/ (~440 MB, once)."""
    import hashlib
    for asset in TREE_MODELS:
        info = json.loads(fetch(f"https://api.polyhaven.com/files/{asset}"))["blend"][POLYHAVEN_RES]["blend"]
        files = [(f"{asset}_{POLYHAVEN_RES}.blend", info)] + list(info.get("include", {}).items())
        for rel, f in files:
            path = os.path.join(CACHE, "polyhaven", asset, *rel.split("/"))
            if os.path.exists(path) and os.path.getsize(path) == f["size"]:
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            data = fetch(f["url"], timeout=600)
            if hashlib.md5(data).hexdigest() != f["md5"]:
                sys.exit(f"{rel}: checksum mismatch - try again")
            with open(path, "wb") as out:
                out.write(data)
            print(f"  {asset}/{rel} {len(data) / 2 ** 20:.1f} MB")
    print(f"tree models -> build/cache/polyhaven/ ({', '.join(TREE_MODELS)})")


def _bmp_rows(data):
    """24/32-bit BMP -> (width, height, rows of RGB bytes, top row first)"""
    off = struct.unpack_from("<I", data, 10)[0]
    w, h, _, bpp = struct.unpack_from("<iiHH", data, 18)
    bpp //= 8
    stride = (w * bpp + 3) & ~3
    rows = []
    for r in range(abs(h)):
        row = data[off + (abs(h) - 1 - r if h > 0 else r) * stride:][:w * bpp]
        rows.append(row if bpp == 3 else b"".join(row[i:i + 3] for i in range(0, len(row), 4)))
    return w, abs(h), rows


def _fetch_wms(cfg, extent, ppm, name, tile=2000):
    """GUGiK orthophoto (WMS) covering `extent` (local metres) at `ppm` px/m -> build/cache/<name>.bmp + .json.

    Requested in EPSG:2180, the photo's own grid (square metre pixels). In EPSG:4326 the server's pixels are square
    in degrees, so north-south only got ~62 % of the asked resolution (every 2nd-3rd row a duplicate). The 2180 grid is
    turned ~1.6 deg against local north (meridian convergence), so the image is kept as it comes and the json carries
    the affine map local metres -> image UV ("uv": [[au, bu, cu], [av, bv, cv]], v = 1 at the top/north edge), used by
    the terrain UVs (trackgen) and by fit.Ortho. Fetched in tiles of at most `tile` px a side (the server refuses large
    images: 4096 x 3416 fails with HTTP 400) and stitched; tile edges fall on whole pixels."""
    x0, y0, x1, y1 = extent
    corners = [to_pl1992(*to_latlon(cfg, x, y)) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]  # (N, E)
    n0, n1 = min(c[0] for c in corners) - 1, max(c[0] for c in corners) + 1
    e0, e1 = min(c[1] for c in corners) - 1, max(c[1] for c in corners) + 1
    w, h = round((e1 - e0) * ppm), round((n1 - n0) * ppm)
    e1, n1 = e0 + w / ppm, n0 + h / ppm  # whole pixels
    out_rows = [bytearray() for _ in range(h)]  # top (north) row first
    for ty in range(0, h, tile):
        for tx in range(0, w, tile):
            tw, th = min(tile, w - tx), min(tile, h - ty)
            te0, te1 = e0 + tx / ppm, e0 + (tx + tw) / ppm
            tn1, tn0 = n1 - ty / ppm, n1 - (ty + th) / ppm
            params = dict(SERVICE="WMS", REQUEST="GetMap", VERSION="1.3.0", LAYERS="Raster", STYLES="",
                          CRS="EPSG:2180", BBOX=f"{tn0:.3f},{te0:.3f},{tn1:.3f},{te1:.3f}",  # 1.3.0: northing first
                          WIDTH=tw, HEIGHT=th, FORMAT="image/bmp")
            data = fetch(ORTHO_WMS + "?" + urllib.parse.urlencode(params))
            if not data.startswith(b"BM"):
                sys.exit("WMS did not return a BMP: " + data[:300].decode("utf-8", "replace"))
            bw, bh, rows = _bmp_rows(data)
            if (bw, bh) != (tw, th):
                sys.exit(f"WMS returned {bw}x{bh} px for a {tw}x{th} tile")
            for r, row in enumerate(rows):
                out_rows[ty + r] += row
    pad = bytes((w * 3 + 3) // 4 * 4 - w * 3)
    pixels = b"".join(bytes(out_rows[r]) + pad for r in reversed(range(h)))  # BMP stores bottom-up
    header = (b"BM" + struct.pack("<IHHI", 54 + len(pixels), 0, 0, 54)
              + struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(pixels), 2835, 2835, 0, 0))
    # local -> (E, N) is affine to well under a millimetre over a few hundred metres: fit it on three corners
    (na, ea), (nb, eb), (nc, ec) = corners[0], corners[1], corners[2]
    to_u = lambda e: (e - e0) / (e1 - e0)
    to_v = lambda n: (n - n0) / (n1 - n0)
    au, bu = (to_u(eb) - to_u(ea)) / (x1 - x0), (to_u(ec) - to_u(ea)) / (y1 - y0)
    av, bv = (to_v(nb) - to_v(na)) / (x1 - x0), (to_v(nc) - to_v(na)) / (y1 - y0)
    uv = [[au, bu, to_u(ea) - au * x0 - bu * y0], [av, bv, to_v(na) - av * x0 - bv * y0]]
    os.makedirs(CACHE, exist_ok=True)
    with open(os.path.join(CACHE, name + ".bmp"), "wb") as f:
        f.write(header + pixels)
    with open(os.path.join(CACHE, name + ".json"), "w") as f:
        json.dump({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "px_per_m": round(ppm, 3), "uv": uv, "crs": "EPSG:2180",
                   "bbox_2180_NE": [n0, e0, n1, e1], "fetched": date.today().isoformat(),
                   "source": "Geoportal.gov.pl / GUGiK, ortofotomapa (WMS HighResolution)"}, f, indent=1)
    print(f"{name} {w}x{h} px, {x1 - x0:.0f}x{y1 - y0:.0f} m, {ppm:.1f} px/m (EPSG:2180) -> build/cache/{name}.bmp")


def fetch_ortho(cfg):
    """Two photos: ortho = the terrain's extent and texture (and the reference for fit), ortho_near = a sharper one of
    the track area (the 2026 flight has 5 cm pixels)."""
    _, pts = trackgen.load(TRACK_JSON, CENTERLINE)
    feats = trackgen.load_features(FEATURES) or {}
    xy = [p[:2] for p in pts] + [q for k in ("barriers", "extra_asphalt") for b in feats.get(k, []) for q in b["points"]]
    lo = [min(p[k] for p in xy) for k in (0, 1)]
    hi = [max(p[k] for p in xy) for k in (0, 1)]
    m = cfg["ortho_margin_m"]
    _fetch_wms(cfg, (math.floor(lo[0] - m), math.floor(lo[1] - m), math.ceil(hi[0] + m), math.ceil(hi[1] + m)),
               cfg["ortho_px_per_m"], "ortho")
    m = cfg["ortho_near_margin_m"]
    near = (math.floor(lo[0] - m), math.floor(lo[1] - m), math.ceil(hi[0] + m), math.ceil(hi[1] + m))
    span = max(near[2] - near[0], near[3] - near[1]) * 1.03 + 2  # + the 1.6 deg turn of the 2180 grid
    _fetch_wms(cfg, near, min(cfg["ortho_near_px_per_m"], 4096 / span), "ortho_near")  # one 4096 texture


def _fetch_wcs(service, bbox, cell, name, tile=400):
    """A GUGiK elevation model (DTM_WCS / DSM_WCS) over bbox = (e0, n0, e1, n1) in EPSG:2180 (multiples of `cell`),
    resampled by the server to `cell` m (SCALEFACTOR) and fetched in tiles of `tile` m (the reply is a multipart
    message holding an ESRI ASCII grid). -> (heights as array('f'), row-major from the south-west corner, NaN where
    the model has no data; columns; rows). Cached as build/cache/<name>.bin + .json: the same request isn't repeated."""
    from array import array
    url, coverage, native = service
    e0, n0, e1, n1 = bbox
    nx, ny = round((e1 - e0) / cell), round((n1 - n0) / cell)
    key = {"coverage": coverage, "bbox": list(bbox), "cell": cell}
    meta_path, bin_path = os.path.join(CACHE, name + ".json"), os.path.join(CACHE, name + ".bin")
    if os.path.exists(meta_path) and os.path.exists(bin_path):
        with open(meta_path) as f:
            if json.load(f).get("key") == key:
                grid = array("f")
                with open(bin_path, "rb") as f:
                    grid.frombytes(f.read())
                return grid, nx, ny
    grid = array("f", [math.nan]) * (nx * ny)
    step = round(tile / cell)
    tiles = [(ti, tj) for tj in range(0, ny, step) for ti in range(0, nx, step)]
    for k, (ti, tj) in enumerate(tiles):
        w, h = min(step, nx - ti), min(step, ny - tj)
        te, tn = e0 + ti * cell, n0 + tj * cell
        query = (f"?SERVICE=WCS&VERSION=2.0.1&REQUEST=GetCoverage&COVERAGEID={coverage}&FORMAT=image/x-aaigrid"
                 f"&SUBSET=x({te:.0f},{te + w * cell:.0f})&SUBSET=y({tn:.0f},{tn + h * cell:.0f})"
                 f"&SCALEFACTOR={native / cell}")
        for attempt in range(3):
            try:
                data = fetch(url + query, timeout=300)
                break
            except OSError as e:
                if attempt == 2:
                    raise
                print(f"  {name}: {e}, retrying")
        at = data.find(b"ncols")
        if at < 0:
            sys.exit(f"{name}: no grid in the WCS reply: {data[:300]!r}")
        lines = data[at:].split(b"\n--wcs")[0].decode().splitlines()
        hdr, r0 = {}, 0
        while lines[r0].split() and lines[r0].split()[0][0].isalpha():
            k_, v_ = lines[r0].split()[:2]
            hdr[k_.lower()] = float(v_)
            r0 += 1
        if (int(hdr["ncols"]), int(hdr["nrows"])) != (w, h) or abs(hdr["xllcorner"] - te) > 0.01:
            sys.exit(f"{name}: asked for {w} x {h} cells at {te}, got {hdr}")
        nodata = hdr.get("nodata_value", -9999.0)
        rows = [line.split() for line in lines[r0:] if line.strip()][:h]
        for r, row in enumerate(rows):  # first row = north
            base = (tj + h - 1 - r) * nx + ti
            for c, v in enumerate(row[:w]):
                z = float(v)
                grid[base + c] = math.nan if z == nodata or z < -100 else z
        print(f"  {name} {k + 1}/{len(tiles)}", end="\r")
    print()
    os.makedirs(CACHE, exist_ok=True)
    with open(bin_path, "wb") as f:
        grid.tofile(f)
    with open(meta_path, "w") as f:
        json.dump({"key": key, "columns": nx, "rows": ny, "fetched": date.today().isoformat(),
                   "source": f"Geoportal.gov.pl / GUGiK, {coverage} (WCS)"}, f, indent=1)
    return grid, nx, ny


def _outline(cells):
    """Outer boundary of a 4-connected set of grid cells (i, j) as a counter-clockwise loop of cell corners."""
    nxt = {}
    for i, j in cells:  # each side facing outside, directed with the cell on its left
        for (a, b), (di, dj) in ((((i, j), (i + 1, j)), (0, -1)), (((i + 1, j), (i + 1, j + 1)), (1, 0)),
                                 (((i + 1, j + 1), (i, j + 1)), (0, 1)), (((i, j + 1), (i, j)), (-1, 0))):
            if (i + di, j + dj) not in cells:
                nxt.setdefault(a, []).append(b)
    loops = []
    while nxt:
        start = min(nxt)
        loop, p = [start], start
        while True:
            q = nxt[p].pop()
            if not nxt[p]:
                del nxt[p]
            if q == start:
                break
            loop.append(q)
            p = q
            if p not in nxt:
                break
        loops.append(loop)
    return max(loops, key=len)


def _simplify(loop, tol):
    """Douglas-Peucker on a closed loop (split at the two points farthest apart)."""
    def dp(pts):
        if len(pts) < 3:
            return pts
        (ax, ay), (bx, by) = pts[0], pts[-1]
        L = math.hypot(bx - ax, by - ay) or 1e-9
        k, dmax = 0, -1.0
        for m in range(1, len(pts) - 1):
            d = abs((bx - ax) * (ay - pts[m][1]) - (ax - pts[m][0]) * (by - ay)) / L
            if d > dmax:
                k, dmax = m, d
        return dp(pts[:k + 1])[:-1] + dp(pts[k:]) if dmax > tol else [pts[0], pts[-1]]
    a = loop[0]
    b = max(range(len(loop)), key=lambda m: math.dist(a, loop[m]))
    return dp(loop[:b + 1])[:-1] + dp(loop[b:] + [a])[:-1]


def _min_rect(pts):
    """Smallest-area rectangle round the points (tried at 1 degree steps): 4 corners, counter-clockwise."""
    best = None
    for k in range(90):
        c, s = math.cos(math.radians(k)), math.sin(math.radians(k))
        us, vs = [x * c + y * s for x, y in pts], [-x * s + y * c for x, y in pts]
        area = (max(us) - min(us)) * (max(vs) - min(vs))
        if best is None or area < best[0]:
            best = (area, c, s, min(us), max(us), min(vs), max(vs))
    _, c, s, u0, u1, v0, v1 = best
    return [(u * c - v * s, u * s + v * c) for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]


def fetch_surroundings(cfg):
    """The land round the track out to surroundings_m: a wide orthophoto (build/cache/ortho_far) and the GUGiK
    terrain and surface models at 2 m (WCS) -> data/surroundings.json: the ground on a surroundings_cell_m grid,
    trees and buildings, all found in the surface model minus the terrain (CHM).

    A cell over 2.5 m is part of a building where the surface model is planar round it (plane fit over the raised
    cells of its 3 x 3 window, RMS residual <= 0.6 m: roof faces) and the photo isn't green there, else a crown;
    cells at a blob's edge (too few raised neighbours to fit) take their neighbours' majority. Buildings: blobs of
    building cells (>= 20 m2, >= 3 m wide, not 30 % green on the photo, not a triangle once simplified: those are
    crowns that came out smooth), outline simplified to ~1 m, height = median CHM; inside the terrain only those clear of
    the track (15 m from the centreline) and of the buildings in features.json. Trees: only outside the terrain (its
    trees are in features.json), tops = highest crown cells at least 4 m apart, crown radius from the crown cells
    nearest each top (at least 0.3 x the height), height = CHM at the top."""
    from array import array
    with open(os.path.join(CACHE, "ortho.json")) as f:
        near = json.load(f)
    R, cell, coarse = cfg["surroundings_m"], 2.0, cfg["surroundings_cell_m"]
    cx, cy = (near["x0"] + near["x1"]) / 2, (near["y0"] + near["y1"]) / 2
    ext = (round(cx - R, -1), round(cy - R, -1), round(cx + R, -1), round(cy + R, -1))
    far_meta = os.path.join(CACHE, "ortho_far.json")
    if not os.path.exists(far_meta) or [json.load(open(far_meta))[k] for k in ("x0", "y0", "x1", "y1")] != list(ext):
        span = max(ext[2] - ext[0], ext[3] - ext[1]) * 1.03 + 2  # + the 1.6 deg turn of the 2180 grid
        _fetch_wms(cfg, ext, 4096 / span, "ortho_far")
    photo = fit.Ortho(os.path.join(CACHE, "ortho_far.bmp"), far_meta)
    pl = lambda x, y: to_pl1992(*to_latlon(cfg, x, y))  # (N, E)
    (na, ea), (nb, eb), (nc, ec) = pl(ext[0], ext[1]), pl(ext[2], ext[1]), pl(ext[0], ext[3])
    sx, sy = ext[2] - ext[0], ext[3] - ext[1]

    def to_ne(x, y):  # affine over the extent: ~0.4 m off at the far corner, fine for scenery
        tx, ty = (x - ext[0]) / sx, (y - ext[1]) / sy
        return na + tx * (nb - na) + ty * (nc - na), ea + tx * (eb - ea) + ty * (ec - ea)
    corners = [pl(x, y) for x in (ext[0], ext[2]) for y in (ext[1], ext[3])]
    bbox = (math.floor((min(c[1] for c in corners) - 10) / cell) * cell, math.floor((min(c[0] for c in corners) - 10) / cell) * cell,
            math.ceil((max(c[1] for c in corners) + 10) / cell) * cell, math.ceil((max(c[0] for c in corners) + 10) / cell) * cell)
    dtm, gx, gy = _fetch_wcs(DTM_WCS, bbox, cell, "dtm_far")
    dsm, _, _ = _fetch_wcs(DSM_WCS, bbox, cell, "dsm_far")

    def sample(g, x, y):  # bilinear between cell centres; NaN where the model has a hole
        n, e = to_ne(x, y)
        fi, fj = (e - bbox[0]) / cell - 0.5, (n - bbox[1]) / cell - 0.5
        i, j = min(max(int(fi), 0), gx - 2), min(max(int(fj), 0), gy - 2)
        a, b = fi - i, fj - j
        k = j * gx + i
        return ((g[k] * (1 - a) + g[k + 1] * a) * (1 - b) + (g[k + gx] * (1 - a) + g[k + gx + 1] * a) * b)

    # local 2 m cells over the extent
    nx, ny = round(sx / cell), round(sy / cell)
    xs = [ext[0] + (i + 0.5) * cell for i in range(nx)]
    ys = [ext[1] + (j + 0.5) * cell for j in range(ny)]
    G = array("f", (sample(dtm, x, y) for y in ys for x in xs))
    S = array("f", (sample(dsm, x, y) for y in ys for x in xs))
    chm = [s - g if s == s and g == g else 0.0 for s, g in zip(S, G)]
    high = bytearray(1 if h > 2.5 else 0 for h in chm)
    print(f"surroundings {nx} x {ny} cells, {sum(high)} raised")

    _, pts = trackgen.load(TRACK_JSON, CENTERLINE)
    feats = trackgen.load_features(FEATURES) or {}
    inside = lambda x, y: near["x0"] <= x <= near["x1"] and near["y0"] <= y <= near["y1"]
    near_track = lambda x, y: min((x - p[0]) ** 2 + (y - p[1]) ** 2 for p in pts[::3]) < 15.0 ** 2
    modelled = [[(x, y) for x, y in b["footprint"]] for b in feats.get("buildings", [])]

    def residual(i, j):  # plane fit over the raised cells of the 3 x 3 window -> RMS residual, None if < 6 cells
        obs = [(di, dj, S[(j + dj) * nx + i + di]) for dj in (-1, 0, 1) for di in (-1, 0, 1)
               if 0 <= i + di < nx and 0 <= j + dj < ny and high[(j + dj) * nx + i + di]]
        n = len(obs)
        if n < 6:
            return None
        sxx = sum(o[0] * o[0] for o in obs)
        syy = sum(o[1] * o[1] for o in obs)
        sxy = sum(o[0] * o[1] for o in obs)
        sx_ = sum(o[0] for o in obs)
        sy_ = sum(o[1] for o in obs)
        sz = sum(o[2] for o in obs)
        sxz = sum(o[0] * o[2] for o in obs)
        syz = sum(o[1] * o[2] for o in obs)
        m = [[n, sx_, sy_, sz], [sx_, sxx, sxy, sxz], [sy_, sxy, syy, syz]]
        for c in range(3):  # Gauss-Jordan on the 3 x 3 normal equations
            p = max(range(c, 3), key=lambda r: abs(m[r][c]))
            if abs(m[p][c]) < 1e-9:
                return None
            m[c], m[p] = m[p], m[c]
            for r in range(3):
                if r != c:
                    f_ = m[r][c] / m[c][c]
                    m[r] = [a - f_ * b for a, b in zip(m[r], m[c])]
        c0, c1, c2 = (m[r][3] / m[r][r] for r in range(3))
        return math.sqrt(sum((z - c0 - c1 * di - c2 * dj) ** 2 for di, dj, z in obs) / n)

    VEG, BLD = 1, 2
    cls = bytearray(nx * ny)
    for j in range(ny):
        for i in range(nx):
            k = j * nx + i
            if not high[k]:
                continue
            rgb = photo.rgb(xs[i], ys[j]) or (0, 0, 0)
            green = rgb[1] > rgb[0] + 5 and rgb[1] > rgb[2] + 5
            res = residual(i, j)
            if green or (res is not None and res > 0.6):
                cls[k] = VEG
            elif res is not None:
                cls[k] = BLD
    for _ in range(3):  # blob edges: the majority of the classified neighbours
        fill = {}
        for k in range(nx * ny):
            if high[k] and not cls[k]:
                i, j = k % nx, k // nx
                votes = [cls[(j + dj) * nx + i + di] for dj in (-1, 0, 1) for di in (-1, 0, 1)
                         if 0 <= i + di < nx and 0 <= j + dj < ny]
                v, b = votes.count(VEG), votes.count(BLD)
                if v or b:
                    fill[k] = VEG if v > b else BLD
        for k, c in fill.items():
            cls[k] = c

    # buildings: 4-connected blobs of building cells
    buildings, seen = [], bytearray(nx * ny)
    for k0 in range(nx * ny):
        if cls[k0] != BLD or seen[k0]:
            continue
        blob, stack = [], [k0]
        seen[k0] = 1
        while stack:
            k = stack.pop()
            blob.append(k)
            i, j = k % nx, k // nx
            for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if 0 <= i + di < nx and 0 <= j + dj < ny:
                    q = (j + dj) * nx + i + di
                    if cls[q] == BLD and not seen[q]:
                        seen[q] = 1
                        stack.append(q)
        if len(blob) * cell * cell < 20:
            continue
        greens = 0
        for k in blob:
            rgb = photo.rgb(xs[k % nx], ys[k // nx]) or (0, 0, 0)
            greens += rgb[1] > rgb[0] + 5 and rgb[1] > rgb[2] + 5
        if greens > 0.3 * len(blob):  # a dense crown that came out smooth (willow, poplar): trees after all
            for k in blob:
                cls[k] = VEG
            continue
        bx = sum(xs[k % nx] for k in blob) / len(blob)
        by = sum(ys[k // nx] for k in blob) / len(blob)
        if inside(bx, by) and (near_track(bx, by) or any(trackgen._in_poly((bx, by), fp) for fp in modelled)
                               or any(min(math.dist((bx, by), q) for q in fp) < 12 for fp in modelled)):
            continue
        loop = _outline({(k % nx, k // nx) for k in blob})
        poly = [(ext[0] + i * cell, ext[1] + j * cell) for i, j in _simplify(loop, 1.0)]
        rect = _min_rect([(xs[k % nx] + dx, ys[k // nx] + dy) for k in blob
                          for dx in (-cell / 2, cell / 2) for dy in (-cell / 2, cell / 2)])
        if min(math.dist(rect[0], rect[1]), math.dist(rect[1], rect[2])) < 3.0 or len(poly) < 4:
            for k in blob:  # a narrow sliver or a triangle: a row of crowns / a hedge rather than a house
                cls[k] = VEG
            continue
        try:
            trackgen._triangulate(poly)
        except ValueError:
            poly = rect
        h = sorted(chm[k] for k in blob)[len(blob) // 2]
        buildings.append({"points": [[round(x, 1), round(y, 1)] for x, y in poly], "height": round(h, 1), "src": "dsm"})

    # trees outside the terrain: crown tops, highest first, >= 4 m apart
    cand = sorted((k for k in range(nx * ny) if cls[k] == VEG and chm[k] > 3.0 and not inside(xs[k % nx], ys[k // nx])),
                  key=lambda k: -chm[k])
    tops, bucket = [], {}
    for k in cand:
        x, y = xs[k % nx], ys[k // nx]
        key = (int(x // 8), int(y // 8))
        if any(math.dist((x, y), tops[t][:2]) < 4.0 for di in (-1, 0, 1) for dj in (-1, 0, 1)
               for t in bucket.get((key[0] + di, key[1] + dj), [])):
            continue
        bucket.setdefault(key, []).append(len(tops))
        tops.append((x, y, chm[k]))
    area = [0] * len(tops)
    for k in range(nx * ny):  # each crown cell to the nearest top within 7 m
        if cls[k] != VEG:
            continue
        x, y = xs[k % nx], ys[k // nx]
        key = (int(x // 8), int(y // 8))
        near_t = [t for di in (-1, 0, 1) for dj in (-1, 0, 1) for t in bucket.get((key[0] + di, key[1] + dj), [])]
        if near_t:
            t = min(near_t, key=lambda t: math.dist((x, y), tops[t][:2]))
            if math.dist((x, y), tops[t][:2]) < 7.0:
                area[t] += 1
    # crown radius from its cells, but at least 0.3 x the height: tops close together share the cells, and a
    # 15 m tree 3 m across reads as a lollipop
    trees = [[round(x, 1), round(y, 1), round(min(max(math.sqrt(a * cell * cell / math.pi), 0.3 * min(h, 30.0), 1.5), 8.0), 1),
              round(min(h, 30.0), 1)] for (x, y, h), a in zip(tops, area)]

    # the ground on the coarse grid (vertices), from the terrain model
    cn = round(sx / coarse), round(sy / coarse)
    ground = []
    for j in range(cn[1] + 1):
        row = []
        for i in range(cn[0] + 1):
            z = sample(dtm, ext[0] + i * coarse, ext[1] + j * coarse)
            row.append(round(z if z == z else row[-1] if row else 90.0, 2))
        ground.append(row)
    out = {"_note": "Surroundings of the track (build.py fetch-surroundings, GUGiK NMT + NMPT 2 m over WCS and the "
                    f"orthophoto, fetched {date.today()}): ground = terrain heights (m a.s.l., PL-EVRF2007-NH) on a "
                    "`cell` m grid from the extent's south-west corner (rows south to north); trees [x, y, crown "
                    "radius, height] outside the terrain extent; buildings = footprint + height (median of the "
                    "surface model over the ground). Local metres as in centerline.csv.",
           "extent": list(ext), "cell": coarse, "ground": ground, "trees": trees, "buildings": buildings}
    fetch_buildings(cfg, out)
    _write_surroundings(out)
    print(f"surroundings: {len(out['trees'])} trees, {len(out['buildings'])} buildings -> {os.path.relpath(SURROUNDINGS, ROOT)}")


def _write_surroundings(out):
    with open(SURROUNDINGS, "w", encoding="utf-8") as f:
        f.write("{\n" + ",\n".join(
            f'  "{k}": ' + (("[\n    " + ",\n    ".join(json.dumps(v) for v in out[k]) + "\n  ]")
                            if k in ("ground", "trees", "buildings") else json.dumps(out[k], ensure_ascii=False))
            for k in out) + "\n}\n")


ROOF_FIT = 0.75  # an outline overlapping a rectangle of its own area this well (intersection / union) becomes that
#                  rectangle, with a pitched roof if it has one; the rest (L-shapes, long blocks) stay, with a flat roof


def _area_rect(poly):
    """The rectangle of the polygon's area best overlapping it: (4 corners counter-clockwise, the first side the long
    one; intersection over union). Its middle, direction and proportions come from the polygon's moments, the
    direction also tried as that of the smallest enclosing rectangle."""
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    step = max(0.5, math.sqrt((max(xs) - min(xs)) * (max(ys) - min(ys))) / 40)
    pts = [(min(xs) + (i + 0.5) * step, min(ys) + (j + 0.5) * step) for i in range(int((max(xs) - min(xs)) / step) + 1)
           for j in range(int((max(ys) - min(ys)) / step) + 1)]
    pts = [p for p in pts if trackgen._in_poly(p, poly)]
    n, area = len(pts), len(pts) * step * step
    mx, my = sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n
    sxx, syy = sum((p[0] - mx) ** 2 for p in pts) / n, sum((p[1] - my) ** 2 for p in pts) / n
    sxy = sum((p[0] - mx) * (p[1] - my) for p in pts) / n
    r = _min_rect(poly)
    best = None
    for ang in (0.5 * math.atan2(2 * sxy, sxx - syy), math.atan2(r[1][1] - r[0][1], r[1][0] - r[0][0]),
                math.atan2(r[2][1] - r[1][1], r[2][0] - r[1][0])):
        c, s = math.cos(ang), math.sin(ang)
        us, vs = [(p[0] - mx) * c + (p[1] - my) * s for p in pts], [(p[1] - my) * c - (p[0] - mx) * s for p in pts]
        ratio = math.sqrt(sum(u * u for u in us) / (sum(v * v for v in vs) or 1e-9))
        if ratio < 1:
            continue
        L = math.sqrt(area * ratio)
        W = area / L
        hit = sum(abs(u) <= L / 2 and abs(v) <= W / 2 for u, v in zip(us, vs)) * step * step
        iou = hit / (2 * area - hit)
        if best is None or iou > best[1]:
            best = ([(mx + u * c - v * s, my + u * s + v * c) for u, v in
                     ((-L / 2, -W / 2), (L / 2, -W / 2), (L / 2, W / 2), (-L / 2, W / 2))], iou)
    return best


def fetch_buildings(cfg, sur):
    """sur["buildings"] (surroundings.json) from the building outlines in OpenStreetMap (its API's map extract, cached
    in build/cache/osm_map.json) and the GUGiK surface model at 2 m: height = median of the surface over the ground;
    outlines under 12 m2, with nothing standing there (< 1.8 m), near the track or modelled in features.json are left
    out; compact buildings the surface model shows where OSM has none stay ("src": "dsm"). Over a (nearly) rectangular
    outline the heights are fitted with a flat, a gable (ridge along either side), a
    hip and a lean-to roof; the best one that beats flat clearly gives the building "roof": {"kind", "eave", "ridge"}
    (m over the ground at its corners), "points" being then its rectangle, the first side along the ridge (lean-to:
    along the low eave). Trees standing in a building are dropped."""
    from array import array
    from collections import Counter
    ext = sur["extent"]
    path = os.path.join(CACHE, "osm_map.json")
    if not os.path.exists(path):
        (la, lo), (lb, lp) = to_latlon(cfg, *ext[:2]), to_latlon(cfg, *ext[2:])
        data = fetch(f"https://api.openstreetmap.org/api/0.6/map.json?bbox={lo:.5f},{la:.5f},{lp:.5f},{lb:.5f}")
        with open(path, "wb") as f:
            f.write(data)
    with open(path, encoding="utf-8") as f:
        elements = json.load(f)["elements"]
    nodes = {e["id"]: to_local(cfg, e["lat"], e["lon"]) for e in elements if e["type"] == "node"}
    with open(os.path.join(CACHE, "dtm_far.json")) as f:
        bbox = json.load(f)["key"]["bbox"]
    dtm = (*_fetch_wcs(DTM_WCS, bbox, 2.0, "dtm_far"), 2.0)
    dsm = (*_fetch_wcs(DSM_WCS, bbox, 2.0, "dsm_far"), 2.0)

    def sample(grid, x, y):
        g, gx, gy, cell = grid
        n, e = to_pl1992(*to_latlon(cfg, x, y))
        fi, fj = (e - bbox[0]) / cell - 0.5, (n - bbox[1]) / cell - 0.5
        i, j = min(max(int(fi), 0), gx - 2), min(max(int(fj), 0), gy - 2)
        a, b, k = fi - i, fj - j, j * gx + i
        return (g[k] * (1 - a) + g[k + 1] * a) * (1 - b) + (g[k + gx] * (1 - a) + g[k + gx + 1] * a) * b

    def line(obs):  # least squares z = a - s t, twice: chimneys, dormers, a crown over the roof left out the second time
        for _ in range(2):
            n, mt, mz = len(obs), sum(o[0] for o in obs) / len(obs), sum(o[1] for o in obs) / len(obs)
            s = -sum((t - mt) * (z - mz) for t, z in obs) / (sum((t - mt) ** 2 for t, _ in obs) or 1.0)
            err = sorted((abs(z - mz + s * (t - mt)), t, z) for t, z in obs)
            obs = [(t, z) for _, t, z in err[:max(6, int(0.88 * n))]]
        return math.sqrt(sum(e[0] ** 2 for e in err) / n), mz + s * mt, s

    _, track = trackgen.load(TRACK_JSON, CENTERLINE)
    modelled = [b["footprint"] for b in (trackgen.load_features(FEATURES) or {}).get("buildings", [])]
    marks = [m["footprint"] for m in (trackgen.load_features(FEATURES) or {}).get("landmarks", []) if "footprint" in m]
    kinds, out = Counter(), []
    outlines = [(_simplify([nodes[i] for i in e["nodes"][:-1]], 0.3), None) for e in elements
                if e["type"] == "way" and "building" in e.get("tags", {}) and e["nodes"][0] == e["nodes"][-1]]
    osm = [(sum(p[0] for p in q) / len(q), sum(p[1] for p in q) / len(q), q) for q, _ in outlines]
    for b in sur["buildings"]:  # found in the surface model, unknown to OSM (a warehouse by the south-west corner...):
        if b.get("src") != "dsm":  # only compact ones, the ragged are shrubs
            continue
        rect, iou = _area_rect(b["points"])
        near = [q for x, y, q in osm if math.dist((x, y), rect[0]) < 100]
        spots = [(rect[0][0] + i / 8 * (rect[1][0] - rect[0][0]) + j / 8 * (rect[3][0] - rect[0][0]),
                  rect[0][1] + i / 8 * (rect[1][1] - rect[0][1]) + j / 8 * (rect[3][1] - rect[0][1]))
                 for i in range(9) for j in range(9)]
        if iou >= ROOF_FIT and math.dist(rect[0], rect[1]) * math.dist(rect[1], rect[2]) >= 40 and not any(
                trackgen._in_poly(p, q) for p in spots for q in near):
            outlines.append((rect, "dsm"))
    for poly, src in outlines:
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1])) / 2
        if area < 0:
            poly, area = poly[::-1], -area
        cx, cy = sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)
        if len(poly) < 4 or area < 12 or not all(ext[0] < x < ext[2] and ext[1] < y < ext[3] for x, y in poly):
            continue
        if min(math.dist((cx, cy), q[:2]) for q in track) < 15 or any(
                trackgen._in_poly((cx, cy), fp) or min(math.dist((cx, cy), q) for q in fp) < 12 for fp in modelled):
            kinds["left out: near the track"] += 1
            continue
        if any(trackgen._in_poly((sum(p[0] for p in fp) / 4, sum(p[1] for p in fp) / 4), poly) for fp in marks):
            kinds["left out: a landmark"] += 1  # the church: modelled in features.json
            continue
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        step = max(0.7, math.sqrt(area) / 25)
        inside = [(min(xs) + (i + 0.5) * step, min(ys) + (j + 0.5) * step)
                  for i in range(int((max(xs) - min(xs)) / step) + 1) for j in range(int((max(ys) - min(ys)) / step) + 1)]
        zs = sorted(z for z in (sample(dsm, *p) for p in inside if trackgen._in_poly(p, poly)) if z == z)
        base = sum(sample(dtm, *p) for p in poly) / len(poly)
        if len(zs) < 6 or base != base or zs[len(zs) // 2] - base < 1.8:
            kinds["left out: nothing standing"] += 1
            continue
        b = {"points": [[round(c, 1) for c in p] for p in poly], "height": round(zs[len(zs) // 2] - base, 1)}
        if src:
            b["src"] = src
            kinds["from the surface model"] += 1
        out.append(b)
        try:
            trackgen._triangulate([tuple(p) for p in b["points"]])
        except ValueError:
            b["points"] = [[round(c, 1) for c in p] for p in _min_rect(poly)]
        rect, iou = _area_rect(poly)
        if iou < ROOF_FIT:
            kinds["flat (not a rectangle)"] += 1
            continue
        L, W = math.dist(rect[0], rect[1]), math.dist(rect[1], rect[2])
        (ox, oy), ux, uy = rect[0], (rect[1][0] - rect[0][0]) / L, (rect[1][1] - rect[0][1]) / L
        obs, m = [], min(1.2, W / 6)  # m: in from the walls, where the model already slopes down to the ground
        nu, nv = max(4, round(L / 0.8)), max(4, round(W / 0.8))
        for i in range(nu):
            for j in range(nv):  # u, v from the middle
                u, v = (i / (nu - 1) - 0.5) * (L - 2 * m), (j / (nv - 1) - 0.5) * (W - 2 * m)
                s, t = u + L / 2, v + W / 2
                z = sample(dsm, ox + s * ux - t * uy, oy + s * uy + t * ux)
                if z == z and z - base > 1.5:
                    obs.append((u, v, z))
        if len(obs) < 9:
            kinds["flat"] += 1
            continue
        flat = line([(0.0, o[2]) for o in obs])[0]
        fits = {"gable": (line([(abs(o[1]), o[2]) for o in obs]), W / 2),
                "gable_across": (line([(abs(o[0]), o[2]) for o in obs]), L / 2),
                "hip": (line([(max(abs(o[1]), abs(o[0]) - (L - W) / 2), o[2]) for o in obs]), W / 2),
                "lean": (line([(o[1], o[2]) for o in obs]), W / 2),
                "lean_across": (line([(o[0], o[2]) for o in obs]), L / 2)}
        kind = min((k for k, ((_, _, s), half) in fits.items() if 0.1 <= (abs(s) if "lean" in k else s) <= 1.6),
                   key=lambda k: fits[k][0][0] * (1.1 if k == "hip" else 1.0), default=None)
        if kind is None or fits[kind][0][0] > 0.7 * flat:
            kinds["flat"] += 1
            continue
        (_, a, s), half = fits[kind]
        lo, hi = (a - abs(s) * half, a + abs(s) * half) if "lean" in kind else (a - s * half, a)
        eave, ridge = max(lo - base, 2.0), hi - base
        if ridge - eave < 0.5:
            kinds["flat"] += 1
            continue
        pts = [[round(c, 1) for c in p] for p in rect]
        if kind == "lean":
            pts = pts if s < 0 else pts[2:] + pts[:2]  # v grows from the first side: z up along v when s < 0
        elif kind == "lean_across":  # low at u = -L/2 (side 3) when s < 0, else at side 1
            pts = pts[3:] + pts[:3] if s < 0 else pts[1:] + pts[:1]
        elif kind == "gable_across":
            pts = pts[1:] + pts[:1]
        b["points"], b["roof"] = pts, {"kind": kind.split("_")[0], "eave": round(eave, 1), "ridge": round(ridge, 1)}
        kinds[b["roof"]["kind"]] += 1
    boxes = [(min(p[0] for p in b["points"]), min(p[1] for p in b["points"]), max(p[0] for p in b["points"]),
              max(p[1] for p in b["points"]), b["points"]) for b in out]
    before = len(sur["trees"])
    sur["trees"] = [t for t in sur["trees"] if not any(x0 < t[0] < x1 and y0 < t[1] < y1 and trackgen._in_poly(t[:2], q)
                                                       for x0, y0, x1, y1, q in boxes)]
    sur["buildings"] = out
    note = (" Buildings: outlines (c) OpenStreetMap contributors, ODbL; heights and roof shapes fitted to the GUGiK surface "
            "model at 2 m (build.py fetch-buildings).")
    sur["_note"] = sur["_note"].replace(note, "") + note
    print(f"{len(out)} buildings, {before - len(sur['trees'])} trees in them dropped; roofs: "
          + ", ".join(f"{n} {k}" for k, n in kinds.most_common()))


def fetch_buildings_command(cfg):
    with open(SURROUNDINGS, encoding="utf-8") as f:
        sur = json.load(f)
    fetch_buildings(cfg, sur)
    _write_surroundings(sur)


def _write_csv(path, rows, header, note):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"# {note}\n{header}\n" + "".join(",".join(f"{v:.2f}" for v in r) + "\n" for r in rows))


def _read_csv(path):
    with open(path, encoding="utf-8") as f:
        return [tuple(map(float, line.split(","))) for line in f if line[0].isdigit() or line[0] == "-"]


PIT_SPEED = 8.0  # m/s on the pit lane line (the paddock: walking pace for karts)


def ai_line(cfg, replays):
    """The clean laps of one or more replays (the first car = the player; within 4 % of the fastest), averaged ->
    data/ai_line.csv (x, y, z, speed every 1 m from the start line; z = the road,
    the recorded car position less ai_line.AC_HEIGHT_OFFSET), and the pit lane line -> data/ai_pit_lane.csv: on the
    track to the pit entry (the yellow lines' lane, half a lane from the edge), up the paddock's west lane, along the
    aisle between the boxes and out of the exit lane as the replay drove it from the boxes, back onto the racing line."""
    import ai_line as ai
    feats = trackgen.load_features(FEATURES)
    laps_ = []
    for replay in replays:
        interval, path = ai.read_replay(replay)
        laps_ += ai.all_laps(path, interval, feats["start_finish"])
    best = min(t for t, _ in laps_)
    laps_ = [tl for tl in laps_ if tl[0] <= best * 1.04]
    lap_s = best
    lap = [(x, y, z - ai.AC_HEIGHT_OFFSET, v) for x, y, z, v in ai.average_laps(laps_)]
    interval, path = ai.read_replay(replays[0])  # the pit lane: the exit as driven in the first replay
    _write_csv(AI_LINE, lap, "x,y,z,speed", f"AI line: {len(laps_)} clean laps ({best:.3f}-{max(t for t, _ in laps_):.3f} s) "
               f"of {', '.join(os.path.basename(r) for r in replays)} averaged ({date.today()}), every 1 m from the "
               "start line; speed m/s")
    _, pts = trackgen.load(TRACK_JSON, CENTERLINE)
    geo = trackgen.build(cfg, pts, trackgen.load_ground(ELEVATION), feats)
    road_l = [p[:2] for p in geo["polylines"]["road_l"]]
    lines = {r["name"]: r["points"] for r in feats.get("road_lines", [])}
    half = 1.15  # half the 2.3 m pit lane
    entry = []
    for p in lines["pit_entry_warning"] + lines["pit_entry"]:
        k = min(range(len(road_l)), key=lambda i: math.dist(road_l[i], p))
        d = math.dist(road_l[k], p)
        if d > 3.0:  # the line has left the track edge (its curve into the paddock lane)
            break
        e = road_l[k]
        entry.append((p[0] + (e[0] - p[0]) * half / (d or 1), p[1] + (e[1] - p[1]) * half / (d or 1)))
    paint = {p["name"]: p for p in feats.get("paint", [])}
    west = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in
            zip(paint["paddock_exit_west"]["points"], paint["paddock_exit_east"]["points"])]
    while len(entry) > 2 and math.dist(entry[-1], west[0]) < 3.5:  # no hook back into the west lane's mouth
        entry.pop()
    tl, tr, br, bl = paint["paddock_boxes"]["corners"]
    v = sum(v0 + v1 for v0, v1, what in paint["paddock_boxes"]["bands"] if what != "boxes") / 2  # the aisle's middle
    aisle = [(tl[0] + v * (bl[0] - tl[0]), tl[1] + v * (bl[1] - tl[1])), (tr[0] + v * (br[0] - tr[0]), tr[1] + v * (br[1] - tr[1]))]
    # the replay from leaving the boxes (east of the aisle's end) until it is back on the racing line
    moving = next(k for k in range(1, len(path)) if math.dist(path[k][:2], path[0][:2]) > 0.5)
    out_ = [p[:2] for p in path[moving:] if p[0] > aisle[1][0] + 0.5]
    lap_xy = [p[:2] for p in lap]
    k_join = next(k for k, p in enumerate(out_) if min(math.dist(p, q) for q in lap_xy) < 0.6 and p[1] < 60)
    line = entry + west + [(west[-1][0] + 2.5, aisle[0][1] - 0.6)] + aisle + out_[:k_join + 1]
    ground = trackgen.load_ground(ELEVATION)
    zfn = lambda x, y: min(lap, key=lambda q: (q[0] - x) ** 2 + (q[1] - y) ** 2)[2] if         min((q[0] - x) ** 2 + (q[1] - y) ** 2 for q in lap) < 9 else ground(x, y)
    pit = [(x, y, zfn(x, y), PIT_SPEED) for x, y in ai.resample([(x, y) for x, y in line], 1.0)]
    _write_csv(AI_PIT, pit, "x,y,z,speed", "Pit lane line: the yellow-lined lane at the entry, the paddock's west lane, "
               "the aisle between the boxes, the exit lane as driven in the replay; speed m/s")
    print(f"ai line: {len(lap)} points from {len(laps_)} laps (best {lap_s:.3f} s) -> {os.path.relpath(AI_LINE, ROOT)}; pit lane {len(pit)} "
          f"points -> {os.path.relpath(AI_PIT, ROOT)}")


def write_ai(cfg, geo, track):
    """ai/fast_lane.ai and ai/pit_lane.ai from data/ai_line.csv / ai_pit_lane.csv, when there are any."""
    import ai_line as ai
    if not os.path.exists(AI_LINE):
        return
    os.makedirs(os.path.join(track, "ai"), exist_ok=True)
    left = [p[:2] for p in geo["polylines"]["road_l"]]
    right = [p[:2] for p in geo["polylines"]["road_r"]]
    n = ai.write_ai(os.path.join(track, "ai", "fast_lane.ai"), _read_csv(AI_LINE), left, right)
    m = ai.write_ai(os.path.join(track, "ai", "pit_lane.ai"), _read_csv(AI_PIT), closed=False)         if os.path.exists(AI_PIT) else 0
    # AC's AI speed multiplier over the whole lap (data/ai_hints.ini, as Kunos use on sections of magione / imola):
    # the AI on the GX270 lapped in ~56 s on the line driven in 50.1 s, slower everywhere - corners and straights
    hint = cfg.get("ai_speed_hint", 1.0)
    path = os.path.join(track, "data", "ai_hints.ini")
    if hint != 1.0:
        with open(path, "w") as f:
            f.write(f"[HINT_0]\nSTART=0.0\nEND=1.0\nVALUE={hint}\n")
    elif os.path.exists(path):
        os.remove(path)
    print(f"ai -> {n} points fast_lane.ai, {m} pit_lane.ai")


def _circular_fill(values):
    """Replace None by linear interpolation between the nearest valid neighbours (closed loop)."""
    n, good = len(values), [i for i, v in enumerate(values) if v is not None]
    out = list(values)
    for k, i in enumerate(good):
        j = good[(k + 1) % len(good)]
        gap = (j - i) % n or n
        for step in range(1, gap):
            out[(i + step) % n] = values[i] + (values[j] - values[i]) * step / gap
    return out


def fit_centreline(cfg, force):
    if not force:
        sys.exit("fit rewrites data/centerline.csv - commit it first, then run with --force")
    ortho = fit.Ortho(os.path.join(CACHE, "ortho.bmp"), os.path.join(CACHE, "ortho.json"))
    _, pts = trackgen.load(TRACK_JSON, CENTERLINE)
    feats = trackgen.load_features(FEATURES) or {}
    barriers = [b["points"] for b in feats.get("barriers", [])]
    plates = [p["points"] + p["points"][:1] for p in feats.get("extra_asphalt", [])]
    samples, length0 = trackgen.resample(pts, cfg["fit_step_m"])
    n, r = len(samples), 3
    for _ in range(2):  # re-centre, then measure again from the new centre
        ds = sum(math.dist(a[:2], b[:2]) for a, b in zip(samples, samples[1:] + samples[:1])) / n
        _, left, _ = trackgen.frames(samples, ds)
        edges = fit.fit_edges(samples, left, ortho.classify)
        # a traced tyre barrier is a hard track edge: where asphalt continues past it (junctions, paddock access),
        # the edge stops just inside the barrier instead of following the other road
        # traced extra-asphalt plates (paddock access, connectors, shortcuts) are not the track either: the edge
        # stops where such a plate begins
        def limit(origin, direction, d):
            hits = [h - c for lines, c in ((barriers, clear), (plates, 0.0))
                    if (h := fit.ray_hit(origin, direction, lines, d + c)) is not None]
            return min([d] + hits)
        clear = cfg["wall_thickness_m"] / 2 + 0.3
        edges = [e if e is None else tuple(limit(sm[:2], (side * nx, side * ny), d) for d, side in zip(e, (1, -1)))
                 for e, sm, (nx, ny) in zip(edges, samples, left)]
        bad = [e is None or not cfg["width_sanity_m"][0] <= sum(e) <= cfg["width_sanity_m"][1] for e in edges]
        if sum(bad) > n / 3:
            sys.exit(f"{sum(bad)}/{n} samples without a clear asphalt edge - is the orthophoto aligned?")
        dl, dr = (_circular_fill([None if b else e[k] for e, b in zip(edges, bad)]) for k in (0, 1))
        dl, dr = ([statistics.median(v[(i + j) % n] for j in range(-r, r + 1)) for i in range(n)] for v in (dl, dr))
        samples = [[s[0] + (a - b) / 2 * nx, s[1] + (a - b) / 2 * ny, s[2], a + b]
                   for s, (nx, ny), a, b in zip(samples, left, dl, dr)]
    widths = [s[3] for s in samples]
    length = sum(math.dist(a[:2], b[:2]) for a, b in zip(samples, samples[1:] + samples[:1]))
    print(f"length {length0:.1f} -> {length:.1f} m; width min {min(widths):.1f} / median {statistics.median(widths):.1f}"
          f" / max {max(widths):.1f} m; {sum(bad)}/{n} samples interpolated (no clear edge)")
    runs, start = [], None
    for i, b in enumerate(bad + [False]):
        if b and start is None:
            start = i
        elif not b and start is not None:
            runs.append((start, i))
            start = None
    for a, b in runs:
        x, y = samples[(a + b) // 2][:2]
        print(f"  interpolated {(b - a) * ds:.0f} m around ({x:.0f}, {y:.0f})")
    if cfg.get("reverse"):
        samples.reverse()  # the CSV keeps its original order; track.json's reverse flag still applies
    with open(CENTERLINE, "w", encoding="utf-8", newline="") as f:
        f.write(f"# Centreline + width fitted to the GUGiK orthophoto ({ortho.meta['fetched']}) by `build.py fit`,\n"
                f"# starting from OpenStreetMap ways {' + '.join(map(str, OSM_WAYS))}, (c) OpenStreetMap contributors, ODbL.\n"
                "# x east / y north [m] around origin_lat_lon from track.json; width = asphalt edge to edge [m].\n"
                "x,y,z,width\n")
        for x, y, z, w in samples:
            f.write(f"{x:.2f},{y:.2f},{'' if not z else f'{z:.2f}'},{w:.2f}\n")
    print(f"wrote {CENTERLINE}: {n} points")


def load_models(feats):
    """{name: baked mesh} of the hand-made models named by the buildings' "model" (assets/<name>.blend) and by the cars
    (trackgen.car_key: assets/<model>.blend with its paint in the car's colour), baked by
    model_bake.py in Blender into build/cache/models/ - again only when the .blend or the script has changed. Without
    Blender (or the file) the building keeps the plain walls trackgen builds from its footprint."""
    import hashlib
    out, script = {}, os.path.join(ROOT, "model_bake.py")
    feats = feats or {}
    wanted = {b["model"]: (b["model"], None) for b in feats.get("buildings", []) if b.get("model")}
    wanted.update({trackgen.car_key(c): (c["model"], c["paint"]) for c in feats.get("cars", [])})
    for name, (source, paint) in sorted(wanted.items()):
        blend, path = os.path.join(ROOT, "assets", source + ".blend"), os.path.join(CACHE, "models", name + ".json")
        if not os.path.exists(blend):
            sys.exit(f"features.json: model {name} - there is no {os.path.relpath(blend, ROOT)}")
        digest = hashlib.sha256()
        for part in (blend, script):
            with open(part, "rb") as f:
                digest.update(f.read())
        key, stamp = digest.hexdigest(), os.path.splitext(path)[0] + ".key"
        if not (os.path.exists(path) and os.path.exists(stamp) and open(stamp).read() == key):
            exe = find_blender()
            if not exe:
                print(f"WARN  model {name} not baked (no Blender) - its plain version is used")
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            subprocess.run([exe, "-b", blend, "--python-exit-code", "1", "-P", script, "--", path] + (["--paint", paint] if paint else []), check=True)
            with open(stamp, "w") as f:
                f.write(key)
        with open(path) as f:
            out[name] = json.load(f)
    return out


def grass_on_photo():
    """green(x, y) for trackgen.build: is the sharp photo clearly green there (mean of 5 pixels, ~20 cm)?"""
    ortho = fit.Ortho(os.path.join(CACHE, "ortho_near.bmp"), os.path.join(CACHE, "ortho_near.json"))

    def green(x, y):
        px = [c for c in (ortho.rgb(x + dx, y + dy) for dx, dy in ((0, 0), (0.1, 0), (-0.1, 0), (0, 0.1), (0, -0.1))) if c]
        return len(px) == 5 and sum(g - max(r, b) for r, g, b in px) > 5 * 5
    return green


def generate(cfg):
    _, pts = trackgen.load(TRACK_JSON, CENTERLINE)
    photo, near, far = (json.load(open(os.path.join(CACHE, n + ".json"))) if os.path.exists(os.path.join(CACHE, n + ".json"))
                        else None for n in ("ortho", "ortho_near", "ortho_far"))
    sur = None
    if os.path.exists(SURROUNDINGS):
        with open(SURROUNDINGS, encoding="utf-8") as f:
            sur = json.load(f)
    feats = trackgen.load_features(FEATURES)
    models = load_models(feats)
    geo = trackgen.build(cfg, pts, trackgen.load_ground(ELEVATION), feats, photo,
                         near if photo else None, sur if photo else None, far if photo else None, models,
                         grass_on_photo() if photo and near else None)
    errors, warnings = trackgen.validate(cfg, pts, geo)
    for w in warnings:
        print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    os.makedirs(BUILD, exist_ok=True)
    with open(os.path.join(BUILD, "mesh.json"), "w") as f:
        json.dump({"objects": geo["objects"], "empties": geo["empties"],
                   "photo": os.path.join(CACHE, "ortho.bmp") if photo else None,
                   "photo_near": os.path.join(CACHE, "ortho_near.bmp") if photo and near else None,
                   "photo_far": os.path.join(CACHE, "ortho_far.bmp") if photo and far and sur else None,
                   "photo_shadows": [[[a * x + b * y + c for a, b, c in near["uv"]] for x, y in s["points"]]
                                     for s in feats.get("photo_shadows", [])] if photo and near and feats else [],
                   "photo_clean": feats.get("photo_clean", []) if feats else [],
                   "tree_models": tree_model_paths(), "cache": CACHE,
                   "models": {f"model_{n}": os.path.join(CACHE, "models", n) for n in models}}, f)
    write_preview(geo, os.path.join(BUILD, "preview.svg"))
    if os.path.exists(os.path.join(CACHE, "ortho.json")):
        write_ortho_overlay(geo, pts, os.path.join(BUILD, "ortho_overlay.svg"))
    zs = [p[2] for p in geo["samples"]]
    print(f"elevation {min(zs):.2f}-{max(zs):.2f} m a.s.l., length {geo['length']:.1f} m, {len(geo['samples'])} samples, "
          f"{sum(len(o['faces']) for o in geo['objects'])} faces -> build/mesh.json, build/preview.svg")
    if errors:
        sys.exit(f"{len(errors)} validation error(s)")
    return geo


def write_preview(geo, path):
    colors = {"road": "#333", "kerb": "#d22", "kerb_apron": "#d22", "kerb_concrete": "#999", "grass": "#5a3", "collider": "#eee"}
    polys = []
    for o in geo["objects"]:
        if o["material"] in colors:
            for f in o["faces"]:
                pts = " ".join(f"{o['verts'][i][0]:.1f},{-o['verts'][i][1]:.1f}" for i in f)
                polys.append(f'<polygon points="{pts}" fill="{colors[o["material"]]}"/>')
    for b in geo["barriers"].values():
        line = " ".join(f"{p[0]:.1f},{-p[1]:.1f}" for p in b)
        polys.append(f'<polyline points="{line}" fill="none" stroke="#000" stroke-width="0.6"/>')
    for e in geo["empties"]:
        x, y, _ = e["pos"]
        color = "#00f" if e["name"].startswith("AC_TIME") else "#fc0"
        polys.append(f'<circle cx="{x:.1f}" cy="{-y:.1f}" r="0.8" fill="{color}"><title>{e["name"]}</title></circle>')
        polys.append(f'<line x1="{x:.1f}" y1="{-y:.1f}" x2="{x + 3 * e["fwd"][0]:.1f}" y2="{-y - 3 * e["fwd"][1]:.1f}" '
                     f'stroke="{color}" stroke-width="0.4"/>')
    xs = [p[0] for p in geo["polylines"]["edge_l"] + geo["polylines"]["edge_r"]]
    ys = [-p[1] for p in geo["polylines"]["edge_l"] + geo["polylines"]["edge_r"]]
    w, h = max(xs) - min(xs) + 10, max(ys) - min(ys) + 10
    with open(path, "w") as f:
        f.write(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{min(xs) - 5:.0f} {min(ys) - 5:.0f} {w:.0f} {h:.0f}" '
                f'width="{1000 * w / max(w, h):.0f}" height="{1000 * h / max(w, h):.0f}" '
                f'style="background:#7a5">{"".join(polys)}</svg>')


def write_ortho_overlay(geo, pts, path):
    """Orthophoto + generated geometry, for checking the model against reality in a browser."""
    with open(os.path.join(CACHE, "ortho.json")) as f:
        m = json.load(f)
    k = m["px_per_m"]

    def line(points, color, width=2.0):
        p = " ".join(f"{(x - m['x0']) * k:.0f},{(m['y1'] - y) * k:.0f}" for x, y, *_ in points)
        return f'<polyline points="{p}" fill="none" stroke="{color}" stroke-width="{width}"/>'

    el = [line(geo["polylines"][key] , "#ff0") for key in ("road_l", "road_r")]
    el += [line(geo["polylines"][key], "#f0f", 1.5) for key in ("edge_l", "edge_r")]
    el += [line(b, "#0ff", 3) for b in geo["barriers"].values()]
    kerb_colors = {"1KERB": "#f80", "1APRON": "#f00", "2APRON": "#ccc"}  # stripes / red concrete / grey concrete
    for o in geo["objects"]:
        if o["name"] in kerb_colors:
            el += [line([o["verts"][i] for i in f + f[:1]], kerb_colors[o["name"]], 1.5) for f in o["faces"]]
        elif o["name"] == "2ROAD":  # plates are a fine triangle grid: draw only their outline (edges of one face)
            count = {}
            for f in o["faces"]:
                for a, b in zip(f, f[1:] + f[:1]):
                    key = tuple(sorted((tuple(o["verts"][a][:2]), tuple(o["verts"][b][:2]))))
                    count[key] = count.get(key, 0) + 1
            el += [line(list(key), "#ff0", 1.5) for key, c in count.items() if c == 1]
    el += [f'<circle cx="{(x - m["x0"]) * k:.0f}" cy="{(m["y1"] - y) * k:.0f}" r="3" fill="#0ff"/>' for x, y, *_ in pts]
    for e in geo["empties"]:
        x, y, _ = e["pos"]
        el.append(f'<circle cx="{(x - m["x0"]) * k:.0f}" cy="{(m["y1"] - y) * k:.0f}" r="6" '
                  f'fill="{"#00f" if e["name"].startswith("AC_TIME") else "#fc0"}"><title>{e["name"]}</title></circle>')
    w, h = round((m["x1"] - m["x0"]) * k), round((m["y1"] - m["y0"]) * k)
    if "uv" in m:  # EPSG:2180 photo, turned: place its pixels with the inverse of its local -> UV map
        with open(os.path.join(CACHE, "ortho.bmp"), "rb") as f:
            iw, ih = struct.unpack_from("<ii", f.read(26), 18)
        ih = abs(ih)
        (au, bu, cu), (av, bv, cv) = m["uv"]
        det = au * bv - bu * av
        i11, i12, i21, i22 = bv / det, -bu / det, -av / det, au / det  # (u, v) - c -> (x, y)
        cx, cy = i11 * -cu + i12 * (1 - cv), i21 * -cu + i22 * (1 - cv)  # pixel (0, 0) = u 0, v 1
        mat = (k * i11 / iw, -k * i21 / iw, -k * i12 / ih, k * i22 / ih, k * (cx - m["x0"]), k * (m["y1"] - cy))
        image = (f'<image href="cache/ortho.bmp" width="{iw}" height="{ih}" '
                 f'transform="matrix({" ".join(f"{v:.6f}" for v in mat)})"/>')
    else:
        image = f'<image href="cache/ortho.bmp" width="{w}" height="{h}"/>'
    with open(path, "w") as f:
        f.write(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
                f'{image}{"".join(el)}</svg>')


# Custom Shaders Patch settings for the track (extension/ext_config.ini; the game without CSP ignores it). GrassFX:
# 3D grass on the photo terrain, by CSP's default colour mask only where the photo is green (not on the paved yard,
# sand or bare soil), and not under what lies on the terrain; short, cut and tidy as in CSP's own config for Kunos'
# magione (extension/config/tracks/loaded/magione.ini). Keys: cup.acstuff.club/docs/csp/tracks/grass-fx
EXT_CONFIG = {"GRASS_FX": {
    "GRASS_MATERIALS": "ortho_near, ortho",
    "OCCLUDING_MATERIALS": "road, kerb, kerb_apron, kerb_apron_red, kerb_concrete, concrete, paint_white, paint_mint, "
                           "paint_blue, paint_yellow, paint_red, chequer, tyre_red, tyre_yellow, tyre_black, roof, roof_red",
    "SHAPE_SIZE": 0.8, "SHAPE_CUT": 1, "SHAPE_TIDY": 1}}


def write_mod(cfg, geo):
    track = os.path.join(BUILD, "content", "tracks", cfg["folder"])
    os.makedirs(os.path.join(track, "data"), exist_ok=True)
    os.makedirs(os.path.join(track, "ui"), exist_ok=True)
    os.makedirs(os.path.join(track, "extension"), exist_ok=True)
    with open(os.path.join(track, "extension", "ext_config.ini"), "w") as f:
        f.write("; Custom Shaders Patch settings, written by build.py (EXT_CONFIG)\n")
        for section, keys in EXT_CONFIG.items():
            f.write(f"\n[{section}]\n" + "".join(f"{k} = {v}\n" for k, v in keys.items()))
    with open(os.path.join(track, "models.ini"), "w") as f:
        f.write(f"[MODEL_0]\nFILE={cfg['folder']}.kn5\nPOSITION=0,0,0\nROTATION=0,0,0\n")
    with open(os.path.join(track, "data", "surfaces.ini"), "w") as f:
        f.write("; values as on Kunos' magione - tune after test drives (lap record 50.4 s, rental karts)\n")
        for i, s in enumerate(SURFACES):
            s = {"KEY": s["KEY"], **dict(WAV="", WAV_PITCH=0, FF_EFFECT="NULL", BLACK_FLAG_TIME=0, IS_PITLANE=0), **s}
            f.write(f"\n[SURFACE_{i}]\n" + "".join(f"{k}={v}\n" for k, v in s.items()))
    sm = geo["samples"]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(sm, sm[1:] + sm[:1]))  # >0 = counter-clockwise
    lat, lon = cfg["origin_lat_lon"]
    ui = {
        "name": cfg["name"],
        "description": f"Kartodrom Gostyń (built {cfg['year']}). Work in progress - centreline, widths, kerbs and "
                       "tyre barriers measured on the GUGiK orthophoto, elevation from the GUGiK terrain model; physics "
                       "placeholders. Orthophoto and terrain (c) GUGiK; initial centreline and buildings (c) OpenStreetMap contributors, ODbL.",
        "tags": ["karting", "circuit", "poland", "wip"],
        "geotags": [f"{lat:.5f}", f"{lon:.5f}"],
        "country": cfg["country"], "city": cfg["city"],
        "length": f"{geo['length']:.0f}", "width": f"{cfg['width_min_m']:.0f}-{cfg['width_max_m']:.0f}",
        "pitboxes": str(cfg["pit_slots"]),
        "run": "counter-clockwise" if area > 0 else "clockwise",
        "url": cfg["url"], "year": cfg["year"], "version": "0.1",
    }
    with open(os.path.join(track, "ui", "ui_track.json"), "w", encoding="utf-8") as f:
        json.dump(ui, f, ensure_ascii=False, indent=2)
    write_outline(geo, os.path.join(track, "ui", "outline.png"))
    write_map(geo, track)
    write_ai(cfg, geo, track)
    write_cameras(geo, track)
    print(f"mod -> {os.path.relpath(track, ROOT)}")


def write_outline(geo, path, size=600, line_px=9, ss=3):
    """ui/outline.png for the AC menu: the centreline as a white line on transparency, north up, antialiased by
    drawing at `ss` x and averaging. Pure stdlib (zlib PNG)."""
    sm = geo["samples"]
    xs, ys = [p[0] for p in sm], [p[1] for p in sm]
    big, margin = size * ss, 0.06 * size * ss
    k = (big - 2 * margin) / max(max(xs) - min(xs), max(ys) - min(ys))
    ox = (big - k * (max(xs) - min(xs))) / 2 - k * min(xs)
    oy = (big - k * (max(ys) - min(ys))) / 2 + k * max(ys)
    r = line_px * ss / 2
    cover = bytearray(big * big)
    for a, b in zip(sm, sm[1:] + sm[:1]):  # stamp discs along each segment
        (ax, ay), (bx, by) = (ox + k * a[0], oy - k * a[1]), (ox + k * b[0], oy - k * b[1])
        steps = max(1, int(math.dist((ax, ay), (bx, by)) / (r / 2)))
        for s in range(steps + 1):
            cx, cy = ax + (bx - ax) * s / steps, ay + (by - ay) * s / steps
            for py in range(max(0, int(cy - r)), min(big, int(cy + r) + 1)):
                for px in range(max(0, int(cx - r)), min(big, int(cx + r) + 1)):
                    if (px - cx) ** 2 + (py - cy) ** 2 <= r * r:
                        cover[py * big + px] = 1
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            a = sum(cover[(y * ss + j) * big + x * ss + i] for j in range(ss) for i in range(ss)) * 255 // (ss * ss)
            raw += bytes((255, 255, 255, a))
    _write_png(path, size, size, raw)


def _write_png(path, w, h, raw):
    """RGBA PNG from filter-0 scanlines (pure stdlib)."""
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


MAP_MARGIN = 20  # px round the track, as Kunos
MAP_SCALE = 0.5  # metres per px: Kunos use 1 (or more) on tracks of several km, the kart track would be 230 px wide


def write_map(geo, track, line_m=5.0, edge_m=1.5, ss=3):
    """map.png + data/map.ini, the map the game's apps draw the karts on: the centreline white with a black edge on
    transparency (as Kunos'), north up. A car at AC (x, z) is drawn at px ((x + X_OFFSET) / SCALE_FACTOR,
    (z + Z_OFFSET) / SCALE_FACTOR), checked on Kunos' spa (scale 1.3); AC z = -y of ours."""
    sm = [(p[0], -p[1]) for p in geo["samples"]]
    (x0, x1), (z0, z1) = ((min(p[k] for p in sm), max(p[k] for p in sm)) for k in (0, 1))
    ox, oz = MAP_MARGIN * MAP_SCALE - x0, MAP_MARGIN * MAP_SCALE - z0
    w, h = (math.ceil((b - a) / MAP_SCALE) + 2 * MAP_MARGIN for a, b in ((x0, x1), (z0, z1)))
    bw, bh, k = w * ss, h * ss, ss / MAP_SCALE
    r_in, r_out = line_m / 2 * k, (line_m / 2 + edge_m) * k
    near = [r_out + 1] * (bw * bh)  # distance to the line, where it is under r_out
    for a, b in zip(sm, sm[1:] + sm[:1]):  # samples are ~1 m apart
        ax, ay, bx, by = (a[0] + ox) * k, (a[1] + oz) * k, (b[0] + ox) * k, (b[1] + oz) * k
        dx, dy = bx - ax, by - ay
        q = dx * dx + dy * dy or 1.0
        for py in range(max(0, int(min(ay, by) - r_out)), min(bh, int(max(ay, by) + r_out) + 2)):
            for px in range(max(0, int(min(ax, bx) - r_out)), min(bw, int(max(ax, bx) + r_out) + 2)):
                cx, cy = px + 0.5 - ax, py + 0.5 - ay
                t = min(1.0, max(0.0, (cx * dx + cy * dy) / q))
                d = math.hypot(cx - t * dx, cy - t * dy)
                if d < near[py * bw + px]:
                    near[py * bw + px] = d
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            ds = [near[(y * ss + j) * bw + x * ss + i] for j in range(ss) for i in range(ss)]
            out = sum(d <= r_out for d in ds)
            grey = 255 * sum(d <= r_in for d in ds) // out if out else 0
            raw += bytes((grey, grey, grey, 255 * out // (ss * ss)))
    _write_png(os.path.join(track, "map.png"), w, h, raw)
    ini = dict(WIDTH=w, HEIGHT=h, MARGIN=MAP_MARGIN, SCALE_FACTOR=MAP_SCALE, MAX_SIZE=1600, X_OFFSET=f"{ox:.3f}",
               Z_OFFSET=f"{oz:.3f}", DRAWING_SIZE=10)
    with open(os.path.join(track, "data", "map.ini"), "w") as f:
        f.write("[PARAMETERS]\n" + "".join(f"{key}={v}\n" for key, v in ini.items()))


CAMERA_FRAME_M = (6.0, 8.0)  # height of the picture at the kart, nearest / farthest: the FOVs follow (vertical, deg)
CAMERA_KEYS = dict(SHADOW_SPLIT0=30, SHADOW_SPLIT1=80, SHADOW_SPLIT2=250, NEAR_PLANE=0.5, FAR_PLANE=5000, MIN_EXPOSURE=0,
                   MAX_EXPOSURE=10000, DOF_FACTOR=1, DOF_RANGE=250, DOF_FOCUS=20, DOF_MANUAL=0, SPLINE="",
                   SPLINE_ROTATION=0, FOV_GAMMA=0.5, SPLINE_ANIMATION_LENGTH=10, IS_FIXED=0)  # as Kunos' TV cameras


def camera_sections(geo, cameras, line):
    """features.json "cameras" -> the [CAMERA_n] sections (dicts) of data/cameras.ini. Each camera takes the kart from
    `from_m` metres after the start line (along `line`, the AI line: AC's lap position) to the next one's. It stands
    `height` m over the ground at `at` and follows the kart; FORWARD (its rest direction) is the middle of its stretch."""
    ground = [v for o in geo["objects"] if o["name"].endswith("GRASS") for v in o["verts"]]
    cum = [0.0]
    for a, b in zip(line, line[1:] + line[:1]):
        cum.append(cum[-1] + math.dist(a[:2], b[:2]))
    total = cum.pop()
    cams, out = sorted(cameras, key=lambda c: c["from_m"]), []
    if cams and (cams[0]["from_m"] != 0 or cams[-1]["from_m"] >= total):
        sys.exit("features.json cameras: the first needs from_m 0, the last one inside the lap")
    ends = [c["from_m"] for c in cams[1:]] + [total]
    for c, end in zip(cams, ends):
        x, y = c["at"]
        z = min(ground, key=lambda v: math.dist(v[:2], (x, y)))[2] + c["height"]
        part = [p for p, s in zip(line, cum) if c["from_m"] <= s <= end]
        dist = [math.dist(p[:3], (x, y, z)) for p in part]
        mid = part[len(part) // 2]
        f = [(m - n) / math.dist(mid[:3], (x, y, z)) for m, n in zip(mid[:3], (x, y, z))]
        flat = math.hypot(f[0], f[1])
        up = (-f[0] * f[2] / flat, -f[1] * f[2] / flat, flat)
        fov = [math.degrees(2 * math.atan(size / 2 / d)) for size, d in zip(CAMERA_FRAME_M, (min(dist), max(dist)))]
        ac = lambda p: " ,".join(f"{v:.6g}" for v in (p[0], p[2], -p[1]))
        out.append(dict(NAME=c["name"], POSITION=ac((x, y, z)), FORWARD=ac(f), UP=ac(up), MIN_FOV=f"{min(fov):.1f}",
                        MAX_FOV=f"{max(fov):.1f}", IN_POINT=f"{c['from_m'] / total:.6f}", OUT_POINT=f"{end / total:.6f}",
                        **CAMERA_KEYS))
    return out


def write_cameras(geo, track):
    """data/cameras.ini: the TV cameras of replays (and of the AI's cars while you watch)."""
    cams = (trackgen.load_features(FEATURES) or {}).get("cameras")
    if not cams or not os.path.exists(AI_LINE):
        return
    secs = camera_sections(geo, cams, _read_csv(AI_LINE))
    with open(os.path.join(track, "data", "cameras.ini"), "w") as f:
        f.write(f"[HEADER]\nVERSION=3\nCAMERA_COUNT={len(secs)}\nSET_NAME=TV 1\n")
        for i, s in enumerate(secs):
            f.write(f"\n[CAMERA_{i}]\n" + "".join(f"{k}={v}\n" for k, v in s.items()))
    print(f"cameras -> {len(secs)}")


def find_blender():
    for exe in (os.environ.get("BLENDER"), shutil.which("blender"), "/Applications/Blender.app/Contents/MacOS/Blender"):
        if exe and os.path.exists(exe):
            return exe
    return None


def blender_exe():
    return find_blender() or sys.exit("Blender not found - set BLENDER=/path/to/blender")


def export_fbx(cfg):
    out = os.path.join(BUILD, "fbx", cfg["folder"] + ".fbx")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    preview = os.path.join(BUILD, "content", "tracks", cfg["folder"], "ui", "preview.png")
    # --python-exit-code: a Python error in the script must fail the build (Blender otherwise exits 0)
    cmd = [blender_exe(), "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(ROOT, "blender_build.py"),
           "--", os.path.join(BUILD, "mesh.json"), out, preview]
    subprocess.run(cmd, check=True)
    print(f"fbx -> {os.path.relpath(out, ROOT)}")


def write_kn5(cfg):
    """The track's KN5 straight from build/mesh.json and the material settings Blender wrote (kn5.py) - ksEditor
    is only needed to inspect it."""
    import kn5
    track = os.path.join(BUILD, "content", "tracks", cfg["folder"])
    os.makedirs(track, exist_ok=True)
    out = os.path.join(track, cfg["folder"] + ".kn5")
    nodes = kn5.write_from_build(BUILD, cfg["folder"], out)
    print(f"kn5 -> {os.path.relpath(out, ROOT)} ({nodes} nodes, {os.path.getsize(out) / 2 ** 20:.1f} MB)")


AC_DEFAULT = r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa"


def install(cfg):
    """Copy the mod folder (with its KN5) into the game: $AC_ROOT, else Steam's default library."""
    ac = os.environ.get("AC_ROOT") or AC_DEFAULT
    if not os.path.exists(os.path.join(ac, "acs.exe")):
        sys.exit(f"Assetto Corsa not found in {ac} - set AC_ROOT")
    src = os.path.join(BUILD, "content", "tracks", cfg["folder"])
    if not os.path.exists(os.path.join(src, cfg["folder"] + ".kn5")):
        sys.exit("no KN5 yet - run `build.py all` first")
    dst = os.path.join(ac, "content", "tracks", cfg["folder"])
    shutil.copytree(src, dst, dirs_exist_ok=True)
    print(f"installed -> {dst}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["import-osm", "fetch-ortho", "fetch-trees", "fit", "fetch-elevation", "fit-kerbs",
                                        "fetch-surroundings", "fetch-buildings", "ai-line", "validate", "mod", "fbx", "all", "install"])
    ap.add_argument("replay", nargs="*", help="ai-line: the .acreplay files whose clean laps are averaged")
    ap.add_argument("--force", action="store_true", help="import-osm / fit: overwrite data/centerline.csv")
    args = ap.parse_args()
    with open(TRACK_JSON, encoding="utf-8") as f:
        cfg = json.load(f)
    if args.command == "import-osm":
        return import_osm(cfg, args.force)
    if args.command == "fetch-ortho":
        return fetch_ortho(cfg)
    if args.command == "fetch-trees":
        return fetch_trees()
    if args.command == "fit":
        return fit_centreline(cfg, args.force)
    if args.command == "fetch-elevation":
        return fetch_elevation(cfg)
    if args.command == "fit-kerbs":
        return fit_kerbs(cfg)
    if args.command == "fetch-surroundings":
        return fetch_surroundings(cfg)
    if args.command == "fetch-buildings":
        return fetch_buildings_command(cfg)
    if args.command == "ai-line":
        return ai_line(cfg, args.replay or sys.exit("ai-line needs the replay file(s)"))
    if args.command == "install":
        return install(cfg)
    geo = generate(cfg)
    if args.command in ("fbx", "all"):
        export_fbx(cfg)
        write_kn5(cfg)
    if args.command in ("mod", "all"):
        write_mod(cfg, geo)


if __name__ == "__main__":
    main()
