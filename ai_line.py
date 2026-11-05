"""The AI line (ai/fast_lane.ai) and the pit lane line (ai/pit_lane.ai) for AC, from a replay of a lap.

AC replay (.acreplay, version 16): a header (version, recording interval as a double, weather, track ...), then the
cars' frames. A car's frame starts with its position (3 floats, AC axes: x, height, -y of ours) and repeats every
`stride` bytes; read_replay finds the first frame and the stride by looking for positions on the track that move on
smoothly from frame to frame, instead of decoding the whole header.

AI spline (.ai, version 7, checked field by field against Kunos' magione): int version, point count, lap time 0,
sample count 0; per point x, y, z (AC axes), distance from the start, index; then the count again and 18 floats per
point - speed [m/s], gas, brake, lateral g (+ in left turns), radius, distance to the left / right edge (as driven),
camber, turn direction (+1 left, -1 right), normal (3), segment length, forward (3), tag, grade; then an int 0 (no
lookup grid, as Kunos' pit lanes). The signs were checked on magione: field 3 and 8 follow the turn (an AI told that
every corner turns right drove slow and careful).

Pure stdlib.
"""
import math
import struct

CURV_M = 5.0  # half the stretch of line a point's curvature is measured over [m]
AC_HEIGHT_OFFSET = 0.30  # the car position AC records is this far above the road (pit box: 90.63 vs 90.33)


def _ac(p):
    return (p[0], p[2], -p[1])


def read_replay(path, box=((-200.0, 200.0), (-200.0, 200.0), (60.0, 130.0))):
    """The first car's path in a replay: (interval [s], [(x, y, z) of ours, one per frame]); a jump between two
    frames is a reset (back to the pits)."""
    with open(path, "rb") as f:
        d = f.read()
    version = struct.unpack_from("<i", d, 0)[0]
    interval = struct.unpack_from("<d", d, 4)[0] / 1000.0 if version >= 14 else 0.03
    (bx, by, bz) = box

    def pos(o):
        if o + 12 > len(d):
            return None
        x, h, z = struct.unpack_from("<3f", d, o)
        p = (x, -z, h)
        ok = bx[0] < p[0] < bx[1] and by[0] < p[1] < by[1] and bz[0] < p[2] < bz[1] and abs(x) > 1e-3
        return p if ok else None

    for o in range(16, min(len(d), 2_000_000)):
        p0 = pos(o)
        if not p0:
            continue
        for stride in range(64, 2048, 4):
            seq, k = [p0], 1
            while k < 50:
                q = pos(o + k * stride)
                if not q or math.dist(q, seq[-1]) > 1.5:
                    break
                seq.append(q)
                k += 1
            if k == 50:
                out, o2 = [], o  # to the end of the car's frames (jumps - back to the pits - kept; laps skip them)
                while True:
                    q = pos(o2)
                    if not q:
                        break
                    out.append(q)
                    o2 += stride
                return interval, out
    raise ValueError(f"{path}: no car path found")


def laps(path, interval, line):
    """Frame indices (float) where the path crosses the start/finish segment `line` [(x, y), (x, y)]."""
    (ax, ay), (bx, by) = line
    side = [(bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax) for p in path]
    out = []
    for k in range(1, len(path)):
        if (side[k - 1] > 0) != (side[k] > 0):
            t = side[k - 1] / (side[k - 1] - side[k])
            x = path[k - 1][0] + t * (path[k][0] - path[k - 1][0])
            y = path[k - 1][1] + t * (path[k][1] - path[k - 1][1])
            u = ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)
            if -0.2 <= u <= 1.2:
                out.append(k - 1 + t)
    return out


