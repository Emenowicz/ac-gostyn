"""Self-check for trackgen: python3 test_trackgen.py"""
import json
import math
import os

import fit
import trackgen

R = 50.0
cfg = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "track.json"), encoding="utf-8"))
cfg.update(length_m=2 * math.pi * R, runoff_m=80.0, placeholder=[], reverse=False, start_xy=[R, 10.0])  # runoff > R: inside must be capped
pts = [(R * math.cos(a), R * math.sin(a), 0.0, 8.0) for a in (i * math.tau / 16 for i in range(16))]

geo = trackgen.build(cfg, pts)
errors, warnings = trackgen.validate(cfg, pts, geo)
assert not errors, errors
assert abs(geo["length"] - 2 * math.pi * R) / (2 * math.pi * R) < 0.005, geo["length"]
assert all(s[3] == 8.0 for s in geo["samples"])

# CCW circle: left = inside. Without traced barriers, the inner wall stays between the road and the centre
# (run-off capped by the free space), the outer wall beyond the road.
assert all(4.0 < R - math.hypot(*p[:2]) < R for p in geo["barriers"]["auto_l"])
assert all(math.hypot(*p[:2]) > R + 4.0 for p in geo["barriers"]["auto_r"])

# traced features: kerb only where a kerb strip is drawn, timing gates on the painted line, barrier on the road = error
feats = {"start_finish": [[R - 5, 0.0], [R + 5, 0.0]],
         "kerbs": [{"name": "k", "points": [[0.0, R - 4.5], [-10.0, R - 5.5]]}],
         "barriers": [{"name": "b", "points": [[-R - 10, 0.0], [-R - 15, 0.0]]}],
         "extra_asphalt": [{"name": "a", "points": [[R + 6, -2.0], [R + 9, -2.0], [R + 9, 2.0], [R + 6, 2.0]]}]}
g2 = trackgen.build(cfg, pts, None, feats)
assert not trackgen.validate(cfg, pts, g2)[0]
kerb = next(o for o in g2["objects"] if o["name"] == "1KERB")
strips = len(trackgen.KERB_PROFILE["stripes"]) - 1  # the humped cross-section
assert 0 < len(kerb["faces"]) < 20 * strips and all(v[1] > R - 10 for v in kerb["verts"]), len(kerb["faces"])
lift = trackgen.KERB_STYLES["stripes"][2]
top = max(v[2] for v in kerb["verts"]) - min(v[2] for v in kerb["verts"])
assert lift * 0.9 < top < lift + 0.05, ("striped kerb peaks ~lift above the asphalt", top)
gates = {e["name"]: e["pos"] for e in g2["empties"] if e["name"].startswith("AC_TIME")}
assert abs(gates["AC_TIME_0_L"][0] - (R - 5.5)) < 0.01 and abs(gates["AC_TIME_0_R"][0] - (R + 5.5)) < 0.01, gates
assert any(o["name"] == "2ROAD" for o in g2["objects"])
# the plate follows the ground on a ~1 m grid and the run-off grass makes way for it
plate = next(o for o in g2["objects"] if o["name"] == "2ROAD")
assert len(plate["faces"]) > 20 and all(math.dist(plate["verts"][f[0]][:2], plate["verts"][f[1]][:2]) <= 1.01
                                        for f in plate["faces"]), len(plate["faces"])
