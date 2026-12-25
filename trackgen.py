"""Track geometry from data: centreline + widths + elevation -> meshes, AC empties, validation.

Pure stdlib, so it runs (and is testable) without Blender. Coordinates: x east, y north, z up, metres.
"""
import csv
import json
import functools
import math
import random
import os
from collections import defaultdict
from itertools import combinations

UV_M = 4.0  # metres per texture tile
YARD_UV_M = 64.0  # the car park's asphalt: its brightness map (blender_build.yard_macro) repeats every 64 m
ROAD_UV_M = 8.0  # asphalt (track and plates): a bigger tile, so its repeats don't show as a grid
# smooth shading (one normal per vertex) for the gently curved ground-like surfaces and the round tyres (each tyre and
# the stack's top are separate ring bands, so the grooves and rims stay sharp); the rest is flat shaded, and ksEditor
# then splits a vertex into a copy per face around it (the copies count towards the KN5 65534-vertex limit, see
# ac_vertex_count; the tyre stacks are split into several objects)
SMOOTH_MATERIALS = {"road", "yard", "hose", "paint_white", "paint_mint", "paint_yellow", "paint_red", "paint_worn", "far_fields", "crack", "brake_text", "long_grass", "tree", "tree_clump", "bark", "bark_birch", "tarp_green", "tarp_foil", "treeline", "chequer", "ortho", "ortho_near", "ortho_far", "grass", "ground",
                    "tyre_red", "tyre_yellow", "tyre_black"}
GROUND_SINK_M = 0.05  # terrain sits below the drivable surfaces to avoid z-fighting
EDGE_BLEND_M = 2.0  # beyond the asphalt edge the ground height eases from the track's into a smooth average
# the verge grass lies a little above the asphalt; kerbs and concrete pours are the climb from one to the other
# (project author). Without a kerb the grass itself ramps up across the kerb-width strip next to the asphalt.
GRASS_LIFT_M = 0.04
# kerb "style" in features.json -> (AC object name = physics, material, peak height [m]). Painted kerbs drive as KERB;
# the concrete pours (red or grey) rumble much less: own APRON surface (project author). One object per material, so
# the pours are 1APRON, 2APRON and 3APRON.
KERB_STYLES = {"stripes": ("1KERB", "kerb", 0.05),  # red/yellow stripes, 0.5 m, 5 cm hump (project author)
               "apron": ("1APRON", "kerb_apron", GRASS_LIFT_M),  # red-dyed concrete band with a light outer border
               "concrete": ("2APRON", "kerb_concrete", GRASS_LIFT_M),  # plain grey concrete
               "apron_red": ("3APRON", "kerb_apron_red", GRASS_LIFT_M)}  # red only + white border (before the line)
# cross-section: (fraction of the width from the asphalt, fraction of the peak height). Striped kerbs rise gently from
# the asphalt, peak near the grass and come down onto the grass (project author); the pours are a plain ramp
KERB_PROFILE = {"stripes": [(0.0, 0.0), (0.25, 0.1), (0.5, 0.35), (0.68, 0.68), (0.8, 0.92), (0.86, 1.0),
                            (0.93, 0.9), (1.0, GRASS_LIFT_M / 0.05)],
                "apron": [(0.0, 0.0), (1.0, 1.0)], "concrete": [(0.0, 0.0), (1.0, 1.0)],
                "apron_red": [(0.0, 0.0), (1.0, 1.0)]}
KERB_OBJECTS = {name for name, _, _ in KERB_STYLES.values()}
KERB_END_RAMP_M = 0.6  # where a kerb starts / ends, its hump blends into the grass ramp over this length


def load(track_path, csv_path):
    with open(track_path, encoding="utf-8") as f:
        cfg = json.load(f)
    pts = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(line for line in f if not line.startswith("#")):
            pts.append((float(r["x"]), float(r["y"]),
                        float(r.get("z") or 0), float(r.get("width") or cfg["default_width_m"])))
    if cfg.get("reverse"):
        pts.reverse()
    # drop duplicates (incl. a repeated closing point) - they break the centripetal parametrisation
    pts = [p for i, p in enumerate(pts) if math.dist(p[:2], pts[i - 1][:2]) > 0.01]
    return cfg, pts


# --- curve -------------------------------------------------------------------------------------

def _catmull_rom(p0, p1, p2, p3, u):
    """Centripetal Catmull-Rom (Barry-Goldman) on (x, y, z, width), parametrised by xy distance."""
    t1 = math.dist(p0[:2], p1[:2]) ** 0.5
    t2 = t1 + math.dist(p1[:2], p2[:2]) ** 0.5
    t3 = t2 + math.dist(p2[:2], p3[:2]) ** 0.5
    t = t1 + (t2 - t1) * u

    def lerp(a, b, ta, tb):
        return [((tb - t) * x + (t - ta) * y) / (tb - ta) for x, y in zip(a, b)]

    a1, a2, a3 = lerp(p0, p1, 0, t1), lerp(p1, p2, t1, t2), lerp(p2, p3, t2, t3)
    return lerp(lerp(a1, a2, 0, t2), lerp(a2, a3, t1, t3), t1, t2)


def resample(pts, step):
    """Closed spline through pts, resampled to equal arc steps. Returns (samples [x,y,z,w], length)."""
    n = len(pts)
    dense = []
    for i in range(n):
        p0, p1, p2, p3 = (pts[(i + j) % n] for j in (-1, 0, 1, 2))
        m = max(2, int(4 * math.dist(p1[:2], p2[:2]) / step) + 1)
        dense += [_catmull_rom(p0, p1, p2, p3, k / m) for k in range(m)]
    dense.append(dense[0])
    cum = [0.0]
    for a, b in zip(dense, dense[1:]):
        cum.append(cum[-1] + math.dist(a[:3], b[:3]))
    length = cum[-1]
    count = max(3, round(length / step))
    out, j = [], 0
    for k in range(count):
        s = k * length / count
        while cum[j + 1] < s:
            j += 1
        f = (s - cum[j]) / ((cum[j + 1] - cum[j]) or 1)
        out.append([a + (b - a) * f for a, b in zip(dense[j], dense[j + 1])])
    return out, length


def _box(v, r):
    n = len(v)
    return [sum(v[(i + j) % n] for j in range(-r, r + 1)) / (2 * r + 1) for i in range(n)]


def _min_filter(v, r):
    n = len(v)
    return [min(v[(i + j) % n] for j in range(-r, r + 1)) for i in range(n)]


def frames(samples, ds):
    """Unit tangents, left normals and smoothed signed curvature (+ = left turn) per sample."""
    n = len(samples)
    tang, heading = [], []
    for i in range(n):
        a, b = samples[i - 1], samples[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = math.hypot(dx, dy)
        tang.append((dx / d, dy / d))
        c = samples[(i + 1) % n]
        heading.append(math.atan2(c[1] - samples[i][1], c[0] - samples[i][0]))
    k = [math.remainder(heading[i] - heading[i - 1], math.tau) / ds for i in range(n)]
    left = [(-ty, tx) for tx, ty in tang]
    return tang, left, _box(k, max(1, round(3 / ds)))


def clearance(samples, left):
    """Per sample and side: radius of the largest empty disc touching the centreline there.

    Offsets kept below it can't fold on tight inside corners or overlap a neighbouring section of
    track - one rule for both. For each other point j the disc centre along the normal at distance
    t is equidistant from i and j when t = |d|^2 / (2 * d.n).
    ponytail: O(n^2), ~1 s for 1 km at 1 m steps; use a grid/KD-tree if tracks get much longer.
    """
    n = len(samples)
    caps = {1: [math.inf] * n, -1: [math.inf] * n}
    for i in range(n):
        xi, yi = samples[i][0], samples[i][1]
        nx, ny = left[i]
        for j in range(n):
            if j == i:
                continue
            dx, dy = samples[j][0] - xi, samples[j][1] - yi
            lat = dx * nx + dy * ny
            if abs(lat) > 1e-6:
                side = 1 if lat > 0 else -1
                t = (dx * dx + dy * dy) / (2 * abs(lat))
                if t < caps[side][i]:
                    caps[side][i] = t
    return caps


# --- meshes ------------------------------------------------------------------------------------

ROAD_SUB = 2  # asphalt grid: rows per centreline sample along the track (~0.5 m)
ROAD_CELL_M = 0.5  # and columns at most this wide across it
# the asphalt's objects, pieces along the lap (2ROAD is the plates); AC lost a single dense 1ROAD in places
ROAD_NAMES = ("1ROAD", "3ROAD", "4ROAD", "5ROAD", "6ROAD", "7ROAD", "8ROAD", "9ROAD")


def _road_mesh(samples, left, half, pieces=len(ROAD_NAMES)):
    """The asphalt as a closed grid: ROAD_SUB rows per sample along, columns <= ROAD_CELL_M wide at the widest,
    heights = the centreline's (straight across), planar UVs. Cut along the lap into `pieces` (verts, faces, uvs) that
    repeat their boundary row - the same coordinates, so no gap between them."""
    n = len(samples)
    cols = max(1, math.ceil(2 * max(half) / ROAD_CELL_M))
    rows_ = n * ROAD_SUB

    def row(r):
        i, t = (r % rows_) // ROAD_SUB, (r % ROAD_SUB) / ROAD_SUB
        a, b = samples[i], samples[(i + 1) % n]
        la, lb = left[i], left[(i + 1) % n]
        cx, cy, cz = (a[k] + t * (b[k] - a[k]) for k in range(3))
        lx, ly = la[0] + t * (lb[0] - la[0]), la[1] + t * (lb[1] - la[1])
        ll = math.hypot(lx, ly) or 1.0
        h = half[i] + t * (half[(i + 1) % n] - half[i])
        return [(cx + u * h * lx / ll, cy + u * h * ly / ll, cz) for u in (-1.0 + 2.0 * c / cols for c in range(cols + 1))]

    out = []
    for p in range(pieces):
        r0, r1 = rows_ * p // pieces, rows_ * (p + 1) // pieces
        verts = [v for r in range(r0, r1 + 1) for v in row(r)]  # u -1 = right edge .. +1 = left edge
        w = cols + 1
        faces = [[k * w + c, (k + 1) * w + c, (k + 1) * w + c + 1, k * w + c + 1] for k in range(r1 - r0) for c in range(cols)]
        out.append((verts, faces, [(v[0] / ROAD_UV_M, v[1] / ROAD_UV_M) for v in verts]))
    return out


def _strip(rows_a, rows_b, mask, flip):
    """Quad strip between two rows of (pos, uv) (len n+1). mask[i] enables the quad i..i+1."""
    verts, uvs, faces, idx = [], [], [], {}

    def vid(k, rows):
        key = (k, rows is rows_b)
        if key not in idx:
            idx[key] = len(verts)
            verts.append(rows[k][0])
            uvs.append(rows[k][1])
        return idx[key]

    for i, on in enumerate(mask):
        if on:
            q = [vid(i, rows_a), vid(i + 1, rows_a), vid(i + 1, rows_b), vid(i, rows_b)]
            faces.append(q[::-1] if flip else q)
    return verts, faces, uvs


def _end_taper(mask, lift, ds, ramp_m):
    """Per-sample lift of a raised kerb along its quads `mask` (circular): 0 at both ends of every run, full `lift`
    after `ramp_m`, so the kerb doesn't start with a step (and an open end you can see under)."""
    n = len(mask)
    on = [mask[r - 1] or mask[r] for r in range(n)]  # row r joins quads r-1 and r
    end = [mask[r - 1] != mask[r] for r in range(n)]
    if not any(end):
        return [lift if on[0] else 0.0] * n
    d = [0 if end[r] or not on[r] else n for r in range(n)]  # rows from the nearest end of the run
    for _ in range(2):  # twice round, for runs across the seam
        for r in range(n):
            d[r] = min(d[r], d[r - 1] + 1)
        for r in reversed(range(n)):
            d[r] = min(d[r], d[(r + 1) % n] + 1)
    return [lift * min(1.0, d[r] * ds / ramp_m) if on[r] else 0.0 for r in range(n)]


def _kerb_taper(ids, tapers, ds, default):
    """Width factor per sample row for kerbs that narrow to a point at their ends (as painted), linearly over
    tapers[j] = [start, end] metres (driving order; default when None). No taper where a kerb meets another kerb."""
    n = len(ids)
    out = [1.0] * n
    starts = [i for i in range(n) if ids[i] is not None and ids[i] != ids[i - 1]]
    for a in starts:  # run of quads a..b (rows a..b+1)
        j, b = ids[a], a
        while ids[(b + 1) % n] == j and (b + 1) % n != a:
            b += 1
        t0, t1 = tapers[j] if tapers[j] else (default, default)
        t0 = t0 if ids[a - 1] is None else 0.0
        t1 = t1 if ids[(b + 1) % n] is None else 0.0
        for r in range(a, b + 2):
            f0 = min(1.0, (r - a) * ds / t0) if t0 > 0 else 1.0
            f1 = min(1.0, (b + 1 - r) * ds / t1) if t1 > 0 else 1.0
            out[r % n] = min(out[r % n], f0, f1)
    return out


def _chunks(name, material, parts, limit=60000):
    """Parts merged into as few objects as keep each under `limit` AC vertices (face corners when flat shaded, the
    vertices when smooth, see ac_vertex_count): name, name_2, name_3..."""
    groups, count = [[]], 0
    for p in parts:
        c = len(p[0]) if material in SMOOTH_MATERIALS else sum(len(f) for f in p[1])
        if groups[-1] and count + c > limit:
            groups.append([])
            count = 0
        groups[-1].append(p)
        count += c
    return [_merge(name if i == 0 else f"{name}_{i + 1}", material, g) for i, g in enumerate(groups)]


def _merge(name, material, parts):
    verts, faces, uvs = [], [], []
    for v, f, uv in parts:
        base = len(verts)
        verts += v
        uvs += uv
        faces += [[base + i for i in face] for face in f]
    return {"name": name, "material": material, "verts": verts, "faces": faces, "uvs": uvs}


def load_ground(path):
    """Regular x,y,h grid (data/elevation.csv) -> bilinear height(x, y), or None if there is no file."""
    if not os.path.exists(path):
        return None
    with open(path, newline="", encoding="utf-8") as f:
        rows = [(float(r["x"]), float(r["y"]), float(r["h"])) for r in csv.DictReader(line for line in f if not line.startswith("#"))]
    xs, ys = sorted({r[0] for r in rows}), sorted({r[1] for r in rows})
    cell = xs[1] - xs[0]
    grid = {(round((x - xs[0]) / cell), round((y - ys[0]) / cell)): h for x, y, h in rows}
    # GUGiK gives heights to 0.1 m: bilinear between them makes 10 cm terraces (waves on the plates and the grass).
    # One pass of a 3 x 3 binomial filter (the cells at the edge average what they have) smooths them away on the 2 m
    # grid while keeping banks like the one under the start straight's benches (+1.3 m over 3 m) - two passes didn't.
    for _ in range(1):
        out = {}
        for (i, j) in grid:
            acc = wsum = 0.0
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    h = grid.get((i + di, j + dj))
                    if h is not None:
                        w = (2 - abs(di)) * (2 - abs(dj))
                        acc, wsum = acc + w * h, wsum + w
            out[i, j] = acc / wsum
        grid = out

    def height(x, y):
        fx = min(max((x - xs[0]) / cell, 0), len(xs) - 1.0001)
        fy = min(max((y - ys[0]) / cell, 0), len(ys) - 1.0001)
        i, j, tx, ty = int(fx), int(fy), fx % 1, fy % 1
        return ((grid[i, j] * (1 - tx) + grid[i + 1, j] * tx) * (1 - ty)
                + (grid[i, j + 1] * (1 - tx) + grid[i + 1, j + 1] * tx) * ty)
    return height


def _ground_fn(samples, reach, ground):
    """Height of the ground at (x, y): track height inside `reach` of the centreline, blending into NMT beyond it.
    On the asphalt the track height is exact (the centreline between the two nearest samples: markings and plates
    under the track sit right on it); over EDGE_BLEND_M beyond the edge it blends into an inverse-distance (1/d^4)
    average of the samples, which runs smoothly across a plate between two straights instead of stepping where the
    nearest sample switches from one straight to the other.

    ponytail: O(samples) per call, a few s for the whole terrain; use a grid index if it grows. The heights are kept
    for the next build with the same track (the test builds one circle over and over).
    """
    return _ground_heights(tuple(tuple(s[:4]) for s in samples), tuple(reach), ground)


@functools.lru_cache(maxsize=4)
def _ground_heights(samples, reach, ground):
    n = len(samples)

    def exact(x, y, k):  # track height at the projection on the centreline segment k-1..k or k..k+1
        best = None
        for a, b in ((samples[k - 1], samples[k]), (samples[k], samples[(k + 1) % n])):
            dx, dy = b[0] - a[0], b[1] - a[1]
            t = min(max(((x - a[0]) * dx + (y - a[1]) * dy) / ((dx * dx + dy * dy) or 1e-12), 0.0), 1.0)
            d = (x - a[0] - t * dx) ** 2 + (y - a[1] - t * dy) ** 2
            if best is None or d < best[0]:
                best = (d, a[2] + t * (b[2] - a[2]))
        return best[1]

    @functools.lru_cache(maxsize=200000)
    def z_at(x, y):
        d2s = [(x - s[0]) ** 2 + (y - s[1]) ** 2 for s in samples]
        k = min(range(n), key=d2s.__getitem__)
        d2 = d2s[k]
        if ground and math.sqrt(d2) - reach[k] >= 6.0:  # wholly NMT: no need for the track's heights
            return ground(x, y) - GROUND_SINK_M
        z = exact(x, y, k)
        off_edge = math.sqrt(d2) - samples[k][3] / 2
        if off_edge > 0:
            ws = [1.0 / (d + 0.25) ** 2 for d in d2s]
            idw = sum(w * s[2] for w, s in zip(ws, samples)) / sum(ws)
            z += min(off_edge / EDGE_BLEND_M, 1.0) * (idw - z)
        z -= GROUND_SINK_M
        if ground:
            t = min(max((math.sqrt(d2) - reach[k]) / 6.0, 0.0), 1.0)
            z += t * (ground(x, y) - GROUND_SINK_M - z)
        return z
    return z_at


def _terrain_grid(z_at, extent, cell):
    """Terrain mesh on a `cell` grid and its exact height function.

    Each cell is split into two triangles along the same diagonal ((i, j)-(i+1, j+1)), written out as triangles so
    no exporter or ksEditor picks the diagonal: the run-off edge, plates and barrier feet can then sit exactly on it.
    """
    x0, y0, x1, y1 = extent
    # cells of `cell` m, the last column/row narrower so the mesh ends exactly on the extent (the photo's: UVs 0..1)
    nx, ny = max(1, math.ceil((x1 - x0) / cell - 1e-9)), max(1, math.ceil((y1 - y0) / cell - 1e-9))
    gx = [min(x0 + i * cell, x1) for i in range(nx + 1)]
    gy = [min(y0 + j * cell, y1) for j in range(ny + 1)]
    zs = {}

    def zv(i, j):
        if (i, j) not in zs:
            zs[i, j] = z_at(gx[i], gy[j])
        return zs[i, j]

    def height(x, y):
        i = min(max(math.floor((x - x0) / cell), 0), nx - 1)
        j = min(max(math.floor((y - y0) / cell), 0), ny - 1)
        tx, ty = (x - gx[i]) / (gx[i + 1] - gx[i]), (y - gy[j]) / (gy[j + 1] - gy[j])
        z00, z10, z01, z11 = zv(i, j), zv(i + 1, j), zv(i, j + 1), zv(i + 1, j + 1)
        if tx >= ty:  # triangle (00, 10, 11)
            return z00 + tx * (z10 - z00) + ty * (z11 - z10)
        return z00 + tx * (z11 - z01) + ty * (z01 - z00)  # triangle (00, 11, 01)

    def mesh():
        verts = [(gx[i], gy[j], zv(i, j)) for j in range(ny + 1) for i in range(nx + 1)]
        v = lambda i, j: j * (nx + 1) + i
        faces = [f for j in range(ny) for i in range(nx)
                 for f in ([v(i, j), v(i + 1, j), v(i + 1, j + 1)], [v(i, j), v(i + 1, j + 1), v(i, j + 1)])]
        return verts, faces, [(p[0] / UV_M, p[1] / UV_M) for p in verts]
    return mesh, height


def _on_terrain(poly, terrain, uv_m):
    """The terrain mesh cut out along a simple polygon and laid 3 cm over it (as the plates): follows the ground
    exactly with the terrain's own few triangles, for areas too big for _plate's grid."""
    ears = [(t, [min(p[k] for p in t) for k in (0, 1)], [max(p[k] for p in t) for k in (0, 1)]) for t in _triangulate(poly)]
    verts, faces = [], []
    tv, tf, _ = terrain
    for f in tf:
        tri = [tv[i] for i in f]
        x0, x1, y0, y1 = min(p[0] for p in tri), max(p[0] for p in tri), min(p[1] for p in tri), max(p[1] for p in tri)
        for ear, lo, hi in ears:
            if x1 <= lo[0] or x0 >= hi[0] or y1 <= lo[1] or y0 >= hi[1]:
                continue
            piece = tri
            for a, b in zip(ear, ear[1:] + ear[:1]):  # both convex: clip the triangle by the ear's sides in turn
                side = [(b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) for p in piece]
                cut = []
                for k, p in enumerate(piece):
                    q, dp, dq = piece[(k + 1) % len(piece)], side[k], side[(k + 1) % len(piece)]
                    if dp >= 0:
                        cut.append(p)
                    if (dp > 0 > dq) or (dp < 0 < dq):
                        cut.append(tuple(u + dp / (dp - dq) * (w - u) for u, w in zip(p, q)))
                piece = cut
                if not piece:
                    break
            for k in range(1, len(piece) - 1):
                a, b, c = piece[0], piece[k], piece[k + 1]
                if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 2e-4:
                    faces.append([len(verts), len(verts) + 1, len(verts) + 2])
                    verts += [(p[0], p[1], p[2] + GROUND_SINK_M - 0.02) for p in (a, b, c)]
    return verts, faces, [(x / uv_m, y / uv_m) for x, y, _ in verts]


def _barrier(points, z_at, height, thick):
    """Tyre wall along a polyline: two vertical sides + top, `thick` wide, standing on the ground."""
    m = len(points)
    closed = m > 2 and math.dist(points[0], points[-1]) < 1e-6
    rows = {}
    for side in (1, -1):
        for top in (False, True):
            rows[side, top] = []
    s = 0.0
    for i, (x, y) in enumerate(points):
        a = points[i - 1] if i > 0 else (points[-2] if closed else points[0])
        b = points[i + 1] if i < m - 1 else (points[1] if closed else points[-1])
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / d, dx / d
        if i:
            s += math.dist(points[i - 1], (x, y))
        zb = z_at(x, y)
        for side in (1, -1):
            px, py = x + side * thick / 2 * nx, y + side * thick / 2 * ny
            rows[side, False].append(((px, py, zb - 0.1), (s / UV_M, 0.0)))
            rows[side, True].append(((px, py, zb + height), (s / UV_M, height / UV_M)))
    every = [True] * (m - 1)
    return [_strip(rows[1, False], rows[1, True], every, True), _strip(rows[-1, False], rows[-1, True], every, False),
            _strip(rows[-1, True], rows[1, True], every, False)]


def _in_poly(p, poly):
    """Point-in-polygon (even-odd ray crossing)."""
    x, y, inside = p[0], p[1], False
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


def _triangulate(poly):
    """Ear clipping of a simple polygon (convex or not) -> counter-clockwise triangles."""
    cross = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    pts = list(poly)
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1])) < 0:
        pts.reverse()  # counter-clockwise -> faces point up
    tris = []
    while len(pts) > 3:
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            if cross(a, b, c) <= 1e-12:
                continue  # reflex (or collinear) corner: not an ear
            if any(cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0
                   for p in pts if p not in (a, b, c)):
                continue  # another corner inside: cutting here would overlap
            tris.append((a, b, c))
            del pts[i]
            break
        else:
            raise ValueError(f"extra_asphalt polygon is not simple (self-intersecting?): {poly}")
    return tris + [tuple(pts)]


