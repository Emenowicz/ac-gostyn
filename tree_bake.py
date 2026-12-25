"""Runs inside Blender (called by blender_build.py): the CC0 tree models (build.py fetch-trees, Poly Haven) rendered
into the tree sprite atlas that trackgen._trees maps onto its crossed planes.

Atlas layout (RGBA, row 0 = bottom, like textures.tree_atlas): trackgen.TREE_VARIANTS kinds side by side (u), and
trackgen.TREE_VIEWS views of each above one another (v), the second turned 90 deg from the first, so crossing planes
show different sides of the tree. Each cell is the tree seen from the side (orthographic, Cycles, sun from the front
and above, a sky, a ground that shades the crown from below), its trunk base on the bottom edge at the middle (where
trackgen's planes cross), the crown CROWN_FILL of the cell wide (the planes are 2.4 r wide for a crown 2 r across)
and the top TOP_MARGIN px under the cell's top. Each cell is scaled to fill the cell on its own (non-uniformly):
the planes stretch it to every tree's measured crown and height anyway.

Rendering takes minutes, so the atlas is cached in build/cache/tree_atlas.png, keyed on this file and the models.
"""
import hashlib
import json
import math
import os

import bpy
import numpy as np
from mathutils import Vector

import textures
from trackgen import (ASH, BIRCH, CLUMP_LOOKS, HORNBEAM, MAPLE, OAK, SHRUB, TREE_OUTLINES, TREE_VARIANTS, TREE_VIEWS,
                      WILLOW)

# trackgen's tree kinds (trackgen.tree_kind picks one by the tree's proportions). The models are small Mediterranean
# trees and the ones round the track are Central European (photos from the track, DSM), so the broadleaves are put
# together here: a trunk, limbs and clumps, every clump one of the models' whole crowns at about its real size.
# outline (trackgen.TREE_OUTLINES): z, half width of the crown in tree heights; clump: its half width; n clumps; leaf: the model;
# droop: how far the clumps are stretched downwards; tint: on the leaves' colour; bark
KINDS = [
    dict(name="maple", leaf="tree_small_02", outline=TREE_OUTLINES[MAPLE],
         clump=0.17, n=34, droop=1.0, tint=(1.10, 1.06, 0.80), bark="brown"),
    dict(name="oak", leaf="island_tree_01", outline=TREE_OUTLINES[OAK],
         clump=0.18, n=36, droop=1.0, tint=(0.92, 1.0, 0.85), bark="brown"),
    dict(name="willow", leaf="tree_small_02", outline=TREE_OUTLINES[WILLOW],
         clump=0.19, n=46, droop=1.35, tint=(1.05, 1.05, 0.88), bark="brown"),
    dict(name="fir", model="fir_tree_01", object="fir_tree_01_a_LOD0"),
    dict(name="birch", leaf="tree_small_02", outline=TREE_OUTLINES[BIRCH],
         clump=0.095, n=44, droop=1.7, tint=(1.06, 1.04, 0.84), bark="birch"),
    dict(name="ash", leaf="tree_small_02", outline=TREE_OUTLINES[ASH],
         clump=0.13, n=44, droop=1.15, tint=(0.98, 1.0, 0.86), bark="brown"),
    dict(name="hornbeam", leaf="tree_small_02", outline=TREE_OUTLINES[HORNBEAM],
         clump=0.13, n=60, droop=1.1, tint=(0.95, 1.0, 0.80), bark="brown"),
    dict(name="shrub", leaf="island_tree_01", outline=TREE_OUTLINES[SHRUB],
         clump=0.27, n=30, droop=1.0, tint=(0.92, 1.0, 0.88), bark="brown")]
CLUMP_OBJECTS = {"tree_small_02": "tree_small_02_LOD0", "island_tree_01": "island_tree_01_LOD0"}
CROWN_MATERIALS = ("leaves", "branches", "twig")  # material names of a model's crown (the rest is trunk)
VIEWS = TREE_VIEWS
assert len(KINDS) == TREE_VARIANTS
CELL = 1024  # px per cell (square: the trees near the track are about as tall as their planes are wide)
CROWN_FILL = 0.83
TOP_MARGIN = 24  # px: the cells don't touch (bilinear filtering and mipmaps would pull in the next cell's trunk)
SAMPLES = 64
# mean sRGB luminance of each kind's opaque pixels: those of the procedural sprites the track was lit for (AC lights
# the sprites like the ground, normal up - the shading is in the texture); the conifer darker
TARGET_LUM = (0.23, 0.22, 0.24, 0.15, 0.235, 0.20, 0.16, 0.21)
SKY, GROUND = (0.55, 0.65, 0.80), (0.10, 0.16, 0.05)