grass = next(o for o in g2["objects"] if o["name"] == "1GRASS")
on_plate = [f for f in grass["faces"] if all(R + 6.5 < grass["verts"][v][0] < R + 8.5 and abs(grass["verts"][v][1]) < 1.5 for v in f)]
assert not on_plate, len(on_plate)
assert trackgen._in_poly((1, 1), [(0, 0), (2, 0), (2, 2), (0, 2)]) and not trackgen._in_poly((3, 1), [(0, 0), (2, 0), (2, 2), (0, 2)])
# concave plate (U shape): ear clipping covers exactly its area, all faces up, nothing in the notch
u_shape = [(0, 0), (6, 0), (6, 4), (4, 4), (4, 1), (2, 1), (2, 4), (0, 4)]
tris = trackgen._triangulate(u_shape)
area = lambda a, b, c: ((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2
assert all(area(*t) > 0 for t in tris) and abs(sum(area(*t) for t in tris) - 18.0) < 1e-9, tris
pv, pf, _ = trackgen._plate(u_shape, lambda x, y: 0.0)
assert not any(trackgen._in_poly((sum(pv[i][0] for i in f) / 3, sum(pv[i][1] for i in f) / 3), [(2, 1), (4, 1), (4, 4), (2, 4)])
               for f in pf)

# kerb styles: each lands in its own object (physics), kerb UVs run 0 -> 1 across the kerb, unknown style = error
for style, name in (("apron", "1APRON"), ("concrete", "2APRON"), ("apron_red", "3APRON"), ("stripes", "1KERB")):
    feats["kerbs"][0]["style"] = style
    g3 = trackgen.build(cfg, pts, None, feats)
    objs = {o["name"]: o for o in g3["objects"]}
    assert name in objs and not ({"1KERB", "1APRON", "2APRON", "3APRON"} - {name}) & set(objs), sorted(objs)
    us = sorted({round(u, 6) for u, _ in objs[name]["uvs"]})
    assert us[0] == 0.0 and us[-1] == 1.0, us
    road_z = max(v[2] for v in objs["1ROAD"]["verts"])  # flat test track: road at z = 0
    top = max(v[2] for v in objs[name]["verts"]) - road_z
    # every kerb climbs from the asphalt (u = 0, road level) to the verge grass (u = 1, GRASS_LIFT_M above it);
    # the pours are that ramp, the striped kerbs hump 5 cm on the way
    assert abs(top - (0.05 if style == "stripes" else trackgen.GRASS_LIFT_M)) < 1e-9, (style, top)
    for (x, y, z), (u, _) in zip(objs[name]["verts"], objs[name]["uvs"]):
        assert u > 0 or abs(z - road_z) < 1e-9, ("inner edge on the asphalt", z)
        assert u < 1 or abs(z - road_z - trackgen.GRASS_LIFT_M) < 1e-9, ("outer edge on the grass", z)
    grass_z = [v[2] for v in objs["1GRASS"]["verts"] if abs(math.hypot(*v[:2]) - R) < 6]
    assert abs(max(grass_z) - road_z - trackgen.GRASS_LIFT_M) < 1e-9, "verge grass a little above the asphalt"
# kerbs narrow to a point at their ends over their taper (start, end); none where a kerb meets another kerb
f = trackgen._kerb_taper([None, 0, 0, 0, 0, 0, 1, 1, None, None], [[2.0, 4.0], None], 1.0, 1.0)
assert f[1] == 0.0 and abs(f[2] - 0.5) < 1e-9 and f[3] == 1.0, f  # kerb 0 starts with a 2 m taper
assert f[5] == 1.0 and f[6] == 1.0  # kerb 0 -> kerb 1: no neck where they meet
assert f[8] == 0.0 and abs(f[7] - 1.0) < 1e-9, f  # kerb 1 ends with the 1 m default taper
kerb_v = next(o for o in g2["objects"] if o["name"] == "1KERB")["verts"]
widths = sorted(abs(math.hypot(*v[:2]) - R) for v in kerb_v)  # this test kerb is on the outside: |r - R| - 4 = width
assert widths[0] < 4.2 and widths[-1] > 4.5, (widths[0], widths[-1])  # pointed ends, full width in the middle

# raised kerbs ramp up from 0 at both ends of every run (also across the seam), full lift after ramp_m
up = trackgen._end_taper([False, True, True, True, True, False, False, False], 0.03, 1.0, 1.5)
assert up[1] == 0.0 and up[5] == 0.0 and abs(up[2] - 0.02) < 1e-9 and abs(up[3] - 0.03) < 1e-9 and up[7] == 0.0, up
seam = trackgen._end_taper([True, True, False, False, False, False, True, True], 0.03, 1.0, 0.5)
assert seam[0] == 0.03 and seam[2] == 0.0 and seam[6] == 0.0 and seam[7] == 0.03, seam

# terrain: explicit triangles, and its height function lies exactly on them (run-off edge, plates, walls use it)
mesh, hz = trackgen._terrain_grid(lambda x, y: 0.1 * x + 0.02 * x * y, (0.0, 0.0, 8.0, 8.0), 4.0)
tv, tf, _ = mesh()
assert all(len(f) == 3 for f in tf) and len(tf) == 2 * 2 * 2, len(tf)
mesh9, _ = trackgen._terrain_grid(lambda x, y: 0.0, (0.0, 0.0, 9.0, 6.0), 4.0)  # ends exactly on the extent
assert {(min(v[k] for v in mesh9()[0]), max(v[k] for v in mesh9()[0])) for k in (0, 1)} == {(0.0, 9.0), (0.0, 6.0)}
for f in tf:
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = (tv[i] for i in f)
    px, py = (ax + bx + cx) / 3, (ay + by + cy) / 3
    assert abs(hz(px, py) - (az + bz + cz) / 3) < 1e-9

feats["kerbs"][0]["style"] = "zebra"
try:
    trackgen.build(cfg, pts, None, feats)
    raise AssertionError("unknown kerb style accepted")
except ValueError as e:
    assert "zebra" in str(e)
del feats["kerbs"][0]["style"]
feats["barriers"].append({"name": "on_road", "points": [[R - 10, 1.0], [R + 10, 1.0]]})
assert any("crosses on_road" in e for e in trackgen.validate(cfg, pts, trackgen.build(cfg, pts, None, feats))[0])

# spawns sit on the centreline ring and point along it
for e in geo["empties"]:
    if e["name"].startswith("AC_START"):
        x, y, _ = e["pos"]
        assert abs(math.hypot(x, y) - R) < 2.5 and abs(e["fwd"][0] * x + e["fwd"][1] * y) < 0.1 * R, e

# painted grid pattern and lane lines, relative to the start line: slots on the pattern (row k // 2, column k % 2),
# lane lines parallel to the centreline (constant offset, common start and end), boxes + chequered line drawn
gfeats = dict(feats, barriers=[b for b in feats["barriers"] if b["name"] != "on_road"],
              grid={"first_m": 1.0, "row_m": 7.0, "stagger_m": 2.0, "lateral_m": [-1.2, 1.2], "painted": 4},
              painted_lines=[{"name": f"lane{k}", "offset": o, "from_m": -4.0, "to_m": 30.0} for k, o in enumerate((-2.0, 2.0))])
g4 = trackgen.build(cfg, pts, None, gfeats)
st = [e for e in g4["empties"] if e["name"].startswith("AC_START")]
assert len(st) == cfg["grid_slots"]
def lateral(p):  # signed distance to the centreline, + = left (inside of this CCW circle)
    s = min(g4["samples"], key=lambda q: math.dist(q[:2], p[:2]))
    return math.hypot(*s[:2]) - math.hypot(*p[:2])
for k, e in enumerate(st):
    assert abs(lateral(e["pos"]) - gfeats["grid"]["lateral_m"][k % 2]) < 0.05, (k, lateral(e["pos"]))
gap = lambda a, b: math.dist(st[a]["pos"][:2], st[b]["pos"][:2])
row_at = lambda k: 7.0 * (R - gfeats["grid"]["lateral_m"][k % 2]) / R  # rows measured along the centreline
assert all(abs(gap(k, k - 2) - row_at(k)) < 0.05 for k in range(2, len(st))), [round(gap(k, k - 2), 2) for k in range(2, len(st))]
lanes = next(o for o in g4["objects"] if o["name"] == "LINES_LANES")
lat = [lateral(v) for v in lanes["verts"]]  # each lane is 0.1 m wide: its two edges at offset +-0.05
for o in (-2.0, 2.0):
    mine = [d for d in lat if abs(d - o) < 0.5]
    assert mine and max(mine) - min(mine) < 0.12, ("lane not parallel to the centreline", o, min(mine), max(mine))
names = {o["name"] for o in g4["objects"]}
assert {"LINES_LANES", "LINES_GRID", "LINES_START"} <= names, names
assert len(next(o for o in g4["objects"] if o["name"] == "LINES_GRID")["faces"]) == 4 * 3  # painted boxes only
road_z4 = max(v[2] for o in g4["objects"] if o["name"] == "1ROAD" for v in o["verts"])  # flat test track
for o in g4["objects"]:  # markings lie on the asphalt (a few mm up against z-fighting), they don't float
    if o["name"].startswith("LINES_"):
        assert all(0 < v[2] - road_z4 <= 0.011 for v in o["verts"]), (o["name"], max(v[2] for v in o["verts"]) - road_z4)
assert trackgen.validate(cfg, pts, g4)[0] == [], trackgen.validate(cfg, pts, g4)[0]

# two photos: grass/terrain faces wholly inside the sharper track-area photo use it, the rest the terrain photo;
# no face lost, UVs within 0..1 of their own photo
far_photo = {"x0": -200.0, "y0": -200.0, "x1": 200.0, "y1": 200.0}  # (this test's run-off reaches ~135 m out)
near_photo = {"x0": -100.0, "y0": -100.0, "x1": 100.0, "y1": 100.0}
g5, g6 = trackgen.build(cfg, pts, None, feats, far_photo), trackgen.build(cfg, pts, None, feats, far_photo, near_photo)
count = lambda g, names: sum(len(o["faces"]) for o in g["objects"] if o["name"] in names)
assert count(g5, {"1GRASS", "2GRASS"}) == count(g6, {"1GRASS", "2GRASS", "3GRASS", "4GRASS"})
mats = {o["name"]: o["material"] for o in g6["objects"]}
assert mats["1GRASS"] == mats["2GRASS"] == "ortho_near" and mats["3GRASS"] == "ortho", mats
assert all(-1e-9 <= c <= 1 + 1e-9 for o in g6["objects"] if o["material"].startswith("ortho") for uv in o["uvs"] for c in uv)

# surroundings: a coarse ground ring round the terrain (no cell inside it, its inner edge on the terrain's edge at
# the terrain's height), buildings with walls facing out and a roof on top, trees two-planed far out; all scenery
sur = {"extent": [-400.0, -400.0, 400.0, 400.0], "cell": 40.0, "ground": [[5.0] * 21 for _ in range(21)],
       "buildings": [{"points": [[300, 0], [310, 0], [310, 8], [300, 8]], "height": 6.0}],
       "trees": [[250.0, 50.0, 3.0, 10.0], [100.0 + 0, -380.0, 3.0, 10.0]]}
g7 = trackgen.build(cfg, pts, None, feats, far_photo, near_photo, sur, {"x0": -400, "y0": -400, "x1": 400, "y1": 400})
far = {o["name"]: o for o in g7["objects"] if o["name"].startswith("FAR_")}
walls = [o for n, o in far.items() if n.startswith("FAR_WALLS_")]
assert len(walls) == 1 and walls[0]["material"].startswith("far_wall_"), set(far)
assert {"FAR_GROUND", "FAR_ROOFS", "FAR_TREES"} <= set(far), set(far)
fg = far["FAR_GROUND"]
assert not any(all(-200 < fg["verts"][i][0] < 200 and -200 < fg["verts"][i][1] < 200 for i in f) for f in fg["faces"])
assert any(abs(v[0] + 200) < 1e-9 for v in fg["verts"]) and max(v[2] for v in fg["verts"]) == 5.0
walls = walls[0]
assert all(trackgen._normal(walls["verts"], f)[0] * (walls["verts"][f[0]][0] - 305) + trackgen._normal(walls["verts"], f)[1]
           * (walls["verts"][f[0]][1] - 4) > 0 for f in walls["faces"]), "walls face out"
assert all(abs(v[2] - 11.0) < 1e-9 for v in far["FAR_ROOFS"]["verts"]) and far["FAR_ROOFS"]["material"] == "ortho_far"
assert len(far["FAR_TREES"]["faces"]) == 2 * 4 + 2 * 2  # near tree four planes, far one two (double-sided)
assert next(o for o in g7["objects"] if o["name"] == "2WALL")["material"] == "collider"
assert trackgen.validate(cfg, pts, g7)[0] == trackgen.validate(cfg, pts, g6)[0]  # nothing new to complain about
# pitched roofs: the ridge at its height, eaves overhanging, every slope drawn from above and below, walls facing out
for kind in ("gable", "hip", "lean"):
    hw, (rv, rf, _) = trackgen._house({"points": [[0, 0], [12, 0], [12, 8], [0, 8]], "height": 5.0,
                                       "roof": {"kind": kind, "eave": 4.0, "ridge": 7.0}}, lambda x, y: 1.0, 3)
    up = [trackgen._normal(rv, f)[2] for f in rf]
    assert sum(u > 0 for u in up) == sum(u < 0 for u in up) == {"gable": 2, "hip": 4, "lean": 1}[kind], (kind, up)
    assert 8.0 - 1e-9 <= max(v[2] for v in rv) < 8.3 and min(v[0] for v in rv) == -trackgen.FAR_EAVE_M, kind
    for v, f, _ in hw:
        c = [sum(p[i] for p in v) / len(v) for i in (0, 1)]
        nx_, ny_, _ = trackgen._normal(v, f[0])
        assert nx_ * (c[0] - 6) + ny_ * (c[1] - 4) > 0, (kind, v)
# on sloping ground the trees and buildings stand on it (feet just below, not floating)
slope = dict(sur, ground=[[0.05 * (i + 2 * j) for i in range(21)] for j in range(21)])
far_h = lambda x, y: 0.05 * ((x + 400) / 40 + 2 * (y + 400) / 40)
g9 = {o["name"]: o for o in trackgen.build(cfg, pts, None, feats, far_photo, near_photo, slope, None)["objects"]}
for name, (x, y) in (("FAR_TREES", (250.0, 50.0)), ("FAR_WALLS_0", (300.0, 0.0))):
    feet = min(v[2] for v in g9[name]["verts"] if abs(v[0] - x) < 12 and abs(v[1] - y) < 12)
    assert -1.5 < feet - far_h(x, y) <= 0, (name, feet, far_h(x, y))

# two-row barriers: side by side ROW_GAP_M apart (symmetric), or a second row of another colour on one side
two = {**feats, "barriers": [{"name": "d", "rows": 2, "points": [[-R - 10, 0.0], [-R - 15, 0.0]]},
                             {"name": "r", "rows": 2, "row2": {"side": "left", "tyres": "black"},
                              "points": [[-R - 10, 10.0], [-R - 15, 10.0]]}]}
gb = trackgen.build(cfg, pts, None, two)
assert set(gb["barriers"]) == {"d", "d_row2", "r", "r_row2"}, set(gb["barriers"])
assert abs(abs(gb["barriers"]["d"][0][1] - gb["barriers"]["d_row2"][0][1]) - trackgen.ROW_GAP_M) < 1e-9
assert gb["barriers"]["r"][0][1] == 10.0 and abs(gb["barriers"]["r_row2"][0][1] - (10.0 - trackgen.ROW_GAP_M)) < 1e-9
assert any(o["name"].startswith("TYRES_BLACK") for o in gb["objects"])  # the black second row

# banners: on a fence, facing the track (the face seen from the track side has its normal towards it), lettering
# unmirrored from the front (u runs left -> right as seen from the track)
bf = {**feats, "fences": [{"name": "f", "height": 2.0, "points": [[-R - 6, -10.0], [-R - 6, 10.0]]}],
      "banners": [{"name": "b", "fence": "f", "at_m": 10.0}]}
bo = next(o for o in trackgen.build(cfg, pts, None, bf)["objects"] if o["name"] == "BANNERS")
front = bo["faces"][0]
assert trackgen._normal(bo["verts"], front)[0] > 0, "faces the track (east of the fence)"
assert abs(max(v[1] for v in bo["verts"]) - min(v[1] for v in bo["verts"]) - trackgen.BANNER_M[0]) < 1e-6
u_south = [bo["uvs"][i][0] for i in front if bo["verts"][i][1] < 0]
assert all(u == 0.0 for u in u_south), "seen from the east, left = south: u = 0 there"

# a marshals' tent: four legs, canopy between eave and peak above the ground, collision round it
gt = trackgen.build(cfg, pts, None, {**feats, "tents": [{"name": "t", "at": [0.0, 0.0], "size": 2.0}]})
tc = next(o for o in gt["objects"] if o["name"] == "TENTS")
zs = [v[2] for v in tc["verts"]]
assert abs(max(zs) - min(zs) - (trackgen.TENT["peak"] - trackgen.TENT["eave"] + trackgen.TENT["valance"])) < 1e-6
assert abs(min(zs) - (trackgen.TENT["eave"] - trackgen.TENT["valance"])) < 0.1  # on the (flat) ground
assert all(abs(abs(v[0]) - 1.0) < 1e-6 or (v[0], v[1]) == (0.0, 0.0) for v in tc["verts"]), "canopy 2 m square"
assert len(next(o for o in gt["objects"] if o["name"] == "1WALL")["faces"]) >     len(next(o for o in trackgen.build(cfg, pts, None, feats)["objects"] if o["name"] == "1WALL")["faces"])

# a low barrier (one tyre lying flat) still collides WALL_MIN_M high; WALL is not a surface (AC's built-in walls)
gl = trackgen.build(cfg, pts, None, {**feats, "barriers": [{"name": "low", "height": 0.25, "points": [[-R - 10, 0.0], [-R - 15, 0.0]]}]})
w1 = next(o for o in gl["objects"] if o["name"] == "1WALL")
assert max(v[2] for v in w1["verts"] if v[0] < -R - 9) >= trackgen.WALL_MIN_M - 0.1
import build  # noqa: E402
_rect_, iou = build._area_rect([(0, 0), (10, 10), (4, 16), (-6, 6)])
assert iou > 0.95 and abs(math.dist(_rect_[0], _rect_[1]) - 200 ** 0.5) < 0.5, (_rect_, iou)
assert "WALL" not in {s["KEY"] for s in build.SURFACES}

# loose tyres: one stack and one collision box per point
g8 = trackgen.build(cfg, pts, None, {**feats, "tyre_groups": [{"name": "t", "tyres": "black", "height": 0.4,
                                                               "points": [[0.0, 0.0], [1.0, 0.0]]}]})
# (2 tyres x their bands + the top sidewall, the hole's wall and its floor) x TYRE_SEG per stack
assert sum(len(o["faces"]) for o in g8["objects"] if o["name"].startswith("TYRES_BLACK")) == \
    2 * (2 * (len(trackgen.TYRE_SIDE) - 1) + 3) * trackgen.TYRE_SEG
assert len(next(o for o in g8["objects"] if o["name"] == "1WALL")["faces"]) == \
    len(next(o for o in trackgen.build(cfg, pts, None, feats)["objects"] if o["name"] == "1WALL")["faces"]) + 2 * 3

# a broken input (two points far apart) must be flagged
broken = pts[:8] + [(p[0] + 200, p[1], 0.0, 8.0) for p in pts[8:]]
assert trackgen.validate(cfg, broken, trackgen.build(cfg, broken))[0]
# edge fitting: 8 m asphalt, white edge line, then a shaded greenish verge (unsaturated, like asphalt) -> edge on the line
def photo(x, y):
    d = abs(y)
    return (120, 125, 124) if d < 3.9 else (230, 230, 228) if d < 4.0 else (88, 101, 90) if d < 5.0 else (110, 135, 100)
road = [[float(x), 0.0, 0.0, 8.0] for x in range(5)]
e = fit.fit_edges(road, [(0.0, 1.0)] * 5, lambda x, y: fit.classify(photo(x, y)))
assert all(abs(a - 4.0) < 0.15 and abs(b - 4.0) < 0.15 for a, b in e), e

assert abs(fit.ray_hit((0, 0), (0, 1), [[(-1, 3), (1, 3)]], 5) - 3) < 1e-9 and fit.ray_hit((0, 0), (0, 1), [[(-1, 3), (1, 3)]], 2) is None

# procedural textures (numpy: bundled with Blender, optional here): right size, 0..1, repeatable, seamless tiles
try:
    import numpy as np
    import textures
except ImportError:
    print("numpy not installed - texture checks skipped (Blender has its own)")
else:
    for tname, (make, strength) in textures.SURFACES.items():
        albedo, height = make()
        assert albedo.ndim == 3 and albedo.shape[2] == 3 and albedo.shape[:2] == height.shape, tname
        assert albedo.min() >= 0 and albedo.max() <= 1, tname
        assert np.array_equal(albedo, make()[0]), f"{tname}: not deterministic"
        nm = textures.normal_map(height, strength)
        assert nm.min() >= 0 and nm.max() <= 1 and nm[..., 2].min() > 0.5, tname
        # across the tile seam the height changes no more than between interior neighbours (the kerb stripes'
        # hard edges along v are excluded: they repeat every stripe, also across the seam)
        for axis in textures.SEAM_AXES.get(tname, (0, 1)):
            seam = np.abs(np.take(height, 0, axis) - np.take(height, -1, axis)).mean()
            inner = np.abs(np.diff(height, axis=axis)).mean()
            assert seam < 3 * inner, (tname, axis, seam, inner)
    # orthophoto detail textures: tileable multipliers around DETAIL_MEAN; the mask splits grass from bare ground
    for tname, (make, strength, tile) in textures.DETAILS.items():
        albedo, height = make()
        assert tile > 0 and abs(albedo.mean() - textures.DETAIL_MEAN) < 0.05, (tname, albedo.mean())
        for axis in (0, 1):
            seam = np.abs(np.take(height, 0, axis) - np.take(height, -1, axis)).mean()
            assert seam < 3 * np.abs(np.diff(height, axis=axis)).mean(), (tname, axis)
    photo_px = np.zeros((40, 40, 3))
    photo_px[:, :20] = (0.25, 0.40, 0.18)  # grass
    photo_px[:, 20:] = (0.55, 0.48, 0.36)  # dry bare soil
    m = textures.ortho_mask(photo_px)
    assert m.shape == (40, 40, 4) and np.allclose(m[..., 0] + m[..., 1], 1) and not m[..., 2:].any()
    assert m[:, :10, 0].min() > 0.99 and m[:, 30:, 1].min() > 0.99, "mask: grass in R, bare soil in G"
    # asphalt brightness map: 1 at the reference asphalt, paint / tyres ignored (filled from around), clipped
    road_px = np.full((40, 40, 3), 0.40)
    road_px[:, 25:] = 0.44  # a lighter, less rubbered band
    road_px[18:21, :] = 0.95  # a white line across
    road_px[5:8, 5:8] = (0.6, 0.1, 0.1)  # a red tyre
    r = textures.asphalt_macro(road_px, ref_px=(np.arange(40).repeat(10), np.tile(np.arange(10), 40)))
    assert abs(r[10, 5] - 1) < 0.01 and abs(r[30, 35] - 1 - 0.1 * textures.MACRO_GAIN) < 0.01, (r[10, 5], r[30, 35])
    assert abs(r[19, 5] - 1) < 0.02 and abs(r[6, 6] - 1) < 0.02, "paint and tyres filled from the asphalt around"
    assert r.min() >= 0.82 and r.max() <= 1.3
    shaded = np.full((240, 60, 3), 0.40)
    shaded[40:70, :] = 0.26  # a tree's shadow across
    shaded[200:, :] = 0.34  # genuinely darker asphalt, outside the marked place
    here = np.zeros((240, 60), bool)
    here[30:80] = True
    r = textures.asphalt_macro(shaded, shadows=here)
    assert np.abs(r[20:90] - 1).max() < 0.02 and abs(r[220, 30] - 0.82) < 1e-9, "shadow filled only where marked"
    lined = np.full((60, 60, 3), 0.40)
    lined[30:32, 10:20] = (0.50, 0.49, 0.44)  # a faded yellow dash, 10 cm wide
    assert np.abs(textures.asphalt_macro(lined) - 1).max() < 0.02, "faded paint leaves no ghost on the asphalt"

# ground height: exact track height on the asphalt even with a higher straight 8 m away (markings sit on it), smooth
# in between (plates across an old shortcut don't step where the nearest straight switches)
two = [[float(x), 0.0, 0.0, 4.0] for x in range(0, 40)] + [[float(x), 8.0, 0.6, 4.0] for x in range(39, -1, -1)]
zf = trackgen._ground_fn(two, [10.0] * len(two), None)
assert abs(zf(20.3, 1.5) + trackgen.GROUND_SINK_M) < 1e-9, zf(20.3, 1.5)  # on the low straight, 1.5 m off its axis
assert abs(zf(20.3, 6.5) - 0.6 + trackgen.GROUND_SINK_M) < 1e-9  # on the high one
mid = [zf(20.3, 2.0 + 0.1 * k) for k in range(41)]  # edge to edge across the gap
assert all(b >= a - 1e-9 for a, b in zip(mid, mid[1:])) and max(b - a for a, b in zip(mid, mid[1:])) < 0.05, mid

# ksEditor vertex count (KN5 limit): smooth = vertices, flat = face corners (upper bound)
quad = {"verts": [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0), (2, 1, 0)], "faces": [[0, 1, 2, 3], [1, 4, 5, 2]]}
assert trackgen.ac_vertex_count({**quad, "material": "road"}) == 6
assert trackgen.ac_vertex_count({**quad, "material": "kerb"}) == 8
assert all(trackgen.ac_vertex_count(o) < 65535 for o in geo["objects"]), "an object over the KN5 vertex limit"

# ksEditor persistence: every shader variable listed (unset = 0), textures in their slots (unset = NULL), CRLF
import persistence  # noqa: E402
ini = persistence.fbx_ini("t.fbx", {"road": ("ksMultilayer_fresnel_nm", {"multR": 24.8}, {"txDiffuse": "a.png"})},
                          ["1ROAD"], ["AC_START_0"], no_shadow=["1ROAD"]).split("\r\n")
assert "VARCOUNT=16" in ini and "VAR_6_FLOAT1=24.8" in ini and "VAR_0_FLOAT1=0.35" in ini, "values and lighting"
assert "RES_0_TEXTURE=a.png" in ini and "RES_6_SLOT=21" in ini and "RES_6_TEXTURE=NULL" in ini
assert "[model_FBX: t.fbx_1ROAD_1ROAD]" in ini and "CAST_SHADOWS=0" in ini
assert "[model_FBX: t.fbx_AC_START_0]" in ini and "[model_FBX: t.fbx_AC_START_0_AC_START_0]" not in ini
try:
    persistence.fbx_ini("t.fbx", {"x": ("ksPerPixel", {}, {"txNormal": "n.png"})}, [], [])
    raise AssertionError("a slot the shader doesn't have must fail")
except AssertionError as e:
    assert "has no" in str(e), e

# trees: three crossed vertical planes each, double-sided, standing on the ground; the sprite atlas has alpha
tv, tf, tu = trackgen._trees([[0.0, 0.0, 2.0, 8.0], [10.0, 5.0, 3.0, 12.0]], lambda x, y: 1.0)
assert len(tf) == 2 * 4 * 2 and len(tv) == 2 * 4 * 4, (len(tf), len(tv))
assert min(v[2] for v in tv) == 0.9 and max(v[2] for v in tv[:16]) == 8.9, "0.1 m into the ground, h tall"
assert all(abs(trackgen._normal(tv, f)[2]) < 1e-9 for f in tf), "vertical planes"
# neighbouring planes on different view rows of the atlas (v 0..0.5, 0.5..1), each row whole
rows = [(min(v for _, v in tu[k:k + 4]), max(v for _, v in tu[k:k + 4])) for k in range(0, 16, 4)]
top_ = trackgen.TREE_V_INSET
assert rows == [(0.0, 0.5 - top_), (0.5, 1.0 - top_)] * 2 and trackgen.TREE_VIEWS == 2, rows
# waved planes: same size and texture, straight at the foot, within the crown's depth above
wv_, wf_, wu_ = trackgen._trees([[0.0, 0.0, 2.0, 8.0]], lambda x, y: 1.0, wave=True)
assert len(wf_) == 2 * 4 * 36 and len(wv_) == len(wu_) == 4 * 49 and max(map(max, wf_)) < len(wv_)
assert min(v[2] for v in wv_) == 0.9 and abs(max(v[2] for v in wv_) - 8.9) < 1e-9
assert max(math.hypot(v[0], v[1]) for v in wv_) <= math.hypot(2.4, 0.64) + 1e-9
assert all(abs(math.hypot(wv_[k][0], wv_[k][1]) - 2.4) < 1e-9 for p in range(4) for k in (49 * p, 49 * p + 6))
# sprites that suit the trees' proportions; the asked-for kind wins
kinds = lambda r, h: {trackgen.tree_kind(r, h, s) for s in range(12)}
assert kinds(3.0, 14.0) == {trackgen.BIRCH, trackgen.ASH} and trackgen.FIR not in kinds(6.0, 11.0) | kinds(3.0, 7.0)
assert kinds(2.0, 3.5) == {trackgen.SHRUB} and kinds(7.0, 12.0) == {trackgen.WILLOW, trackgen.OAK}
assert trackgen._trees([[0, 0, 2.0, 8.0, trackgen.FIR]], lambda x, y: 0.0)[2][0][0] == trackgen.FIR / trackgen.TREE_VARIANTS
# the horizon: starts exactly on the surroundings' edge, faces up; woods upright and facing the middle
hg, (wv, wf, wu) = trackgen._horizon([-100.0, 0.0, 100.0], [-100.0, 0.0, 100.0], lambda x, y: 90.0 + 0.05 * x)
assert all(abs(v[2] - 90.0 - 0.05 * v[0]) < 1e-9 and max(abs(v[0]), abs(v[1])) == 100.0 for v in hg[0][:8])
assert all(trackgen._normal(hg[0], f)[2] > 0 for f in hg[1])
for f in wf:
    nx, ny, nz = trackgen._normal(wv, f)
    assert abs(nz) < 1e-6 and nx * wv[f[0]][0] + ny * wv[f[0]][1] < 0
# a waved tree in the KN5: its crooked quads don't multiply the vertices, normals up
import kn5  # noqa: E402
kv_, ki_ = kn5.mesh_buffers({"name": "T", "material": "tree", "verts": wv_, "faces": wf_, "uvs": wu_, "normal_up": True})
assert len(kv_) == len(wv_) and len(ki_) == 6 * len(wf_) and all(v[3:6] == (0.0, 1.0, 0.0) for v in kv_)
# trees near the track built of clumps: inside the crown (+ a card), on the ground, the trunk facing outwards
for spec in ([5.0, 5.0, 4.5, 17.0], [5.0, 5.0, 4.5, 8.0], [5.0, 5.0, 2.0, 3.0], [5.0, 5.0, 2.0, 12.0, trackgen.BIRCH]):
    parts_ = trackgen._clump_trees([spec], lambda x, y: 1.0)
    (cv_, cf_, cu_), = parts_["tree_clump"]
    assert 14 * 4 <= len(cf_) <= 64 * 4 and min(v[2] for v in cv_) >= 0.9 and max(v[2] for v in cv_) < 1 + spec[3] * 1.05 + 2
    assert max(math.hypot(v[0] - 5, v[1] - 5) for v in cv_) < 1.9 * spec[2] + 1 and all(0 <= c <= 1 for uv in cu_ for c in uv)
    (bv_, bf_, _), = parts_["bark_birch" if len(spec) > 4 else "bark"] if len(spec) > 4 else parts_["bark"] or parts_["bark_birch"]
    f0 = bf_[0]
    nx, ny, _ = trackgen._normal(bv_, f0)
    mid_ = [sum(bv_[k][c] for k in f0) / 4 - sum(bv_[k][c] for k in range(8)) / 8 for c in (0, 1)]
    assert nx * mid_[0] + ny * mid_[1] > 0, "trunk inside out"
assert textures.tree_clumps(cell=64).shape == (256, 64 * trackgen.CLUMP_LOOKS, 4)
# tarps: over the ground except the rim, facing up
(tv_, tf_, _), = trackgen._tarps([{"points": [[0, 0], [6, 1]], "width": 3, "material": "tarp_green"}], lambda x, y: 2.0)["tarp_green"]
assert all(trackgen._normal(tv_, f)[2] > 0 for f in tf_) and min(v[2] for v in tv_) == 1.97 and 2.07 < max(v[2] for v in tv_) < 2.6
# shadows out of the photo: the dark bluish half comes up to a green near the lit one, which stays
shade = np.full((80, 80, 3), (0.24, 0.30, 0.16))
shade[:, 50:] = (0.07, 0.10, 0.10)
lifted = textures.lift_shadows(shade, 4)
assert np.allclose(lifted[:, :40], shade[:, :40]) and lifted[40, 70, 1] > 0.19 and lifted[40, 70, 1] > 1.3 * lifted[40, 70, 2]
# clone stamp: the stain takes the pixels beside it, the rest stays
stain = np.full((60, 60, 3), 0.3)
stain[20:30, 20:30] = (0.8, 0.1, 0.1)
textures.clone_patch(stain, [(18, 18), (32, 18), (32, 32), (18, 32)], (0, 20), 2)
assert abs(stain - 0.3).max() < 0.02, abs(stain - 0.3).max()
fen = textures.fence_mesh()
assert 0.08 < fen[..., 3].mean() < 0.25, fen[..., 3].mean()
photo_ = np.full((200, 200, 3), (0.2, 0.3, 0.1))
photo_[:, 100:104], hard_ = 0.9, np.zeros((200, 200), bool)  # a white line just outside the asphalt (x < 100)
hard_[:, :100] = True
healed = textures.heal_verge(photo_, hard_, 20)
assert abs(healed[:, 100:104] - (0.2, 0.3, 0.1)).max() < 0.12 and np.allclose(healed[:, 150:], photo_[:, 150:])
assert trackgen.FAR_WALL_COLOURS == len(textures.FAR_WALL_PLASTERS)
atlas = textures.tree_atlas(w=64, h=128)
assert atlas.shape == (128, 64 * trackgen.TREE_VARIANTS, 4) and set(np.unique(atlas[..., 3])) <= {0.0, 1.0}
assert 0.15 < atlas[..., 3].mean() < 0.6, atlas[..., 3].mean()

# stands: benches along the line, the fence `away` behind them (+left normal here: y > 0), 1.8 m tall, posts
sb, sf, sline, sposts = trackgen._stands([[0.0, 0.0], [10.0, 0.0]], lambda x, y: 0.0, 1)
assert sposts, "fence posts"
assert len(sb) >= 3 * 3 and all(abs(p[1] - trackgen.FENCE["offset"]) < 1e-9 for p in sline), sline
rows_y = {round(sum(v[1] for v in part[0]) / len(part[0]), 2) for part in sb if part[2][0][0] < 0.25}  # planks (red uv)
assert any(y < 0 for y in rows_y) and any(y > 0 for y in rows_y), ("two rows of benches", rows_y)
assert max(v[2] for v, _, _ in sf for v in v) == trackgen.FENCE["height"] - 0.05
seat_tops = {round(max(v[2] for v in part[0]), 3) for part in sb}
assert trackgen.BENCH["seat"] in seat_tops, seat_tops

# buildings: walls face out whichever way the footprint runs, the sign on the edge given, roof at height, collision ring
for fp in ([[0, 0], [6, 0], [6, 4], [0, 4]], [[0, 4], [6, 4], [6, 0], [0, 0]]):  # CCW, CW
    parts, ring = trackgen._building({"footprint": fp, "height": 3.0, "facade": "booth", "sign_edge": 0},
                                     lambda x, y: 0.0)
    assert len(parts["booth"]) == 3 and len(parts["booth_sign"]) == 1 and ring[0] == ring[-1]
    sv = parts["booth_sign"][0][0]
    assert {(round(v[0]), round(v[1])) for v in sv} == {tuple(fp[0]), tuple(fp[1])}, "sign on edge 0 as given"
    for v, f, _ in parts["booth"] + parts["booth_sign"]:
        nx, ny, _ = trackgen._normal(v, f[0])
        cx, cy = sum(p[0] for p in v) / 4, sum(p[1] for p in v) / 4
        assert nx * (cx - 3) + ny * (cy - 2) > 0, "wall faces out"
    rv = parts["roof"][0][0]
    assert all(abs(v[2] - 3.0) < 1e-9 for v in rv), "flat roof at the height"
# the booth: textures measured from the door's ground, a roof falling to the back, the lower storey set back
parts, _ = trackgen._building({"footprint": [[0, 0], [0, 4], [4, 4], [4, 0]], "height": 6.0, "facade": "booth", "sign_edge": 0,
                               "signs": {"1": "booth_side"}, "base_at": [-1, 2], "roof_drop": 1.0,
                               "overhang": {"height": 2.0, "inset": 0.5}, "floodlights": [[0.2, 0.2]],
                               "awning": {"depth": 0.4, "drop": 1.0, "from_top": 0.0, "material": "awning"}}, lambda x, y: 1.0 if x > 0 else 0.0)
assert len(parts["booth_sign"]) == len(parts["booth_side"]) == 2 and len(parts["booth"]) == 5 and len(parts["lamp"]) == 2
upper, lower = (p[0] for p in parts["booth_sign"])
assert {round(v[0], 6) for v in upper} == {0.0} and {round(v[0], 6) for v in lower} == {0.5}, "set back"
assert max(v[2] for v in upper) == 6.0 and min(v[2] for v in upper) == max(v[2] for v in lower) == 2.0
assert all(abs(v[2] - (6.0 - v[0] / 4)) < 1e-9 for v in parts["roof"][0][0]), "falls to the back"
assert all(abs(uv[1] - v[2] / 6.0) < 1e-9 for p in parts["booth_sign"] for v, uv in zip(p[0], p[2]))
assert min(v[0] for v in parts["awning"][0][0]) == -0.4, "the mansard hangs out of the sign wall"
# a hand-made model: origin in the middle of the sign wall on the ground, x to the right seen from outside, y inwards
for fp, k in (([[0, 0], [0, 4], [4, 4], [4, 0]], 0), ([[0, 4], [0, 0], [4, 0], [4, 4]], 0)):  # west wall, CW and CCW
    v, f, uv = trackgen._place_model({"verts": [[0, 0, 0], [1, 0, 0], [0, 2, 3]], "faces": [[0, 1, 2]], "uvs": [[0, 0]] * 3},
                                     {"footprint": fp, "sign_edge": k}, lambda x, y: 7.0)
    assert [tuple(round(c, 9) for c in p) for p in v] == [(0, 2, 7), (0, 1, 7), (2, 2, 10)], v
# a parked car: bonnet (model +y) along its heading, its right side to the right, level on level ground, on the slope's plane
_car = {"verts": [[-1, -2, 0], [1, -2, 0], [1, 2, 0], [-1, 2, 0]], "faces": [[0, 1, 2, 3]], "uvs": [[0, 0]] * 4, "normals": [[0, 1, 0]] * 4}
(cv, _, _, cn), cbox = trackgen._place_car(_car, {"at": [10, 20], "heading": 0}, lambda x, y: 5 + 0.1 * x)
assert all(math.dist(p, q) < 1e-9 for p, q in zip(cv, [(8, 21, 5.8), (8, 19, 5.8), (12, 19, 6.2), (12, 21, 6.2)])), cv
assert math.dist(cn[0], (1, 0, 0)) < 1e-9 and len(cbox) == 5 and trackgen.car_key({"model": "car_x", "paint": "#AB12cd"}) == "car_x_ab12cd"
# the low fence before the stands clears the front row of benches
_front_row = -min(trackgen.BENCH["rows"]) + (trackgen.BENCH["planks"] * (trackgen.BENCH["plank_w"] + trackgen.BENCH["plank_gap"])) / 2
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "features.json"), encoding="utf-8") as _f:
    for _st in json.load(_f)["stands"]:
        assert _st["front_fence"]["offset"] > _front_row + 0.1, (_st["name"], _front_row)

