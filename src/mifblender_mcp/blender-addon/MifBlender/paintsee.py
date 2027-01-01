"""Pictures of what paint_texture just painted: the object from six sides, the painted spot from close by, and one layer's mask in
black and white from the same places.

WHY (spec, "See a painted layer", 2026-12-27): a caller judged a layer by its coverage number, or built cameras, lights and a material
by hand to look at it. A mark on the wrong side of the object has the right number.

THE SCENE IS LEFT ALONE. A copy of the object, with its modifiers, is rendered in a scene of its own by Cycles on the processor, so it
works without a window or a graphics card; everything made for it is removed again. The painted maps are shown on every material slot
that uses one of them, on all slots when none does, wired here and not read from the object's material.
"""
from __future__ import annotations

import math
import os
import tempfile
import time

import bpy

from .ops_common import MifOpError, abs_output_path, check_output_path, own_layers, take, take_float, take_int

SIDES = ("FRONT", "RIGHT", "BACK", "LEFT", "TOP", "BOTTOM")
KEYS = ("folder", "name", "layer", "closeCm", "sizePx", "samples")


def parse(raw, params, tail):
    """see checked before anything is painted."""
    if not isinstance(raw, dict) or set(raw) - set(KEYS):
        raise MifOpError("see takes {%s}, got %r. %s" % (", ".join(KEYS), raw, tail))
    folder = take(raw, "folder", default=None, kind=str)
    if not folder:
        raise MifOpError("see.folder is required: where the pictures go. %s" % tail)
    name = take(raw, "name", default="seen", kind=str)
    if not name or len(name) > 64 or not all(c.isalnum() or c in "_-." for c in name):
        raise MifOpError("see.name is 1-64 letters, digits, '_', '-' or '.', got %r. %s" % (name, tail))
    size, samples = take_int(raw, "sizePx", default=512), take_int(raw, "samples", default=16)
    close = take_float(raw, "closeCm", default=40.0)
    if not 32 <= size <= 2048 or not 1 <= samples <= 1024 or not 0.1 <= close <= 100000.0:
        raise MifOpError("see.sizePx is 32-2048, samples 1-1024 and closeCm 0.1-100000, got %r, %r and %r. %s"
                         % (size, samples, close, tail))
    if params.get("render") is False:
        raise MifOpError("see shows what was painted and render false paints nothing. %s" % tail)
    files = {}
    for key in ("sides", "spot", "layerSides", "layerSpot"):
        p = os.path.join(folder, "%s_%s.png" % (name, key))
        files[key] = abs_output_path(p)
        check_output_path(p, files[key], "rendered")
    return {"files": files, "layer": take(raw, "layer", default=None, kind=str), "sizePx": size, "samples": samples, "closeCm": close}


def choose(see, parsed, obj, tail):
    """The layer to show, marked so that its mask is kept: the one named, or the top one that is shown."""
    if obj is None:
        raise MifOpError("see renders the object the maps are on - pass object. %s" % tail)
    shown = [lay for lay in parsed if not lay["hidden"] and not any(f["hidden"] for f in lay["folders"])]
    hits = [lay for lay in shown if see["layer"] in (None, lay["name"])]
    if not hits and see["layer"] is not None:
        raise MifOpError("see.layer '%s' is not a layer that is shown; those are %s. %s"
                         % (see["layer"], ", ".join("'%s'" % lay["name"] for lay in shown) or "none", tail))
    if hits:
        hits[-1]["seen"] = see
        see["layer"] = hits[-1]["name"]


