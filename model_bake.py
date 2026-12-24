"""Runs inside Blender: a hand-made model (assets/<name>.blend) -> one mesh with one baked texture, for trackgen.

    blender -b assets/<name>.blend --python-exit-code 1 -P model_bake.py -- <out.json> [texture px] [--paint #rrggbb]

Every mesh visible in renders is taken with its modifiers, joined, triangulated and unwrapped anew; its materials
(any nodes, image textures too) are baked into <out>.png - colour x ambient occlusion - and their relief into
<out>_nm.png. So a model may use whatever materials it likes; AC gets one draw call. The .blend itself isn't changed.

Model axes: metres, z up, the origin on the ground in the middle of the front wall, x to the right as seen from the
front, y into the building (trackgen places it on the footprint's `sign_edge`). Called by build.load_models (cached).

A car (scene property `smooth`): origin on the ground under its middle, y towards the bonnet; its smooth shading goes
into "normals", and --paint recolours every RGB node named "paint" (one .blend, many colours).
"""
import json
import os
import sys

import bpy
import numpy as np

AO_DISTANCE, AO_FLOOR, AO_SAMPLES, MARGIN_PX = 1.2, 0.35, 48, 12  # metres; how dark the deepest corner gets


def joined():
    """All rendered meshes as one new object, modifiers applied, in world space."""
    deps, parts = bpy.context.evaluated_depsgraph_get(), []
    for ob in [o for o in bpy.context.scene.objects if o.type in ("MESH", "CURVE", "FONT") and not o.hide_render]:
        me = bpy.data.meshes.new_from_object(ob.evaluated_get(deps), preserve_all_data_layers=True, depsgraph=deps)
        if not me.polygons:
            continue
        me.transform(ob.matrix_world)
        if ob.matrix_world.determinant() < 0:
            me.flip_normals()
        src = next((l for l in me.uv_layers if l.active_render), None)  # the image textures' layer, whatever its name
        uv = np.zeros(len(me.loops) * 2, np.float32)
        if src:
            src.data.foreach_get("uv", uv)
        me.uv_layers.new(name="model").data.foreach_set("uv", uv)
        parts.append(bpy.data.objects.new("bake", me))
    assert parts, "no meshes in the model"
    for ob in list(bpy.context.scene.objects):
        ob.hide_render = True
        ob.select_set(False)
    for p in parts:
        bpy.context.scene.collection.objects.link(p)
        p.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.object.join()
    return bpy.context.view_layer.objects.active


def bake(ob, kind, size, colorspace, samples, **kw):
    """One bake pass of ob into a new image -> (h, w, 3) array, row 0 = bottom."""
    img = bpy.data.images.new("bake_" + kind, size, size)
    img.colorspace_settings.name = colorspace
    for slot in ob.material_slots:
        nodes = slot.material.node_tree.nodes
        node = nodes.get("bake_target") or nodes.new("ShaderNodeTexImage")
        node.name, node.image = "bake_target", img
        nodes.active = node
    bpy.context.scene.cycles.samples = samples
    bpy.ops.object.bake(type=kind, margin=MARGIN_PX, margin_type="EXTEND", use_clear=True, **kw)
    px = np.empty(size * size * 4, np.float32)
    img.pixels.foreach_get(px)
    return px.reshape(size, size, 4)[..., :3]


def linear(hex_colour):
    rgb = [int(hex_colour.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return (*(((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in rgb), 1.0)


def main(out, size=None, paint=None):
    scene = bpy.context.scene
    if paint:
        nodes = [n for m in bpy.data.materials if m.node_tree for n in m.node_tree.nodes if n.name == "paint"]
        assert nodes, "--paint: no RGB node named paint in the model"
        for n in nodes:
            n.outputs[0].default_value = linear(paint)
    size = size or int(scene.get("texture_px", 2048))  # a custom property of the .blend's scene, for big buildings
    ob = joined()
    me = ob.data
    if not me.materials:
        me.materials.append(bpy.data.materials.new("plain"))
    for m in me.materials:
        if not m.node_tree:
            m.use_nodes = True
    layer = me.uv_layers.new(name="bake")
    me.uv_layers.active = layer  # baked into; image textures read the render layer (joining and adding one reset it)
    me.uv_layers["model"].active_render = True
    assert [l.name for l in me.uv_layers if l.active_render] == ["model"], "image textures would be read with the wrong UVs"
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.quads_convert_to_tris()
    bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.002, area_weight=0.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    if scene.world is None:
        scene.world = bpy.data.worlds.new("w")
    scene.world.light_settings.distance = AO_DISTANCE
    colour = bake(ob, "DIFFUSE", size, "sRGB", 4, pass_filter={"COLOR"})
    relief = bake(ob, "NORMAL", size, "Non-Color", 4)
    bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 0, 0))  # the ground darkens the foot of the walls
    ground = bpy.context.active_object
    ground.hide_render = False
    ground.select_set(False)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    ao = bake(ob, "AO", size, "Non-Color", AO_SAMPLES)[..., :1]
    base = os.path.splitext(out)[0]
    for path, px, space in ((base + ".png", colour * (AO_FLOOR + (1 - AO_FLOOR) * ao), "sRGB"), (base + "_nm.png", relief, "Non-Color")):
        img = bpy.data.images.new(os.path.basename(path), size, size)
        img.colorspace_settings.name = space
        img.pixels.foreach_set(np.dstack((px, np.ones((size, size)))).astype(np.float32).ravel())
        img.filepath_raw, img.file_format = path, "PNG"
        img.save()
    uv = me.uv_layers["bake"].data
    index, verts, uvs, faces, normals, smooth = {}, [], [], [], [], bool(scene.get("smooth"))
    me.calc_loop_triangles()
    for tri in me.loop_triangles:
        if tri.area < 1e-8:
            continue
        face = []
        for li in tri.loops:
            vi, (u, v) = me.loops[li].vertex_index, uv[li].uv
            key = (vi, round(u, 5), round(v, 5))
            if smooth:
                key += tuple(round(c, 3) for c in me.corner_normals[li].vector)
            if key not in index:
                index[key] = len(verts)
                verts.append([round(c, 4) for c in me.vertices[vi].co])
                uvs.append([key[1], key[2]])
                normals.append(key[3:])
            face.append(index[key])
        faces.append(face)
    with open(out, "w") as f:
        json.dump({"verts": verts, "faces": faces, "uvs": uvs, **({"normals": normals} if smooth else {})}, f)
    print(f"model -> {out}: {len(verts)} vertices, {len(faces)} triangles, {size} px")


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    colour = args.pop(args.index("--paint") + 1) if "--paint" in args else None
    args = [a for a in args if a != "--paint"]
    main(os.path.abspath(args[0]), *(int(a) for a in args[1:2]), paint=colour)
