# Copyright 2026 Mifsopo. All Rights Reserved.
"""What a model looks like outside the scene it was made in: even light, a neutral tone curve, no exposure (2026-12-27).

WHY, read off nine measured builds of three props. Two of three chairs were washed out as soon as they stood in a file viewer,
and neither builder saw it: both looked at the chair in their own three lights under AgX, which draws a pale base color a good
deal darker than it is. One of the two had asked for a little sheen (weight 0.15) as well, and the glTF exporter of Blender
4.2 to 5.2 writes the sheen's tint and not its weight, so the file held a full white sheen.

  studio(stage)     the light: an even sky that is brighter above, one soft sun, Khronos PBR Neutral, a plain backdrop
  sheen_as_written  the materials as that exporter writes them, while the picture is drawn
  sheen_carried     the same look with the weight inside the tint, so that the file says what the scene shows
  Points            points on the model a camera sees, with their material and base color: read once, compared in any picture
"""
from __future__ import annotations

import bpy
import mathutils
import numpy as np

ACROSS, UP = 48, 27
LEAST = 10                       # points of a material before anything is said about it
# Distances in CIE L*a*b*, lightness 0 to 100. The two chairs named above: 23 paler in base color than in the builder's own
# picture; the other builds 13 at most.
FAR = 18.0
# Two pictures from one place, one in each light: 18 and 16 for the washed-out chair, 11 at most for the other eight.
PAIR_FAR = 14.0


def lab(rgb):
    """L*, a*, b* of sRGB values 0 to 1, any shape with three channels last."""
    rgb = np.clip(np.asarray(rgb, dtype=np.float64)[..., :3], 0.0, 1.0)
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    xyz = lin @ np.array(((0.4339, 0.2126, 0.0177), (0.3762, 0.7152, 0.1095), (0.1899, 0.0722, 0.8728)))
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16.0 / 116.0)
    return np.stack((116.0 * f[..., 1] - 16.0, 500.0 * (f[..., 0] - f[..., 1]), 200.0 * (f[..., 1] - f[..., 2])), axis=-1)


def _coded(lin):
    lin = np.clip(np.asarray(lin, dtype=np.float64), 0.0, 1.0)
    return np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1.0 / 2.4) - 0.055)


def _shader(mat):
    """The Principled BSDF that is the material's surface, or None: one that is mixed or left lying says nothing alone."""
    tree = mat.node_tree if mat is not None and mat.use_nodes else None
    end = tree.get_output_node("ALL") or tree.get_output_node("CYCLES") if tree else None
    node = _from(end.inputs.get("Surface")) if end is not None else None
    return node if node is not None and node.type == "BSDF_PRINCIPLED" else None


def _untouched(color):
    """A new material's own light gray: nobody has chosen a color yet, as in a clay preview."""
    return not color.is_linked and all(abs(c - 0.8) < 1e-4 for c in color.default_value[:3])


def _from(socket):
    return socket.links[0].from_node if socket is not None and socket.is_linked and socket.links else None


def _plain_image(node):
    """The image of a texture node laid on by the mesh's own UV map, else None."""
    if node is None or node.type != "TEX_IMAGE" or node.image is None or node.image.source not in ("FILE", "GENERATED"):
        return None
    by = _from(node.inputs.get("Vector"))
    if by is not None and by.type not in ("UVMAP", "TEX_COORD"):
        return None
    return node.image if node.image.size[0] and node.image.size[1] else None