# landmarks: faces outwards, heights over the ground; a tower keeps its battlements
sq = [[0, 0], [10, 0], [10, 10], [0, 10]]
lm = trackgen._landmarks([{"kind": "tower", "footprint": sq, "height": 40, "material": "church_tower", "merlons": 5},
                          {"kind": "gable", "footprint": sq, "height": 8, "ridge": 20, "material": "church_wall", "roof": "church_roof"},
                          {"kind": "silo", "at": [0, 0], "radius": 20, "wall": 40, "top": 60},
                          {"kind": "monument", "at": [0, 0], "width": 3, "pillar": 2, "head": 2},
                          {"kind": "steps", "bottom": [0, 0], "top": [0, 10], "width": 2}], lambda x, y: 5.0)
top_of = lambda mat: max(v[2] for p in lm[mat] for v in p[0])
assert abs(top_of("church_tower") - 46.2) < 1e-6 and top_of("church_roof") == 25 and top_of("monument") == 9 and len(lm["church_tower"]) == 24
for mat in ("church_tower", "church_wall", "silo"):
    for v, f, _ in lm[mat][:4]:
        n_, m_ = trackgen._normal(v, f[0]), [sum(v[i][c] for i in f[0]) / len(f[0]) for c in (0, 1)]
        c_ = (0, 0) if mat == "silo" else (5, 5)
        if abs(n_[2]) < 0.5:
            assert n_[0] * (m_[0] - c_[0]) + n_[1] * (m_[1] - c_[1]) > 0, (mat, "faces out")