def _spot(np, S, mask, close):
    """(middle, facing) of the closeCm wide place that holds the most of the mask, in the surface's cm, or None without a mask."""
    v = mask[S.tex] * S.tau[S.tri] ** 2
    on = np.nonzero(v > 0)[0]
    if not len(on):
        return None
    P, v, tri = S.P[on], v[on], S.tri[on]
    best = None
    for shift in (0.0, 0.5):                               # a spot on a cell's border is whole in the other grid
        c = np.floor(P / close + shift).astype(np.int64)
        c -= c.min(axis=0)
        n = c.max(axis=0) + 1
        _k, cell = np.unique((c[:, 0] * n[1] + c[:, 1]) * n[2] + c[:, 2], return_inverse=True)
        side = np.argmax(np.abs(S.N[tri]), axis=1)
        cell = cell.ravel() * 6 + side * 2 + (S.N[tri, side] > 0)       # each side of a thin wall on its own
        full = np.bincount(cell, weights=v)
        if best is None or full.max() > best[0] * 1.001:
            best = (full.max(), np.nonzero(cell == int(full.argmax()))[0])
    w = v[best[1]][:, None]
    middle = (P[best[1]] * w).sum(axis=0) / w.sum()
    near = best[1][int(((P[best[1]] - middle) ** 2).sum(axis=1).argmin())]
    facing = (S.N[tri[best[1]]] * w).sum(axis=0)
    return P[near].astype(float), (facing / max(float(np.sqrt(facing.dot(facing))), 1e-9)).astype(float)


def _wire(tree, see):
    """The painted maps on a Principled shader."""
    nodes, link = tree.nodes, tree.links.new
    nodes.clear()
    out, bsdf = nodes.new("ShaderNodeOutputMaterial"), nodes.new("ShaderNodeBsdfPrincipled")
    link(bsdf.outputs[0], out.inputs["Surface"])
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = see["uvMap"]
    tex = {}

    def read(role):
        img, ch = see["maps"][role]
        if img.name not in tex:
            tex[img.name] = nodes.new("ShaderNodeTexImage")
            tex[img.name].image = img
            link(uv.outputs[0], tex[img.name].inputs["Vector"])
        if ch is None or ch == "A":
            return tex[img.name].outputs["Alpha" if ch else "Color"]
        split = nodes.new("ShaderNodeSeparateColor")
        link(tex[img.name].outputs["Color"], split.inputs[0])
        return split.outputs["RGB".index(ch)]
    for role, sock in (("color", "Base Color"), ("roughness", "Roughness"), ("metallic", "Metallic")):
        if role in see["maps"]:
            link(read(role), bsdf.inputs[sock])
    if "normal" in see["maps"]:
        bent, col = nodes.new("ShaderNodeNormalMap"), read("normal")
        bent.uv_map = see["uvMap"]
        if see["green"] == "DIRECTX":
            split, flip, join = (nodes.new("ShaderNode" + k) for k in ("SeparateColor", "Math", "CombineColor"))
            flip.operation = "SUBTRACT"
            flip.inputs[0].default_value = 1.0
            link(col, split.inputs[0])
            link(split.outputs[1], flip.inputs[1])
            for k, s in enumerate((split.outputs[0], flip.outputs[0], split.outputs[2])):
                link(s, join.inputs[k])
            col = join.outputs[0]
        link(col, bent.inputs["Color"])
        link(bent.outputs[0], bsdf.inputs["Normal"])
    elif "height" in see["maps"]:
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Distance"].default_value = 2.0 * see["heightRangeCm"] / see["cm"]
        link(read("height"), bump.inputs["Height"])
        link(bump.outputs[0], bsdf.inputs["Normal"])


def _wire_mask(tree, img, uv_name):
    """The mask as light, black where the layer paints nothing."""
    nodes, link = tree.nodes, tree.links.new
    nodes.clear()
    out, glow, tex, uv = (nodes.new("ShaderNode" + k) for k in ("OutputMaterial", "Emission", "TexImage", "UVMap"))
    uv.uv_map, tex.image = uv_name, img
    link(uv.outputs[0], tex.inputs["Vector"])
    link(tex.outputs["Color"], glow.inputs["Color"])
    link(glow.outputs[0], out.inputs["Surface"])


def _nodes(db):
    if getattr(db, "node_tree", None) is None:
        db.use_nodes = True
    return db.node_tree


