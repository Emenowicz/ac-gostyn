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
from trackgen import TREE_VARIANTS, TREE_VIEWS

# trackgen's tree kinds: 0-2 broadleaf (chosen by position), 3 the conifer (only where a tree asks for it).
# (asset, object, turn in degrees, crown copies): the third kind is the first tree from two other sides. The models
# are open-crowned (Mediterranean), the trees round the track dense (photo, DSM): broadleaf crowns get extra copies
# of their leaves and branches, turned round the crown's axis and a little smaller (no trunk: one trunk stays)
KINDS = [("tree_small_02", "tree_small_02_LOD0", 0, 2), ("island_tree_01", "island_tree_01_LOD0", 0, 2),
         ("tree_small_02", "tree_small_02_LOD0", 135, 2), ("fir_tree_01", "fir_tree_01_a_LOD0", 0, 0)]
CROWN_MATERIALS = ("leaves", "branches", "twig")  # material names of a model's crown (the rest is trunk)
COPY_SCALE = 0.85
VIEWS = TREE_VIEWS
assert len(KINDS) == TREE_VARIANTS
CELL = 1024  # px per cell (square: the trees near the track are about as tall as their planes are wide)
CROWN_FILL = 0.83
TOP_MARGIN = 8  # px: the cells don't touch (bilinear filtering and mipmaps would pull in the next cell's trunk)
SAMPLES = 64
# mean sRGB luminance of each kind's opaque pixels: those of the procedural sprites the track was lit for (AC lights
# the sprites like the ground, normal up - the shading is in the texture); the conifer darker
TARGET_LUM = (0.22, 0.24, 0.20, 0.15)
SKY, GROUND = (0.55, 0.65, 0.80), (0.10, 0.16, 0.05)


def cache_key(models):
    """Changes when this file or a model does: the cached atlas is rebuilt."""
    h = hashlib.sha1()
    with open(__file__, "rb") as f:
        h.update(f.read())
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
        json.dump({"key": key, "kinds": KINDS, "views": VIEWS, "cell": CELL}, f, indent=1)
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


def _crown_copies(sc, obj, co, copies):
    """`copies` extra crowns (obj's leaf and branch faces) parented to obj, turned round the vertical through the
    crown's centre and scaled by COPY_SCALE about it -> their vertices in obj's space (for the framing)."""
    import bmesh
    if not copies:
        return []
    keep = [i for i, m in enumerate(obj.data.materials) if m and any(k in m.name for k in CROWN_MATERIALS)]
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.material_index not in keep], context="FACES")
    crown = bpy.data.meshes.new(obj.name + "_crown")
    bm.to_mesh(crown)
    bm.free()
    for i, m in enumerate(obj.data.materials):
        crown.materials.append(m)
    pts = np.empty(len(crown.vertices) * 3, np.float32)
    crown.vertices.foreach_get("co", pts)
    pts = pts.reshape(-1, 3)
    cx, cy = pts[:, 0].mean(), pts[:, 1].mean()
    out = []
    for k in range(copies):
        phi = 2 * math.pi * (k + 1) / (copies + 1)
        c, s = math.cos(phi), math.sin(phi)
        dup = bpy.data.objects.new(f"{obj.name}_crown_{k}", crown)
        dup.parent = obj
        # about (cx, cy, 0): rotate by phi, scale (the crown stays on its trunk's top, a little lower)
        dup.location = (cx - COPY_SCALE * (c * cx - s * cy), cy - COPY_SCALE * (s * cx + c * cy), 0.0)
        dup.rotation_euler, dup.scale = (0.0, 0.0, phi), (COPY_SCALE,) * 3
        sc.collection.objects.link(dup)
        x, y = pts[:, 0] * c - pts[:, 1] * s, pts[:, 0] * s + pts[:, 1] * c
        out.append(np.column_stack((COPY_SCALE * x + dup.location[0], COPY_SCALE * y + dup.location[1],
                                    COPY_SCALE * pts[:, 2])))
    return out


def _render(sc, path):
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True, scene=sc.name)
    img = _read_png(path)
    os.remove(path)
    return img


def _finish(cell, target):
    """A rendered cell -> sprite: mean brightness to `target`, alpha firmed up for the alpha test (a mipmapped
    cut-out thins as its alpha averages down), and colour pushed out into the transparent pixels, so filtering doesn't
    pull dark fringes in from them."""
    rgb, a = cell[..., :3].copy(), cell[..., 3]
    solid = a > 0.5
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
    for kind, (asset, name, turn, copies) in enumerate(KINDS):
        obj = _load(models[asset], name)
        sc.collection.objects.link(obj)
        co = np.empty(len(obj.data.vertices) * 3, np.float32)
        obj.data.vertices.foreach_get("co", co)
        co = np.concatenate([co.reshape(-1, 3)] + _crown_copies(sc, obj, co.reshape(-1, 3), copies))
        top = co[:, 2].max()
        for view in range(VIEWS):
            ang = math.radians(turn + 90 * view)
            across = co[:, 0] * math.cos(ang) - co[:, 1] * math.sin(ang)  # image x after turning the tree by ang
            sx = 0.5 * CROWN_FILL / np.abs(across).max()
            sz = (1 - TOP_MARGIN / CELL) / top
            obj.rotation_euler, obj.scale = (0.0, 0.0, ang), (sx, sx, sz)
            cell = _render(sc, tmp)
            out[view * CELL:(view + 1) * CELL, kind * CELL:(kind + 1) * CELL] = _finish(cell, TARGET_LUM[kind])
            print(f"tree atlas: {asset} view {view} done")
        meshes = {o.data.as_pointer(): o.data for o in [*obj.children, obj]}
        for o in [*obj.children, obj]:  # free each model before the next (a few GB each)
            bpy.data.objects.remove(o)
        for m in meshes.values():
            bpy.data.meshes.remove(m)
    bpy.data.scenes.remove(sc)
    for k in DATA:  # the rest: the models' materials and images, the camera, sun, sky...
        coll = getattr(bpy.data, k)
        for block in [b for b in coll if b.as_pointer() not in before[k]]:
            coll.remove(block)
    return out