def resample(points, step, closed=False):
    """Points every `step` metres along a polyline (closed: back to the start)."""
    pts = list(points) + ([points[0]] if closed else [])
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + math.dist(a[:2], b[:2]))
    n = max(2, round(cum[-1] / step))
    out, k = [], 0
    for i in range(n if closed else n + 1):
        s = cum[-1] * i / n
        while k < len(cum) - 2 and cum[k + 1] < s:
            k += 1
        t = (s - cum[k]) / ((cum[k + 1] - cum[k]) or 1.0)
        out.append(tuple(pts[k][c] + t * (pts[k + 1][c] - pts[k][c]) for c in range(len(pts[0]))))
    return out


def best_lap(path, interval, line, step=1.0):
    """The fastest complete lap of the path, resampled every `step` m from the line: (lap time, [(x, y, z, speed)])."""
    cr = laps(path, interval, line)
    if len(cr) < 2:
        raise ValueError("no complete lap in the replay")
    whole = [(a, b) for a, b in zip(cr, cr[1:])  # no jump inside (a reset to the pits)
             if all(math.dist(path[k][:2], path[k + 1][:2]) < 3.0 for k in range(int(a), int(b) + 1))]
    if not whole:
        raise ValueError("no complete lap in the replay")
    a, b = min(whole, key=lambda ab: ab[1] - ab[0])
    k0, k1 = math.ceil(a), math.floor(b)
    pts = []
    for k in range(k0, k1 + 1):
        p, q = path[max(k - 1, 0)], path[min(k + 1, len(path) - 1)]
        v = math.dist(p[:2], q[:2]) / (2 * interval)
        pts.append((*path[k], v))
    return (b - a) * interval, resample(pts, step, closed=True)


def all_laps(path, interval, line, step=1.0, slack=1.04):
    """Every complete lap of the path without a reset in it and within `slack` x the fastest one (no spins, no laps
    in traffic or from the pits): [(lap time, [(x, y, z, speed)] every `step` m from the line)]."""
    cr = laps(path, interval, line)
    out = []
    for a, b in zip(cr, cr[1:]):
        if any(math.dist(path[k][:2], path[k + 1][:2]) >= 3.0 for k in range(int(a), int(b) + 1)):
            continue
        pts = []
        for k in range(math.ceil(a), math.floor(b) + 1):
            p, q = path[max(k - 1, 0)], path[min(k + 1, len(path) - 1)]
            pts.append((*path[k], math.dist(p[:2], q[:2]) / (2 * interval)))
        out.append(((b - a) * interval, resample(pts, step, closed=True)))
    if not out:
        return out
    best = min(t for t, _ in out)
    return [(t, l) for t, l in out if t <= best * slack]


def average_laps(laps_, smooth=2):
    """Several laps -> one line: each point of the fastest lap averaged with the nearest point of every other lap
    (searched near the same share of the lap), then a +-`smooth` point moving average. A single recorded lap carries
    every steering correction of its driver; the AI copies them (twitches in corners) and slows for them -
    averaging cancels the random ones and keeps the line."""
    laps_ = sorted(laps_, key=lambda tl: tl[0])
    ref = laps_[0][1]
    n = len(ref)
    acc = [list(p) for p in ref]
    cnt = 1
    for _, lap in laps_[1:]:
        m = len(lap)
        for i, p in enumerate(ref):
            c = round(i * m / n)
            j = min(((c + k) % m for k in range(-15, 16)), key=lambda j: math.dist(lap[j][:2], p[:2]))
            for c_ in range(4):
                acc[i][c_] += lap[j][c_]
        cnt += 1
    avg = [tuple(v / cnt for v in p) for p in acc]
    return [tuple(sum(avg[(i + k) % n][c] for k in range(-smooth, smooth + 1)) / (2 * smooth + 1) for c in range(4))
            for i in range(n)]