def cache_key(models):
    """Changes when this file or a model does: the cached atlas is rebuilt."""
    h = hashlib.sha1()
    with open(__file__, "rb") as f:
        h.update(f.read())
    h.update(repr((KINDS, CLUMP_LOOKS)).encode())
    for asset in sorted(models):
        h.update(f"{asset}:{os.path.getsize(models[asset])}".encode())
    return h.hexdigest()


def atlas(models, cache_dir):
    """{asset: .blend path} -> the atlas (h, w, 4) array; from the cache when it is current."""
    png, meta = os.path.join(cache_dir, "tree_atlas.png"), os.path.join(cache_dir, "tree_atlas.json")
    key = cache_key(models)
    if os.path.exists(png) and os.path.exists(meta):
        with open(meta) as f:
            if json.load(f).get("key") == key:
                return _read_png(png)
    out = bake(models)
    textures.write_png(png, out)
    with open(meta, "w") as f:
        json.dump({"key": key, "kinds": [k["name"] for k in KINDS], "views": VIEWS, "cell": CELL}, f, indent=1)
    return out


def _read_png(path):
    img = bpy.data.images.load(path)
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return px.reshape(h, w, 4)


def _use_gpu(scene):
    """Cycles on the GPU when there is one (several times faster than the CPU), else the CPU."""
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
    except KeyError:
        return
    for kind in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        prefs.get_devices()
        if any(d.type == kind for d in prefs.devices):
            for d in prefs.devices:
                d.use = d.type == kind
            scene.cycles.device = "GPU"
            print(f"tree atlas: rendering on {kind}")
            return
    print("tree atlas: rendering on the CPU")


def _setup_scene():
    sc = bpy.data.scenes.new("tree_bake")
    sc.render.engine = "CYCLES"
    sc.cycles.samples, sc.cycles.use_denoising, sc.cycles.seed = SAMPLES, False, 0
    sc.cycles.max_bounces, sc.cycles.transparent_max_bounces = 6, 64  # leaves are alpha-cut cards, many deep
    sc.render.film_transparent = True
    sc.render.resolution_x = sc.render.resolution_y = CELL
    sc.render.resolution_percentage = 100
    sc.view_settings.view_transform = "Standard"  # texture colours, no filmic curve
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    _use_gpu(sc)
    sc.world = bpy.data.worlds.new("tree_bake_sky")
    sc.world.use_nodes = True
    bg = next(n for n in sc.world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (*SKY, 1.0)
    bg.inputs["Strength"].default_value = 0.8
    cam = bpy.data.objects.new("tree_bake_cam", bpy.data.cameras.new("tree_bake_cam"))
    cam.data.type, cam.data.ortho_scale, cam.data.clip_end = "ORTHO", 1.0, 200.0
    cam.location, cam.rotation_euler = (0.0, -50.0, 0.5), (math.pi / 2, 0.0, 0.0)  # looking north (+y), 1 x 1 frame
    sun = bpy.data.objects.new("tree_bake_sun", bpy.data.lights.new("tree_bake_sun", "SUN"))
    sun.data.energy, sun.data.angle = 3.0, math.radians(3)
    towards = Vector((0.45, 0.75, -0.85)).normalized()  # from the front left, 45 deg up: the side the camera sees lit
    sun.rotation_euler = towards.to_track_quat("-Z", "Y").to_euler()
    ground = bpy.data.objects.new("tree_bake_ground", bpy.data.meshes.new("tree_bake_ground"))
    ground.data.from_pydata([(-20, -20, 0), (20, -20, 0), (20, 20, 0), (-20, 20, 0)], [], [[0, 1, 2, 3]])
    mat = bpy.data.materials.new("tree_bake_ground")
    mat.use_nodes = True
    next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = (*GROUND, 1)
    ground.data.materials.append(mat)
    ground.visible_camera = False  # shades and lights the crown from below, not in the picture
    for o in (cam, sun, ground):
        sc.collection.objects.link(o)
    sc.camera = cam
    return sc


def _load(path, name):
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        dst.objects = [name]
    return dst.objects[0]


def _crown(obj):
    """The leaf and branch faces of a model as a mesh round its own centre, 1 wide to each side -> (mesh, points)."""
    import bmesh
    keep = [i for i, m in enumerate(obj.data.materials) if m and any(k in m.name for k in CROWN_MATERIALS)]
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.material_index not in keep], context="FACES")
    crown = bpy.data.meshes.new(obj.name + "_crown")
    bm.to_mesh(crown)
    bm.free()
    for m in obj.data.materials:
        crown.materials.append(m)
    pts = np.empty(len(crown.vertices) * 3, np.float32)
    crown.vertices.foreach_get("co", pts)
    pts = pts.reshape(-1, 3)
    lo, hi = np.percentile(pts, 2, axis=0), np.percentile(pts, 98, axis=0)
    pts = (pts - (lo + hi) / 2) / ((hi - lo)[:2].mean() / 2)
    crown.vertices.foreach_set("co", pts.ravel())
    return crown, pts[::50]