def pictures(np, see):
    """Renders the files. see also holds object, uvMap, maps, green, heightRangeCm, w, h and the layer's mask from the painting."""
    from mathutils import Euler, Matrix, Vector   # noqa: PLC0415
    from . import surfacebrush as SB   # noqa: PLC0415
    from .ops_create import _VIEW_ROTATION   # noqa: PLC0415
    from .ops_render import _rs_write_png   # noqa: PLC0415
    t0, obj, w, h, n = time.time(), see["object"], see["w"], see["h"], see["sizePx"]
    see["cm"] = cm = 100.0 * float(bpy.context.scene.unit_settings.scale_length or 1.0)
    bpy.context.view_layer.update()
    mask = see.pop("mask", None)
    mask = np.clip(mask, 0.0, 1.0).astype(np.float32).ravel() if mask is not None else None
    spot = None
    if mask is not None:
        S = SB.Surface(np, obj, see["uvMap"], w, h, None, cm)
        spot = _spot(np, S, mask, see["closeCm"])
        if spot is not None:
            back = see["closeCm"] * 1.4
            hit = S.bvh.ray_cast(Vector(spot[0] + spot[1] * 0.05), Vector(spot[1]), back)     # no wall between camera and spot
            if hit[0] is not None:
                back = max(hit[3] * 0.9, 0.1)
            spot = (Vector((spot[0] + S.origin) / cm), Vector(spot[1]), back / cm, min(back / 1.4, see["closeCm"]) / cm)
        del S
    made, home = [], tempfile.mkdtemp(prefix="mif_see_")

    def keep(store, *args, **kw):
        db = store.new(*args, **kw)
        made.append((store, db))
        return db
    try:
        sc = keep(bpy.data.scenes, "MifSee")
        mesh = own_layers(obj.data.copy())
        made.append((bpy.data.meshes, mesh))
        ob = obj.copy()
        made.append((bpy.data.objects, ob))
        ob.data, ob.parent, ob.matrix_world, ob.hide_render = mesh, None, obj.matrix_world.copy(), False
        sc.collection.objects.link(ob)
        shader = keep(bpy.data.materials, "MifSee")
        _wire(_nodes(shader), see)
        painted = {img.name for img, _c in see["maps"].values()}
        uses = [i for i, s in enumerate(ob.material_slots) if s.material is not None and s.material.node_tree is not None
                and any(getattr(nd, "image", None) is not None and nd.image.name in painted for nd in s.material.node_tree.nodes)]
        if not len(ob.material_slots):
            mesh.materials.append(shader)
        slots = [ob.material_slots[i] for i in uses or range(len(ob.material_slots))]
        world = keep(bpy.data.worlds, "MifSee")
        bg = next(nd for nd in _nodes(world).nodes if nd.type == "BACKGROUND")
        sun_data = keep(bpy.data.lights, "MifSee", "SUN")
        sun_data.angle = 0.1
        sun, cam_data = keep(bpy.data.objects, "MifSeeSun", sun_data), keep(bpy.data.cameras, "MifSee")
        cam = keep(bpy.data.objects, "MifSeeCam", cam_data)
        sc.collection.objects.link(sun)
        sc.collection.objects.link(cam)
        sc.camera, sc.world, sc.render.engine = cam, world, "CYCLES"
        sc.cycles.device = "CPU"
        if hasattr(sc.cycles, "use_denoising"):
            sc.cycles.use_denoising = False
        rd = sc.render
        rd.film_transparent = False
        rd.resolution_x = rd.resolution_y = n
        rd.resolution_percentage = 100
        rd.image_settings.file_format, rd.image_settings.color_mode, rd.image_settings.color_depth = "PNG", "RGB", "8"

        corners = [ob.matrix_world @ Vector(c) for c in ob.bound_box]
        lo, hi = (Vector([f(c[i] for c in corners) for i in range(3)]) for f in (min, max))
        middle, reach = (lo + hi) * 0.5, max((hi - lo).length, 1e-4)

        def shoot(place):
            """One tile as rows, the top one first."""
            if place == "SPOT":
                at, facing, back, wide = spot
                rot = facing.to_track_quat("Z", "Y").to_matrix()
                if abs(facing.z) < 0.99:                   # upright, as somebody stands before it
                    right = Vector((0, 0, 1)).cross(facing).normalized()
                    rot = Matrix((right, facing.cross(right), facing)).transposed()
                cam_data.type, cam_data.sensor_width = "PERSP", 36.0
                cam_data.angle = 2.0 * math.atan(wide * 0.5 / back)
            else:
                rot = Euler([math.radians(a) for a in _VIEW_ROTATION[place]], "XYZ").to_matrix()
                at, back = middle, reach
                cam_data.type, cam_data.ortho_scale = "ORTHO", max(
                    max(abs((rot.transposed() @ (c - middle))[i]) for c in corners) for i in (0, 1)) * 2.1 or 1e-4
            cam_data.clip_start, cam_data.clip_end = back * 0.001, back + 2.0 * reach
            cam.matrix_world = Matrix.Translation(at + rot.col[2] * back) @ rot.to_4x4()
            sun.matrix_world = (rot @ Euler((math.radians(-45), math.radians(-35), 0)).to_matrix()).to_4x4()
            rd.filepath = os.path.join(home, "t.png")
            bpy.ops.render.render(write_still=True, scene=sc.name)
            img = bpy.data.images.load(rd.filepath, check_existing=False)
            try:
                px = np.empty(n * n * 4, dtype=np.float32)
                img.pixels.foreach_get(px)
            finally:
                bpy.data.images.remove(img)
            return px.reshape(n, n, 4)[::-1]

        def both(sides_file, spot_file):
            tiles = [shoot(v) for v in SIDES]
            os.makedirs(os.path.dirname(see["files"][sides_file]), exist_ok=True)
            _rs_write_png(np, see["files"][sides_file], np.concatenate([np.concatenate(tiles[:3], axis=1),
                                                                        np.concatenate(tiles[3:], axis=1)], axis=0))
            wrote[sides_file] = see["files"][sides_file]
            if spot is not None:
                _rs_write_png(np, see["files"][spot_file], shoot("SPOT"))
                wrote[spot_file] = see["files"][spot_file]

        def dress(mat):
            for s in slots or ob.material_slots:
                s.link, s.material = "OBJECT", mat
        wrote = {}
        dress(shader)
        sc.cycles.samples = see["samples"]
        sc.view_settings.view_transform = "Standard"
        bg.inputs["Color"].default_value, sun_data.energy = (0.35, 0.36, 0.38, 1.0), 2.5
        both("sides", "spot")
        if mask is not None:
            img = keep(bpy.data.images, "MifSee", w, h)
            img.colorspace_settings.name = "Non-Color"
            img.pixels.foreach_set(np.stack([mask, mask, mask, np.ones_like(mask)], axis=1).ravel())
            img.update()
            white = keep(bpy.data.materials, "MifSeeMask")
            _wire_mask(_nodes(white), img, see["uvMap"])
            if uses:                                       # the other slots have no part in the layer
                dark = keep(bpy.data.materials, "MifSeeDark")
                nodes = _nodes(dark).nodes
                nodes.clear()
                for i, s in enumerate(ob.material_slots):
                    if i not in uses:
                        s.link, s.material = "OBJECT", dark
            dress(white)
            sc.cycles.samples = min(see["samples"], 8)
            sc.view_settings.view_transform = "Raw"
            bg.inputs["Color"].default_value, sun_data.energy = (0.0, 0.05, 0.2, 1.0), 0.0        # blue: not a part of the object
            both("layerSides", "layerSpot")
    finally:
        for store, db in reversed(made):
            try:
                store.remove(db)
            except (ReferenceError, RuntimeError):
                pass
        try:
            for f in os.listdir(home):
                os.remove(os.path.join(home, f))
            os.rmdir(home)
        except OSError:
            pass
    out = {"files": wrote, "order": list(SIDES), "layer": see["layer"], "seconds": round(time.time() - t0, 2)}
    if spot is not None:
        out["spot"] = {"at": [round(c, 5) for c in spot[0]], "facing": [round(c, 4) for c in spot[1]], "wideCm": round(spot[3] * cm, 3)}
    elif mask is not None:
        out["note"] = "the layer paints nothing on the object, so there is no spot"
    return out