class Points:
    """Points of the model that `cam` sees in `sc`, on an even grid over the picture."""

    def __init__(self, sc, dg, cam, only=None, frame=None):
        """`frame` is the scene whose picture size counts when that is not `sc`."""
        self.rows, self.hits = {}, []                          # material name -> [(u, v, L*a*b* of the base color)]
        # a camera made a moment ago has no matrix_world yet
        m = (cam.matrix_world if cam.parent or cam.constraints else cam.matrix_basis).normalized()
        corners = cam.data.view_frame(scene=frame or sc)
        z = corners[0].z
        x0, x1 = min(c.x for c in corners), max(c.x for c in corners)
        y0, y1 = min(c.y for c in corners), max(c.y for c in corners)
        turn = m.to_3x3()
        start = m.translation + (turn @ mathutils.Vector((0, 0, -1))) * cam.data.clip_start
        for i in range(ACROSS):
            for j in range(UP):
                u, v = (i + 0.5) / ACROSS, (j + 0.5) / UP
                ray = turn @ mathutils.Vector((x0 + (x1 - x0) * u, y0 + (y1 - y0) * v, z))
                hit, _w, _n, face, by, _m = sc.ray_cast(dg, start, ray.normalized(), distance=cam.data.clip_end)
                if hit and (only is None or by.name in only):
                    self.hits.append((u, v, by.name, face))
        self._read(dg)

    def _read(self, dg):
        by_object = {}
        for h in self.hits:
            by_object.setdefault(h[2], []).append(h)
        pixels = {}
        for name, hits in by_object.items():
            ob = bpy.data.objects.get(name)
            ev = ob.evaluated_get(dg) if ob is not None and ob.type == "MESH" else None
            me = ev.data if ev is not None else None
            if me is None or not me.polygons:
                continue
            uv = me.uv_layers.active
            for slot in {me.polygons[h[3]].material_index for h in hits if h[3] < len(me.polygons)}:
                mat = ev.material_slots[slot].material if slot < len(ev.material_slots) else None
                node = _shader(mat)
                if node is None or not self._opaque(node):
                    continue
                color, metal = node.inputs["Base Color"], node.inputs["Metallic"]
                image = _plain_image(_from(color))
                if _untouched(color) or color.is_linked and (image is None or uv is None):
                    continue
                if not metal.is_linked and metal.default_value > 0.5:
                    continue                                   # a metal shows its surroundings, not its color
                split = _from(metal)
                metal_image = _plain_image(_from(split.inputs[0])) if split is not None and split.inputs else None
                channel = {"Red": 0, "Green": 1, "Blue": 2}.get(metal.links[0].from_socket.name) if metal.is_linked else None
                for u, v, _name, face in hits:
                    if face >= len(me.polygons) or me.polygons[face].material_index != slot:
                        continue
                    at = None
                    if uv is not None:
                        at = sum((uv.data[k].uv for k in me.polygons[face].loop_indices), mathutils.Vector((0.0, 0.0)))
                        at = at / me.polygons[face].loop_total
                    if metal_image is not None and channel is not None and at is not None \
                            and self._at(metal_image, at, pixels)[channel] > 0.5:
                        continue
                    rgb = self._at(image, at, pixels) if image is not None else _coded(color.default_value[:3])
                    if image is not None and image.colorspace_settings.name not in ("sRGB",):
                        rgb = _coded(rgb) if image.is_float else rgb
                    self.rows.setdefault(mat.name, []).append((u, v, lab(rgb[:3])))

    @staticmethod
    def _opaque(node):
        for name in ("Transmission Weight", "Transmission"):
            s = node.inputs.get(name)
            if s is not None:
                if s.is_linked or s.default_value > 0.3:
                    return False
                break
        glow, power = node.inputs.get("Emission Color") or node.inputs.get("Emission"), node.inputs.get("Emission Strength")
        if glow is not None and (glow.is_linked or max(glow.default_value[:3]) > 0.02) \
                and (power is None or power.is_linked or power.default_value > 0.05):
            return False
        a = node.inputs.get("Alpha")
        return a is None or a.is_linked or a.default_value > 0.7

    @staticmethod
    def _at(image, at, cache):
        from .ops_renderplus import _pixels                    # noqa: PLC0415
        if image.name not in cache:
            cache[image.name] = _pixels(image)
        px = cache[image.name]
        h, w = px.shape[:2]
        got = px[int((at[1] % 1.0) * h) % h, int((at[0] % 1.0) * w) % w]
        return got[:3] if px.shape[2] >= 3 else np.repeat(got[:1], 3)

    def base(self):
        """{material: [points, 3]}: L*a*b* of its base color where the camera sees it"""
        return {k: np.array([r[2] for r in rows]) for k, rows in self.rows.items() if len(rows) >= LEAST}

    def drawn(self, px):
        """The same of a picture (h, w, 3), bottom row first, at the same points."""
        h, w = px.shape[:2]
        def spot(u, v):                                        # three by three, so the grain of a quick picture is no color
            y, x = int(v * h), int(u * w)
            return px[max(y - 1, 0):y + 2, max(x - 1, 0):x + 2, :3].mean(axis=(0, 1))
        return {k: lab(np.array([spot(u, v) for u, v, _l in rows]))
                for k, rows in self.rows.items() if len(rows) >= LEAST}


def far_apart(scene, viewer, limit=PAIR_FAR):
    """[{material, off, viewer: "paler, more colorful"}] where the picture in the scene's light and the one in a viewer's
    differ by more than `limit` at the middle one of the points, the furthest first."""
    rows = []
    for k in scene:
        d = viewer[k] - scene[k]
        off = float(np.median(np.linalg.norm(d, axis=1)))
        if off <= limit:
            continue
        light = float(np.median(d[:, 0]))
        rich = float(np.median(np.linalg.norm(viewer[k][:, 1:], axis=1) - np.linalg.norm(scene[k][:, 1:], axis=1)))
        words = [w for w, on in (("paler", light > 6.0), ("darker", light < -6.0), ("more colorful", rich > 6.0),
                                 ("grayer", rich < -6.0)) if on]
        rows.append({"material": k, "off": round(off), "inAViewer": ", ".join(words) or "another hue"})
    return sorted(rows, key=lambda r: -r["off"])[:6]