rt = trackgen._road_text({"at": [0, 0], "dir": [0, 1]}, lambda x, y: 0.0)
assert trackgen._normal(rt[0], rt[1][0])[2] > 0 and min(v[0] for v in rt[0]) == -trackgen.ROAD_TEXT_M[1], "tops to the left"
# long grass: only where the photo is green and the place is clear, both sides, the same every time
tf = trackgen._tufts([(0, 0), (20, 0)], (0.4, -0.4), (0.2, 0.3), lambda x, y: x < 10, lambda x, y: y > 0, lambda x, y: 1.0)
assert 20 < len(tf) < 45 and all(-0.3 < v[0] < 10.3 and v[1] > 0 and 0.97 < v[2] < 1.29 for part in tf for v in part[0])
assert tf == trackgen._tufts([(0, 0), (20, 0)], (0.4, -0.4), (0.2, 0.3), lambda x, y: x < 10, lambda x, y: y > 0, lambda x, y: 1.0)
# cracks: a ribbon facing up, pointed at both ends, each kind on its own half of the texture
for kind, (u0, u1) in (("sealed", (0.0, 0.5)), ("open", (0.5, 1.0))):
    cv, cf, cuv = trackgen._crack({"kind": kind, "width": 0.2, "points": [[0, 0], [3, 0.4], [6, 0]]}, lambda x, y: 0.0, 3)
    wide = [math.dist(cv[i], cv[i + 1]) for i in range(0, len(cv), 2)]
    assert all(trackgen._normal(cv, f)[2] > 0 for f in cf) and all(u0 <= u <= u1 for u, _ in cuv)
    assert max(wide[0], wide[-1]) < 0.1 and abs(max(wide) - 0.2 * trackgen.CRACK_RIBBON) < 1e-6, wide