def _edge_dist(p, line):
    best = math.inf
    for a, b in zip(line, line[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = min(max(((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ((dx * dx + dy * dy) or 1e-9), 0.0), 1.0)
        best = min(best, math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy))
    return best


def write_ai(path, points, left=None, right=None, closed=True):
    """points [(x, y, z, speed)] in our axes -> AC AI spline file. left / right: the asphalt edge polylines (to the
    left / right of the driving direction) for the edge distances, else 3 m each."""
    n = len(points)
    P = [_ac(p) for p in points]
    seg = [math.dist(P[i], P[(i + 1) % n]) if (closed or i < n - 1) else math.dist(P[i - 1], P[i]) for i in range(n)]
    cum = [0.0]
    for s in seg[:-1]:
        cum.append(cum[-1] + s)
    out = [struct.pack("<4i", 7, n, 0, 0)]
    out += [struct.pack("<4fi", *P[i], cum[i], i) for i in range(n)]
    out.append(struct.pack("<i", n))
    # curvature [1/m] from the plan direction's turn over +-CURV_M (a recorded path wobbles by centimetres: over
    # +-2 m that made sweepers look like hairpins and the AI slow there), then a +-2 point moving average
    hw = max(1, round(CURV_M / ((sum(seg) / n) or 1.0)))
    raw = []
    for i in range(n):
        ia, ib = (i - hw) % n if closed else max(i - hw, 0), (i + hw) % n if closed else min(i + hw, n - 1)
        pa, pc, pb = points[ia], points[i], points[ib]
        h1 = math.atan2(pc[1] - pa[1], pc[0] - pa[0])
        h2 = math.atan2(pb[1] - pc[1], pb[0] - pc[0])
        arc = (math.dist(pa[:2], pc[:2]) + math.dist(pc[:2], pb[:2])) / 2 or 1.0
        raw.append(((h2 - h1 + math.pi) % (2 * math.pi) - math.pi) / arc)
    curv = [sum(raw[(i + k) % n] if closed else raw[min(max(i + k, 0), n - 1)] for k in range(-2, 3)) / 5 for i in range(n)]
    for i in range(n):
        a, b = P[(i - 1) % n] if (closed or i) else P[i], P[(i + 1) % n] if (closed or i < n - 1) else P[i]
        fx, fy, fz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        fl = math.sqrt(fx * fx + fy * fy + fz * fz) or 1.0
        fwd = (fx / fl, fy / fl, fz / fl)
        dh = curv[i]  # + = left
        radius = min(1.0 / abs(dh), 10000.0) if dh else 10000.0
        v = points[i][3]
        # longitudinal acceleration v dv/ds over +-2 points: brake pressure from the deceleration (~6 m/s2 = full,
        # coasting and scrub under 0.5 m/s2 = none), as Kunos' files have it (partial, mean ~0.4 where on)
        span = sum(seg[(i + k) % n] for k in range(-2, 2)) or 1.0
        acc = v * (points[(i + 2) % n][3] - points[(i - 2) % n][3]) / span if closed or 2 <= i < n - 2 else 0.0
        gas = 1.0 if acc > -0.3 else 0.0
        brake = min(max((-acc - 0.5) / 5.5, 0.0), 1.0)
        sl = _edge_dist(points[i], left) if left else 3.0
        sr = _edge_dist(points[i], right) if right else 3.0
        grade = fy / (math.hypot(fx, fz) or 1.0)  # rise over run
        turn = 1.0 if dh > 0 else -1.0  # our plan: + = left turn; Kunos: lateral g + and direction +1 for left
        out.append(struct.pack("<18f", v, gas, brake,
                               turn * v * v / radius / 9.81, radius, sl, sr, 0.0, turn, 0.0, 1.0, 0.0, seg[i], *fwd,
                               0.0, grade))
    out.append(struct.pack("<i", 0))
    with open(path, "wb") as f:
        f.write(b"".join(out))
    return n


def read_ai(path):
    """[(x, y, z) of ours] of an AI spline (to check what write_ai wrote)."""
    with open(path, "rb") as f:
        d = f.read()
    _, n, _, _ = struct.unpack_from("<4i", d, 0)
    out = []
    for i in range(n):
        x, h, z, _, _ = struct.unpack_from("<4fi", d, 16 + 20 * i)
        out.append((x, -z, h))
    return out