def paler_outside(base, picture, limit=FAR):
    """[{material, lightness, baseColor}] whose base color is much paler than the picture draws it. Even light shows about the
    base color, so that is what a viewer or an engine will show. The other way round says nothing: a highlight does that."""
    rows = []
    for k in base:
        a, b = float(np.median(picture[k][:, 0])), float(np.median(base[k][:, 0]))
        if float(np.median(base[k][:, 0] - picture[k][:, 0])) > limit:
            rows.append({"material": k, "lightness": round(a), "baseColor": round(b)})
    return sorted(rows, key=lambda r: r["lightness"] - r["baseColor"])[:6]


def sheens(mats):
    """[(material, weight socket, tint socket)] whose sheen weight the glTF exporter leaves out."""
    out = []
    for mat in mats:
        node = _shader(mat)
        weight, tint = (node.inputs.get(n) for n in ("Sheen Weight", "Sheen Tint")) if node is not None else (None, None)
        if weight is None or tint is None or tint.type != "RGBA" or weight.is_linked or tint.is_linked:
            continue
        if 0.0 < weight.default_value < 1.0 and max(tint.default_value[:3]) > 0.0:
            out.append((mat, weight, tint))
    return out


def sheen_carried(mats, undo):
    """Move each such weight into its tint. The shader multiplies the two, so the scene looks the same and the file is right.
    Returns the material names; what was there goes on `undo`."""
    names = []
    for mat, weight, tint in sheens(m for m in mats if m is not None and m.library is None):
        w, t = weight.default_value, tuple(tint.default_value)
        undo.append(lambda a=weight, b=tint, w=w, t=t: (setattr(a, "default_value", w), setattr(b, "default_value", t)))
        tint.default_value = tuple(c * w for c in t[:3]) + (t[3],)
        weight.default_value = 1.0
        names.append(mat.name)
    return names


def sheen_as_written(mats, undo):
    for _mat, weight, _tint in sheens(m for m in mats if m is not None and m.library is None):
        undo.append(lambda a=weight, w=weight.default_value: setattr(a, "default_value", w))
        weight.default_value = 1.0


def studio(stage, name, made):
    """Light `stage` like a file viewer; the new sun goes on `made`. The world is new and the caller's to remove."""
    world = bpy.data.worlds.new(name)
    if bpy.app.version < (5, 0):
        world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()
    new, link = tree.nodes.new, tree.links.new
    end, path, pick = new("ShaderNodeOutputWorld"), new("ShaderNodeLightPath"), new("ShaderNodeMixShader")
    sky, back, where, split, ramp = (new(k) for k in ("ShaderNodeBackground", "ShaderNodeBackground", "ShaderNodeTexCoord",
                                                    "ShaderNodeSeparateXYZ", "ShaderNodeMapRange"))
    link(where.outputs["Generated"], split.inputs[0])
    link(split.outputs["Z"], ramp.inputs["Value"])
    for key, v in (("From Min", -1.0), ("From Max", 1.0), ("To Min", 0.45), ("To Max", 1.15)):
        ramp.inputs[key].default_value = v
    link(ramp.outputs[0], sky.inputs["Strength"])
    sky.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    back.inputs["Color"].default_value = (0.36, 0.36, 0.36, 1.0)
    link(path.outputs["Is Camera Ray"], pick.inputs[0])
    link(sky.outputs[0], pick.inputs[1])
    link(back.outputs[0], pick.inputs[2])
    link(pick.outputs[0], end.inputs["Surface"])
    stage.world = world
    data = bpy.data.lights.new(name + "Sun", "SUN")
    data.energy, data.angle = 1.2, 0.35
    sun = bpy.data.objects.new(name + "Sun", data)
    sun.rotation_euler = (0.75, 0.0, -0.45)                    # from above, in front and a little to the left
    stage.collection.objects.link(sun)
    made.append(sun)
    view = stage.view_settings
    stage.display_settings.display_device = "sRGB"
    for transform in ("Khronos PBR Neutral", "Standard"):
        try:
            view.view_transform = transform
            break
        except TypeError:                                      # a color set-up of the studio's own without it
            continue
    view.look, view.exposure, view.gamma = "None", 0.0, 1.0
    if "CYCLES" in stage.render.engine:
        c = stage.cycles
        c.max_bounces, c.diffuse_bounces, c.glossy_bounces = 4, 1, 2
        c.caustics_reflective = c.caustics_refractive = False
    return world


def has_light(sc):
    """Whether the scene has light of its own to compare with."""
    if any(o.type == "LIGHT" and not o.hide_render for o in sc.objects):
        return True
    w = sc.world
    return w is not None and w.node_tree is not None and any(n.type in ("TEX_ENVIRONMENT", "TEX_SKY") for n in w.node_tree.nodes)