def _bark(kind):
    """Brown bark, or a birch's: white with dark marks, blackish at the foot."""
    mat = bpy.data.materials.new("tree_bake_bark_" + kind)
    mat.use_nodes = True
    N, L = mat.node_tree.nodes, mat.node_tree.links
    noise, ramp, co, squash = (N.new("ShaderNode" + k) for k in ("TexNoise", "ValToRGB", "TexCoord", "Mapping"))
    squash.inputs["Scale"].default_value = (25, 25, 60) if kind == "birch" else (60, 60, 9)
    noise.inputs["Scale"].default_value = 1.0
    lo, hi = ((0.05, 0.045, 0.04), (0.62, 0.60, 0.55)) if kind == "birch" else ((0.05, 0.035, 0.025), (0.17, 0.13, 0.10))
    a, b = ramp.color_ramp.elements
    a.position, a.color, b.position, b.color = 0.36, (*lo, 1), (0.44 if kind == "birch" else 0.65), (*hi, 1)
    L.new(co.outputs["Object"], squash.inputs["Vector"])
    L.new(squash.outputs["Vector"], noise.inputs["Vector"])
    L.new(noise.outputs[0], ramp.inputs[0])
    L.new(ramp.outputs[0], next(n for n in N if n.type == "BSDF_PRINCIPLED").inputs["Base Color"])
    return mat


def _limb(verts, faces, p, q, r0, r1, sag=0.0, rings=6, sides=8):
    """A tapering limb from p to q, bent upwards by sag, added to verts / faces."""
    p, q = Vector(p), Vector(q)
    d = (q - p).normalized()
    a = d.cross(Vector((0.3, 1, 0.1))).normalized()
    b, base = d.cross(a), len(verts)
    for i in range(rings + 1):
        t = i / rings
        c, r = p.lerp(q, t) + Vector((0, 0, -sag * 4 * t * (1 - t))), r0 + (r1 - r0) * t
        verts += [c + (a * math.cos(2 * math.pi * k / sides) + b * math.sin(2 * math.pi * k / sides)) * r for k in range(sides)]
    faces += [(base + i * sides + k, base + i * sides + (k + 1) % sides, base + (i + 1) * sides + (k + 1) % sides,
               base + (i + 1) * sides + k) for i in range(rings) for k in range(sides)]


def _compose(sc, kind, crown, pts, seed):
    """A broadleaf of KINDS, one unit tall, from clumps of `crown` -> (its root object, points for the framing).
    The clumps sit under the outline's surface, spread evenly (each the farthest of a few tries from the others)."""
    rng = np.random.default_rng(seed)
    root = bpy.data.objects.new("tree_bake_root", None)
    sc.collection.objects.link(root)
    zs, ws = zip(*kind["outline"])
    s = kind["clump"]
    spots, out = [], []
    while len(spots) < kind["n"]:
        tries = []
        for _ in range(12):
            z = rng.uniform(zs[0], zs[-1])
            w = float(np.interp(z, zs, ws))
            if rng.uniform(0, max(ws)) > w + 0.05:
                continue
            a = rng.uniform(0, 2 * math.pi)
            rad = max(w - 0.75 * s, 0) * (1 if rng.random() < 0.75 else rng.uniform(0.1, 0.8))
            tries.append((rad * math.cos(a), rad * math.sin(a), max(z, 0.8 * s)))
        if tries:
            spots.append(max(tries, key=lambda q: min([math.dist(q, o) for o in spots], default=0)))
    verts, faces, top = [], [], zs[-1] - 0.1
    thick = 0.012 if kind["bark"] == "birch" else 0.020
    stems = [(0.0, 0.0)] if kind["name"] != "shrub" else [(0.05, 0.02), (-0.04, 0.03), (0.0, -0.05)]
    for x, y in stems:
        _limb(verts, faces, (x, y, 0), (3 * x, 3 * y, top), thick, 0.004, rings=10)
    for x, y, z in spots:
        rad = math.hypot(x, y)
        _limb(verts, faces, (0, 0, max(0.10, min(z - 0.6 * rad, top))), (x, y, z), 0.35 * thick, 0.0015, sag=0.1 * rad)
        size = s * rng.uniform(0.85, 1.15) * (0.75 if z > 0.85 else 1)
        ob = bpy.data.objects.new("tree_bake_clump", crown)
        ob.parent = root
        turn = rng.uniform(0, 2 * math.pi)
        ob.location, ob.rotation_euler, ob.scale = (x, y, z), (rng.normal(0, 0.2), rng.normal(0, 0.2), turn), (size, size, size * kind["droop"])
        sc.collection.objects.link(ob)
        c, n = math.cos(turn), math.sin(turn)
        out.append(np.column_stack((x + size * (pts[:, 0] * c - pts[:, 1] * n), y + size * (pts[:, 0] * n + pts[:, 1] * c),
                                    z + size * kind["droop"] * pts[:, 2])))
    wood = bpy.data.meshes.new("tree_bake_wood")
    wood.from_pydata(verts, [], faces)
    wood.materials.append(_bark(kind["bark"]))
    trunk = bpy.data.objects.new("tree_bake_wood", wood)
    trunk.parent = root
    sc.collection.objects.link(trunk)
    return root, np.concatenate(out)