# paint: a 2-band grid -> mint on every other box, a blue strip, white outlines, all just above the surface
pt = trackgen._paint([{"kind": "grid", "corners": [[0, 2], [4, 2], [4, 0], [0, 0]], "cols": 4,
                       "bands": [[0, 0.5, "boxes"], [0.5, 1, "blue"]], "line": 0.05}], lambda x, y: 1.0)
assert len(pt["paint_mint"]) == 2 and len(pt["paint_blue"]) == 1 and len(pt["paint_white"]) == 4 * 4 + 4
assert all(1.0 < v[2] < 1.02 for k in pt for part in pt[k] for v in part[0])
# worn paint: each strength on its half of the texture, under the fresh lines
for colour, (u0, u1) in (("worn", (0.0, 0.5)), ("faint", (0.5, 1.0))):
    (wv, wf, wuv), = trackgen._paint([{"name": "w", "kind": "line", "points": [[0, 0], [6, 0]], "width": 0.1, "colour": colour}],
                                     lambda x, y: 1.0)["paint_worn"]
    assert all(u0 < u < u1 for u, _ in wuv) and all(1.0 < v[2] < 1.0 + 1.5 * trackgen.PAINT_LIFT for v in wv)
# mobile fence: whole panels of about 3.5 m, a foot at every joint, frames standing between them
pm, pf = trackgen._panel_fence([(0, 0), (7, 0), (7, 3.4)], lambda x, y: 0.1 * x, 2.0)
assert len(pm) == 3 and len(pf) == 4 + 3 * 4
assert all(abs(max(v[2] - 0.1 * v[0] for v in part[0]) - 2.0) < 1e-6 for part in pm)
# stairs: steps rising from the bottom to the top ground height, railings on both sides
stp, rl = trackgen._stairs({"bottom": [0, 0], "top": [5, 0], "width": 1.2}, lambda x, y: 0.2 * x)
tops = [max(v[2] for v in s_[0]) for s_ in stp]
assert len(stp) == round(1.0 / trackgen.RISER_M) and tops == sorted(tops) and abs(tops[-1] - 1.0) < 1e-9, tops
assert len(rl) == 2 * (round(5 / 1.5) + 1) + 4