def _plate(poly, z_at, cell=1.0):
    """Simple polygon, ear-clipped, each triangle split into a k x k triangle grid (~`cell` m) so the plate follows the
    ground instead of spanning it flat (the terrain between the corners would poke through). One k for the whole plate,
    so an edge shared by two triangles is split at the same points on both sides."""
    tris = _triangulate(poly)
    k = max(1, math.ceil(max(math.dist(a, b) for t in tris for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0]))) / cell))
    verts, faces = [], []
    for a, b, c in tris:
        idx = {}
        for i in range(k + 1):
            for j in range(k + 1 - i):
                x = a[0] + i / k * (b[0] - a[0]) + j / k * (c[0] - a[0])
                y = a[1] + i / k * (b[1] - a[1]) + j / k * (c[1] - a[1])
                idx[i, j] = len(verts)
                verts.append((x, y, z_at(x, y) + GROUND_SINK_M - 0.02))  # just under the main asphalt where they overlap
        for i in range(k):
            for j in range(k - i):
                faces.append([idx[i, j], idx[i + 1, j], idx[i, j + 1]])
                if i + j < k - 1:
                    faces.append([idx[i + 1, j], idx[i + 1, j + 1], idx[i, j + 1]])
    return verts, faces, [(x / ROAD_UV_M, y / ROAD_UV_M) for x, y, _ in verts]


WALL_MIN_M = 0.5  # tyre walls collide at least this high, whatever the stack (a low box launches karts)
TYRE_R = 0.3  # tyre barriers: car tyres lying flat, 0.6 m across (= wall_thickness_m), ~0.2 m each
TYRE_BLOCK = 3  # stacks per colour block (red / yellow alternate, as painted)
TYRE_MATERIALS = ("tyre_red", "tyre_yellow", "tyre_black")  # a barrier's "tyres": "black" = all black (unpainted)


ROW_GAP_M = 0.58  # two tyre rows side by side: centre to centre (tyres 0.6 m across, touching)


def _offset_line(points, d):
    """The polyline moved d metres to its left (mitred at the corners); a closed one stays closed."""
    m, closed = len(points), len(points) > 2 and math.dist(points[0], points[-1]) < 1e-6
    out = []
    for i, (x, y) in enumerate(points):
        a = points[i - 1] if i > 0 else (points[-2] if closed else points[0])
        b = points[i + 1] if i < m - 1 else (points[1] if closed else points[-1])
        dx, dy = b[0] - a[0], b[1] - a[1]
        dl = math.hypot(dx, dy) or 1.0
        out.append((x - dy / dl * d, y + dx / dl * d))
    return out


def _barrier_rows(barriers_spec):
    """features["barriers"] -> [(row name, barrier name, polyline, colour)]: one row per barrier, or two with "rows":
    2 - side by side ROW_GAP_M apart, symmetric about the traced line, or with "row2": {"side": "left" | "right",
    "tyres": colour} the first on the line and the second beside it on that side (the black ring round tyre_ring)."""
    out = []
    for b in barriers_spec:
        line, colour = [tuple(p) for p in b["points"]], b.get("tyres")
        if b.get("rows", 1) == 1:
            out.append((b["name"], b["name"], line, colour))
            continue
        r2 = b.get("row2")
        if r2:
            out += [(b["name"], b["name"], line, colour),
                    (b["name"] + "_row2", b["name"], _offset_line(line, ROW_GAP_M * (1 if r2["side"] == "left" else -1)),
                     r2.get("tyres", colour))]
        else:
            out += [(b["name"], b["name"], _offset_line(line, ROW_GAP_M / 2), colour),
                    (b["name"] + "_row2", b["name"], _offset_line(line, -ROW_GAP_M / 2), colour)]
    return out


def _clear_rows(rows):
    """Second rows stop where they would run into another barrier (the black ring round tyre_ring where
    infield_long joins it): their points closer than ROW_GAP_M to another barrier's line are dropped and the row is
    split there (pieces name_row2, name_row2b, ...; shorter than two tyres are dropped)."""
    out = []
    for row, name, line, colour in rows:
        if row == name:
            out.append((row, name, line, colour))
            continue
        others = [ln for r, n, ln, _ in rows if n != name]
        dense = _densify(line, 0.25)
        keep = [all(_dist_to_polyline(p, ln) >= ROW_GAP_M for ln in others) for p in dense]
        pieces, cur = [], []
        for p, k in zip(dense, keep):
            if k:
                cur.append(p)
            elif cur:
                pieces.append(cur)
                cur = []
        if cur:
            pieces.append(cur)
        if len(pieces) > 1 and keep[0] and keep[-1] and math.dist(line[0], line[-1]) < 1e-6:
            pieces = [pieces[-1] + pieces[0][1:]] + pieces[1:-1]  # a closed ring cut once: one piece round the cut
        pieces = [pc for pc in pieces if sum(math.dist(a, b) for a, b in zip(pc, pc[1:])) >= 4 * TYRE_R]
        out += [(row + "bcdefgh"[k - 1] if k else row, name, pc, colour) for k, pc in enumerate(pieces)]
    return out


TYRE_SEG = 12  # segments round a stack (smooth shaded, so it reads round)
# one tyre's outside, from the joint below it to the joint above: (fraction of its height, radius / TYRE_R). Car
# tyres lying flat: the tread bulges out between its shoulders, the sidewalls of two tyres meet in a groove
TYRE_SIDE = ((0.0, 0.86), (0.2, 0.98), (0.5, 1.0), (0.8, 0.98), (1.0, 0.86))
TYRE_BEAD = 0.62  # the hole in the top tyre (the rim's seat): radius / TYRE_R
TYRE_HOLE_M = 0.08  # the hole's wall goes this far down to a dark floor
# rows of the tyre texture (v; textures.tyre draws them): the bottom tyre's side (mud), the other tyres' sides, the
# top tyre's upper sidewall (outer edge to bead), the hole's wall, its floor
TYRE_V = {"bottom": (0.0, 0.4), "side": (0.4, 0.8), "top": (0.8, 0.9), "hole": (0.9, 0.97), "floor": (0.97, 1.0)}