CLUMP_CELL = 512
CLUMP_LEAVES = (("tree_small_02", (1.10, 1.06, 0.80), 0.25), ("tree_small_02", (1.0, 1.02, 0.86), 0.215),
                ("island_tree_01", (0.92, 1.0, 0.86), 0.22), ("tree_small_02", (0.95, 1.0, 0.80), 0.165))  # leaf, tint, lum
assert len(CLUMP_LEAVES) == CLUMP_LOOKS


def clumps(models, cache_dir):
    """The leaf clumps of trackgen._clump_trees, cached like the atlas: CLUMP_LOOKS leaf looks side by side; rows from
    the bottom: two views in the sun, the same two in the crown's shade."""
    png, meta = os.path.join(cache_dir, "tree_clumps.png"), os.path.join(cache_dir, "tree_clumps.json")
    key = cache_key(models)
    if os.path.exists(png) and os.path.exists(meta):
        with open(meta) as f:
            if json.load(f).get("key") == key:
                return _read_png(png)
    before = {k: {b.as_pointer() for b in getattr(bpy.data, k)} for k in DATA}
    sc = _setup_scene()
    size = sc.render.resolution_x, sc.render.resolution_y
    sc.render.resolution_x = sc.render.resolution_y = CLUMP_CELL
    tmp, n = os.path.join(bpy.app.tempdir, "tree_clump.png"), CLUMP_CELL
    out, raw = np.zeros((4 * n, CLUMP_LOOKS * n, 4), np.float32), {}
    for leaf in dict.fromkeys(l for l, _, _ in CLUMP_LEAVES):
        obj = _load(models[leaf], CLUMP_OBJECTS[leaf])
        crown, _ = _crown(obj)
        rng, obs = np.random.default_rng(7), []
        for x, y, z in ((-0.12, 0, 0.40), (0.13, 0.05, 0.44), (0.0, -0.05, 0.60), (0.02, 0.1, 0.5)):
            ob = bpy.data.objects.new("tree_bake_clump", crown)
            ob.location, ob.scale, ob.rotation_euler = (x, y, z), (0.27,) * 3, (*rng.normal(0, 0.3, 2), rng.uniform(0, 6.28))
            sc.collection.objects.link(ob)
            obs.append(ob)
        views = [_render(sc, tmp)]
        for ob in obs:  # the second view: from the side
            ob.location, ob.rotation_euler[2] = (-ob.location.y, ob.location.x, ob.location.z), ob.rotation_euler[2] + math.pi / 2
        views.append(_render(sc, tmp))
        raw[leaf] = views
        for ob in obs:
            bpy.data.objects.remove(ob)
    for k, (leaf, tint, lum) in enumerate(CLUMP_LEAVES):
        for view in range(2):
            for shade, level in enumerate((1.0, 0.62)):
                cell = _finish(raw[leaf][view], lum * level, tint)
                cell[:8, :, 3] = cell[-8:, :, 3] = 0  # clear of the neighbours in the mipmaps
                cell[:, :8, 3] = cell[:, -8:, 3] = 0
                r = shade * 2 + view
                out[r * n:(r + 1) * n, k * n:(k + 1) * n] = cell
    sc.render.resolution_x, sc.render.resolution_y = size
    bpy.data.scenes.remove(sc)
    for k in DATA:
        coll = getattr(bpy.data, k)
        for block in [b for b in coll if b.as_pointer() not in before[k]]:
            coll.remove(block)
    textures.write_png(png, out)
    with open(meta, "w") as f:
        json.dump({"key": key}, f)
    return out