# AI spline writer: the layout of Kunos' files (header 7 / n / 0 / 0, n x (x, y, z, distance, index), n x 18 floats,
# then 0); positions in AC axes come back as ours, the distance runs on along the line
import struct  # noqa: E402
import tempfile  # noqa: E402
import ai_line  # noqa: E402
ring = [(R * math.cos(a), R * math.sin(a), 0.5, 10.0) for a in (i * math.tau / 100 for i in range(100))]
with tempfile.TemporaryDirectory() as tmp:
    ai_line.write_ai(os.path.join(tmp, "f.ai"), ring)
    blob = open(os.path.join(tmp, "f.ai"), "rb").read()
    back = ai_line.read_ai(os.path.join(tmp, "f.ai"))
assert struct.unpack_from("<4i", blob, 0) == (7, 100, 0, 0) and len(blob) == 16 + 100 * 20 + 4 + 100 * 72 + 4
assert all(math.dist(p[:3], q) < 1e-4 for p, q in zip(ring, back))
ex = struct.unpack_from("<18f", blob, 16 + 2000 + 4)
assert abs(ex[0] - 10.0) < 1e-6 and abs(ex[4] - R) / R < 0.01, ex  # speed, radius
assert ex[3] > 0 and ex[8] == 1.0, ex  # counter-clockwise ring = left turn: lateral g +, direction +1 (as Kunos)
assert abs(sum(struct.unpack_from("<f", blob, 16 + 20 * 99 + 12)) - 2 * math.pi * R * 99 / 100) < 0.1  # distance