def _tyre_stacks(points, base_fn, height, seg=TYRE_SEG, colour=None):
    """Visual tyre stacks along a barrier polyline: one stack every 2 * TYRE_R, round(height / 0.2) tyres high,
    in blocks of red and yellow, or all one `colour` (e.g. "black": the plain rows along the embankment).

    Every tyre is its own ring band (TYRE_SIDE; no shared vertices, so the groove between two tyres stays sharp
    under smooth shading), turned by its own u offset so neighbours don't repeat the texture; on top the upper
    sidewall down to the bead, the hole's wall and its floor. u goes round (one texture width per turn), v runs
    through the TYRE_V rows. Returns {material: (verts, faces, uvs)}; the collision stays the plain 1WALL box.
    """
    n_t = max(1, round(height / 0.2))
    top = height + 0.01  # 1 cm above the collision box, so its top doesn't flicker through
    th = top / n_t
    total = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    count = max(1, round(total / (2 * TYRE_R)))
    out = {m: ([], [], []) for m in TYRE_MATERIALS}
    seg_i, done = 0, 0.0
    for j in range(count + (0 if points[0] == points[-1] else 1)):
        s = j * total / count if count else 0.0
        while seg_i < len(points) - 2 and done + math.dist(points[seg_i], points[seg_i + 1]) < s:
            done += math.dist(points[seg_i], points[seg_i + 1])
            seg_i += 1
        a, b = points[seg_i], points[seg_i + 1]
        t = min(1.0, (s - done) / (math.dist(a, b) or 1.0))
        cx, cy = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
        z0 = base_fn(cx, cy)
        verts, faces, uvs = out[f"tyre_{colour}" if colour else
                                "tyre_red" if (j // TYRE_BLOCK) % 2 == 0 else "tyre_yellow"]
        seed = int(abs(cx * 73.1 + cy * 19.7) * 100)

        def band(rings, row, off):
            """rings [(z, r, fraction of the row)] -> a quad band, faces out (up, or into the hole going down)."""
            base, (v0, v1) = len(verts), TYRE_V[row]
            for z, r, f in rings:
                for k in range(seg + 1):  # seg + 1 columns: the texture seam gets its own vertices
                    ang = 2 * math.pi * k / seg
                    verts.append((cx + r * math.cos(ang), cy + r * math.sin(ang), z0 + z))
                    uvs.append((off + k / seg, v0 + f * (v1 - v0)))
            for ring in range(len(rings) - 1):
                for k in range(seg):
                    p = base + ring * (seg + 1) + k
                    faces.append([p, p + 1, p + seg + 2, p + seg + 1])

        for i in range(n_t):
            off = (seed * 0.618 * (i + 1)) % 1.0
            band([(th * (i + f), TYRE_R * r, f) for f, r in TYRE_SIDE], "bottom" if i == 0 else "side", off)
        off, bead, floor_z = (seed * 0.382) % 1.0, TYRE_BEAD * TYRE_R, top - TYRE_HOLE_M
        band([(top, TYRE_R * TYRE_SIDE[-1][1], 0.0), (top - 0.01, bead, 1.0)], "top", off)
        band([(top - 0.01, bead, 0.0), (floor_z, bead, 1.0)], "hole", off)
        base = len(verts)  # the floor: a fan (own ring: the crease from the wall stays sharp)
        for k in range(seg + 1):
            ang = 2 * math.pi * k / seg
            verts.append((cx + bead * math.cos(ang), cy + bead * math.sin(ang), z0 + floor_z))
            uvs.append((off + k / seg, TYRE_V["floor"][0]))
        verts.append((cx, cy, z0 + floor_z))
        uvs.append((off + 0.5, TYRE_V["floor"][1]))
        faces += [[base + k, base + k + 1, base + seg + 1] for k in range(seg)]
    return out


TREE_VARIANTS = 8  # tree kinds side by side in the tree texture, u (tree_bake.KINDS / textures.TREE_KINDS)
MAPLE, OAK, WILLOW, FIR, BIRCH, ASH, HORNBEAM, SHRUB = range(TREE_VARIANTS)
TREE_VIEWS = 2  # views of each kind above one another, v: the crossed planes alternate between them


TREE_OUTLINES = {  # the crowns' outlines: (height, half width) in tree heights, for tree_bake and _clump_trees
    MAPLE: [(0.20, 0.16), (0.35, 0.36), (0.55, 0.42), (0.78, 0.30), (0.95, 0.10)],
    OAK: [(0.16, 0.20), (0.34, 0.42), (0.58, 0.46), (0.80, 0.34), (0.94, 0.14)],
    WILLOW: [(0.06, 0.44), (0.25, 0.60), (0.50, 0.60), (0.75, 0.42), (0.93, 0.16)],
    BIRCH: [(0.20, 0.10), (0.36, 0.20), (0.58, 0.21), (0.80, 0.13), (0.97, 0.03)],
    ASH: [(0.14, 0.14), (0.32, 0.27), (0.58, 0.30), (0.82, 0.21), (0.96, 0.06)],
    HORNBEAM: [(0.05, 0.30), (0.20, 0.40), (0.45, 0.33), (0.72, 0.18), (0.96, 0.03)],
    SHRUB: [(0.04, 0.50), (0.30, 0.66), (0.60, 0.58), (0.88, 0.26)],
}
CLUMP_LOOKS = 4  # leaf looks side by side in the clump texture (tree_bake.clumps): light, mid, oak, dark
CLUMP_LOOK = {MAPLE: 0, BIRCH: 0, WILLOW: 1, ASH: 1, OAK: 2, SHRUB: 2, HORNBEAM: 3}
CLUMP_TREE_M = 27.0  # trees nearer than this to the centreline are built of clumps, the rest are sprites


def _clump_trees(trees, ground):
    """Trees close to the track, built up instead of a sprite: a trunk and limbs, and leaf clumps under the surface of
    the kind's outline - each a card facing outwards and one across it, twice drawn (AC draws one side); the inner and
    the low ones from the texture's shaded rows. -> {material: parts}, one part per tree."""
    out = {"tree_clump": [], "bark": [], "bark_birch": []}
    for t in trees:
        x, y, r, h = t[:4]
        seed = int(abs(x * 7.3 + y * 13.1) * 10)
        kind = t[4] if len(t) > 4 else tree_kind(r, h, seed)
        rng, z0 = random.Random(seed), ground(x, y) - 0.1
        outline = TREE_OUTLINES[kind]
        widest, (lo, top) = max(w for _, w in outline), (outline[0][0], outline[-1][0])

        def half(z):
            for (za, wa), (zb, wb) in zip(outline, outline[1:]):
                if z <= zb:
                    return (wa + (wb - wa) * max(z - za, 0) / (zb - za)) / widest * r
            return outline[-1][1] / widest * r
        size = min(max(0.42 * r, 0.7), 1.7)
        area = sum(2 * math.pi * half(lo + (top - lo) * (k + 0.5) / 8) * (top - lo) * h / 8 for k in range(8))
        count = min(max(round(1.5 * area / (math.pi * size * size)), 14), 64)
        spots = []
        while len(spots) < count:
            tries = []
            for _ in range(10):
                z = rng.uniform(lo, top)
                if rng.random() * r > half(z) + 0.1 * r:
                    continue
                a, inner = rng.uniform(0, 2 * math.pi), len(spots) % 4 == 3
                d = max(half(z) - 0.7 * size, 0) * (rng.uniform(0.0, 0.6) if inner else 1)
                tries.append((d * math.cos(a), d * math.sin(a), max(z * h, 0.75 * size), a, inner))
            if tries:
                spots.append(max(tries, key=lambda q: min((math.dist(q[:3], o[:3]) for o in spots), default=0)))
        verts, faces, uvs = [], [], []
        look = CLUMP_LOOK[kind]
        for px, py, pz, a, inner in spots:
            full = 1.25 * size * rng.uniform(0.85, 1.2)
            shade = 2 if inner or pz / h < lo + 0.22 * (top - lo) else 0
            for card in range(2):  # the one across is smaller and in the shade: seen edge-on it is a streak
                s = full * (1 - 0.3 * card)
                yaw = a + math.pi / 2 * (1 - card) + rng.uniform(-0.5, 0.5)
                tilt, roll = rng.uniform(-0.45, 0.45), rng.uniform(-0.35, 0.35)
                ux, uy = math.cos(yaw), math.sin(yaw)
                U = (ux * math.cos(roll), uy * math.cos(roll), math.sin(roll))
                nx, ny = -uy * math.sin(tilt), ux * math.sin(tilt)
                V = (nx - ux * math.sin(roll) * math.cos(tilt), ny - uy * math.sin(roll) * math.cos(tilt), math.cos(roll) * math.cos(tilt))
                base, row = len(verts), max(shade, 2 * card) + rng.randrange(2)
                flip = rng.random() < 0.5
                for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                    verts.append((x + px + s * (su * U[0] + sv * V[0]), y + py + s * (su * U[1] + sv * V[1]),
                                  max(z0 + pz + s * (su * U[2] + sv * V[2]), z0)))
                    uvs.append(((look + (0.5 - su / 2 if flip else 0.5 + su / 2)) / CLUMP_LOOKS, (row + 0.5 + sv / 2) / 4))
                faces += [[base, base + 1, base + 2, base + 3], [base + 3, base + 2, base + 1, base]]
        out["tree_clump"].append((verts, faces, uvs))
        wood = ([], [], [])
        thick = 0.011 * h + 0.03 * r

        def limb(p, q, r0, r1, seg=8, rings=4):
            b = len(wood[0])
            L = math.dist(p, q)
            for i in range(rings + 1):
                k = i / rings
                for j in range(seg + 1):
                    g = 2 * math.pi * j / seg
                    rad = r0 + (r1 - r0) * k
                    wood[0].append((p[0] + (q[0] - p[0]) * k + rad * math.cos(g), p[1] + (q[1] - p[1]) * k + rad * math.sin(g),
                                    p[2] + (q[2] - p[2]) * k))
                    wood[2].append((j / seg, L * k / 2))
            for i in range(rings):
                for j in range(seg):
                    m = b + i * (seg + 1) + j
                    wood[1].append([m, m + 1, m + seg + 2, m + seg + 1])
        for sx, sy in ([(0, 0)] if kind != SHRUB else [(0.1, 0.05), (-0.1, 0.06), (0.0, -0.1)]):
            limb((x + sx, y + sy, z0 - 0.3), (x + 3 * sx, y + 3 * sy, z0 + 0.85 * top * h), thick * (1 if kind != SHRUB else 0.5), 0.03)
        for px, py, pz, _, inner in spots[::3]:
            d = math.hypot(px, py)
            z1 = min(max(pz - 0.7 * d, 0.12 * h), 0.8 * top * h)
            if pz > z1 + 0.2:
                limb((x, y, z0 + z1), (x + px, y + py, z0 + pz), 0.3 * thick, 0.015, 5, 2)
        out["bark_birch" if kind == BIRCH else "bark"].append(wood)
    return out


def tree_kind(r, h, seed):
    """The sprite whose own proportions suit a crown of radius r on a tree h tall, so that it isn't stretched: a low one
    a shrub, a tall slim one a birch or an ash, a broad one a willow or an oak, else a maple or an oak."""
    slim = h / (2 * r)
    if h < 4.5:
        return SHRUB if slim < 1.2 else HORNBEAM
    if slim > 1.35:
        return (BIRCH, ASH, ASH)[seed % 3] if h > 9 else (ASH, MAPLE)[seed % 2]
    return (WILLOW, OAK)[seed % 2] if slim < 1.0 else (MAPLE, OAK, MAPLE)[seed % 3]


TREE_V_INSET = 0.004  # off the top of a view row: the row above starts with its trees' feet (mipmaps pull them in)
TREE_GRID = (6, 6)  # cells across, up in a waved plane


def _trees(trees, ground, planes=4, wave=False):
    """Each tree [x, y, crown radius, height(, sprite kind)]: `planes` vertical planes crossed (four: at 45 deg),
    2.4 r wide (the sprite's crown fills ~80 % of it), double-sided (AC draws one side), standing 0.1 m into the
    ground; without a kind the one that suits its proportions (tree_kind), and a turn per tree, so neighbours differ.
    Neighbouring planes show different views of the kind (the second view is the tree turned 90 deg).
    wave: the planes are sheets waving through the crown instead of flat (the foot stays straight): a flat one seen
    edge-on is a dark column in the middle of the tree. For the trees near the track, it takes 36 x the faces."""
    verts, faces, uvs = [], [], []
    for t in trees:
        x, y, r, h = t[:4]
        seed = int(abs(x * 7.3 + y * 13.1) * 10)
        var = t[4] if len(t) > 4 else tree_kind(r, h, seed)
        turn = (seed % 45) * math.pi / 180
        z0, half = ground(x, y) - 0.1, 1.2 * r
        u0, u1 = var / TREE_VARIANTS, (var + 1) / TREE_VARIANTS
        for k in range(planes):
            a = turn + k * math.pi / planes
            dx, dy = half * math.cos(a), half * math.sin(a)
            v0, v1 = (k % TREE_VIEWS) / TREE_VIEWS, (k % TREE_VIEWS + 1) / TREE_VIEWS
            v1 -= TREE_V_INSET
            base = len(verts)
            if wave:
                nx, nz = TREE_GRID
                rng = random.Random(seed * 8 + k)
                for j in range(nz + 1):
                    deep = 0.32 * r * min(max((j / nz - 0.1) / 0.25, 0.0), 1.0)
                    for i in range(nx + 1):
                        s, d = 2 * i / nx - 1, rng.uniform(-deep, deep)
                        verts.append((x + dx * s - d * math.sin(a), y + dy * s + d * math.cos(a), z0 + h * j / nz))
                        uvs.append((u0 + (u1 - u0) * i / nx, v0 + (v1 - v0) * j / nz))
                for j in range(nz):
                    for i in range(nx):
                        q = base + j * (nx + 1) + i
                        q = [q, q + 1, q + nx + 2, q + nx + 1]
                        faces += [q, q[::-1]]
                continue
            verts += [(x - dx, y - dy, z0), (x + dx, y + dy, z0), (x + dx, y + dy, z0 + h), (x - dx, y - dy, z0 + h)]
            uvs += [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
            faces += [[base, base + 1, base + 2, base + 3], [base + 3, base + 2, base + 1, base]]
    return verts, faces, uvs


TUFT_VARIANTS = 4  # sprites side by side in textures.long_grass
TUFT_STEP_M = 0.3
TUFT_TALL, TUFT_LOW = (0.16, 0.36), (0.08, 0.15)  # heights [m]: where the mower can't reach / behind the kerbs


def _tarps(specs, ground):
    """Plastic sheets lying over a bank (features "tarps"): each along a line, `width` m across, draped on the ground
    with folds, the edges ragged and on the ground. -> {material: parts}; scenery, no collision."""
    out = {}
    for n, s in enumerate(specs):
        line, w = _densify([tuple(p) for p in s["points"]], 0.3), s["width"] / 2
        rng, m = random.Random(500 + n), 12
        folds = [(rng.uniform(1.2, 3.2), rng.uniform(-2.5, 2.5), rng.uniform(0, 6.3), rng.uniform(0.02, 0.055)) for _ in range(7)]
        verts, uvs, run = [], [], 0.0
        ragged = [[rng.uniform(-1, 1) for _ in range(len(line) // 4 + 3)] for _ in range(2)]
        for i, p in enumerate(line):
            q0, q1 = line[max(i - 2, 0)], line[min(i + 2, len(line) - 1)]
            L = math.dist(q0, q1)
            dx, dy = (q1[0] - q0[0]) / L, (q1[1] - q0[1]) / L
            run += math.dist(p, line[i - 1]) if i else 0.0
            end = min(run, 1.2) / 1.2 * 0.35 + 0.65
            for j in range(m + 1):
                t = 2 * j / m - 1  # left (+1) .. right (-1) of the line
                e = ragged[t > 0]
                k = i / 4
                rag = e[int(k)] + (e[int(k) + 1] - e[int(k)]) * (k % 1)
                a = t * w * end * (1 + 0.22 * rag)
                x, y = p[0] - dy * a, p[1] + dx * a
                fold = sum(abs(math.sin(fx * run + fa * a + ph)) * h for fx, fa, ph, h in folds)
                rim = j in (0, m) or i in (0, len(line) - 1)
                verts.append((x, y, ground(x, y) + (-0.03 if rim else 0.07 + fold)))
                uvs.append((run / 2, a / 2))
        faces = [[i * (m + 1) + j, (i + 1) * (m + 1) + j, (i + 1) * (m + 1) + j + 1, i * (m + 1) + j + 1]
                 for i in range(len(line) - 1) for j in range(m)]
        out.setdefault(s["material"], []).append((verts, faces, uvs))
    return out


def _tufts(line, side_offsets, height, green, clear, zfn, seed=0, look=0.0):
    """Tufts of uncut grass along a polyline, one part each: two crossed double-sided planes. Every TUFT_STEP_M on each
    side offset (jittered, left positive), only where the place is clear(x, y) and the photo is green(x, y) `look` m
    further out - right beside tyres and kerbs it shows their blurred colours and shadow."""
    rng, out = random.Random(seed), []
    for (ax, ay), (bx, by) in zip(line, line[1:]):
        d = math.dist((ax, ay), (bx, by))
        if d < 1e-6:
            continue
        nx, ny = -(by - ay) / d, (bx - ax) / d
        count = int(d / TUFT_STEP_M + rng.random())
        for off in side_offsets:
            for _ in range(count):
                t, o = rng.random(), off + rng.uniform(-0.07, 0.07)
                x, y = ax + (bx - ax) * t + nx * o, ay + (by - ay) * t + ny * o
                h, turn, var = rng.uniform(*height), rng.uniform(0, math.pi), rng.randrange(TUFT_VARIANTS)
                far = look if off > 0 else -look
                if not clear(x, y) or not green(x + nx * far, y + ny * far):
                    continue
                z, half = zfn(x, y) - 0.02, 0.10 + 0.45 * h
                v, f, uv = [], [], []
                for a in (turn, turn + math.pi / 2):
                    dx, dy, k = half * math.cos(a), half * math.sin(a), len(v)
                    v += [(x - dx, y - dy, z), (x + dx, y + dy, z), (x + dx, y + dy, z + h), (x - dx, y - dy, z + h)]
                    uv += [((var + p) / TUFT_VARIANTS, q) for p, q in ((0, 0), (1, 0), (1, 1), (0, 1))]
                    f += [[k, k + 1, k + 2, k + 3], [k + 3, k + 2, k + 1, k]]
                out.append((v, f, uv))
    return out


# spectator benches (5 cm photo: seats ~0.45 m deep, runs of ~8 m with ~1 m gaps; photos: red planks on dark frames)
# two rows of them, one behind the other up the bank (project author): row centres this far from the stand line
BENCH = dict(unit=8.0, gap=1.0, seat=0.43, planks=3, plank_w=0.13, plank_gap=0.03, plank_t=0.04, frame_every=2.0,
             leg=0.05, rows=(-0.55, 0.55))
FENCE = dict(offset=2.9, height=2.5, post_every=2.5, post=0.06, uv_m=2.5, uv_h=1.8)  # wire mesh behind them (photos: ~2.5 m, galvanised); the mesh texture repeats every uv_m x uv_h


def _cuboid(cx, cy, z0, along, across, height, ux, uy, uv):
    """Axis box along unit (ux, uy): `along` x `across` x `height`, base at z0, no bottom face; every face mapped to
    the uv rectangle (u0, v0, u1, v1) of the bench atlas."""
    nx, ny = -uy, ux
    a, c = along / 2, across / 2
    corners = [(cx + sa * a * ux + sc * c * nx, cy + sa * a * uy + sc * c * ny) for sa, sc in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    verts = [(x, y, z0) for x, y in corners] + [(x, y, z0 + height) for x, y in corners]
    u0, v0, u1, v1 = uv
    faces = [[4, 5, 6, 7]] + [[k, (k + 1) % 4, 4 + (k + 1) % 4, 4 + k] for k in range(4)]
    out_v, out_f, out_uv = [], [], []
    for f in faces:  # own corners per face, so each maps the whole uv rectangle
        base = len(out_v)
        out_v += [verts[i] for i in f]
        out_uv += [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
        out_f.append([base, base + 1, base + 2, base + 3])
    return out_v, out_f, out_uv


def _beam(p, q, zp, zq, width, thick, uv):
    """A box from p to q (plan), its top at zp / zq at the ends (follows the slope), `width` across, `thick` deep."""
    d = math.dist(p, q) or 1.0
    nx, ny = -(q[1] - p[1]) / d * width / 2, (q[0] - p[0]) / d * width / 2
    top = [(p[0] - nx, p[1] - ny, zp), (q[0] - nx, q[1] - ny, zq), (q[0] + nx, q[1] + ny, zq), (p[0] + nx, p[1] + ny, zp)]
    bot = [(x, y, z - thick) for x, y, z in top]
    u0, v0, u1, v1 = uv
    quads = [top[::-1] if False else top, [bot[3], bot[2], bot[1], bot[0]]]
    for k in range(4):
        a, b = k, (k + 1) % 4
        quads.append([bot[a], bot[b], top[b], top[a]])
    verts, faces, uvs = [], [], []
    for qd in quads:
        base = len(verts)
        verts += qd
        uvs += [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
        faces.append([base, base + 1, base + 2, base + 3])
    return verts, faces, uvs


def _stands(points, ground, away, runs=None, fence_offset=None):
    """Spectator area along a polyline: benches and, `away` from the track behind them, a wire mesh fence with posts.

    runs: [[s0, s1], ...] metres along the polyline where a bench stands (traced on the photo), else BENCH unit / gap
    repeated. A bench = BENCH planks (red, along it, following the slope) on frames every ~frame_every m (two dark
    legs and a cross bar). Returns (bench parts, fence parts, fence line); benches + posts use the bench atlas
    (planks u 0..0.5, metal u 0.5..1), the fence its alpha-tested mesh texture."""
    benches, fence = [], []
    total = sum(math.dist(a, b) for a, b in zip(points, points[1:]))

    def at(s):
        for a, b in zip(points, points[1:]):
            d = math.dist(a, b)
            if s <= d or b is points[-1]:
                t = min(1.0, s / (d or 1.0))
                ux, uy = (b[0] - a[0]) / (d or 1.0), (b[1] - a[1]) / (d or 1.0)
                return a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), ux, uy
            s -= d
    B, F = BENCH, FENCE
    # inset: at the very edge the neighbouring colour bleeds in
    red, yellow, metal = (0.01, 0.0, 0.24, 1.0), (0.26, 0.0, 0.49, 1.0), (0.51, 0.0, 0.99, 1.0)
    if runs is None:
        runs, s = [], B["gap"] / 2
        while s + B["unit"] <= total:
            runs.append([s, s + B["unit"]])
            s += B["unit"] + B["gap"]
    depth = B["planks"] * B["plank_w"] + (B["planks"] - 1) * B["plank_gap"]
    for k_run, (s0, s1), row in ((k, r, o) for k, r in enumerate(runs) for o in B["rows"]):
        wood = red if k_run % 2 == 0 else yellow  # each pair one colour, the pairs alternate
        s0, s1 = max(0.0, s0), min(total, s1)
        n = max(1, round((s1 - s0) / B["frame_every"]))
        stations = [s0 + (s1 - s0) * k / n for k in range(n + 1)]
        pts = [(x + away * -uy * row, y + away * ux * row, ux, uy) for x, y, ux, uy in (at(t) for t in stations)]
        seat_z = [ground(x, y) + B["seat"] for x, y, _, _ in pts]
        for k in range(B["planks"]):  # planks along the bench, side by side across it
            off = -depth / 2 + B["plank_w"] / 2 + k * (B["plank_w"] + B["plank_gap"])
            for (xa, ya, ux, uy), (xb, yb, _, _), za, zb in zip(pts, pts[1:], seat_z, seat_z[1:]):
                nx, ny = -uy * off, ux * off
                benches.append(_beam((xa + nx, ya + ny), (xb + nx, yb + ny), za, zb, B["plank_w"], B["plank_t"], wood))
        for (x, y, ux, uy), z in zip(pts, seat_z):  # frames: two legs and a cross bar under the planks
            nx, ny = -uy, ux
            for e in (-1, 1):
                lx, ly = x + e * (depth / 2 - 0.05) * nx, y + e * (depth / 2 - 0.05) * ny
                g = ground(lx, ly) - 0.05
                benches.append(_cuboid(lx, ly, g, B["leg"], B["leg"], z - B["plank_t"] - g, ux, uy, metal))
            benches.append(_beam((x - nx * depth / 2, y - ny * depth / 2), (x + nx * depth / 2, y + ny * depth / 2),
                                 z - B["plank_t"], z - B["plank_t"], 0.05, 0.05, metal))
    # the fence: one quad per polyline segment (double-sided), offset away from the track
    off = F["offset"] if fence_offset is None else fence_offset
    line = []
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        d = math.dist((ax, ay), (bx, by)) or 1.0
        nx, ny = away * -(by - ay) / d, away * (bx - ax) / d
        line.append(((ax + nx * off, ay + ny * off), (bx + nx * off, by + ny * off)))
    run = 0.0
    for (p, q) in line:
        d = math.dist(p, q)
        zp, zq = ground(*p) - 0.05, ground(*q) - 0.05
    mesh, posts = _fence([line[0][0]] + [q for _, q in line], ground, F["height"])
    return benches, fence + mesh, [line[0][0]] + [q for _, q in line], posts


def _fence(points, ground, height, post_every=None, tile=(None, None)):
    """A fence along a polyline: one double-sided quad per segment (mesh texture repeating every tile = (m along,
    m up); FENCE uv_m / uv_h by default) and posts (galvanised, lamp atlas light half) every post_every m.
    Returns (mesh parts, post parts)."""
    F = FENCE
    every = post_every or F["post_every"]
    tu, tv = tile[0] or F["uv_m"], tile[1] or F["uv_h"]
    mesh, posts, run = [], [], 0.0
    for p, q in zip(points, points[1:]):
        d = math.dist(p, q) or 1.0
        zp, zq = ground(*p) - 0.05, ground(*q) - 0.05
        v = [(p[0], p[1], zp), (q[0], q[1], zq), (q[0], q[1], zq + height), (p[0], p[1], zp + height)]
        uv = [(run / tu, 0.0), ((run + d) / tu, 0.0), ((run + d) / tu, height / tv), (run / tu, height / tv)]
        mesh.append((v, [[0, 1, 2, 3], [3, 2, 1, 0]], uv))
        n = max(1, round(d / every))
        for k in range(n + (1 if q == points[-1] else 0)):
            t = k / n
            px_, py_ = p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])
            posts.append(_cuboid(px_, py_, ground(px_, py_) - 0.1, F["post"], F["post"], height + 0.15,
                                 (q[0] - p[0]) / d, (q[1] - p[1]) / d, (0.5, 0.0, 1.0, 1.0)))
        run += d
    return mesh, posts


PANEL = dict(length=3.5, tube=0.042, foot=(0.7, 0.24, 0.14))  # a mobile fence panel; its foot across the fence


def _panel_fence(points, ground, height):
    """A fence of mobile panels (photo from the paddock): every segment in whole panels about PANEL["length"] long, each
    a galvanised tube frame filled with the mesh, its uprights standing in dark feet laid across the fence, which
    neighbours share. Returns (mesh parts, frame parts)."""
    galv, dark, tube = (0.5, 0.0, 1.0, 1.0), (0.1, 0.4, 0.4, 0.6), PANEL["tube"]
    along, across, tall = PANEL["foot"]
    joints = [tuple(points[0])]
    for p, q in zip(points, points[1:]):
        n = max(1, round(math.dist(p, q) / PANEL["length"]))
        joints += [(p[0] + (q[0] - p[0]) * k / n, p[1] + (q[1] - p[1]) * k / n) for k in range(1, n + 1)]
    mesh, frame = [], []
    for i, (x, y) in enumerate(joints):
        a, b = joints[max(i - 1, 0)], joints[min(i + 1, len(joints) - 1)]
        d = math.dist(a, b) or 1.0
        frame.append(_cuboid(x, y, ground(x, y) - 0.02, along, across, tall + 0.02, -(b[1] - a[1]) / d, (b[0] - a[0]) / d, dark))
    for p, q in zip(joints, joints[1:]):
        d = math.dist(p, q) or 1.0
        ux, uy = (q[0] - p[0]) / d, (q[1] - p[1]) / d
        a, b = (p[0] + 0.05 * ux, p[1] + 0.05 * uy), (q[0] - 0.05 * ux, q[1] - 0.05 * uy)
        za, zb = ground(*a), ground(*b)
        for x, y, z in ((*a, za), (*b, zb)):
            frame.append(_cuboid(x, y, z + 0.03, tube, tube, height - 0.03, ux, uy, galv))
        for h in (0.2, height):
            frame.append(_beam(a, b, za + h, zb + h, tube, tube, galv))
        w, t = d - 0.1, height - 0.2
        mesh.append(([(*a, za + 0.2), (*b, zb + 0.2), (*b, zb + height), (*a, za + height)], [[0, 1, 2, 3], [3, 2, 1, 0]],
                     [(0.0, 0.0), (w / FENCE["uv_m"], 0.0), (w / FENCE["uv_m"], t / FENCE["uv_h"]), (0.0, t / FENCE["uv_h"])]))
    return mesh, frame


def _gate(a, b, ground, height):
    """A field gate between posts a and b: a galvanised tube frame (top, bottom and a mid rail, end and middle
    stiles) with mesh filling it (photo by the road). Returns (frame parts, mesh parts)."""
    d = math.dist(a, b) or 1.0
    ux, uy = (b[0] - a[0]) / d, (b[1] - a[1]) / d
    z = max(ground(*a), ground(*b))
    galv, tube = (0.5, 0.0, 1.0, 1.0), 0.05
    frame = []
    for h in (0.15, height / 2, height):
        frame.append(_beam(a, b, z + h, z + h, tube, tube, galv))
    for t in (0.0, 0.5, 1.0):
        x, y = a[0] + ux * d * t, a[1] + uy * d * t
        frame.append(_cuboid(x, y, ground(x, y) - 0.1, tube, tube, z - ground(x, y) + height + 0.1, ux, uy, galv))
    for e in (a, b):  # the gate posts, a little taller
        frame.append(_cuboid(e[0], e[1], ground(*e) - 0.1, 0.08, 0.08, z - ground(*e) + height + 0.3, ux, uy, galv))
    v = [(a[0], a[1], z + 0.15), (b[0], b[1], z + 0.15), (b[0], b[1], z + height), (a[0], a[1], z + height)]
    mesh = [(v, [[0, 1, 2, 3], [3, 2, 1, 0]], [(0, 0), (d / FENCE["uv_m"], 0), (d / FENCE["uv_m"], (height - 0.15) / FENCE["uv_h"]),
                                               (0, (height - 0.15) / FENCE["uv_h"])])]
    return frame, mesh


PAINT_LIFT = 0.008  # painted areas on a plate / the asphalt; their outlines a little higher
FACADE_TILE_M = {"club": 6.0, "annex": 4.0, "booth": 4.2, "shed": 3.0, "garage": 3.0}  # facade textures repeat every this many metres (textures)
SCENERY_PREFIXES = ("LONG_GRASS", "TARPS", "CAR_", "KART_", "CONES", "TREES", "FENCE", "STANDS", "BLDG_", "BOARD", "LAMPS", "FAR_", "BANNERS", "TENTS")  # vertical / boxy: only degenerate faces count
FAR_SKIRT_M = 0.6  # skirt hanging from the terrain's edge: no crack where the coarse surroundings meet it
FAR_TREE_SINK_M = 1.0  # surrounding trees stand this far into the ground (coarse ground cells on slopes)
FAR_TREE_WAVE_M = 200.0  # nearer than this: their planes waved (_trees)
FAR_TREE_FULL_M = 300.0  # surrounding trees farther than this from the track: two crossed planes instead of four
FAR_WALL_COLOURS = 6  # house wall materials far_wall_0..5 (textures.FAR_WALL_PLASTERS)
FAR_WALL_TILES = (4, 2)  # their texture: this many window bays x storeys, each window a little different
FAR_BAY_M, FAR_STOREY_M = 3.6, 2.9  # about one window bay / storey: a wall is cut into whole ones
FAR_BLANK_V = 0.12  # storey fraction under the windows' sills: plain plaster (gables, garages, narrow walls)
FAR_HALL = (300.0, 9.0)  # over this area [m2] and under this height [m]: a hall, sheet metal walls (far_hall)
FAR_HALL_TILE_M = 6.0  # their texture along the wall (textures.hall_facade)
FAR_EAVE_M = 0.45  # pitched roofs overhang the walls this far


def _is_hall(b):
    """A big low building: a warehouse, shop or workshop rather than a house (blocks of flats are higher)."""
    pts = b["points"]
    area = abs(sum(a[0] * q[1] - q[0] * a[1] for a, q in zip(pts, pts[1:] + pts[:1]))) / 2
    return area > FAR_HALL[0] and b["height"] < FAR_HALL[1]


def _house(b, height, k, centre=(0.0, 0.0)):
    """One building of surroundings.json -> ([wall parts], roof part). Walls: whole window bays and storeys, starting at
    a window that depends on `k`; plain on garages, halls, narrow walls and gables. Roof: "roof" {"kind", "eave", "ridge"}
    (build.fit_roofs) over the rectangle "points", its first side along the ridge (lean-to: the low eave), with
    overhanging eaves seen from below too; without it flat at "height". UVs of the roof come from the photo later."""
    pts = [tuple(p) for p in b["points"]]
    if sum(a[0] * q[1] - q[0] * a[1] for a, q in zip(pts, pts[1:] + pts[:1])) < 0:
        pts.reverse()  # counter-clockwise: walls face out
    zs = [height(*p) for p in pts]
    base, z0 = sum(zs) / len(zs), min(zs) - 0.3
    roof = b.get("roof")
    eave = base + (roof["eave"] if roof else b["height"])
    top = base + roof["ridge"] if roof else eave
    lean = bool(roof) and roof["kind"] == "lean"
    area = abs(sum(a[0] * q[1] - q[0] * a[1] for a, q in zip(pts, pts[1:] + pts[:1]))) / 2
    nu, nv = FAR_WALL_TILES
    storeys = max(1, round((eave - base) / FAR_STOREY_M))
    blank, hall = area < 35 or eave - base < 2.4, _is_hall(b)
    plain = FAR_BLANK_V / nv
    # a hall's doors: on the long side farthest from the track (its texture: textures.hall_facade)
    mids = [((a[0] + q[0]) / 2, (a[1] + q[1]) / 2, math.dist(a, q)) for a, q in zip(pts, pts[1:] + pts[:1])]
    door = max(range(len(mids)), key=lambda i: (mids[i][2] > 0.7 * max(m[2] for m in mids), math.dist(mids[i][:2], centre)))
    walls = []
    for i, (a, q) in enumerate(zip(pts, pts[1:] + pts[:1])):
        d = math.dist(a, q)
        bays = round(d / FAR_BAY_M)
        ground = min(height(*a), height(*q))
        u0, v0 = (k * 5 + i) % nu, k % nv
        if hall:
            u1, v0 = max(1, round(d / FAR_HALL_TILE_M)), 0.5 if i == door else 0.0
            uv = [(0.0, v0), (u1, v0), (u1, v0 + 0.5), (0.0, v0 + 0.5)]
        elif blank or bays == 0:
            uv = [(0.0, 0.0), (0.02, 0.0), (0.02, plain), (0.0, plain)]
        else:  # v = v0 at the ground: whole storeys up to the eave
            va, vb = (v0 - (ground - z0) / FAR_STOREY_M) / nv, (v0 + storeys) / nv
            uv = [(u0 / nu, va), ((u0 + bays) / nu, va), ((u0 + bays) / nu, vb), (u0 / nu, vb)]
        walls.append(([(*a, z0), (*q, z0), (*q, eave), (*a, eave)], [[0, 1, 2, 3]], uv))
    plain3 = [(0.0, 0.0), (0.02, 0.0), (0.01, plain)] if not hall else [(0.0, 0.15), (1.0, 0.15), (0.5, 0.3)]
    if not roof:
        tris = [t for t in _triangulate(pts)  # collinear outline points leave slivers of no area
                if abs((t[1][0] - t[0][0]) * (t[2][1] - t[0][1]) - (t[1][1] - t[0][1]) * (t[2][0] - t[0][0])) > 1e-4]
        rv = [(x, y, top) for t in tris for x, y in t]
        return walls, (rv, [[3 * m, 3 * m + 1, 3 * m + 2] for m in range(len(tris))], [(0.0, 0.0)] * len(rv))
    # local frame: u along side 0 -> 1 (length L), v across it (width W)
    p0, L, W = pts[0], math.dist(pts[0], pts[1]), math.dist(pts[1], pts[2])
    ux, uy = (pts[1][0] - p0[0]) / L, (pts[1][1] - p0[1]) / L
    at = lambda u, v, z: (p0[0] + u * ux - v * uy, p0[1] + u * uy + v * ux, z)
    o = FAR_EAVE_M
    if lean:
        s = (top - eave) / W
        for p, q, tri in ((pts[1], pts[2], True), (pts[3], pts[0], False)):  # side walls' wedges, the high wall's top
            walls.append(([(*p, eave), (*q, eave), (*(q if tri else p), top)], [[0, 1, 2]], plain3))
        walls.append(([(*pts[2], eave), (*pts[3], eave), (*pts[3], top), (*pts[2], top)], [[0, 1, 2, 3]],
                      [(0.0, 0.0), (0.02, 0.0), (0.02, plain), (0.0, plain)] if not hall else
                      [(0.0, 0.15), (1.0, 0.15), (1.0, 0.3), (0.0, 0.3)]))
        polys = [[at(-o, -o, eave - s * o), at(L + o, -o, eave - s * o), at(L + o, W + o, top + s * o), at(-o, W + o, top + s * o)]]
    else:
        s = (top - eave) / (W / 2)
        zl = eave - s * o
        c = [at(-o, -o, zl), at(L + o, -o, zl), at(L + o, W + o, zl), at(-o, W + o, zl)]
        if roof["kind"] == "hip" and L >= W:
            r0, r1 = at(W / 2, W / 2, top), at(L - W / 2, W / 2, top)
            ends = [[c[1], c[2], r1], [c[3], c[0], r0]]
        else:
            r0, r1 = at(-o, W / 2, top), at(L + o, W / 2, top)
            ends = []
            for p, q in ((pts[1], pts[2]), (pts[3], pts[0])):
                walls.append(([(*p, eave), (*q, eave), ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, top)], [[0, 1, 2]], plain3))
        if math.dist(r0, r1) < 0.05:  # a square hip: a pyramid
            polys = [[c[0], c[1], r0], [c[2], c[3], r0]] + ends
        else:
            polys = [[c[0], c[1], r1, r0], [c[2], c[3], r0, r1]] + ends
    rv, rf = [], []
    for p in polys:
        n = len(rv)
        rv += p
        rf += [list(range(n, n + len(p))), list(range(n + len(p) - 1, n - 1, -1))]  # and its underside (the eaves)
    return walls, (rv, rf, [(0.0, 0.0)] * len(rv))


HORIZON_RINGS = (1.0, 1.12, 1.35, 1.8, 2.6, 4.0)  # the land beyond the surroundings: rings, x their half size
HORIZON_FIELDS_M = 1600.0  # its field pattern repeats (textures.far_fields)
TREELINE_M = (150.0, 19.0)  # one tile of the distant woods (blender_build.treeline): along x up


def _horizon(gxs, gys, height, seed=11):
    """Land beyond the surroundings' square, so the world doesn't end 700 m away in a bare edge: rings of ground growing
    out of the square's own edge, its height easing into gently rolling fields, and strips of distant woods standing on
    it, facing the middle. Made up, not mapped (the data ends there). -> (ground part, woods part)"""
    (x0, x1), (y0, y1) = (gxs[0], gxs[-1]), (gys[0], gys[-1])
    cx, cy, hx, hy = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    edge = ([(x, y0) for x in gxs[:-1]] + [(x1, y) for y in gys[:-1]] + [(x, y1) for x in gxs[:0:-1]] + [(x0, y) for y in gys[:0:-1]])
    n, H = len(edge), [height(*p) for p in edge]
    plain = sorted(H)[n // 2] + 3.0
    soft = [sum(H[(k + j) % n] for j in range(-12, 13)) / 25 for k in range(n)]  # the edge's bumps don't run outwards

    def at(k, s):
        x, y = cx + (edge[k][0] - cx) * s, cy + (edge[k][1] - cy) * s
        t = min((s - 1.0) / 1.6, 1.0)
        t = t * t * (3 - 2 * t)
        near = H[k] + (soft[k] - H[k]) * min((s - 1.0) / 0.12, 1.0)
        roll = 7.0 * math.sin(x / 410.0 + 1.3) * math.cos(y / 530.0) + 4.0 * math.sin((x + y) / 270.0)
        return x, y, near * (1 - t) + (plain + roll) * t
    verts = [at(k, s) for s in HORIZON_RINGS for k in range(n)]
    faces = [[i * n + k, (i + 1) * n + k, (i + 1) * n + (k + 1) % n, i * n + (k + 1) % n]
             for i in range(len(HORIZON_RINGS) - 1) for k in range(n)]
    ground = (verts, faces, [(x / HORIZON_FIELDS_M, y / HORIZON_FIELDS_M) for x, y, _ in verts])
    rng, wv, wf, wu = random.Random(seed), [], [], []
    for _ in range(130):
        s = rng.choice((1.05, 1.15, 1.3, 1.5, 1.8, 2.2, 2.7, 3.2)) * rng.uniform(0.96, 1.04)
        k0, count, slant = rng.randrange(n), rng.randint(6, 26), rng.uniform(-0.006, 0.006)
        tall, u = TREELINE_M[1] * rng.uniform(0.7, 1.15), rng.random()
        prev = None
        for j in range(count + 1):
            x, y, z = at((k0 + j) % n, max(s + slant * j, 1.02))
            u += math.dist(prev, (x, y)) / TREELINE_M[0] if prev else 0.0
            prev, b = (x, y), len(wv)
            wv += [(x, y, z - 3.0), (x, y, z - 3.0 + tall)]
            wu += [(u, 0.0), (u, 1.0)]
            if j:
                wf.append([b, b - 2, b - 1, b + 1])  # seen from the middle (the edge runs counter-clockwise)
    return ground, (wv, wf, wu)


def _surroundings(sur, near, ground_z, centre):
    """The land round the terrain from data/surroundings.json -> (height fn, objects):
    FAR_GROUND - its ground grid, the cells wholly inside the terrain extent `near` left out; grid lines run along
    the terrain's edges, so both meet there (at the terrain's own height), plus a skirt hanging FAR_SKIRT_M from the
    edge against cracks where the coarse cells meet the terrain's 2 m ones;
    FAR_WALLS_<k> / FAR_ROOFS - buildings: plastered walls with a window per bay and storey (one of FAR_WALL_COLOURS
    materials), the roof fitted to the surface model (_house; the photo, draped later);
    FAR_TREES - trees, two planes beyond FAR_TREE_FULL_M from `centre`. No digit prefix: no physics (the 2WALL
    perimeter keeps cars on the terrain)."""
    x0, y0, x1, y1 = sur["extent"]
    c, H = sur["cell"], sur["ground"]
    ni, nj = len(H[0]) - 1, len(H) - 1

    def far_h(x, y):
        fx = min(max((x - x0) / c, 0.0), ni - 1e-6)
        fy = min(max((y - y0) / c, 0.0), nj - 1e-6)
        i, j = int(fx), int(fy)
        tx, ty = fx - i, fy - j
        return ((H[j][i] * (1 - tx) + H[j][i + 1] * tx) * (1 - ty)
                + (H[j + 1][i] * (1 - tx) + H[j + 1][i + 1] * tx) * ty)
    nx0, ny0, nx1, ny1 = near
    inside = lambda x, y: nx0 <= x <= nx1 and ny0 <= y <= ny1
    height = lambda x, y: ground_z(x, y) if inside(x, y) else far_h(x, y)

    gxs = sorted({round(x0 + i * c, 3) for i in range(ni + 1)} | {nx0, nx1})
    gys = sorted({round(y0 + j * c, 3) for j in range(nj + 1)} | {ny0, ny1})
    verts = [(x, y, height(x, y)) for y in gys for x in gxs]
    v = lambda i, j: j * len(gxs) + i
    faces = [[v(i, j), v(i + 1, j), v(i + 1, j + 1), v(i, j + 1)]
             for j in range(len(gys) - 1) for i in range(len(gxs) - 1)
             if not (gxs[i] >= nx0 and gxs[i + 1] <= nx1 and gys[j] >= ny0 and gys[j + 1] <= ny1)]
    parts = [(verts, faces, [(p[0] / UV_M, p[1] / UV_M) for p in verts])]
    rim = [(nx0, ny0), (nx1, ny0), (nx1, ny1), (nx0, ny1), (nx0, ny0)]  # counter-clockwise: faces outwards
    skirt = _densify(rim, 2.0)
    sv = [p for x, y in skirt for p in ((x, y, ground_z(x, y) - FAR_SKIRT_M), (x, y, ground_z(x, y)))]
    parts.append((sv, [[2 * k, 2 * k + 2, 2 * k + 3, 2 * k + 1] for k in range(len(skirt) - 1)],
                  [(p[0] / UV_M, p[1] / UV_M) for p in sv]))
    objects = [_merge("FAR_GROUND", "ortho_far", parts)]
    fields, woods = _horizon(gxs, gys, far_h)
    objects += [_merge("FAR_FIELDS", "far_fields", [fields]), {**_merge("FAR_WOODS", "treeline", [woods]), "normal_up": True}]

    walls, halls, roofs = [[] for _ in range(FAR_WALL_COLOURS)], [], []
    for k, b in enumerate(sur.get("buildings", [])):
        w, r = _house(b, height, k, centre)
        (halls if _is_hall(b) else walls[k * 7 % FAR_WALL_COLOURS]).extend(w)
        roofs.append(r)
    for col in range(FAR_WALL_COLOURS):  # (not `c`: far_h reads the cell size c)
        objects += _chunks(f"FAR_WALLS_{col}", f"far_wall_{col}", walls[col])
    objects += _chunks("FAR_HALLS", "far_hall", halls) + _chunks("FAR_ROOFS", "ortho_far", roofs)
    trees = sur.get("trees", [])
    full = [t for t in trees if math.dist(t[:2], centre) <= FAR_TREE_FULL_M]
    thin = [t for t in trees if math.dist(t[:2], centre) > FAR_TREE_FULL_M]
    # feet 1 m into the ground: on slopes the coarse cells' triangles lie up to ~1 m under the bilinear height
    sunk = lambda x, y: height(x, y) - FAR_TREE_SINK_M
    parts = [_trees([t], sunk, wave=math.dist(t[:2], centre) <= FAR_TREE_WAVE_M) for t in full] + [_trees([t], sunk, planes=2) for t in thin]
    objects += [{**o, "normal_up": True} for o in _chunks("FAR_TREES", "tree", parts)]
    return height, [o for o in objects if o["faces"]]


def _densify(points, step=1.0):
    out = [tuple(points[0])]
    for a, b in zip(points, points[1:]):
        n = max(1, math.ceil(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
    return out


def _paint(specs, zfn):
    """Painted areas on the ground (paddock boxes, pit lane strip, lines): {material: [parts]}.

    kind "grid": a quadrilateral (corners TL, TR, BR, BL) cut into `bands` across its depth ([v0, v1, what]):
    "boxes" = `cols` boxes, every other one filled mint, "blue" = one blue strip; white outlines `line` wide round
    every box and strip. kind "line": a white / blue polyline `width` wide, `dash` = [on, off] metres; colour "worn" /
    "faint": old white paint mostly gone (textures.paint_worn), under the rest. zfn(x, y) = the surface height there."""
    out = {"paint_white": [], "paint_mint": [], "paint_blue": [], "paint_worn": []}
    lift_fill = lambda x, y: zfn(x, y) + PAINT_LIFT - GROUND_SINK_M + 0.02  # _plate adds GROUND_SINK_M - 0.02
    lift_line = lambda x, y: zfn(x, y) + 1.5 * PAINT_LIFT
    for s in specs:
        if s.get("colour") in ("worn", "faint"):  # each on its half of the texture
            u0 = 0.5 * (s["colour"] == "faint")
            v, f, uv = _ribbon(_densify(s["points"]), s["width"], lambda x, y: zfn(x, y) + 0.6 * PAINT_LIFT)
            out["paint_worn"].append((v, f, [(u0 + 0.02 + 0.46 * a, b) for a, b in uv]))
            continue
        if s["kind"] == "line":
            out[f"paint_{s.get('colour', 'white')}"] += [_ribbon(piece, s["width"], lift_line) for piece in
                                                        (_dashed(s["points"], s["dash"]) if "dash" in s else [_densify(s["points"])])]
            continue
        tl, tr, br, bl = s["corners"]

        def at(u, v):
            top = (tl[0] + (tr[0] - tl[0]) * u, tl[1] + (tr[1] - tl[1]) * u)
            bot = (bl[0] + (br[0] - bl[0]) * u, bl[1] + (br[1] - bl[1]) * u)
            return (top[0] + (bot[0] - top[0]) * v, top[1] + (bot[1] - top[1]) * v)
        cells = []
        for v0, v1, what in s["bands"]:
            if what == "blue":
                cells.append(((0.0, 1.0, v0, v1), "paint_blue"))
            else:
                n = s["cols"]
                cells += [((k / n, (k + 1) / n, v0, v1), "paint_mint" if k % 2 == 0 else None) for k in range(n)]
        for (u0, u1, v0, v1), fill in cells:
            quad = [at(u0, v0), at(u1, v0), at(u1, v1), at(u0, v1)]
            if fill:
                out[fill].append(_plate(quad, lift_fill, cell=0.5))
            for a, b in zip(quad, quad[1:] + quad[:1]):
                out["paint_white"].append(_ribbon(_densify([a, b]), s["line"], lift_line))
    return out


def _building(spec, ground):
    """A building from its footprint: walls from below the ground to `height` above its highest corner - or above the
    ground at `base_at` (a door at the foot of a bank) - in the facade material, u in FACADE_TILE_M metres along them;
    the `sign_edge` wall gets <facade>_sign mapped once across it, `signs` {edge: material} other walls likewise. The
    roof is flat, or falls `roof_drop` m from the sign wall to the back. `overhang` {"height", "inset"}: below that
    height the walls stand `inset` m further in. Returns ({material: [parts]}, closed footprint for the collision)."""
    fp = [tuple(p) for p in spec["footprint"]]
    sign = spec.get("sign_edge")  # edge k joins footprint points k and k + 1, as given
    signs = {int(k): m for k, m in spec.get("signs", {}).items()}
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(fp, fp[1:] + fp[:1])) < 0:
        fp = fp[::-1]  # counter-clockwise: walls face out; edge k of the given order is edge n - 2 - k now
        if sign is not None:
            sign = (len(fp) - 2 - sign) % len(fp)
        signs = {(len(fp) - 2 - k) % len(fp): m for k, m in signs.items()}
    facade = spec.get("facade", "club")
    if sign is not None:
        signs[sign] = facade + "_sign"
    gz = [ground(*p) for p in fp]
    zero = ground(*spec["base_at"]) if "base_at" in spec else min(gz) - 0.2  # the facade textures' lower edge
    base, top = min(gz + [zero]) - (0.2 if "base_at" in spec else 0.0), (zero if "base_at" in spec else max(gz)) + spec["height"]
    drop = spec.get("roof_drop", 0.0) if sign is not None else 0.0

    def back(x, y):  # 0 on the sign wall .. 1 at the farthest corner
        (ax, ay), (bx, by) = fp[sign], fp[(sign + 1) % len(fp)]
        away = lambda p: abs((bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax))
        return away((x, y)) / (max(away(p) for p in fp) or 1.0)
    roof_z = (lambda x, y: top - drop * back(x, y)) if drop else (lambda x, y: top)
    roof_mat = spec.get("roof", "roof")
    out = {facade: [], roof_mat: []}
    over = spec.get("overhang")
    split = zero + over["height"] if over else base
    cx, cy = sum(p[0] for p in fp) / len(fp), sum(p[1] for p in fp) / len(fp)
    run = 0.0
    for k, (a, b) in enumerate(zip(fp, fp[1:] + fp[:1])):
        d = math.dist(a, b)
        mat = signs.get(k, facade)
        t = d if k in signs else FACADE_TILE_M.get(facade, 4.0)
        u0 = 0.0 if k in signs else run / t
        v_at = lambda z: (z - zero) / (top - zero)

        def wall(p, q, zs, us):
            v = [(*p, zs[0]), (*q, zs[0]), (*q, zs[2]), (*p, zs[1])]
            out.setdefault(mat, []).append((v, [[0, 1, 2, 3]], [(us[0], v_at(zs[0])), (us[1], v_at(zs[0])),
                                                                (us[1], v_at(zs[2])), (us[0], v_at(zs[1]))]))
        wall(a, b, (split, roof_z(*a), roof_z(*b)), (u0, u0 + d / t))
        if over:  # the lower storey, shrunk towards the middle
            f = 1 - 2 * over["inset"] / d
            low = lambda p: (cx + (p[0] - cx) * f, cy + (p[1] - cy) * f)
            wall(low(a), low(b), (base, split, split), (u0 + (1 - f) / 2 * d / t, u0 + (1 + f) / 2 * d / t))
        run += d
    if over:  # its ceiling, seen from below
        out[facade].append(([(*p, split) for p in fp], [list(range(len(fp)))[::-1]], [(0.02, 0.45)] * len(fp)))
    out[roof_mat].append(_plate(fp, lambda x, y: roof_z(x, y) - GROUND_SINK_M + 0.02, cell=100.0))
    aw = spec.get("awning")  # a sloping canopy or mansard over the sign wall's windows (the booth's black tiles)
    if aw and sign is not None:
        a, b = fp[sign], fp[(sign + 1) % len(fp)]
        d = math.dist(a, b)
        tx, ty, s = (b[0] - a[0]) / d, (b[1] - a[1]) / d, aw.get("side", 0.0)
        a, b, d = (a[0] - s * tx, a[1] - s * ty), (b[0] + s * tx, b[1] + s * ty), d + 2 * s
        ox, oy = ty * aw["depth"], -tx * aw["depth"]  # out of the wall (CCW footprint)
        z1, z2 = top - aw.get("from_top", 0.3), top - aw.get("from_top", 0.3) - aw["drop"]
        v = [(*a, z1), (*b, z1), (b[0] + ox, b[1] + oy, z2), (a[0] + ox, a[1] + oy, z2)]
        w, h = AWNING_TILE_M
        slope = math.hypot(aw["depth"], aw["drop"]) / h
        mat = aw.get("material", "roof_red")
        out.setdefault(mat, []).append((v, [[0, 3, 2, 1], [0, 1, 2, 3]], [(0, slope), (d / w, slope), (d / w, 0), (0, 0)]))
        for p, tri in ((a, [0, 1, 2]), (b, [2, 1, 0])):  # its ends
            out[mat].append(([(*p, z1), (*p, z2), (p[0] + ox, p[1] + oy, z2)], [tri], [(0.06, 0.9), (0.06, 0.5), (0.08, 0.5)]))
    for x, y in spec.get("floodlights", []):  # LED panels on bent poles at the roof's edge
        g = roof_z(x, y) - 0.3
        out.setdefault("lamp", []).extend([_cuboid(x, y, g, 0.06, 0.06, 1.2, 1.0, 0.0, (0.0, 0.0, 0.5, 1.0)),
                                           _cuboid(x, y, g + 1.15, 0.08, 0.2, 0.6, 1.0, 0.0, (0.5, 0.0, 1.0, 1.0))])
    return out, fp + [fp[0]]


def _place_model(model, spec, ground):
    """A baked model (model_bake.py) as a part: its origin in the middle of the footprint's `sign_edge` on the ground
    there (or at `base_at`), its x along that wall to the right as seen from outside, its y into the building."""
    fp, k = [tuple(p) for p in spec["footprint"]], spec["sign_edge"]
    a, b = fp[k], fp[(k + 1) % len(fp)]
    if sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(fp, fp[1:] + fp[:1])) < 0:
        a, b = b, a  # counter-clockwise: from outside a is on the left
    d = math.dist(a, b)
    ux, uy, ox, oy = (b[0] - a[0]) / d, (b[1] - a[1]) / d, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    z0 = ground(*spec.get("base_at", (ox, oy)))
    return ([(ox + x * ux - y * uy, oy + x * uy + y * ux, z0 + z) for x, y, z in model["verts"]],
            [list(f) for f in model["faces"]], [tuple(uv) for uv in model["uvs"]])


CAR_BOX = 1.4  # height of a parked car's collision box, m


def _place_car(model, spec, ground):
    """A parked car (features `cars`): a baked model with its origin on the ground under its middle, y towards the
    bonnet; `heading` = where the bonnet points, degrees anticlockwise from east. Tilted to the ground under its
    wheels. -> (verts, faces, uvs, normals), outline"""
    h = math.radians(spec["heading"])
    (fx, fy), (x0, y0) = (math.cos(h), math.sin(h)), spec["at"]
    at = lambda x, y: (x0 + x * fy + y * fx, y0 - x * fx + y * fy)
    xs, ys = [v[0] for v in model["verts"]], [v[1] for v in model["verts"]]
    a, b = 0.42 * (max(xs) - min(xs)), 0.29 * (max(ys) - min(ys))
    z = {(i, j): ground(*at(i * a, j * b)) for i in (-1, 1) for j in (-1, 1)}
    z0, sx, sy = sum(z.values()) / 4, sum(i * v for (i, _), v in z.items()) / 4 / a, sum(j * v for (_, j), v in z.items()) / 4 / b
    verts = [(*at(x, y), z0 + sx * x + sy * y + v) for x, y, v in model["verts"]]
    normals = [(x * fy + y * fx, -x * fx + y * fy, v) for x, y, v in model["normals"]]
    box = [at(x, y) for x, y in ((min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)), (min(xs), max(ys)))]
    return (verts, [list(f) for f in model["faces"]], [tuple(uv) for uv in model["uvs"]], normals), box + box[:1]


def car_key(car):
    """Name of the baked model of a car: its body and its paint."""
    return car["model"] + "_" + car["paint"].lstrip("#").lower()


AWNING_TILE_M = (1.44, 1.2)  # textures.pantile
CONE_M = (0.125, 0.025, 0.5, 0.3)  # traffic cone: radius at the foot and the top, height (its shadow on the photo), base plate


def _cone(x, y, ground):
    """A traffic cone (visual only: the real ones fly away)."""
    r0, r1, h, plate = CONE_M
    z, n = ground(x, y), 10
    v, f, uv = [], [], []
    for k in range(n + 1):
        c, s = math.cos(2 * math.pi * k / n), math.sin(2 * math.pi * k / n)
        v += [(x + r0 * c, y + r0 * s, z + 0.03), (x + r1 * c, y + r1 * s, z + h)]
        uv += [(k / n, 0.0), (k / n, 1.0)]
        if k:
            f.append([2 * k - 2, 2 * k, 2 * k + 1, 2 * k - 1])
    return [(v, f, uv), _cuboid(x, y, z - 0.03, plate, plate, 0.06, 1.0, 0.0, (0.0, 0.0, 1.0, 0.1))]


ROAD_TEXT_M = (7.2, 0.65)  # textures.road_text


BRAKE_TEXT_M = (1.46, 0.31)  # textures.brake_text


def _road_text(spec, zfn, size=ROAD_TEXT_M):
    """Letters painted on the asphalt: a strip from `at` (the first letter's foot) along `dir`, following the road."""
    (x, y), (dx, dy) = spec["at"], spec["dir"]
    d = math.hypot(dx, dy)
    dx, dy = dx / d, dy / d
    n, (length, tall) = 14, size
    v, uv = [], []
    for k in range(n + 1):
        for e in (0, 1):  # the letters' tops to the left of the reading direction
            px, py = x + dx * length * k / n - dy * tall * e, y + dy * length * k / n + dx * tall * e
            v.append((px, py, zfn(px, py)))
            uv.append((k / n, float(e)))
    return v, [[2 * k, 2 * k + 2, 2 * k + 3, 2 * k + 1] for k in range(n)], uv


def _landmarks(specs, height):
    """What stands out on the skyline (features "landmarks"), {material: [parts]}; `height` = ground. Kinds:
    "tower": walls `height` m up a four-sided footprint, `material` once per side, battlements if `merlons`;
    "gable": a roof (`roof`) with its ridge along the first side, walls and gables in `material` (8 m tile);
    "silo": a drum of radius `radius` to `wall` m, a dome to `top` m; "monument": a head on a pillar;
    "steps": a flight up the hill (_stairs without its railing); "lamp_posts": dark park lamps `height` m tall at
    `points`; "mast": a thin white pole; "chain": white posts every `step` m round a circle, a sagging chain between."""
    out = {}
    add = lambda mat, part: out.setdefault(mat, []).append(part)
    for s in specs:
        if s["kind"] == "steps":
            for part in _stairs(s, lambda x, y: height(x, y) + 0.12)[0]:
                add("concrete", part)
        elif s["kind"] in ("tower", "gable"):
            fp = [tuple(p) for p in s["footprint"]]  # counter-clockwise
            base = sum(height(*p) for p in fp) / 4
            z0, eave = min(height(*p) for p in fp) - 0.3, base + s["height"]
            tile = None if s["kind"] == "tower" else 8.0
            for a, b in zip(fp, fp[1:] + fp[:1]):
                u, v = (1.0, 1.0) if tile is None else (max(1, round(math.dist(a, b) / tile)), s["height"] / tile)
                add(s["material"], ([(*a, z0), (*b, z0), (*b, eave), (*a, eave)], [[0, 1, 2, 3]], [(0, 0), (u, 0), (u, v), (0, v)]))
            if s["kind"] == "tower":
                add("roof", (([(*p, eave - 0.3) for p in fp]), [[0, 1, 2, 3]], [(0, 0), (2, 0), (2, 2), (0, 2)]))
                m = s.get("merlons", 0)
                for a, b in zip(fp, fp[1:] + fp[:1]):
                    d = math.dist(a, b)
                    ux, uy = (b[0] - a[0]) / d, (b[1] - a[1]) / d
                    for k in range(m):
                        t = (k + 0.5) / m
                        add(s["material"], _cuboid(a[0] + (b[0] - a[0]) * t - uy * 0.25, a[1] + (b[1] - a[1]) * t + ux * 0.25,
                                                   eave - 0.3, d / m * 0.6, 0.5, 1.5, ux, uy, (0.2, 0.93, 0.35, 0.96)))
                continue
            ridge, o = base + s["ridge"], 0.5
            mid = lambda p, q: ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
            m0, m1 = mid(fp[3], fp[0]), mid(fp[1], fp[2])
            for p, q, m in ((fp[1], fp[2], m1), (fp[3], fp[0], m0)):
                add(s["material"], ([(*p, eave), (*q, eave), (*m, ridge)], [[0, 1, 2]], [(0.05, 0.05), (0.14, 0.05), (0.1, 0.1)]))
            L, half = math.dist(fp[0], fp[1]), math.dist(fp[1], fp[2]) / 2
            ov = lambda e, m: (e[0] + (e[0] - m[0]) * o / half, e[1] + (e[1] - m[1]) * o / half, eave - (ridge - eave) * o / half)
            for e0, e1, r0, r1 in ((fp[0], fp[1], m0, m1), (fp[2], fp[3], m1, m0)):
                add(s["roof"], ([ov(e0, r0), ov(e1, r1), (*r1, ridge), (*r0, ridge)], [[0, 1, 2, 3], [3, 2, 1, 0]],
                                [(0, 0), (L / 8, 0), (L / 8, half / 6), (0, half / 6)]))
        elif s["kind"] == "silo":
            (x, y), r, n = s["at"], s["radius"], 32
            z = height(x, y)
            rings = [(r, z - 1), (r, z + s["wall"])]
            rings += [(max(r * math.cos(math.pi / 2 * k / 6), 0.18 * r), z + s["wall"] + (s["top"] - s["wall"]) * math.sin(math.pi / 2 * k / 6))
                      for k in range(1, 7)]
            v = [(x + q * math.cos(2 * math.pi * k / n), y + q * math.sin(2 * math.pi * k / n), h) for q, h in rings for k in range(n + 1)]
            uv = [(k / n * 8, (h - z) / 16) for _, h in rings for k in range(n + 1)]
            f = [[i * (n + 1) + k, i * (n + 1) + k + 1, (i + 1) * (n + 1) + k + 1, (i + 1) * (n + 1) + k]
                 for i in range(len(rings) - 1) for k in range(n)]
            add("silo", (v, f, uv))
            # the conveyor housing across the dome's top and the lift's head at its end (photo from the start line)
            add("roof", _cuboid(x + 0.05 * r, y, z + s["top"] - 1.5, 0.75 * r, 0.16 * r, 5.0, 1.0, 0.0, (0.1, 0.1, 0.9, 0.3)))
            add("roof", _cuboid(x - 0.42 * r, y, z + s["top"] - 7.0, 0.30 * r, 0.22 * r, 12.0, 1.0, 0.0, (0.1, 0.1, 0.5, 0.9)))
        elif s["kind"] == "lamp_posts":
            dark = (0.1, 0.4, 0.4, 0.6)
            for x, y in s["points"]:
                z, h = height(x, y) - 0.3, s["height"] + 0.3
                add("lamp", _cuboid(x, y, z, 0.11, 0.11, h, 1.0, 0.0, dark))
                add("lamp", _cuboid(x, y, z + h, 0.30, 0.30, 0.28, 1.0, 0.0, (0.6, 0.4, 0.9, 0.6)))
                add("lamp", _cuboid(x, y, z + h + 0.28, 0.62, 0.62, 0.07, 1.0, 0.0, dark))
        elif s["kind"] == "mast":
            (x, y), light = s["at"], (0.6, 0.4, 0.9, 0.6)
            z = height(x, y) - 0.3
            add("lamp", _cuboid(x, y, z, 0.12, 0.12, 0.6 * s["height"], 1.0, 0.0, light))
            add("lamp", _cuboid(x, y, z + 0.6 * s["height"], 0.07, 0.07, 0.4 * s["height"] + 0.3, 1.0, 0.0, light))
        elif s["kind"] == "chain":
            (x, y), r = s["at"], s["radius"]
            count = max(3, round(2 * math.pi * r / s["step"]))
            spots = [(x + r * math.cos(2 * math.pi * k / count), y + r * math.sin(2 * math.pi * k / count)) for k in range(count)]
            shut = lambda k: not any(a <= 360.0 * (k % count) / count <= b for a, b in s.get("gaps", []))
            for k, p in enumerate(spots):
                if not shut(k):
                    continue
                add("lamp", _cuboid(*p, height(*p) - 0.3, 0.14, 0.14, 1.25, 1.0, 0.0, (0.6, 0.4, 0.9, 0.6)))
                q = spots[(k + 1) % count]
                if shut(k + 1):
                    m = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
                    zp, zq = height(*p) + 0.88, height(*q) + 0.88
                    zm = (zp + zq) / 2 - 0.28
                    add("lamp", _beam(p, m, zp, zm, 0.05, 0.05, (0.1, 0.4, 0.4, 0.6)))
                    add("lamp", _beam(m, q, zm, zq, 0.05, 0.05, (0.1, 0.4, 0.4, 0.6)))
        elif s["kind"] == "monument":
            (x, y), w = s["at"], s["width"]
            z, t = height(x, y), math.radians(s.get("turn", 0.0))
            ux, uy = math.cos(t), math.sin(t)
            add("concrete", _cuboid(x, y, z - 0.3, 0.75 * w, 0.75 * w, s["pillar"] + 0.3, ux, uy, (0.0, 0.0, 0.5, 0.5)))
            add("monument", _cuboid(x, y, z + s["pillar"], w, w, s["head"], ux, uy, (0.0, 0.0, 1.0, 1.0)))
            low = [(sa * w / 2, sb * w / 2) for sa, sb in ((-1, -1), (-1, 1), (1, 1), (1, -1))]  # the head's underside
            add("concrete", ([(x + a * ux - b * uy, y + a * uy + b * ux, z + s["pillar"]) for a, b in low], [[0, 1, 2, 3]], [(0, 0)] * 4))
        else:
            raise ValueError(f"unknown landmark kind {s['kind']}")
    return out


def _board(spec, ground):
    """Timing board: a screen box on two posts, the screen (timing_board texture) on the side facing `facing`."""
    x, y = spec["x"], spec["y"]
    fx, fy = spec["facing"]
    fl = math.hypot(fx, fy)
    fx, fy = fx / fl, fy / fl
    ux, uy = fy, -fx  # along the board, so that ux, uy then the facing make a right turn: the screen faces fx, fy
    w, b, t, depth = spec["width"], spec["bottom"], spec["top"], 0.2
    z = ground(x, y)
    metal = (0.0, 0.0, 0.5, 1.0)  # lamp atlas: metal half
    parts = [_cuboid(x, y, z + b, w, depth, t - b, ux, uy, metal)]
    for e in (-1, 1):  # each post from its own ground (on a slope they differ) up into the screen box
        px_, py_ = x + e * (w / 2 - 0.15) * ux, y + e * (w / 2 - 0.15) * uy
        g = ground(px_, py_) - 0.1
        parts.append(_cuboid(px_, py_, g, 0.12, 0.12, z + b + 0.05 - g, ux, uy, metal))
    cx, cy = x + fx * (depth / 2 + 0.01), y + fy * (depth / 2 + 0.01)
    screen = [(cx - ux * w / 2 * 0.95, cy - uy * w / 2 * 0.95, z + b + 0.05),
              (cx + ux * w / 2 * 0.95, cy + uy * w / 2 * 0.95, z + b + 0.05),
              (cx + ux * w / 2 * 0.95, cy + uy * w / 2 * 0.95, z + t - 0.05),
              (cx - ux * w / 2 * 0.95, cy - uy * w / 2 * 0.95, z + t - 0.05)]
    if (screen[1][0] - screen[0][0]) * fy - (screen[1][1] - screen[0][1]) * fx < 0:  # wind it to face fx, fy
        screen = [screen[1], screen[0], screen[3], screen[2]]
    return parts, [(screen, [[0, 1, 2, 3]], [(0, 0), (1, 0), (1, 1), (0, 1)])]


TENT = dict(eave=2.0, peak=2.7, valance=0.25, leg=0.04)  # pop-up canopy (marshals' tents): heights [m], leg tube


def _tent(spec, ground):
    """A white pop-up canopy (marshals' tent): spec {"at": [x, y], "size": m, "turn": deg}; four legs, a valance
    round the eaves and a four-sided pyramid roof, double-sided so it reads from below too. Returns (frame parts
    in the lamp atlas, canvas parts in the tent texture), and its outline for the collision."""
    (x, y), half = spec["at"], spec.get("size", 2.5) / 2
    t = math.radians(spec.get("turn", 0.0))
    ux, uy = math.cos(t), math.sin(t)
    corner = lambda a, b: (x + a * half * ux - b * half * uy, y + a * half * uy + b * half * ux)
    cs = [corner(-1, -1), corner(1, -1), corner(1, 1), corner(-1, 1)]  # counter-clockwise
    z = max(ground(*c) for c in cs)
    frame = [_cuboid(cx, cy, ground(cx, cy) - 0.05, TENT["leg"], TENT["leg"], z - ground(cx, cy) + TENT["eave"] + 0.05,
                     ux, uy, (0.5, 0.0, 1.0, 1.0)) for cx, cy in cs]
    eave, low, top = z + TENT["eave"], z + TENT["eave"] - TENT["valance"], z + TENT["peak"]
    canvas = []
    for a, b in zip(cs, cs[1:] + cs[:1]):
        side = [(a[0], a[1], low), (b[0], b[1], low), (b[0], b[1], eave), (a[0], a[1], eave)]  # valance, faces out
        canvas.append((side + side, [[0, 1, 2, 3], [7, 6, 5, 4]], [(0, 0), (1, 0), (1, 0.2), (0, 0.2)] * 2))
        roof = [(a[0], a[1], eave), (b[0], b[1], eave), (x, y, top)]
        canvas.append((roof + roof, [[0, 1, 2], [5, 4, 3]], [(0, 0.2), (1, 0.2), (0.5, 1)] * 2))
    return frame, canvas, cs + cs[:1]


BANNER_M = (3.0, 0.9)  # textures.BANNER_M: the banner texture is mapped once across it
BANNER_OFF_M = 0.04  # hung this far in front of the fence mesh, on the track side


def _banner(fence, at_m, ground, toward, bottom=0.5, size=BANNER_M):
    """A banner on a fence polyline, centred at_m metres along it, hung `bottom` m above the ground on the side
    facing the point `toward` (the nearest track sample); both faces carry the texture, mirrored at the back so the
    lettering reads from both sides. Returns a part."""
    cum = [0.0]
    for a, b in zip(fence, fence[1:]):
        cum.append(cum[-1] + math.dist(a, b))

    def at(s):
        s = min(max(s, 0.0), cum[-1])
        k = max(i for i in range(len(cum) - 1) if cum[i] <= s) if s < cum[-1] else len(cum) - 2
        t = (s - cum[k]) / ((cum[k + 1] - cum[k]) or 1.0)
        return (fence[k][0] + t * (fence[k + 1][0] - fence[k][0]), fence[k][1] + t * (fence[k + 1][1] - fence[k][1]))
    p, q = at(at_m - size[0] / 2), at(at_m + size[0] / 2)
    d = math.dist(p, q) or 1.0
    nx, ny = -(q[1] - p[1]) / d, (q[0] - p[0]) / d  # left of p -> q
    mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
    if (toward[0] - mx) * nx + (toward[1] - my) * ny < 0:  # face the track: p -> q runs with the track on its left
        p, q, nx, ny = q, p, -nx, -ny
    p, q = (p[0] + nx * BANNER_OFF_M, p[1] + ny * BANNER_OFF_M), (q[0] + nx * BANNER_OFF_M, q[1] + ny * BANNER_OFF_M)
    z = min(ground(*p), ground(*q)) + bottom
    v = [(q[0], q[1], z), (p[0], p[1], z), (p[0], p[1], z + size[1]), (q[0], q[1], z + size[1])]  # seen from the track
    v += v  # the back: same corners, mirrored u
    uv = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    return v, [[0, 1, 2, 3], [7, 6, 5, 4]], uv


def _lamps(lamps, ground):
    """Lamp posts [x, y, height]: a slim pole and a round-ish luminaire on top (lamp atlas: metal, white)."""
    parts = []
    for x, y, h in lamps:
        z = ground(x, y) - 0.1
        parts.append(_cuboid(x, y, z, 0.12, 0.12, h + 0.1, 1.0, 0.0, (0.0, 0.0, 0.5, 1.0)))
        parts.append(_cuboid(x, y, z + h + 0.1, 0.45, 0.45, 0.4, 1.0, 0.0, (0.5, 0.0, 1.0, 1.0)))
    return parts


RISER_M = 0.17


def _stairs(spec, ground):
    """Concrete steps from `bottom` up to `top` (terrain heights at both ends), `width` wide, riser ~RISER_M; and a
    red / white railing on both sides (posts every ~1.5 m, a top and a mid rail, 1.0 m above the steps).
    Returns (steps, railing) parts: steps in the concrete material, the railing in its striped texture."""
    (ax, ay), (bx, by) = spec["bottom"], spec["top"]
    run = math.dist((ax, ay), (bx, by))
    ux, uy = (bx - ax) / run, (by - ay) / run
    za, zb = ground(ax, ay), ground(bx, by) + spec.get("top_lift", 0.0)  # top_lift: up to a floor
    n = max(1, round(abs(zb - za) / RISER_M))
    tread, rise, w = run / n, (zb - za) / n, spec["width"]
    steps = []
    for k in range(n):
        cx, cy = ax + ux * tread * (k + 0.5), ay + uy * tread * (k + 0.5)
        h = za + rise * (k + 1)  # top of step k
        if spec.get("open"):  # a steel flight: thin treads between two stringers (below)
            steps.append(_cuboid(cx, cy, h - 0.04, tread + 0.02, w, 0.04, ux, uy, (0.0, 0.0, 0.5, 1.0)))
            continue
        low = min(ground(cx - ux * tread / 2, cy - uy * tread / 2), ground(cx + ux * tread / 2, cy + uy * tread / 2))
        steps.append(_cuboid(cx, cy, low - 0.1, tread, w, h - low + 0.1, ux, uy, (0.0, 0.0, 1.0, 1.0)))
    rail = []
    nx, ny = -uy, ux
    if spec.get("open"):
        for e in (-1, 1):
            p = (ax + e * w / 2 * nx, ay + e * w / 2 * ny)
            q = (bx + e * w / 2 * nx, by + e * w / 2 * ny)
            steps.append(([(*p, za - 0.1), (*q, zb - 0.15), (*q, zb + 0.05), (*p, za + 0.1)], [[0, 1, 2, 3], [3, 2, 1, 0]],
                          [(0.25, 0.5)] * 4))
    posts = max(2, round(run / 1.5) + 1)
    for side in (1, -1):
        ox, oy = side * (w / 2 + 0.05) * nx, side * (w / 2 + 0.05) * ny
        for k in range(posts):
            t = k / (posts - 1)
            px_, py_ = ax + ux * run * t + ox, ay + uy * run * t + oy
            zt = za + (zb - za) * t
            rail.append(_cuboid(px_, py_, ground(px_, py_) - 0.1, 0.05, 0.05, zt - ground(px_, py_) + 1.1, ux, uy,
                                (0.0, 0.0, 0.02, 1.0)))
        for hgt in (1.0, 0.5):  # rails: a sloped tube from bottom to top, red / white along it
            p, q = (ax + ox, ay + oy, za + hgt), (bx + ox, by + oy, zb + hgt)
            th = 0.04
            v = [(p[0], p[1], p[2] - th), (q[0], q[1], q[2] - th), (q[0], q[1], q[2] + th), (p[0], p[1], p[2] + th)]
            rail.append((v, [[0, 1, 2, 3], [3, 2, 1, 0]], [(0, 0), (run / RAIL_STRIPE_M, 0),
                                                            (run / RAIL_STRIPE_M, 1), (0, 1)]))
    return steps, rail


RAIL_STRIPE_M = 1.0  # one red + one white stripe per metre of rail (texture railing)


def _ribbon(points, width, zfn):
    """Flat strip `width` wide centred on a polyline, faces up; u 0 (right of the polyline's direction) -> 1 (left),
    v = distance / UV_M along. For painted markings (no physics)."""
    verts, uvs, faces, s = [], [], [], 0.0
    m = len(points)
    for i, (x, y) in enumerate(points):
        a, b = points[max(i - 1, 0)], points[min(i + 1, m - 1)]
        d = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        lx, ly = -(b[1] - a[1]) / d, (b[0] - a[0]) / d
        if i:
            s += math.dist(points[i - 1], (x, y))
        for side, u in ((-1, 0.0), (1, 1.0)):  # right, left
            px, py = x + side * width / 2 * lx, y + side * width / 2 * ly
            verts.append((px, py, zfn(px, py)))
            uvs.append((u, s / UV_M))
    for i in range(m - 1):
        faces.append([2 * i, 2 * i + 2, 2 * i + 3, 2 * i + 1])  # right, right next, left next, left: up
    return verts, faces, uvs


CRACK_KINDS = {"sealed": 0.0, "open": 0.5}  # texture crack: which half across holds this kind
CRACK_RIBBON = 2.2  # the ribbon's width / the crack's `width`: room for the line's wandering in the texture


def _crack(spec, zfn, k=0):
    """A crack in the asphalt: a ribbon along its points with the half of the texture that shows its `kind`, narrowing
    to a point at both ends. k (its number) shifts the texture along, so the cracks don't all look the same."""
    pts = _densify([tuple(p) for p in spec["points"]], 0.25)
    v, f, uv = _ribbon(pts, 1.0, lambda x, y: 0.0)
    n, u0, out = len(pts), CRACK_KINDS[spec["kind"]], []
    for i, (x, y, _) in enumerate(v):
        cx, cy = pts[i // 2]
        w = spec["width"] * CRACK_RIBBON * min(1.0, 0.15 + 0.3 * min(i // 2, n - 1 - i // 2))
        px, py = cx + (x - cx) * w, cy + (y - cy) * w
        out.append((px, py, zfn(px, py)))
    return out, f, [(u0 + 0.5 * u, t + 0.37 * k) for u, t in uv]


HOSE_R = 0.05  # the hoses edging the children's track lie on the asphalt [m]


def _hose(points, zfn, step=0.3):
    """A hose lying on the ground along a smooth curve through the points (visual only): half a hexagonal tube."""
    pts, n = [tuple(p) for p in points], len(points)
    curve = []
    for i in range(n - 1):  # Catmull-Rom
        p0, p1, p2, p3 = pts[max(i - 1, 0)], pts[i], pts[i + 1], pts[min(i + 2, n - 1)]
        m = max(1, math.ceil(math.dist(p1, p2) / step))
        curve += [tuple(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3)
                        for a, b, c, d in zip(p0, p1, p2, p3)) for t in (k / m for k in range(m))]
    curve.append(pts[-1])
    verts, faces, uvs, s = [], [], [], 0.0
    for i, (x, y) in enumerate(curve):
        a, b = curve[max(i - 1, 0)], curve[min(i + 1, len(curve) - 1)]
        d = math.dist(a, b) or 1.0
        nx, ny, z = -(b[1] - a[1]) / d, (b[0] - a[0]) / d, zfn(x, y)
        s += math.dist(curve[i - 1], (x, y)) if i else 0.0
        for k in range(5):  # right foot, over the top, left foot
            w = math.pi * k / 4
            verts.append((x - nx * HOSE_R * math.cos(w), y - ny * HOSE_R * math.cos(w), z + 2 * HOSE_R * math.sin(w) - 0.01))
            uvs.append((k / 4 * 0.1, s / 2.0))
        if i:
            faces += [[5 * i - 5 + k, 5 * i - 4 + k, 5 * i + 1 + k, 5 * i + k][::-1] for k in range(4)]
    return verts, faces, uvs


def _dashed(points, dash, solid_m=0.0, step=0.25):
    """A polyline cut into pieces: solid for the first solid_m metres, then `dash` = (on, off) metres; each piece
    densified every `step` m so a ribbon on it follows the ground."""
    pts = _densify([tuple(p) for p in points], step)
    if not dash:
        return [pts]
    on, off = dash
    pieces, cur, s = [], [pts[0]], 0.0
    for p, q in zip(pts, pts[1:]):
        s += math.dist(p, q)
        phase = (s - solid_m) % (on + off) if s > solid_m else 0.0
        if phase <= on:
            cur.append(q)
        elif len(cur) > 1:
            pieces.append(cur)
            cur = [q]
        else:
            cur = [q]
    if len(cur) > 1:
        pieces.append(cur)
    return pieces


def _arrow(at, direction, length, zfn, shaft=0.15, head=(0.5, 0.55)):
    """A painted arrow centred on `at`, pointing along `direction`: a shaft ribbon and a triangular head
    (head = (length, width)). Faces up."""
    d = math.hypot(*direction) or 1.0
    ux, uy = direction[0] / d, direction[1] / d
    tail = (at[0] - ux * length / 2, at[1] - uy * length / 2)
    neck = (at[0] + ux * (length / 2 - head[0]), at[1] + uy * (length / 2 - head[0]))
    tip = (at[0] + ux * length / 2, at[1] + uy * length / 2)
    hw = head[1] / 2
    tri = [(neck[0] + uy * hw, neck[1] - ux * hw), tip, (neck[0] - uy * hw, neck[1] + ux * hw)]  # right, tip, left: up
    return [_ribbon([tail, neck], shaft, zfn),
            ([(x, y, zfn(x, y)) for x, y in tri], [[0, 1, 2]], [(0.0, 0.0), (0.5, 1.0), (1.0, 0.0)])]


GRID_BOX = (1.2, 1.5, 0.12)  # painted grid box (U open at the back): length along, width across, line width [m]
START_LINE_M = 0.8  # chequered start/finish band, across the track (orthophoto)


def _grid_box(cx, cy, fx, fy, zfn):
    """U-shaped grid box centred on a start slot, closed at the front (driving direction fx, fy)."""
    ln, wd, lw = GRID_BOX
    lx, ly = -fy, fx
    p = lambda a, l: (cx + a * fx + l * lx, cy + a * fy + l * ly)
    parts = [_ribbon([p(ln / 2 - lw / 2, -wd / 2), p(ln / 2 - lw / 2, wd / 2)], lw, zfn)]  # front bar
    for side in (-1, 1):
        parts.append(_ribbon([p(-ln / 2, side * (wd / 2 - lw / 2)), p(ln / 2 - lw, side * (wd / 2 - lw / 2))], lw, zfn))
    return parts


def _dist_to_polyline(p, line):
    best = math.inf
    for a, b in zip(line, line[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy or 1.0)))
        best = min(best, math.hypot(a[0] + t * dx - p[0], a[1] + t * dy - p[1]))
    return best


def load_features(path):
    """data/features.json (traced barriers, kerbs, start line, extra asphalt), or None if there is no file."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _split(o, keep):
    """Object -> (faces where keep(face), the other faces), each with only the vertices it uses."""
    parts = []
    for want in (True, False):
        remap, verts, uvs, faces = {}, [], [], []
        for f in o["faces"]:
            if bool(keep(f)) != want:
                continue
            for i in f:
                if i not in remap:
                    remap[i] = len(verts)
                    verts.append(o["verts"][i])
                    uvs.append(o["uvs"][i])
            faces.append([remap[i] for i in f])
        parts.append(dict(o, verts=verts, uvs=uvs, faces=faces))
    return parts


def build(cfg, pts, ground=None, features=None, photo=None, photo_near=None, surroundings=None, photo_far=None,
          models=None, green=None):
    """green(x, y): is there grass on the photo? Without it no long grass along the barriers.
    photo / photo_near: ortho.json / ortho_near.json extents (local metres) - the terrain photo and an optional
    sharper one of the track area, draped on the grass and terrain faces wholly inside it. surroundings: the
    data/surroundings.json land round the terrain (_surroundings), photo_far: ortho_far.json, its photo. models:
    {name: baked mesh} of assets/*.blend (build.load_models) for the buildings with a "model" and the cars."""
    samples, length = resample(pts, cfg["sample_step_m"])
    n = len(samples)
    ds = length / n
    r = round(cfg.get("smooth_m", 0) / ds)
    if r:  # tracing noise (GPS/OSM, +-1-2 m) makes the spline wiggle; the asphalt edge would fold on it
        samples = [list(p) for p in zip(*(_box(_box([s[c] for s in samples], r), r) for c in range(4)))]
        length = sum(math.dist(a[:3], b[:3]) for a, b in zip(samples, samples[1:] + samples[:1]))
        ds = length / n
    r = round(cfg.get("z_smooth_m", 0) / 2 / ds)
    if r:  # NMT is noisy by ~10 cm; the asphalt shouldn't be
        for sm, z in zip(samples, _box(_box([sm[2] for sm in samples], r), r)):
            sm[2] = z
    tang, left, curv = frames(samples, ds)
    raw_caps = clearance(samples, left)
    r = max(1, round(cfg.get("offset_smooth_m", 5) / ds))
    caps = {s: _box(_min_filter(c, r), r) for s, c in raw_caps.items()}  # smoothed, never above the raw cap

    half = [s[3] / 2 for s in samples]
    kw = cfg["kerb_width_m"]
    if features:  # kerbs where the asphalt edge runs along a traced kerb strip; each strip may carry its measured width
        klines = features.get("kerbs", [])

        def nearest_kerb(p):
            d, j = min(((_dist_to_polyline(p, k["points"]), j) for j, k in enumerate(klines)), default=(math.inf, None))
            return j if d < cfg["kerb_snap_m"] else None
        kerb_id = {side: [nearest_kerb((sm[0] + side * h * l[0], sm[1] + side * h * l[1])) for sm, h, l in zip(samples, half, left)]
                   for side in (1, -1)}
        kerb = {side: [j is not None for j in ids] for side, ids in kerb_id.items()}
        kwidth = {side: [klines[j].get("width", kw) if j is not None else kw for j in ids] for side, ids in kerb_id.items()}
        # painted kerbs narrow to a point at both ends; "taper_m": [start, end] per kerb, else kerb_taper_m
        tapers = [k.get("taper_m") for k in klines]
        factor = {side: _kerb_taper(ids, tapers, ds, cfg.get("kerb_taper_m", 1.5)) for side, ids in kerb_id.items()}
        kwidth = {side: [w * f for w, f in zip(kwidth[side], factor[side])] for side in kwidth}
        # "behind": {"style", "width"}: a second band between the kerb and the grass (a pour behind the stripes),
        # tapering with the kerb
        bwidth = {side: [klines[j].get("behind", {}).get("width", 0.0) * f if j is not None else 0.0
                         for j, f in zip(ids, factor[side])] for side, ids in kerb_id.items()}
        bstyle = {side: [klines[j].get("behind", {}).get("style") if j is not None else None for j in ids]
                  for side, ids in kerb_id.items()}
    else:  # fallback: inside of corners
        kerb_id = {side: [None] * n for side in (1, -1)}
        kerb = {side: [side * k > cfg["kerb_min_curvature"] for k in curv] for side in (1, -1)}
        kwidth = {side: [kw] * n for side in (1, -1)}
        bwidth = {side: [0.0] * n for side in (1, -1)}
        bstyle = {side: [None] * n for side in (1, -1)}
    kerb_out, behind_out, wall_off = {}, {}, {}
    for side in (1, -1):
        # kerbs keep their (end-tapered) width along the asphalt edge unless the free space really ends;
        # the raw cap is used because the smoothed one also narrows the kerb before and after a tight apex
        kerb_out[side] = [max(h + 0.1, min(h + w, 0.9 * c)) for h, w, c in zip(half, kwidth[side], raw_caps[side])]
        behind_out[side] = [max(ko, min(ko + b, 0.9 * c)) for ko, b, c in zip(kerb_out[side], bwidth[side], raw_caps[side])]
        # run-off just stops where space runs out (the terrain covers the rest) instead of pinching into a notch
        wall_off[side] = [ko + 0.1 if 0.85 * c - ko < 0.5 else min(max(h + kw + cfg["runoff_m"], ko + 0.5), 0.85 * c)
                          for h, ko, c in zip(half, behind_out[side], caps[side])]

    def rows(offs, dz=0.0, u=None, zfn=None):
        """Row of (pos, uv) at lateral offsets `offs`. dz: scalar or per-sample list; u: fixed texture u for the whole
        row (kerbs: 0 = asphalt side, 1 = outer side); zfn(x, y): height from a function instead of the track's."""
        out = []
        for k in range(n + 1):  # row n duplicates row 0 at s=length, so UVs don't wrap at the seam
            i = k % n
            x, y = samples[i][0] + offs[i] * left[i][0], samples[i][1] + offs[i] * left[i][1]
            z = (zfn(x, y) if zfn else samples[i][2]) + (dz[i] if isinstance(dz, list) else dz)
            out.append(((x, y, z), (offs[i] / UV_M if u is None else u, k * ds / UV_M)))
        return out

    every = [True] * n
    road_l, road_r = rows(half), rows([-h for h in half])
    # TEST 2026-11-06: a dense grid as one object (0.5 m cells, 70k triangles, for bumps) made AC lose the asphalt
    # for metres on the straights - the kart sank onto the terrain 5 cm below (GRASS: 3 cm sine bumps) and was
    # thrown up at 50-65 km/h (replays 2026-11-05/06). The same grid, flat, in ROAD_NAMES pieces as Kunos split
    # their roads - if the kart keeps a constant height over it, bumps can follow
    # asphalt texture in plan (like the plates): along-track UVs would squeeze it at the inside of a hairpin
    objects = [_merge(name, "road", [piece]) for name, piece in zip(ROAD_NAMES, _road_mesh(samples, left, half))]
    # painted lines: visual only (no digit prefix = no physics in AC), lifted 5 mm so they don't z-fight the asphalt
    lift, lw = 0.005, cfg["line_width_m"]
    edge_lines = [_strip(rows([side * (h - lw - 0.05) for h in half], lift), rows([side * (h - 0.05) for h in half], lift),
                         every, side < 0) for side in (1, -1)]
    objects.append(_merge("LINES_WHITE", "paint_white", edge_lines))
    plates = [p["points"] for p in (features or {}).get("extra_asphalt", [])]

    # the terrain comes first: the run-off's outer edge, the plates and the barrier feet sit exactly on it
    reach = [max(wall_off[1][i], wall_off[-1][i]) + 1.0 for i in range(n)]
    z_at = _ground_fn(samples, reach, ground)
    outer_xy = {side: [p[:2] for p, _ in rows([side * o for o in wall_off[side]])] for side in (1, -1)}
    if features:
        rows_ = _clear_rows(_barrier_rows(features.get("barriers", [])))  # a two-row barrier = two lines
        barriers = {row: line for row, _, line, _ in rows_}
        of_row = {row: name for row, name, _, _ in rows_}
    else:  # no traced barriers: a wall along the outer edge of the run-off on both sides
        barriers = {f"auto_{'l' if side == 1 else 'r'}": outer_xy[side] for side in (1, -1)}
    pts_all = [p[:2] for line in list(outer_xy.values()) + list(barriers.values()) for p in line]
    m = cfg["terrain_margin_m"]
    extent = ((photo["x0"], photo["y0"], photo["x1"], photo["y1"]) if photo else
              (min(p[0] for p in pts_all) - m, min(p[1] for p in pts_all) - m,
               max(p[0] for p in pts_all) + m, max(p[1] for p in pts_all) + m))
    terrain_mesh, ground_z = _terrain_grid(z_at, extent, cfg["terrain_cell_m"])

    def off_plate(a, b):  # run-off quads i..i+1 between rows a and b, dropped only where they lie wholly on a plate
        return [not any(all(_in_poly(p[0], pl) for p in (a[i], a[i + 1], b[i], b[i + 1])) for pl in plates)
                for i in range(n)]  # (a quad only partly on a plate would leave a hole down to the terrain)

    klines = (features or {}).get("kerbs", [])
    for k in klines:
        if k.get("style", "stripes") not in KERB_STYLES:
            raise ValueError(f"kerb {k['name']}: unknown style {k['style']!r} (one of {', '.join(KERB_STYLES)})")
    style = {side: [klines[j].get("style", "stripes") if j is not None else "stripes" for j in ids]
             for side, ids in kerb_id.items()}
    kerbs, grass, outer = {s: [] for s in KERB_STYLES}, [], {}
    for side in (1, -1):
        edge = road_l if side == 1 else road_r
        ko = rows([side * o for o in kerb_out[side]], GRASS_LIFT_M)  # the grass level beside the track
        outer[side] = rows([side * o for o in wall_off[side]], zfn=ground_z)  # run-off slopes down onto the terrain
        flip = side < 0
        for s, (_, _, peak) in KERB_STYLES.items():  # (not `lift`: that is the markings' lift, used further down)
            mask = [m and st == s for m, st in zip(kerb[side], style[side])]
            # along the track: full profile inside a kerb, blending into the plain grass ramp (0 -> GRASS_LIFT_M)
            # where it starts / ends, so the kerb meets the grass beside it without a step or a gap
            t = _end_taper(mask, 1.0, ds, KERB_END_RAMP_M)
            prof = [rows([side * (h + f * (o - h)) for h, o in zip(half, kerb_out[side])],
                         [f * GRASS_LIFT_M + ti * (z * peak - f * GRASS_LIFT_M) for ti in t], u=f)
                    for f, z in KERB_PROFILE[s]]
            kerbs[s] += [_strip(a, b, mask, flip) for a, b in zip(prof, prof[1:])]
        # a band behind the kerb (flat, at grass level) where a kerb has one; the grass starts beyond it
        kb = rows([side * o for o in behind_out[side]], GRASS_LIFT_M)
        for s in KERB_STYLES:
            band = [st == s and bo - o > 0.01 for st, bo, o in zip(bstyle[side], behind_out[side], kerb_out[side])]
            mask = [band[i] or band[(i + 1) % n] for i in range(n)]  # quad i joins rows i and i + 1
            if any(mask):
                kerbs[s].append(_strip(rows([side * o for o in kerb_out[side]], GRASS_LIFT_M, u=0.0),
                                       rows([side * o for o in behind_out[side]], GRASS_LIFT_M, u=1.0), mask, flip))
        grass.append(_strip(edge, ko, [not m and f for m, f in zip(kerb[side], off_plate(edge, ko))], flip))
        grass.append(_strip(kb, outer[side], off_plate(kb, outer[side]), flip))
    objects += [_merge(name, material, kerbs[s]) for s, (name, material, _) in KERB_STYLES.items()]
    objects.append(_merge("1GRASS", "grass", grass))

    edge_lines = {side: [p for p, _ in outer[side]] for side in (1, -1)}
    heights = {b["name"]: b.get("height", cfg["wall_height_m"]) for b in (features or {}).get("barriers", [])}
    if features:  # second rows share their barrier's settings
        heights.update({row: heights[name] for row, name in of_row.items()})
    # the collision at least WALL_MIN_M high: under a single tyre lying flat (0.25 m) a box that low is a ramp
    # apex markers (single tyres lying on a kerb, on_kerb and below 0.3 m) don't collide: loose tyres get pushed away,
    # a solid box at the apex would be a trap
    markers = {b["name"] for b in (features or {}).get("barriers", []) if b.get("on_kerb") and b.get("height", 1) < 0.3}
    walls = [part for name, line in barriers.items() if (of_row.get(name, name) if features else name) not in markers
             for part in _barrier(line, ground_z, max(heights.get(name, cfg["wall_height_m"]), WALL_MIN_M),
                                  cfg["wall_thickness_m"])]
    x0, y0, x1, y1 = (v + d for v, d in zip(extent, (1, 1, -1, -1)))  # perimeter, so nobody drives off the world
    # collision box around the tyre stacks; "collider" is a fully transparent alpha-test material: AC doesn't draw it
    objects.append(_merge("1WALL", "collider", walls))
    on_kerb = {b["name"] for b in (features or {}).get("barriers", []) if b.get("on_kerb")}
    on_kerb |= {row for row, name in (of_row if features else {}).items() if name in on_kerb}
    stacks = {m: [] for m in TYRE_MATERIALS}
    colours = {row: colour for row, _, _, colour in (rows_ if features else [])}
    for name, line in barriers.items():
        if name.startswith("auto_"):
            continue
        # tyres on a kerb stand on it (track level); the rest on the terrain, sunk 2 cm so they don't float
        base = (lambda x, y: max(ground_z(x, y), z_at(x, y) + GROUND_SINK_M) - 0.02) if name in on_kerb else \
               (lambda x, y: ground_z(x, y) - 0.02)
        for colour, part in _tyre_stacks(line, base, heights.get(name, cfg["wall_height_m"]),
                                         colour=colours.get(name)).items():
            if part[1]:
                stacks[colour].append(part)
    kerb_top = lambda x, y: max(ground_z(x, y), z_at(x, y) + GROUND_SINK_M) - 0.02
    for grp in (features or {}).get("tyre_groups", []):  # loose tyres, one stack per point (the paddock mini track)
        ht = grp.get("height", cfg["wall_height_m"])
        for p in grp["points"]:
            for colour, part in _tyre_stacks([tuple(p), tuple(p)], kerb_top if grp.get("on_kerb") else
                                             lambda x, y, up=grp.get("lift", 0.0): ground_z(x, y) - 0.02 + up, ht,
                                             colour=grp.get("tyres")).items():
                if part[1] and grp.get("tilt"):  # lying on a slope: leaning with it
                    sx = (ground_z(p[0] + 0.6, p[1]) - ground_z(p[0] - 0.6, p[1])) / 1.2
                    sy = (ground_z(p[0], p[1] + 0.6) - ground_z(p[0], p[1] - 0.6)) / 1.2
                    part = ([(x, y, z + sx * (x - p[0]) + sy * (y - p[1])) for x, y, z in part[0]], *part[1:])
                if part[1]:
                    stacks[colour].append(part)
            if ht >= 0.3:  # a single tyre lying flat doesn't collide, as the apex markers: a box that low is a ramp
                walls += _barrier([(p[0] - 0.2, p[1]), (p[0] + 0.2, p[1])], ground_z, ht, 2 * TYRE_R * 0.9)
    for c, parts in stacks.items():  # visual only; split to stay under the KN5 vertex limit
        objects += _chunks(f"TYRES_{c.split('_')[1].upper()}", c, parts)
    if green and features:  # uncut grass at the foot of the tyre walls and fences and behind the kerbs
        real = [ln for name, ln in barriers.items() if not name.startswith("auto_")]
        segs = [(a, b) for ln in real for a, b in zip(ln, ln[1:])]
        near_track = {}
        for sx, sy, _, w in samples:
            near_track.setdefault((int(sx // 8), int(sy // 8)), []).append((sx, sy, w / 2 + 0.15))

        def off_track(x, y):
            i, j = int(x // 8), int(y // 8)
            return all((x - sx) ** 2 + (y - sy) ** 2 > r * r for p in (i - 1, i, i + 1) for q in (j - 1, j, j + 1)
                       for sx, sy, r in near_track.get((p, q), ()))

        def off_tyres(x, y):
            for (ax, ay), (bx, by) in segs:
                if min(ax, bx) - 0.4 < x < max(ax, bx) + 0.4 and min(ay, by) - 0.4 < y < max(ay, by) + 0.4:
                    dx, dy = bx - ax, by - ay
                    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy or 1.0)))
                    if math.hypot(x - ax - t * dx, y - ay - t * dy) < TYRE_R + 0.02:
                        return False
            return off_track(x, y) and not any(_in_poly((x, y), poly) for poly in plates)
        plates = [pl["points"] for pl in features.get("extra_asphalt", [])]
        tufts = []
        for k, ln in enumerate(real):
            tufts += _tufts(ln, (TYRE_R + 0.12, -TYRE_R - 0.12), TUFT_TALL, green, off_tyres, ground_z, k, 0.45)
        for k, fc in enumerate(features.get("fences", [])):
            tufts += _tufts([tuple(p) for p in fc["points"]], (0.06, -0.06), TUFT_TALL, green, off_tyres, ground_z, 100 + k)
        for side in (1, -1):
            back = [p for p, _ in rows([side * (o + 0.08) for o in behind_out[side]], GRASS_LIFT_M)]
            for i in range(n):
                if kerb[side][i] and kerb[side][(i + 1) % n]:
                    a, b = back[i], back[(i + 1) % n]
                    ln = [a[:2], b[:2]] if side > 0 else [b[:2], a[:2]]  # outwards = left
                    tufts += _tufts(ln, (0.01,), TUFT_LOW, green, off_tyres,
                                    lambda x, y, z=min(a[2], b[2]): z, 1000 + 2 * i + (side > 0), 0.35)
        if tufts:
            objects += [{**o, "normal_up": True} for o in _chunks("LONG_GRASS", "long_grass", tufts)]
    if (features or {}).get("trees"):  # scenery only: no digit prefix = no physics; lit from above (normal_up)
        near = lambda t: (len(t) < 5 or t[4] in TREE_OUTLINES) and min(math.dist(t[:2], s[:2]) for s in samples) < CLUMP_TREE_M
        built = [t for t in features["trees"] if near(t)]
        objects += [{**o, "normal_up": True} for o in _chunks(
            "TREES", "tree", [_trees([t], ground_z, wave=True) for t in features["trees"] if t not in built]) if o["faces"]]
        for mat, parts in _clump_trees(built, ground_z).items():
            if parts:
                objects += [{**o, "normal_up": True} if mat == "tree_clump" else o for o in _chunks(f"TREES_{mat.upper()}", mat, parts)]
    for mat, parts in _tarps((features or {}).get("tarps", []), ground_z).items():  # sheets over the south bank
        objects.append(_merge(f"TARPS_{mat.upper()}", mat, parts))
    benches, fences, stand_posts = [], [], []  # the fence posts are galvanised like the rest (FENCE_POSTS)
    for st in (features or {}).get("stands", []):  # benches + fence; the fence also gets a collision box (1WALL)
        p0 = st["points"][len(st["points"]) // 2]
        k = min(range(n), key=lambda i: (samples[i][0] - p0[0]) ** 2 + (samples[i][1] - p0[1]) ** 2)
        (ax, ay), (bx, by) = st["points"][0], st["points"][-1]
        side = (-(by - ay)) * (p0[0] - samples[k][0]) + (bx - ax) * (p0[1] - samples[k][1])  # left normal . away
        b, f, line, posts = _stands(st["points"], ground_z, 1 if side > 0 else -1, st.get("benches"),
                                    st.get("fence_offset"))
        ff = st.get("front_fence")
        if ff:  # a low fence along the whole bench line on the track side (project author), collision in 1WALL
            front = _offset_line([tuple(p) for p in st["points"]], ff.get("offset", 1.2) * (-1 if side > 0 else 1))
            fm, fp = _fence(front, ground_z, ff.get("height", 1.0), ff.get("post_every", 2.0))
            f += fm
            posts += fp
            walls += _barrier(front, ground_z, ff.get("height", 1.0), 0.1)
        benches += b
        fences += f
        stand_posts += posts
        walls += _barrier(line, ground_z, FENCE["height"], 0.1)
    if benches:
        objects += [_merge("STANDS", "bench", benches), _merge("FENCE", "fence", fences)]
    feats = features or {}
    extra_mesh, extra_wire, extra_posts = [], [], stand_posts
    for fc in feats.get("fences", []):  # fences round the corner behind the stands (photos), collision in 1WALL
        kind = fc.get("kind", "mesh")
        if kind == "panel":
            mesh, posts = _panel_fence(fc["points"], lambda x, y: ground_z(x, y) + 0.03, fc["height"])  # on the asphalt
        else:
            mesh, posts = _fence(fc["points"], ground_z, fc["height"], fc.get("post_every"),
                                 (None, None) if kind == "mesh" else (2.0, 1.4))
        (extra_wire if kind == "wire" else extra_mesh).extend(mesh)
        extra_posts += posts
        walls += _barrier(fc["points"], ground_z, fc["height"], 0.1)
    for g in feats.get("gates", []):
        frame, mesh = _gate(g["a"], g["b"], ground_z, g["height"])
        extra_posts += frame
        extra_mesh += mesh
        walls += _barrier([g["a"], g["b"]], ground_z, g["height"], 0.1)
    if extra_mesh:
        objects.append(_merge("FENCE_CORNER", "fence", extra_mesh))
    if extra_wire:
        objects.append(_merge("FENCE_WIRE", "fence_wire", extra_wire))
    if extra_posts:
        objects.append(_merge("FENCE_POSTS", "lamp", extra_posts))
    # painted areas (paddock boxes, pit lane strip, lines) on the asphalt / the plates, like the plates' own surface
    plate_z = lambda x, y: max(z_at(x, y), ground_z(x, y)) + GROUND_SINK_M - 0.02
    for mat, parts in _paint(feats.get("paint", []), plate_z).items():
        if parts:
            objects.append(_merge(f"LINES_{mat.split('_')[1].upper()}_PAINT", mat, parts))
    if feats.get("hoses"):
        objects.append(_merge("HOSES", "hose", [_hose(h["points"], plate_z) for h in feats["hoses"]]))
    blds = {}
    for b in feats.get("buildings", []):  # buildings: one object per material (BLDG_<material>), collision in 1WALL
        parts, outline = _building(b, ground_z)
        model = (models or {}).get(b.get("model"))
        if model:  # modelled by hand in Blender: takes the place of the walls and roof built here
            objects.append(_merge(f"BLDG_MODEL_{b['model'].upper()}", f"model_{b['model']}", [_place_model(model, b, ground_z)]))
            parts = {}
        for mat, ps in parts.items():
            blds.setdefault(mat, []).extend(ps)
        walls += _barrier(outline, ground_z, b["height"], 0.3)
    objects += [_merge(f"BLDG_{mat.upper()}", mat, ps) for mat, ps in blds.items() if ps]
    board_frames, screens = [], []
    for bd in feats.get("boards", []):
        f, s = _board(bd, ground_z)
        board_frames += f
        screens += s
        walls += _barrier([(bd["x"] - 0.1 * bd["facing"][1], bd["y"] + 0.1 * bd["facing"][0]),
                           (bd["x"] + 0.1 * bd["facing"][1], bd["y"] - 0.1 * bd["facing"][0])], ground_z, bd["top"], 0.3)
    if board_frames:
        objects += [_merge("BOARD_FRAME", "lamp", board_frames), _merge("BOARD_SCREEN", "timing_board", screens)]
    lamp_parts = _lamps(feats.get("lamps", []), ground_z)
    tent_frames, tent_canvas = [], []
    for tn in feats.get("tents", []):  # marshals' tents; the canopy's outline collides (1WALL)
        fr, cv, outline = _tent(tn, ground_z)
        tent_frames += fr
        tent_canvas += cv
        walls += _barrier(outline, ground_z, TENT["eave"], 0.1)
    if tent_canvas:
        objects += [_merge("TENTS", "tent", tent_canvas), _merge("TENTS_FRAME", "lamp", tent_frames)]
    fence_lines = {fc["name"]: [tuple(p) for p in fc["points"]] for fc in feats.get("fences", [])}
    banners = []
    for bn in feats.get("banners", []):  # on a named fence, facing the nearest bit of track
        line = fence_lines[bn["fence"]]
        mid = _densify(line, 0.5)[min(int(bn["at_m"] / 0.5), len(_densify(line, 0.5)) - 1)]
        near = min(samples, key=lambda sm: (sm[0] - mid[0]) ** 2 + (sm[1] - mid[1]) ** 2)
        banners.append(_banner(line, bn["at_m"], ground_z, near[:2], bn.get("bottom", 0.5)))
    if banners:
        objects.append(_merge("BANNERS", "banner", banners))
    for st in feats.get("stairs", []):
        steps, rail = _stairs(st, ground_z)
        if st.get("rail") == "galv":  # plain galvanised railing (the booth's), lamp atlas light half
            rail = [(v, f, [(0.75, 0.5)] * len(v)) for v, f, _ in rail]
        objects += [_merge(f"BLDG_STAIRS_{st['name'].upper()}", st.get("steps", "concrete"), steps),
                    _merge(f"BLDG_RAIL_{st['name'].upper()}", "lamp" if st.get("rail") == "galv" else "railing", rail)]
    if lamp_parts:
        objects.append(_merge("LAMPS", "lamp", lamp_parts))
    cars = {}
    for c in feats.get("cars", []):  # parked cars: one object per body and paint, a collision box each
        model = (models or {}).get(car_key(c))
        if model:  # without Blender there are none
            part, box = _place_car(model, c, lambda x, y: ground_z(x, y) + 0.03)  # the car park lies 3 cm over the terrain
            cars.setdefault(car_key(c), []).append(part)
            walls += _barrier(box, ground_z, CAR_BOX, 0.1)
    for key, parts in cars.items():
        objects.append({**_merge(key.upper(), f"model_{key}", [p[:3] for p in parts]),
                        "normals": [n for p in parts for n in p[3]]})
    if feats.get("cones"):
        objects.append(_merge("CONES", "cone", [part for c in feats["cones"] for part in _cone(*c, kerb_top)]))
    objects = [o if o["name"] != "1WALL" else _merge("1WALL", "collider", walls) for o in objects]

    # painted markings (visual only, lifted like the edge lines; the chequered line a little higher where they cross)
    on_road = lambda dz: (lambda x, y: z_at(x, y) + GROUND_SINK_M + dz)
    along = _along(samples, tang, left, ds, _start_index(cfg, samples, features)[0])
    lanes = []
    for pl in (features or {}).get("painted_lines", []):  # parallel to the centreline, from_m..to_m before the line
        a, b = pl["from_m"], pl["to_m"]
        steps = max(1, math.ceil(abs(b - a) / ds))
        lanes.append(_ribbon([along(a + (b - a) * k / steps, pl["offset"])[:2] for k in range(steps + 1)],
                             pl.get("width", lw), on_road(lift)))
    for cl in (features or {}).get("painted_cross", []):  # dashed line across the asphalt, at_m before the line
        x, y, _, (tx, ty) = along(cl["at_m"], 0.0)
        i = min(range(n), key=lambda k: math.dist(samples[k][:2], (x, y)))
        reach, dash, gap = samples[i][3] / 2 - 0.15, cl.get("dash_m", 0.3), cl.get("gap_m", 0.2)
        t = -reach
        while t < reach:  # each dash a short ribbon along the left normal (-ty, tx)
            e = min(t + dash, reach)
            lanes.append(_ribbon([(x - ty * t, y + tx * t), (x - ty * e, y + tx * e)], cl.get("width", 0.12),
                                 on_road(1.5 * lift)))
            t = e + gap
    objects.append(_merge("LINES_LANES", "paint_white", lanes))
    # markings anywhere on the asphalt (the yellow pit entry / exit lines, arrows): on the track or on a plate there,
    # whichever is higher, lifted like the lanes
    plate_top = lambda x, y: max(z_at(x, y), ground_z(x, y)) + GROUND_SINK_M - 0.02
    on_any = lambda x, y: max(z_at(x, y) + GROUND_SINK_M, plate_top(x, y)) + 1.5 * lift
    marks = {}
    for rl in (features or {}).get("road_lines", []):
        for piece in _dashed(rl["points"], rl.get("dash"), rl.get("solid_m", 0.0)):
            marks.setdefault(f"paint_{rl.get('colour', 'white')}", []).append(_ribbon(piece, rl.get("width", lw), on_any))
    for ar in (features or {}).get("arrows", []):
        marks.setdefault(f"paint_{ar.get('colour', 'white')}", []).extend(
            _arrow(ar["at"], ar["dir"], ar.get("length", 1.5), on_any))
    for bl in (features or {}).get("brake_lines", []):  # a white bar, HAMUJ (brake) and a thin red line behind it
        marks.setdefault("paint_white", []).append(_ribbon(_densify(bl["bar"], 0.5), 0.15, on_any))
        marks.setdefault("paint_red", []).append(_ribbon(_densify(bl["red"], 0.5), 0.08, on_any))
    if (features or {}).get("brake_lines"):
        objects.append(_merge("LINES_BRAKE", "brake_text", [_road_text(bl, lambda x, y: on_any(x, y) + 0.5 * lift, BRAKE_TEXT_M)
                                                            for bl in features["brake_lines"]]))
    if (features or {}).get("cracks"):  # under the paint
        objects.append(_merge("LINES_CRACKS", "crack", [_crack(c, lambda x, y: on_any(x, y) - 0.75 * lift, k)
                                                        for k, c in enumerate(features["cracks"])]))
    if (features or {}).get("road_text"):
        objects.append(_merge("LINES_TEXT", "road_text", [_road_text(features["road_text"], on_road(2 * lift))]))
    for mat, parts in marks.items():
        objects.append(_merge(f"LINES_{mat.split('_')[1].upper()}_ROAD", mat, parts))
    empties = _empties(cfg, samples, tang, left, ds, features,
                       lambda x, y: max(z_at(x, y), ground_z(x, y)) + GROUND_SINK_M)
    painted = ((features or {}).get("grid") or {}).get("painted", 0)
    boxes = [part for e in empties[3:3 + painted]
             for part in _grid_box(e["pos"][0], e["pos"][1], e["fwd"][0], e["fwd"][1], on_road(lift))]
    objects.append(_merge("LINES_GRID", "paint_mint", boxes))
    if features and features.get("start_finish"):
        objects.append(_merge("LINES_START", "chequer",
                              [_ribbon([tuple(p) for p in features["start_finish"]], START_LINE_M, on_road(2 * lift))]))
    # the perimeter only keeps cars on the terrain: invisible like 1WALL (a grey wall stood out on the horizon)
    objects.append(_merge("2WALL", "collider", _barrier([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], ground_z, 2.0, 0.5)))
    if plates:  # on the terrain mesh, or on z_at where that is higher (under the track asphalt they overlap)
        on_ground = lambda x, y: max(z_at(x, y), ground_z(x, y))
        kinds = [p.get("surface", "road") for p in (features or {}).get("extra_asphalt", [])]
        road = [_plate(pl, on_ground) for pl, k in zip(plates, kinds) if k == "road"]
        pit = [_plate(pl, on_ground) for pl, k in zip(plates, kinds) if k == "pit"]
        if road:
            objects.append(_merge("2ROAD", "road", road))
        if pit:  # the paddock and its lanes: pit lane surface (PIT, IS_PITLANE in surfaces.ini)
            objects.append(_merge("1PIT", "road", pit))
        yard = [_on_terrain(pl, terrain_mesh(), YARD_UV_M) for pl, k in zip(plates, kinds) if k == "yard"]
        if yard:  # the car park: clean asphalt instead of the photo's shadows and cars; not on the track (as PIT)
            objects.append(_merge("2PIT", "yard" if photo_near else "road", yard))
    objects.append(_merge("2GRASS", "ground", [terrain_mesh()]))
    if surroundings:  # the land round the terrain: distant ground, buildings, trees
        own = (features or {}).get("far_trees", [])  # set by hand from photos, instead of the surface model's there
        surroundings = dict(surroundings, trees=[t for t in surroundings.get("trees", [])
                                                 if all(math.dist(t[:2], o[:2]) > 2.5 for o in own)] + own)
        centre = (sum(s[0] for s in samples) / n, sum(s[1] for s in samples) / n)
        height, far = _surroundings(surroundings, extent, ground_z, centre)
        objects += far
        for mat, parts in _landmarks((features or {}).get("landmarks", []), height).items():
            objects.append(_merge(f"FAR_MARK_{mat.upper()}", mat, parts))
    objects = [o for o in objects if o["faces"]]

    def photo_uv(ph):  # local metres -> UV of that photo: its affine (EPSG:2180, turned) or its axis-aligned extent
        if "uv" in ph:
            (au, bu, cu), (av, bv, cv) = ph["uv"]
            return lambda x, y: (au * x + bu * y + cu, av * x + bv * y + cv)
        return lambda x, y: ((x - ph["x0"]) / (ph["x1"] - ph["x0"]), (y - ph["y0"]) / (ph["y1"] - ph["y0"]))
    drape = lambda o, mat, ph: dict(o, material=mat, uvs=[photo_uv(ph)(v[0], v[1]) for v in o["verts"]])
    for k, o in enumerate(objects):  # the surroundings' ground and roofs: the wide photo, else plain ground / roof
        if o["material"] == "ortho_far":
            objects[k] = (drape(o, "ortho_far", photo_far) if photo_far else
                          dict(o, material="roof" if o["name"].startswith("FAR_ROOFS") else "ground",
                               uvs=[(v[0] / UV_M, v[1] / UV_M) for v in o["verts"]]))
    if photo:  # orthophoto draped over the terrain and the run-off grass: planar UVs over the photo's extent
        out = []
        for o in objects:
            if o["name"] in ROAD_NAMES + ("2ROAD", "1PIT") and photo_near:
                # asphalt on the sharp photo's UVs: its brightness map (rubbered line, darker / lighter sections)
                # is the base, the 8 m asphalt tile the detail on top (ksMultilayer, multR = photo / ROAD_UV_M)
                out.append(drape(o, "road", photo_near))
            elif o["name"] not in ("1GRASS", "2GRASS"):
                out.append(o)
            elif photo_near:  # faces wholly inside the sharper track-area photo use it; the rest the terrain photo
                ne = (photo_near["x0"], photo_near["y0"], photo_near["x1"], photo_near["y1"])
                inside = lambda f: all(ne[0] <= o["verts"][i][0] <= ne[2] and ne[1] <= o["verts"][i][1] <= ne[3] for i in f)
                near, far = _split(o, inside)
                far["name"] = {"1GRASS": "4GRASS", "2GRASS": "3GRASS"}[o["name"]]  # same GRASS physics
                out += [drape(near, "ortho_near", photo_near), drape(far, "ortho", photo)]
            else:
                out.append(drape(o, "ortho", photo))
        objects = [o for o in out if o["faces"]]

    return {
        "samples": samples, "length": length, "ds": ds, "curvature": curv,
        "objects": objects, "empties": empties,
        "polylines": {"road_l": [p for p, _ in road_l], "road_r": [p for p, _ in road_r],
                      "edge_l": edge_lines[1], "edge_r": edge_lines[-1]},
        "barriers": barriers, "kerb_id": kerb_id, "left": left,
        "on_kerb": on_kerb,
        "corners": sum(1 for i in range(n) if (abs(curv[i]) > cfg["kerb_min_curvature"])
                       and not abs(curv[i - 1]) > cfg["kerb_min_curvature"]),
    }


def _start_index(cfg, samples, features):
    """Centreline sample nearest the start/finish line (or start_xy), so editing the centreline doesn't move it."""
    line = (features or {}).get("start_finish")
    sx, sy = ((line[0][0] + line[1][0]) / 2, (line[0][1] + line[1][1]) / 2) if line else cfg["start_xy"]
    return min(range(len(samples)), key=lambda i: math.dist(samples[i][:2], (sx, sy))), (sx, sy)


def _along(samples, tang, left, ds, i0):
    """(back, lateral) -> (x, y, z, tangent): `back` metres before the start line against the driving direction
    (negative = after it), `lateral` metres to the left; interpolated between samples."""
    n = len(samples)

    def at(back, lateral):
        f = i0 - back / ds
        i, t = math.floor(f), f - math.floor(f)
        a, b = i % n, (i + 1) % n
        lerp = lambda p, q: tuple(p[k] + t * (q[k] - p[k]) for k in range(len(p)))
        (x, y, z), (lx, ly), (tx, ty) = lerp(samples[a][:3], samples[b][:3]), lerp(left[a], left[b]), lerp(tang[a], tang[b])
        dl, dt = math.hypot(lx, ly) or 1.0, math.hypot(tx, ty) or 1.0
        return x + lateral * lx / dl, y + lateral * ly / dl, z, (tx / dt, ty / dt)
    return at


def _empties(cfg, samples, tang, left, ds, features, zfn=None):
    flip = -1 if cfg.get("spawn_flip") else 1
    line = features.get("start_finish") if features else None
    i0, (sx, sy) = _start_index(cfg, samples, features)
    along = _along(samples, tang, left, ds, i0)

    def at(back, lateral, name):
        x, y, z, (tx, ty) = along(back, lateral)
        return {"name": name, "pos": (x, y, z), "fwd": (flip * tx, flip * ty)}

    half = samples[i0][3] / 2
    sp = cfg["grid_spacing_m"]
    out = [at(0, half + 0.5, "AC_TIME_0_L"), at(0, -half - 0.5, "AC_TIME_0_R"),
           at(cfg["hotlap_back_m"], 0, "AC_HOTLAP_START_0")]
    if line:  # timing gates on the painted line, 0.5 m beyond each end
        z, (lx, ly) = samples[i0][2], left[i0]
        for e in out[:2]:
            p = max(line, key=lambda q: (q[0] - sx) * lx * (1 if e["name"].endswith("L") else -1)
                    + (q[1] - sy) * ly * (1 if e["name"].endswith("L") else -1))
            d = math.dist(p, (sx, sy)) or 1.0
            e["pos"] = (p[0] + (p[0] - sx) / d * 0.5, p[1] + (p[1] - sy) / d * 0.5, z)
    grid = (features or {}).get("grid")
    if grid:  # the painted grid pattern (orthophoto): slot k in row k // 2, column k % 2 (column 0 nearest the line)
        out += [at(grid["first_m"] + (k // 2) * grid["row_m"] + (k % 2) * grid["stagger_m"],
                   grid["lateral_m"][k % 2], f"AC_START_{k}") for k in range(cfg["grid_slots"])]
    else:  # two staggered columns, sp apart
        out += [at(3 + (k // 2) * sp + (k % 2) * sp / 2, (half / 2) * (1 if k % 2 == 0 else -1), f"AC_START_{k}")
                for k in range(cfg["grid_slots"])]
    boxes = _pit_boxes(features, zfn) if zfn else []
    if boxes:  # pit boxes in the painted paddock boxes, the one nearest the exit first
        out += [dict(b, name=f"AC_PIT_{k}") for k, b in enumerate(boxes[:cfg["pit_slots"]])]
    else:  # no paddock boxes: the pits share the grid slots (AC uses pits in practice, the grid in a race)
        out += [dict(e, name=f"AC_PIT_{k}") for k, e in enumerate(out[3:3 + cfg["pit_slots"]])]
    return out


def _pit_boxes(features, zfn):
    """AC_PIT positions from features["pits"] = {"paint": name of a paint grid, "exit": [x, y]}: the centre of every
    box of the grid's "boxes" bands, sorted nearest the exit first and facing along the rows towards it, ready to
    drive out (project author); without an exit, facing the aisle next to the box (the blue strip / the other row).
    zfn(x, y) = the paddock surface height."""
    spec = (features or {}).get("pits")
    if not spec:
        return []
    grid = next(g for g in features.get("paint", []) if g["name"] == spec["paint"])
    tl, tr, br, bl = grid["corners"]

    def at(u, v):
        top = (tl[0] + (tr[0] - tl[0]) * u, tl[1] + (tr[1] - tl[1]) * u)
        bot = (bl[0] + (br[0] - bl[0]) * u, bl[1] + (br[1] - bl[1]) * u)
        return (top[0] + (bot[0] - top[0]) * v, top[1] + (bot[1] - top[1]) * v)
    aisles = [(v0 + v1) / 2 for v0, v1, what in grid["bands"] if what != "boxes"] or [0.5]
    out, n = [], grid["cols"]
    for v0, v1, what in grid["bands"]:
        if what != "boxes":
            continue
        vm = (v0 + v1) / 2
        va = min(aisles, key=lambda a: abs(a - vm))
        for k in range(n):
            u = (k + 0.5) / n
            (x, y), (ax, ay) = at(u, vm), at(u, va)
            d = math.hypot(ax - x, ay - y) or 1.0
            out.append({"pos": (x, y, zfn(x, y)), "fwd": ((ax - x) / d, (ay - y) / d)})
    ex = spec.get("exit")
    if ex:
        out.sort(key=lambda b: math.dist(b["pos"][:2], ex))
        d = math.dist(tl, tr) or 1.0
        ux, uy = (tr[0] - tl[0]) / d, (tr[1] - tl[1]) / d  # along the rows
        for b in out:
            sign = 1 if (ex[0] - b["pos"][0]) * ux + (ex[1] - b["pos"][1]) * uy >= 0 else -1
            b["fwd"] = (sign * ux, sign * uy)
    return out


# --- validation --------------------------------------------------------------------------------

def _crossings(polylines, cell=5.0):
    """Pairs of non-adjacent segments that properly intersect (xy). Grid-bucketed."""
    segs = [(a, b, pi, i) for pi, line in enumerate(polylines) for i, (a, b) in enumerate(zip(line, line[1:]))]
    grid = defaultdict(list)
    for k, (a, b, _, _) in enumerate(segs):
        for cx in range(math.floor(min(a[0], b[0]) / cell), math.floor(max(a[0], b[0]) / cell) + 1):
            for cy in range(math.floor(min(a[1], b[1]) / cell), math.floor(max(a[1], b[1]) / cell) + 1):
                grid[cx, cy].append(k)

    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    hits = set()
    for bucket in grid.values():
        for u, v in combinations(bucket, 2):
            a, b, pa, ia = segs[u]
            c, d, pb, ib = segs[v]
            last = len(polylines[pa]) - 2
            if pa == pb and (abs(ia - ib) <= 1 or {ia, ib} == {0, last}):
                continue
            if orient(a, b, c) * orient(a, b, d) < 0 and orient(c, d, a) * orient(c, d, b) < 0:
                hits.add((min(u, v), max(u, v)))
    return [(segs[u], segs[v]) for u, v in sorted(hits)]


def ac_vertex_count(o):
    """Vertices ksEditor makes of object o: smooth shaded = one per vertex (UVs are per vertex too); flat shaded =
    counted as one per face corner, an upper bound (ksEditor merges a few corners of coplanar neighbours: 155796 of
    166239 corners for a flat 2ROAD, 75856 of 77408 for flat TYRES_RED)."""
    if o["material"] in SMOOTH_MATERIALS or o.get("normals"):
        return len(o["verts"])
    return sum(len(f) for f in o["faces"])


def _normal(verts, face):
    nx = ny = nz = 0.0
    for a, b in zip(face, face[1:] + face[:1]):  # Newell's method
        (x1, y1, z1), (x2, y2, z2) = verts[a], verts[b]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    return nx, ny, nz


def validate(cfg, pts, geo):
    """Returns (errors, warnings). Errors make the track unusable; warnings need a human look."""
    errors, warnings = [], []
    L, target, tol = geo["length"], cfg["length_m"], cfg["length_tolerance"]
    dev = (L - target) / target
    msg = f"length {L:.1f} m vs official {target} m ({dev:+.1%}, tolerance {tol:.0%})"
    (errors if abs(dev) > tol else warnings if abs(dev) > 0.01 else []).append(msg)

    widths = [s[3] for s in geo["samples"]]
    lo, hi = cfg["width_sanity_m"]
    bad = [i for i, w in enumerate(widths) if not lo <= w <= hi]
    if bad:
        errors.append(f"width outside sanity range {lo}-{hi} m at {len(bad)} samples, "
                      f"first at s={bad[0] * geo['ds']:.0f} m ({widths[bad[0]]:.2f} m)")
    off = [w for w in widths if not cfg["width_min_m"] <= w <= cfg["width_max_m"]]
    if off:  # measured widths may legitimately differ a bit from the website's round numbers
        warnings.append(f"width outside official {cfg['width_min_m']}-{cfg['width_max_m']} m on {len(off) * geo['ds']:.0f} m "
                        f"of track (range {min(widths):.1f}-{max(widths):.1f} m)")

    s = 0.0
    for a, b in zip(pts, pts[1:] + pts[:1]):
        gap = math.dist(a[:2], b[:2])
        if gap > cfg["max_input_gap_m"]:
            warnings.append(f"input gap {gap:.0f} m between centreline points at s~{s:.0f} m - verify this section")
        s += gap

    sm = geo["samples"]
    k = max(1, round(5 / geo["ds"]))
    grade = max(abs(sm[(i + k) % len(sm)][2] - sm[i][2]) / (k * geo["ds"]) for i in range(len(sm)))
    if grade > cfg.get("max_grade", 0.08):
        warnings.append(f"steepest 5 m of track: {grade:.1%} grade - check elevation data")
    worst = max(math.dist(a[:3], b[:3]) for a, b in zip(sm, sm[1:] + sm[:1]))
    if worst > 1.5 * geo["ds"]:
        errors.append(f"surface discontinuity: sample spacing {worst:.2f} m > 1.5 x {geo['ds']:.2f} m")

    tang = frames(sm, geo["ds"])[0]
    for key in ("edge_l", "edge_r"):  # run-off edge must move forward with the track, never fold back
        line = geo["polylines"][key]
        back = [i for i in range(len(sm)) if (line[i + 1][0] - line[i][0]) * tang[i][0] + (line[i + 1][1] - line[i][1]) * tang[i][1] < 0]
        if back:
            errors.append(f"{key} folds back at {len(back)} samples, first near ({line[back[0]][0]:.0f}, {line[back[0]][1]:.0f})")
    for key in ("road_l", "road_r"):  # a very tight inner edge makes kerbs/run-off pinch into a notch
        line = geo["polylines"][key]
        for i in range(3, len(line) - 3):
            a, b, c = line[i - 3], line[i], line[i + 3]
            area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
            if area2 > 1e-9 and math.dist(a[:2], b[:2]) * math.dist(b[:2], c[:2]) * math.dist(c[:2], a[:2]) / (2 * area2) < 2.5:
                warnings.append(f"{key}: asphalt edge radius < 2.5 m near ({b[0]:.0f}, {b[1]:.0f}) - raise smooth_m or check the width")
                break
    for group in (geo["polylines"], {"road_l": geo["polylines"]["road_l"], "road_r": geo["polylines"]["road_r"],
                                     **geo["barriers"]}):
        names = list(group)
        hits = _crossings(list(group.values()))
        for (a, _, pa, _), (_, _, pb, _) in hits[:5]:
            errors.append(f"{names[pa]} crosses {names[pb]} near ({a[0]:.0f}, {a[1]:.0f})")
        if len(hits) > 5:
            errors.append(f"... {len(hits) - 5} more crossings")

    # barrier footprint (centre line +- half thickness) vs asphalt and kerbs; tyres on a kerb can be real (apex markers)
    quads = {o["name"]: [[o["verts"][i] for i in f] for f in o["faces"]] for o in geo["objects"]
             if o["name"] in KERB_OBJECTS}
    rl, rr = geo["polylines"]["road_l"], geo["polylines"]["road_r"]  # the asphalt, one quad per sample (its mesh is
    quads["1ROAD"] = [[rr[i], rr[i + 1], rl[i + 1], rl[i]] for i in range(len(rl) - 1)]  # far denser)
    ht = cfg["wall_thickness_m"] / 2

    def inside(p, poly):
        c = False
        for (x1, y1, _), (x2, y2, _) in zip(poly, poly[1:] + poly[:1]):
            if (y1 > p[1]) != (y2 > p[1]) and p[0] < (x2 - x1) * (p[1] - y1) / (y2 - y1) + x1:
                c = not c
        return c

    for name, line in geo["barriers"].items():
        if name.startswith("auto_"):
            continue
        on = set()
        for a, b in zip(line, line[1:]):
            steps = max(1, int(math.dist(a, b) / 0.25))
            for k in range(steps + 1):
                p = (a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps)
                for surface, qs in quads.items():
                    if surface not in on and any(
                            min(v[0] for v in q) - ht <= p[0] <= max(v[0] for v in q) + ht
                            and min(v[1] for v in q) - ht <= p[1] <= max(v[1] for v in q) + ht
                            and any(inside((p[0] + dx, p[1] + dy), q) for dx, dy in ((0, 0), (ht, 0), (-ht, 0), (0, ht), (0, -ht)))
                            for q in qs):
                        on.add(surface)
        if "1ROAD" in on:
            errors.append(f"barrier {name} stands on the asphalt - move it in data/features.json")
        elif on & KERB_OBJECTS and name not in geo.get("on_kerb", ()):
            warnings.append(f"barrier {name} stands on a kerb - fine if the tyres really lie there (check the overlay)")
    road_faces = sum(len(o["faces"]) for o in geo["objects"] if o["name"] in ROAD_NAMES)
    if not road_faces or road_faces % (len(sm) * ROAD_SUB):  # whole rows of the grid round the lap = no holes
        errors.append(f"the asphalt has {road_faces} quads for {len(sm)} samples - it has holes")
    for o in geo["objects"]:
        n_ac = ac_vertex_count(o)
        if n_ac >= 65535:
            errors.append(f"{o['name']}: {n_ac} vertices in ksEditor, KN5 limit is 65534 per object - split it")
        wall = o["name"].endswith("WALL")  # vertical sides are fine, upside-down not
        # tyre bulges face down below their widest point, tree planes are vertical and double-sided: only degenerate counts
        round_ = o["name"].startswith(("TYRES_",) + SCENERY_PREFIXES)
        for f in o["faces"]:
            nx, ny, nz = _normal(o["verts"], f)
            area = math.sqrt(nx * nx + ny * ny + nz * nz)
            if area < 1e-9 or (not round_ and (nz < -0.01 * area if wall else nz <= 0)):
                errors.append(f"{o['name']}: degenerate or flipped face {f}")
                break

    warnings.append(f"corners detected (|k| > {cfg['kerb_min_curvature']}): {geo['corners']} "
                    f"vs official {cfg['turns']} - rough shape check only")
    if cfg.get("placeholder"):
        warnings.append("PLACEHOLDER values in use: " + ", ".join(cfg["placeholder"]))
    return errors, warnings