def _render(sc, path):
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True, scene=sc.name)
    img = _read_png(path)
    os.remove(path)
    return img


def _finish(cell, target, tint=(1.0, 1.0, 1.0)):
    """A rendered cell -> sprite: its greens tinted, mean brightness to `target`, alpha firmed up for the alpha test (a mipmapped
    cut-out thins as its alpha averages down), and colour pushed out into the transparent pixels, so filtering doesn't
    pull dark fringes in from them."""
    rgb, a = cell[..., :3].copy(), cell[..., 3]
    solid = a > 0.5
    leaf = np.clip((rgb[..., 1] - rgb[..., 0]) / np.maximum(rgb[..., 1], 1e-3) / 0.1, 0, 1)[..., None]  # not the bark
    rgb *= 1 + leaf * (np.array(tint) - 1)
    if solid.any():
        lum = (rgb[solid] * (0.2126, 0.7152, 0.0722)).sum(-1).mean()
        rgb = np.clip(rgb * (target / max(lum, 1e-3)), 0, 1)
    a = np.clip((a - 0.15) / 0.5, 0, 1)
    w = (a > 0.99).astype(np.float32)
    filled = rgb * w[..., None]
    for r in (1, 2, 4, 8, 16, 32, 64):  # grow the colour outward, ring by ring
        if w.min() >= 1:
            break
        num = np.dstack([textures._box_blur(filled[..., k], r) for k in range(3)])
        den = textures._box_blur(w, r)
        grow = (w < 1) & (den > 1e-3)
        filled[grow] = num[grow] / den[grow][..., None]
        w = np.where(grow, 1.0, w)
    mean = rgb[solid].mean(0) if solid.any() else np.array(SKY)
    filled[w < 1] = mean
    return np.dstack((np.where(a[..., None] > 0.99, rgb, filled), a))


DATA = ("objects", "meshes", "materials", "images", "node_groups", "textures", "worlds", "cameras", "lights",
        "curves", "collections")


def bake(models):
    """Render every kind from VIEWS sides -> the atlas (VIEWS * CELL, len(KINDS) * CELL, 4). Everything it adds to
    bpy.data is removed again (the track's .blend stays as it was)."""
    before = {k: {b.as_pointer() for b in getattr(bpy.data, k)} for k in DATA}
    sc = _setup_scene()
    tmp = os.path.join(bpy.app.tempdir, "tree_bake.png")
    out = np.zeros((VIEWS * CELL, len(KINDS) * CELL, 4), np.float32)
    crowns = {}
    for k, kind in enumerate(KINDS):
        if "model" in kind:
            root = _load(models[kind["model"]], kind["object"])
            sc.collection.objects.link(root)
            co = np.empty(len(root.data.vertices) * 3, np.float32)
            root.data.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
        else:
            if kind["leaf"] not in crowns:
                obj = _load(models[kind["leaf"]], CLUMP_OBJECTS[kind["leaf"]])
                crowns[kind["leaf"]] = _crown(obj)
                me = obj.data
                bpy.data.objects.remove(obj)
                bpy.data.meshes.remove(me)
            root, co = _compose(sc, kind, *crowns[kind["leaf"]], seed=40 + k)
        top = 1.01 * co[:, 2].max()
        for view in range(VIEWS):
            ang = math.radians(90 * view)
            across = co[:, 0] * math.cos(ang) - co[:, 1] * math.sin(ang)  # image x after turning the tree by ang
            sx = 0.5 * CROWN_FILL / np.percentile(np.abs(across), 99.8)
            sz = (1 - TOP_MARGIN / CELL) / top
            root.rotation_euler, root.scale = (0.0, 0.0, ang), (sx, sx, sz)
            cell = _render(sc, tmp)
            out[view * CELL:(view + 1) * CELL, k * CELL:(k + 1) * CELL] = _finish(cell, TARGET_LUM[k], kind.get("tint", (1, 1, 1)))
            print(f"tree atlas: {kind['name']} view {view} done")
        for o in [*root.children, root]:  # free each tree before the next
            me = o.data
            bpy.data.objects.remove(o)
            if me and me.users == 0 and me not in [c for c, _ in crowns.values()]:
                bpy.data.meshes.remove(me)
    bpy.data.scenes.remove(sc)
    for k in DATA:  # the rest: the models' materials and images, the camera, sun, sky...
        coll = getattr(bpy.data, k)
        for block in [b for b in coll if b.as_pointer() not in before[k]]:
            coll.remove(block)
    return out