# map: every centreline point lands on an opaque white pixel by the game's formula; cameras: lap covered, looking in
import tempfile  # noqa: E402
import zlib  # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    os.makedirs(os.path.join(tmp, "data"))
    build.write_map(geo, tmp)
    with open(os.path.join(tmp, "data", "map.ini")) as f:
        mp = dict(l.strip().split("=") for l in f if "=" in l)
    with open(os.path.join(tmp, "map.png"), "rb") as f:
        png = f.read()
mw, mh = struct.unpack_from(">II", png, 16)
px_ = zlib.decompress(png[41:41 + struct.unpack_from(">I", png, 33)[0]])
for x, y, *_ in geo["samples"]:
    X, Y = (int((v + float(mp[k])) / float(mp["SCALE_FACTOR"])) for v, k in ((x, "X_OFFSET"), (-y, "Z_OFFSET")))
    o = Y * (mw * 4 + 1) + 1 + X * 4
    assert 0 <= X < mw and 0 <= Y < mh and px_[o] == px_[o + 3] == 255, (x, y, X, Y)
cs = build.camera_sections(geo, [{"name": "b", "at": [0.0, 0.0], "height": 2.0, "from_m": 100.0},
                                 {"name": "a", "at": [R + 12, 0.0], "height": 2.0, "from_m": 0}], geo["samples"])
assert [c["NAME"] for c in cs] == ["a", "b"] and float(cs[0]["IN_POINT"]) == 0 and float(cs[1]["OUT_POINT"]) == 1
assert cs[0]["OUT_POINT"] == cs[1]["IN_POINT"] and all(float(c["MIN_FOV"]) <= float(c["MAX_FOV"]) for c in cs)
fw, up = ([float(v) for v in cs[0][k].split(",")] for k in ("FORWARD", "UP"))
assert abs(sum(v * v for v in fw) - 1) < 1e-4 and abs(sum(a * b for a, b in zip(fw, up))) < 1e-4 and up[1] > 0.9

# the asphalt: a closed grid in pieces along the lap (a single dense 1ROAD made AC drop the kart onto the terrain)
pieces = [o for o in geo["objects"] if o["name"] in trackgen.ROAD_NAMES]
assert [o["name"] for o in pieces] == list(trackgen.ROAD_NAMES)
assert sum(len(o["faces"]) for o in pieces) % (len(geo["samples"]) * trackgen.ROAD_SUB) == 0
w = math.ceil(max(s[3] for s in geo["samples"]) / trackgen.ROAD_CELL_M) + 1  # vertices across
for a, b in zip(pieces, pieces[1:] + pieces[:1]):  # each piece ends on the row the next one starts with: no gap
    assert a["verts"][-w:] == b["verts"][:w], (a["name"], b["name"])
assert max(abs(v[2]) for o in pieces for v in o["verts"]) < 1e-9  # flat test track: flat asphalt
gd = trackgen.build(cfg, pts, None, {**feats, "barriers": [], "road_lines": [
    {"name": "d", "colour": "yellow", "width": 0.12, "dash": [1.0, 1.0], "points": [[R - 2, -8.0], [R - 2, 8.0]]}]})
dashes = next(o for o in gd["objects"] if o["name"] == "LINES_YELLOW_ROAD")
assert 7 <= len({round(v[1]) for v in dashes["verts"]}) <= 17, "a dashed line: pieces with gaps"

# KN5 writer: a one-quad track + a start dummy round-trips through the layout ksEditor writes; AC axes (x, z, -y),
# uv (u, -v), winding kept (face normal along the vertex normal), tangent orthogonal to the normal
import kn5  # noqa: E402
quad = {"objects": [{"name": "1ROAD", "material": "road", "verts": [(0, 0, 1), (4, 0, 1), (4, 4, 1), (0, 4, 1)],
                     "faces": [[0, 1, 2, 3]], "uvs": [(0, 0), (1, 0), (1, 1), (0, 1)]}],
        "empties": [{"name": "AC_START_0", "pos": [1, 2, 1], "fwd": [0.0, 1.0]}]}
with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, "a.png"), "wb").write(b"\x89PNGtest")
    kn5.write(os.path.join(tmp, "t.kn5"), quad, {"road": ("ksPerPixel", {}, {"txDiffuse": "a.png"})}, tmp, "t")
    blob = open(os.path.join(tmp, "t.kn5"), "rb").read()
assert blob[:6] == b"sc6969" and struct.unpack_from("<iii", blob, 6) == (6, 0, 1)
at = blob.index(b"1ROAD") + 5 + 4 + 1 + 3  # name, child count, active, cast / visible / transparent
nv = struct.unpack_from("<i", blob, at)[0]
vs = [struct.unpack_from("<11f", blob, at + 4 + 44 * k) for k in range(nv)]
ni = struct.unpack_from("<i", blob, at + 4 + 44 * nv)[0]
tri = struct.unpack_from("<3H", blob, at + 8 + 44 * nv)
assert nv == 4 and ni == 6, (nv, ni)
assert vs[2][:3] == (4.0, 1.0, -4.0) and vs[2][6:8] == (1.0, -1.0), vs[2]  # (x, z, -y), (u, -v)
e1, e2 = [[vs[tri[k]][i] - vs[tri[0]][i] for i in range(3)] for k in (1, 2)]
fn = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
assert all(abs(v[4] - 1) < 1e-6 for v in vs) and fn[1] > 0, ("normal up, winding kept", fn)
assert all(abs(sum(v[3 + i] * v[8 + i] for i in range(3))) < 1e-6 for v in vs), "tangent _|_ normal"
start = blob.index(b"AC_START_0") + 10 + 4 + 1
assert struct.unpack_from("<16f", blob, start)[8:15] == (0.0, 0.0, -1.0, 0.0, 1.0, 1.0, -2.0), "Z row = driving direction"

print("ok", f"{geo['length']:.2f} m,", sum(len(o['faces']) for o in geo['objects']), "faces")

# the car park: the terrain's own triangles cut along the polygon, 3 cm over it, covering exactly its area
yard_poly = [(1.0, 1.0), (7.0, 1.0), (7.0, 7.0), (4.0, 3.0), (1.5, 6.5)]  # not convex
yv, yf, _ = trackgen._on_terrain(yard_poly, mesh(), 64.0)
tri_area = lambda t: ((t[1][0] - t[0][0]) * (t[2][1] - t[0][1]) - (t[1][1] - t[0][1]) * (t[2][0] - t[0][0])) / 2
poly_area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(yard_poly, yard_poly[1:] + yard_poly[:1]))) / 2
assert abs(sum(tri_area([yv[i] for i in f]) for f in yf) - poly_area) < 0.01
assert all(abs(z - hz(x, y) - trackgen.GROUND_SINK_M + 0.02) < 1e-9 for x, y, z in yv)
# a dashed painted line leaves gaps; a hose lies on the ground, its faces outwards (up)
dashes = trackgen._paint([{"kind": "line", "points": [[0, 0], [9.5, 0]], "width": 0.1, "dash": [1.0, 1.0]}], lambda x, y: 0.0)
assert len(dashes["paint_white"]) == 5, len(dashes["paint_white"])
hv, hf, _ = trackgen._hose([[0, 0], [2, 1], [4, 0]], lambda x, y: 1.0)
assert min(p[2] for p in hv) < 1.0 < max(p[2] for p in hv) < 1.11
assert all(tri_area([hv[i] for i in f[:3]]) > 0 for f in hf)
print("ok car park")
